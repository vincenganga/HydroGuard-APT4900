"""Integration tests for Increment 2 against the DEPLOYED stack: F-07, F-08, S-01, S-03.
Temporary Cognito users are created and deleted by the `staff_tokens` fixture (no email is sent)."""
import base64
from http.client import HTTPConnection
import json
import time
import urllib.error
import urllib.request
from decimal import Decimal
from urllib.parse import urlparse

import boto3
import pytest
from boto3.dynamodb.conditions import Key

from tests.integration.test_pipeline import QUIET_WAIT_S, check_evaluation_health, invoke, now_ms

EVIL = "https://evil.example"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def http(method, url, token=None, body=None, headers=None):
    """Returns (status, headers, parsed_body_or_text). Never follows redirects."""
    request = urllib.request.Request(url, method=method, data=body.encode() if body else None, headers=dict(headers or {}))
    if token is not None:
        request.add_header("Authorization", token)
    if body:
        request.add_header("Content-Type", "application/json")
    try:
        response = urllib.request.build_opener(NoRedirect).open(request, timeout=20)
        status, hdrs, raw = response.status, dict(response.headers), response.read().decode()
    except urllib.error.HTTPError as err:
        status, hdrs, raw = err.code, dict(err.headers), err.read().decode()
    try:
        return status, hdrs, json.loads(raw)
    except ValueError:
        return status, hdrs, raw


def sub_of(token):
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["sub"]


@pytest.fixture(scope="module")
def api(stack):
    return stack["api_url"].rstrip("/")


def get(api, path, token):
    return http("GET", api + path, token)


def put_threshold(api, token, value_text):
    return http("PUT", api + "/threshold", token, f'{{"limit_m": {value_text}}}')


# ------------------------------------------------------------------ F-07
def _stale_limit_minutes(lam, stack):
    """The stale limit as DEPLOYED on the API function (not as the API reports it)."""
    env = lam.get_function_configuration(FunctionName=stack["api_function"])["Environment"]["Variables"]
    return int(env["STALE_AFTER_MINUTES"])


def _newest(tables, stack):
    items = tables["readings"].query(KeyConditionExpression=Key("location_id").eq(stack["location_id"]),
                                     ScanIndexForward=False, Limit=1, ConsistentRead=True)["Items"]
    return items[0] if items else None


def test_f07_api_matches_dynamodb_exactly(api, stack, lam, tables, staff_tokens):
    """F-07, independent of what is in the table: no readings, a stale reading, a fresh reading or a breach.
    The expected status is worked out from DynamoDB and the deployed stale limit (tests/integration/f07_expect.py)."""
    from datetime import datetime, timezone

    from tests.integration import f07_expect as fx

    token = staff_tokens["viewer"]
    limit_min = _stale_limit_minutes(lam, stack)
    item = tables["thresholds"].get_item(Key={"location_id": stack["location_id"]}, ConsistentRead=True).get("Item")
    threshold = item["limit_m"] if item else None

    # Latest reading + status. Read DynamoDB on both sides of the API call so a reading written in between
    # (if the schedule happens to be on) cannot cause a false failure.
    for _ in range(3):
        before = _newest(tables, stack)
        status, _, latest = get(api, "/readings/latest", token)
        assert status == 200, latest
        after = _newest(tables, stack)
        if (before or {}).get("timestamp") == (after or {}).get("timestamp"):
            break
        time.sleep(2)
    expected = fx.expected_latest(after, threshold, limit_min, datetime.now(timezone.utc))
    problems = fx.latest_problems(latest, expected, limit_min)
    assert not problems, problems

    # History and alerts: same rows, same order. Retried once in case a write lands between the two reads.
    for attempt in range(2):
        _, _, history = get(api, "/readings?limit=20", token)
        direct = tables["readings"].query(KeyConditionExpression=Key("location_id").eq(stack["location_id"]),
                                          ScanIndexForward=False, Limit=20, ConsistentRead=True)["Items"]
        _, _, alerts = get(api, "/alerts?limit=20", token)
        direct_alerts = tables["alerts"].query(KeyConditionExpression=Key("location_id").eq(stack["location_id"]),
                                               ScanIndexForward=False, Limit=20, ConsistentRead=True)["Items"]
        same = (fx.readings_rows(history["readings"]) == fx.readings_rows_from_items(direct)
                and fx.alert_rows(alerts["alerts"]) == fx.alert_rows_from_items(direct_alerts))
        if same or attempt == 1:
            break
        time.sleep(3)
    assert fx.readings_rows(history["readings"]) == fx.readings_rows_from_items(direct)
    assert fx.alert_rows(alerts["alerts"]) == fx.alert_rows_from_items(direct_alerts)


def test_nfr17_no_api_response_contains_a_contact(api, staff_tokens):
    import re
    for token in (staff_tokens["responder"], staff_tokens["viewer"]):
        for path in ("/readings/latest", "/readings?limit=288", "/alerts?limit=20", "/threshold"):
            status, _, body = get(api, path, token)
            text = json.dumps(body)
            assert status == 200 and not re.search(r"@|\+\d{8,}|contact|subscriber", text), path
    assert get(api, "/subscribers", staff_tokens["responder"])[0] in (403, 404)  # no such route (API Gateway answers 403 for unknown paths)


def test_viewer_and_responder_can_read_the_threshold(api, staff_tokens):
    for who in ("viewer", "responder"):
        status, _, body = get(api, "/threshold", staff_tokens[who])
        assert status == 200 and body["min_m"] == "0.50" and body["max_m"] == "10.00" and body["limit_m"]


# ------------------------------------------------------------------ F-08
def test_f08_responder_raises_threshold_then_4_20_does_not_alert(api, stack, lam, logs, tables, staff_tokens):
    token = staff_tokens["responder"]
    original = get(api, "/threshold", token)[2]["limit_m"]
    since = now_ms()
    try:
        status, _, body = put_threshold(api, token, "4.50")
        assert status == 200 and body["limit_m"] == "4.50"
        row = tables["thresholds"].get_item(Key={"location_id": stack["location_id"]}, ConsistentRead=True)["Item"]
        assert row["limit_m"] == Decimal("4.50") and row["changed_by"] == sub_of(token) and "@" not in row["changed_by"]

        out = invoke(lam, stack, {"inject": 4.20})
        assert out["status"] == "stored"
        time.sleep(QUIET_WAIT_S)
        check_evaluation_health(lam, logs, stack, since)  # a crashed evaluator would also give "no alert"
        got = tables["alerts"].get_item(Key={"location_id": stack["location_id"], "reading_timestamp": out["timestamp"]}, ConsistentRead=True)
        assert "Item" not in got, "an alert was sent although 4.20 < 4.50"
        assert get(api, "/readings/latest", token)[2]["threshold_m"] == "4.50"
    finally:
        restore = put_threshold(api, token, original)
        assert restore[0] == 200, "COULD NOT RESTORE THE THRESHOLD: set it back to " + original


def test_threshold_validation_rejects_a_typo_and_changes_nothing(api, staff_tokens):
    token = staff_tokens["responder"]
    before = get(api, "/threshold", token)[2]
    for bad in ("400", "0", "-1", "4.505", '"4.5"', "null", "0.49", "10.01"):
        status, _, body = put_threshold(api, token, bad)
        assert status == 400 and body["error"] == "invalid_threshold", bad
    assert http("PUT", api + "/threshold", token, "not json")[0] == 400
    assert get(api, "/threshold", token)[2]["limit_m"] == before["limit_m"]


# ------------------------------------------------------------------ S-01
def forged_expired_token():
    enc = lambda obj: base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'RS256', 'kid': 'x'})}.{enc({'sub': 'x', 'exp': 1, 'cognito:groups': ['responders']})}.c2ln"


@pytest.mark.parametrize("path", ["/readings/latest", "/readings", "/alerts", "/threshold"])
def test_s01_missing_malformed_and_expired_tokens_are_rejected_at_api_gateway(api, path):
    assert http("GET", api + path)[0] == 401                                       # no token
    assert http("GET", api + path, "abc")[0] == 401                                # malformed
    assert http("GET", api + path, "a.b.c")[0] == 401                              # malformed JWT shape
    assert http("GET", api + path, forged_expired_token())[0] == 401               # expired (and badly signed)
    assert http("PUT", api + "/threshold", "abc", '{"limit_m": 9}')[0] == 401


def test_s01_viewer_cannot_change_the_threshold_and_a_user_without_a_group_gets_nothing(api, staff_tokens):
    before = get(api, "/threshold", staff_tokens["viewer"])[2]["limit_m"]
    assert put_threshold(api, staff_tokens["viewer"], "9.00")[0] == 403
    assert get(api, "/threshold", staff_tokens["viewer"])[2]["limit_m"] == before
    for path in ("/readings/latest", "/readings", "/alerts", "/threshold"):
        assert get(api, path, staff_tokens["nogroup"])[0] == 403, path
    assert put_threshold(api, staff_tokens["nogroup"], "9.00")[0] == 403


def test_s01_cors_is_pinned_to_the_dashboard_origin(api, stack):
    origin = stack["dashboard_url"].rstrip("/")
    status, headers, _ = http("OPTIONS", api + "/threshold", headers={"Origin": origin, "Access-Control-Request-Method": "PUT",
                                                                       "Access-Control-Request-Headers": "authorization"})
    headers = {k.lower(): v for k, v in headers.items()}
    assert status == 200 and headers["access-control-allow-origin"] == origin and "*" not in headers["access-control-allow-origin"]
    # an unauthenticated request from another origin never gets that origin echoed back, and a 401 is readable by the dashboard
    status, headers, _ = http("GET", api + "/threshold", headers={"Origin": EVIL})
    headers = {k.lower(): v for k, v in headers.items()}
    assert status == 401 and headers.get("access-control-allow-origin") == origin


# ------------------------------------------------------------------ S-03
@pytest.fixture(scope="module")
def site(stack, region):
    return {"bucket": stack["dashboard_bucket"], "url": stack["dashboard_url"].rstrip("/"), "s3": boto3.client("s3", region_name=region),
            "cf": boto3.client("cloudfront"), "dist_id": stack["cloudfront_distribution_id"]}


def test_s03_block_public_access_encryption_and_no_public_policy(site):
    s3, bucket = site["s3"], site["bucket"]
    block = s3.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"]
    assert all(block[k] for k in ("BlockPublicAcls", "BlockPublicPolicy", "IgnorePublicAcls", "RestrictPublicBuckets"))
    assert s3.get_bucket_policy_status(Bucket=bucket)["PolicyStatus"]["IsPublic"] is False
    enc = s3.get_bucket_encryption(Bucket=bucket)["ServerSideEncryptionConfiguration"]["Rules"][0]["ApplyServerSideEncryptionByDefault"]
    assert enc["SSEAlgorithm"] == "AES256"  # SSE-S3, no customer-managed key
    policy = json.loads(s3.get_bucket_policy(Bucket=bucket)["Policy"])
    allows = [s for s in policy["Statement"] if s["Effect"] == "Allow"]
    assert len(allows) == 1 and allows[0]["Principal"] == {"Service": "cloudfront.amazonaws.com"} and allows[0]["Action"] == "s3:GetObject"


def test_s03_the_bucket_is_not_readable_directly(site, region):
    for key in ("index.html", "config.js"):
        status, _, _ = http("GET", f"https://{site['bucket']}.s3.{region}.amazonaws.com/{key}")
        assert status == 403, key


def test_s03_cloudfront_serves_over_https_and_redirects_http(site):
    host = urlparse(site["url"]).netloc
    connection = HTTPConnection(host, timeout=20)
    connection.request("GET", "/")
    response = connection.getresponse()
    assert response.status in (301, 302, 307, 308) and response.getheader("Location", "").startswith("https://")
    status, headers, body = http("GET", site["url"] + "/")
    headers = {k.lower(): v for k, v in headers.items()}
    assert status == 200 and "HydroGuard" in body
    assert "script-src 'self'" in headers["content-security-policy"] and "max-age=" in headers["strict-transport-security"]
    assert headers["x-content-type-options"] == "nosniff" and headers["x-frame-options"] == "DENY"


def test_s03_config_js_is_public_identifiers_only_and_not_cached(site, stack):
    status, headers, body = http("GET", site["url"] + "/config.js")
    headers = {k.lower(): v for k, v in headers.items()}
    assert status == 200 and "javascript" in headers["content-type"] and "no-cache" in headers.get("cache-control", "")
    for needle in (stack["api_url"], stack["user_pool_id"], stack["app_client_id"], stack["hosted_ui_domain"]):
        assert needle in body
    assert "secret" not in body.lower() and "password" not in body.lower()


def test_s03_distribution_settings(site, region):
    config = site["cf"].get_distribution_config(Id=site["dist_id"])["DistributionConfig"]
    assert config["DefaultCacheBehavior"]["ViewerProtocolPolicy"] == "redirect-to-https"
    origin = config["Origins"]["Items"][0]
    assert origin["DomainName"] == f"{site['bucket']}.s3.{region}.amazonaws.com"  # the REGIONAL name (opt-in Region)
    assert origin["OriginAccessControlId"] and not origin.get("S3OriginConfig", {}).get("OriginAccessIdentity")
    assert config["ViewerCertificate"]["CloudFrontDefaultCertificate"] is True and config["PriceClass"] == "PriceClass_200"
    assert config.get("WebACLId", "") == "" and not config.get("Aliases", {}).get("Items")


# ------------------------------------------------------------------ Increment 3 dashboard fixes
def test_stale_status_follows_the_age_of_the_latest_reading_and_is_never_normal_when_old(api, stack, tables, staff_tokens):
    from datetime import datetime, timezone
    body = get(api, "/readings/latest", staff_tokens["viewer"])[2]
    newest = tables["readings"].query(KeyConditionExpression=Key("location_id").eq(stack["location_id"]), ScanIndexForward=False,
                                      Limit=1, ConsistentRead=True)["Items"][0]
    stamp = datetime.strptime(newest["timestamp"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - stamp).total_seconds()
    limit = body["stale_after_minutes"] * 60
    assert abs(body["age_seconds"] - age) < 30  # the server's clock and ours agree within seconds
    if age > limit + 30:
        assert body["status"] == "stale" and body["status"] != "normal"
    elif age < limit - 30:
        assert body["status"] in ("normal", "breach")
    assert body["last_status"] in ("normal", "breach")


def test_the_24_hour_window_returns_only_readings_from_the_last_24_hours(api, staff_tokens):
    from datetime import datetime, timedelta, timezone
    status, _, body = get(api, "/readings?hours=24&limit=288", staff_tokens["viewer"])
    assert status == 200 and body["window_hours"] == 24
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24, minutes=1)
    for r in body["readings"]:
        assert datetime.strptime(r["timestamp"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc) >= cutoff
    for bad in ("0", "25", "abc"):
        assert get(api, f"/readings?hours={bad}", staff_tokens["viewer"])[0] == 400
