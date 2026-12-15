"""Build each handler exactly as Lambda would and run it with ONLY the
environment variables Terraform sets for that function (parsed from
infra/modules/*/main.tf, so this test cannot drift from Terraform), plus the
variables the Lambda runtime itself provides.

Regression test for the F-03/F-04 integration failure: the evaluation Lambda
crashed at start-up with KeyError 'READINGS_TABLE', a variable Terraform (rightly)
never gave it, because its role has no access to the readings table.
"""
import pathlib
import re
from decimal import Decimal
from unittest import mock

import boto3
import hcl2
import pytest
from moto import mock_aws

from tests.unit.fakes import LOC, stream_record

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

# Set by the Lambda runtime itself (not by Terraform).
RUNTIME_ENV = {
    "AWS_REGION": "af-south-1", "AWS_DEFAULT_REGION": "af-south-1",
    "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_SESSION_TOKEN": "testing",
    "AWS_LAMBDA_FUNCTION_NAME": "test",
}


def _unquote(key):
    return key.strip('"')


def terraform_env(module: str) -> dict:
    """The environment variables Terraform sets on the module's Lambda, with
    harmless placeholder values (only the NAMES matter; tables get created
    under these names in the in-memory AWS)."""
    parsed = hcl2.loads((ROOT / "infra" / "modules" / module / "main.tf").read_text())
    for block in parsed["resource"]:
        for rtype, instances in block.items():
            if _unquote(rtype) == "aws_lambda_function":
                for config in instances.values():
                    variables = config["environment"][0]["variables"]
                    return {_unquote(k): f"hg-{_unquote(k).lower()}" for k in variables}
    raise AssertionError(f"no aws_lambda_function in {module}")


def values(env: dict) -> dict:
    env = dict(env)
    if "SENDER_ADDRESS" in env:
        env["SENDER_ADDRESS"] = "sender@example.test"
    if "TEST_MODE" in env:
        env["TEST_MODE"] = "true"
    if "LOCATION_ID" in env:
        env["LOCATION_ID"] = LOC
    if "MIN_THRESHOLD_M" in env:
        env["MIN_THRESHOLD_M"], env["MAX_THRESHOLD_M"] = "0.50", "10.00"
    if "STALE_AFTER_MINUTES" in env:
        env["STALE_AFTER_MINUTES"] = "15"
    if "SCHEDULE_UNTIL" in env:
        env["SCHEDULE_UNTIL"] = "none"  # what Terraform sends by default: no limit
    if "CORS_ORIGIN" in env:
        env["CORS_ORIGIN"] = "https://d111.cloudfront.net"
    return env


class Context:
    def get_remaining_time_in_millis(self):
        return 30000


def make_table(name, hash_key, range_key=None):
    schema, attrs = [{"AttributeName": hash_key, "KeyType": "HASH"}], [{"AttributeName": hash_key, "AttributeType": "S"}]
    if range_key:
        schema.append({"AttributeName": range_key, "KeyType": "RANGE"})
        attrs.append({"AttributeName": range_key, "AttributeType": "S"})
    return boto3.resource("dynamodb").create_table(TableName=name, KeySchema=schema, AttributeDefinitions=attrs,
                                                   BillingMode="PAY_PER_REQUEST")


@pytest.fixture
def clean_modules(monkeypatch):
    import evaluation.handler as evaluation
    import ingestion.handler as ingestion
    monkeypatch.setattr(evaluation, "_handler", None)
    monkeypatch.setattr(ingestion, "_handler", None)
    return evaluation, ingestion


def test_the_two_functions_get_different_tables_as_designed():
    ingestion, evaluation = terraform_env("ingestion"), terraform_env("alerting")
    assert "READINGS_TABLE" in ingestion and "READINGS_TABLE" not in evaluation
    assert {"THRESHOLDS_TABLE", "ALERTS_TABLE", "SUBSCRIBERS_TABLE", "SENDER_ADDRESS"} <= set(evaluation)
    # and the evaluation role has no policy statement on the readings table (only its stream)
    assert "var.readings_arn" not in (ROOT / "infra/modules/alerting/main.tf").read_text()


def test_ingestion_runs_with_only_its_terraform_environment(clean_modules):
    _, ingestion = clean_modules
    env = values(terraform_env("ingestion"))
    with mock.patch.dict("os.environ", {**RUNTIME_ENV, **env}, clear=True), mock_aws():
        make_table(env["READINGS_TABLE"], "location_id", "timestamp")
        out = ingestion.lambda_handler({"inject": 4.01}, Context())
        assert out["status"] == "stored"
        stored = boto3.resource("dynamodb").Table(env["READINGS_TABLE"]).scan()["Items"]
        assert [i["level_m"] for i in stored] == [Decimal("4.01")]


def test_evaluation_runs_with_only_its_terraform_environment(clean_modules):
    evaluation, _ = clean_modules
    env = values(terraform_env("alerting"))
    assert "READINGS_TABLE" not in env
    with mock.patch.dict("os.environ", {**RUNTIME_ENV, **env}, clear=True), mock_aws():
        make_table(env["THRESHOLDS_TABLE"], "location_id")
        make_table(env["ALERTS_TABLE"], "location_id", "reading_timestamp")
        make_table(env["SUBSCRIBERS_TABLE"], "location_id", "contact")
        db = boto3.resource("dynamodb")
        db.Table(env["THRESHOLDS_TABLE"]).put_item(Item={"location_id": LOC, "limit_m": Decimal("4.00")})
        db.Table(env["SUBSCRIBERS_TABLE"]).put_item(Item={
            "location_id": LOC, "contact": "a@example.test", "channel": "email", "audience": "staff",
            "status": "active", "opted_in_at": "2026-11-30T00:00:00.000000Z"})
        ses = boto3.client("ses")
        ses.verify_email_identity(EmailAddress=env["SENDER_ADDRESS"])
        ses.verify_email_identity(EmailAddress="a@example.test")

        out = evaluation.lambda_handler({"Records": [stream_record("4.01")]}, Context())
        assert out == {"outcomes": ["alerted"]}
        alert = db.Table(env["ALERTS_TABLE"]).scan()["Items"][0]
        assert (alert["attempted_count"], alert["accepted_count"]) == (1, 1) and len(alert["message_ids"]) == 1


def test_evaluation_below_threshold_needs_no_subscribers_table_data(clean_modules):
    evaluation, _ = clean_modules
    env = values(terraform_env("alerting"))
    with mock.patch.dict("os.environ", {**RUNTIME_ENV, **env}, clear=True), mock_aws():
        make_table(env["THRESHOLDS_TABLE"], "location_id")
        make_table(env["ALERTS_TABLE"], "location_id", "reading_timestamp")
        make_table(env["SUBSCRIBERS_TABLE"], "location_id", "contact")
        boto3.resource("dynamodb").Table(env["THRESHOLDS_TABLE"]).put_item(Item={"location_id": LOC, "limit_m": Decimal("4.00")})
        assert evaluation.lambda_handler({"Records": [stream_record("3.99")]}, Context()) == {"outcomes": ["no_breach"]}


def test_every_required_environment_variable_in_the_code_is_set_by_terraform():
    """Drift guard: any os.environ["X"] (a REQUIRED variable) in src/ must be
    set by Terraform on at least one function, and a function's own entry
    point may only require variables Terraform gives THAT function."""
    provided = {"ingestion": set(terraform_env("ingestion")), "evaluation": set(terraform_env("alerting")),
                "api": set(terraform_env("api"))}
    required = {}
    for path in SRC.rglob("*.py"):
        for name in re.findall(r'os\.environ\[\s*"([A-Z_]+)"\s*\]', path.read_text()):
            required.setdefault(name, set()).add(path.name)
    union = provided["ingestion"] | provided["evaluation"] | provided["api"]
    assert set(required) <= union, f"required but never set by Terraform: {set(required) - union}"
    # per-function: the handler modules' own direct requirements
    own = {"ingestion": "src/ingestion/handler.py", "evaluation": "src/evaluation/handler.py", "api": "src/api/handler.py"}
    for fn, rel in own.items():
        needs = set(re.findall(r'os\.environ\[\s*"([A-Z_]+)"\s*\]', (ROOT / rel).read_text()))
        assert needs <= provided[fn], f"{fn} requires {needs - provided[fn]}"


def test_repository_only_needs_the_table_it_uses():
    from common.repository import Repository
    with mock.patch.dict("os.environ", {**RUNTIME_ENV, "THRESHOLDS_TABLE": "t"}, clear=True), mock_aws():
        repo = Repository()  # building it must not need any table variable
        with pytest.raises(RuntimeError, match="READINGS_TABLE is not set"):
            repo.put_reading(mock.Mock(location_id="x", timestamp="t", level_m=Decimal("1")), "w")


# ------------------------------- API function (Increment 2) -------------------------------
def api_claims_event(method, resource, groups, body=None, sub="sub-1"):
    from tests.unit.fakes import api_event
    return api_event(method, resource, groups=groups, sub=sub, body=body)


def test_api_function_environment_is_least_privilege_by_design():
    env = terraform_env("api")
    assert {"READINGS_TABLE", "ALERTS_TABLE", "THRESHOLDS_TABLE", "LOCATION_ID", "CORS_ORIGIN",
            "MIN_THRESHOLD_M", "MAX_THRESHOLD_M", "STALE_AFTER_MINUTES"} == set(env)
    assert not {"SUBSCRIBERS_TABLE", "SENDER_ADDRESS"} & set(env)  # no contacts, no SES (NFR-17)


def test_api_runs_with_only_its_terraform_environment(monkeypatch):
    import api.handler as api
    monkeypatch.setattr(api, "_handler", None)
    env = values(terraform_env("api"))
    with mock.patch.dict("os.environ", {**RUNTIME_ENV, **env}, clear=True), mock_aws():
        make_table(env["READINGS_TABLE"], "location_id", "timestamp")
        make_table(env["ALERTS_TABLE"], "location_id", "reading_timestamp")
        make_table(env["THRESHOLDS_TABLE"], "location_id")
        db = boto3.resource("dynamodb")
        db.Table(env["THRESHOLDS_TABLE"]).put_item(Item={"location_id": LOC, "limit_m": Decimal("4.00"), "last_changed": "seed"})
        from common.timeutil import to_iso, utcnow
        db.Table(env["READINGS_TABLE"]).put_item(Item={"location_id": LOC, "timestamp": to_iso(utcnow()),
                                                       "level_m": Decimal("4.01"), "written_at": "w"})
        import json
        out = api.lambda_handler(api_claims_event("GET", "/readings/latest", "viewers"), Context())
        assert out["statusCode"] == 200 and json.loads(out["body"])["status"] == "breach"  # fresh reading
        # a reading an hour old (the Terraform default limit is 15 minutes) is stale, never normal
        db.Table(env["READINGS_TABLE"]).delete_item(Key={"location_id": LOC, "timestamp": json.loads(out["body"])["reading"]["timestamp"]})
        from datetime import timedelta
        db.Table(env["READINGS_TABLE"]).put_item(Item={"location_id": LOC, "timestamp": to_iso(utcnow() - timedelta(hours=1)),
                                                       "level_m": Decimal("2.50"), "written_at": "w"})
        old = json.loads(api.lambda_handler(api_claims_event("GET", "/readings/latest", "viewers"), Context())["body"])
        assert old["status"] == "stale" and old["stale_after_minutes"] == 15 and old["age_seconds"] >= 3600
        db.Table(env["READINGS_TABLE"]).put_item(Item={"location_id": LOC, "timestamp": to_iso(utcnow()),
                                                       "level_m": Decimal("4.01"), "written_at": "w"})
        assert out["headers"]["Access-Control-Allow-Origin"] == "https://d111.cloudfront.net"

        # viewer cannot write; responder can; the row gets last_changed + changed_by (the sub)
        assert api.lambda_handler(api_claims_event("PUT", "/threshold", "viewers", '{"limit_m": 4.5}'), Context())["statusCode"] == 403
        ok = api.lambda_handler(api_claims_event("PUT", "/threshold", "responders", '{"limit_m": 4.5}', sub="the-sub"), Context())
        assert ok["statusCode"] == 200
        row = db.Table(env["THRESHOLDS_TABLE"]).get_item(Key={"location_id": LOC})["Item"]
        assert (row["limit_m"], row["changed_by"]) == (Decimal("4.50"), "the-sub") and row["last_changed"].endswith("Z")
        assert api.lambda_handler(api_claims_event("PUT", "/threshold", "responders", '{"limit_m": 400}'), Context())["statusCode"] == 400
        assert db.Table(env["THRESHOLDS_TABLE"]).get_item(Key={"location_id": LOC})["Item"]["limit_m"] == Decimal("4.50")


def test_api_cannot_touch_a_table_terraform_did_not_give_it(monkeypatch):
    """The subscribers table has no variable in the API's environment, so even code that tried would fail."""
    from common.repository import Repository
    env = values(terraform_env("api"))
    with mock.patch.dict("os.environ", {**RUNTIME_ENV, **env}, clear=True), mock_aws():
        with pytest.raises(RuntimeError, match="SUBSCRIBERS_TABLE is not set"):
            Repository().list_subscribers(LOC)


def test_the_api_refuses_to_start_with_a_nonsense_stale_limit(monkeypatch):
    import api.handler as api
    monkeypatch.setattr(api, "_handler", None)
    env = values(terraform_env("api"))
    for bad in ("0", "1441", "abc"):
        with mock.patch.dict("os.environ", {**RUNTIME_ENV, **env, "STALE_AFTER_MINUTES": bad}, clear=True), mock_aws():
            with pytest.raises(ValueError):
                api._build()


def test_ingestion_environment_includes_the_schedule_stop_and_defaults_to_no_limit():
    env = terraform_env("ingestion")
    assert "SCHEDULE_UNTIL" in env
    import re
    text = (ROOT / "infra" / "variables.tf").read_text()
    assert re.search(r'variable "schedule_until".*?default\s+= ""', text, re.S)
