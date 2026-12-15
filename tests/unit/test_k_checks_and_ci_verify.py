import fnmatch
from datetime import datetime, timezone

import _k_checks as k
from tests.unit import test_ci_permissions as spec
import verify_ci_policies as v


# ------------------------------------------------------------------ K-02
def test_percentages_and_the_100_percent_rule():
    assert k.percent(500_000, 1_000_000) == 50.0 and k.row("DynamoDB provisioned read units", 24)["ok"]
    assert not k.row("DynamoDB provisioned read units", 25)["ok"] and k.row("DynamoDB provisioned read units", 12.5)["percent"] == 50.0


def test_dynamodb_totals_add_up_across_tables():
    d = [{"Table": {"ProvisionedThroughput": {"ReadCapacityUnits": r, "WriteCapacityUnits": w}}} for r, w in ((3, 3), (2, 1), (3, 2), (2, 1))]
    assert k.provisioned_totals(d) == (10, 7)


class CW:
    def __init__(self, per_metric):
        self.per, self.calls = per_metric, []

    def get_metric_statistics(self, **kw):
        self.calls.append(kw["MetricName"])
        return {"Datapoints": [{"Sum": self.per.get(kw["MetricName"], 0)}]}

    def describe_alarms(self, **kw):
        return {"MetricAlarms": [{"AlarmName": "hydroguard-x"}]}


def test_collect_uses_only_the_free_read_apis_and_never_cost_explorer():
    names = {"readings_table": "r", "thresholds_table": "t", "alerts_table": "a", "subscribers_table": "s", "ingestion_function": "i",
             "evaluation_function": "e", "api_function": "p", "cloudfront_distribution_id": "E1"}
    ddb = type("D", (), {"describe_table": lambda self, TableName: {"Table": {"ProvisionedThroughput": {"ReadCapacityUnits": 3, "WriteCapacityUnits": 2}}}})()
    lam = type("L", (), {"get_function_configuration": lambda self, FunctionName: {"MemorySize": 256}})()
    ses = type("S", (), {"get_send_quota": lambda self: {"SentLast24Hours": 16}})()
    logs = type("G", (), {"describe_log_groups": lambda self, logGroupNamePrefix: {"logGroups": [{"storedBytes": 2_000_000}]}})()
    cw = CW({"Invocations": 100, "Duration": 2000, "Count": 50, "Requests": 400})
    rows = k.collect(names, "af-south-1", {"dynamodb": ddb, "lambda": lam, "cloudwatch": cw, "cloudwatch_us": cw, "ses": ses, "logs": logs},
                     now=datetime(2026, 12, 10, tzinfo=timezone.utc))
    by = {r["service"]: r for r in rows}
    assert by["Lambda requests (30 days)"]["used"] == 300 and by["DynamoDB provisioned read units"]["used"] == 12
    assert by["SES emails (last 24 h, sandbox cap)"]["used"] == 16 and all(r["ok"] for r in rows)
    assert by["Lambda GB-seconds (30 days)"]["used"] == round(3 * 2000 / 1000 * 0.25, 4)


def test_the_k_script_source_never_calls_cost_explorer():
    import inspect
    src = inspect.getsource(k)
    assert "boto3.client(\"ce\"" not in src and "get_cost_and_usage" not in src and "ce:" not in src.replace("price:", "")


# ------------------------------------------------------------------ verify_ci_policies
class FakeIam:
    """Answers like AWS would, using the local evaluator on the real policies."""

    def __init__(self, flip=None):
        self.flip, self.calls = flip, []

    def simulate_principal_policy(self, PolicySourceArn, ActionNames, ResourceArns, ContextEntries=None):
        self.calls.append((PolicySourceArn, ActionNames[0], ResourceArns[0], ContextEntries))
        docs = spec.PLAN_DOCS if PolicySourceArn.endswith("plan") else spec.APPLY_DOCS
        resource = ResourceArns[0].replace("999999999999", spec.ACCT).replace("my-state-bucket", spec.STATE_BUCKET)
        allowed = spec.allows(docs, ActionNames[0], resource)
        if self.flip and self.flip == (PolicySourceArn.split("-")[-1], ActionNames[0]):
            allowed = not allowed
        return {"EvaluationResults": [{"EvalDecision": "allowed" if allowed else "implicitDeny"}]}


def test_the_simulator_check_agrees_with_the_local_evaluator_on_every_case():
    lines = []
    assert v.verify(FakeIam(), "999999999999", "my-state-bucket", say=lines.append) == []
    assert "checks match" in lines[0] and lines[0].split()[0] == lines[0].split()[2]


def test_a_mismatch_is_reported_by_action_name_only():
    lines = []
    out = v.verify(FakeIam(flip=("apply", "iam:CreateUser")), "999999999999", "my-state-bucket", say=lines.append)
    assert out == [("apply", "iam:CreateUser", "should be DENIED")] and any("MISMATCH apply: iam:CreateUser" in l for l in lines)


def test_conditions_are_supplied_to_the_simulator_for_the_two_conditioned_statements():
    iam = FakeIam()
    v.verify(iam, "999999999999", "my-state-bucket", say=lambda *_: None)
    pass_role = [c for c in iam.calls if c[1] == "iam:PassRole" and c[3]]
    mapping = [c for c in iam.calls if c[1] == "lambda:CreateEventSourceMapping" and c[3]]
    assert pass_role and pass_role[0][3][0]["ContextKeyValues"] == ["lambda.amazonaws.com"]
    assert mapping and mapping[0][3][0]["ContextKeyName"] == "lambda:FunctionArn"


def test_the_real_account_id_and_bucket_replace_the_test_values():
    cases = v.build_cases("999999999999", "my-state-bucket")
    assert cases and not any(spec.ACCT in c[2] or spec.STATE_BUCKET in c[2] for c in cases)
    assert any("999999999999" in c[2] for c in cases) and any("my-state-bucket" in c[2] for c in cases)
