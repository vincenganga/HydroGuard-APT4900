"""Integration tests for Increment 1: F-01, F-02, F-03, F-04, F-06, F-09, R-02
and the boundary cases. F-05 (open the email) is a manual check, see README."""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import pytest
from boto3.dynamodb.conditions import Key

POLL_S, ALERT_WAIT_S, QUIET_WAIT_S = 2, 90, 25

# Signs that the evaluation function itself broke (as opposed to our own,
# expected ERROR log lines such as a rejected recipient in R-02).
CRASH_FILTER = '?"Traceback" ?"Task timed out" ?"Runtime.ImportModuleError" ?"Process exited before completing"'


def now_ms():
    return int(time.time() * 1000) - 2000  # small margin for clock skew


def check_evaluation_health(lam, logs, stack, since_ms):
    """Fail at once, with the reason, if the evaluation function crashed or its
    stream trigger reports a problem, instead of waiting out the timeout."""
    found = logs.filter_log_events(logGroupName=stack["evaluation_log_group"], startTime=since_ms,
                                   filterPattern=CRASH_FILTER, limit=5)["events"]
    if found:
        detail = " | ".join(e["message"].strip().replace("\n", " ")[:300] for e in found[:2])
        pytest.fail(f"The evaluation Lambda crashed (see CloudWatch group {stack['evaluation_log_group']}): {detail}", pytrace=False)
    for mapping in lam.list_event_source_mappings(FunctionName=stack["evaluation_function"])["EventSourceMappings"]:
        result = mapping.get("LastProcessingResult") or ""
        if result.startswith("PROBLEM") or mapping.get("State") in ("Disabled", "Unhealthy"):
            pytest.fail(f"The stream trigger for the evaluation Lambda is unhealthy: state={mapping.get('State')} "
                        f"last_result={result[:200]}", pytrace=False)


def invoke(lam, stack, payload):
    response = lam.invoke(FunctionName=stack["ingestion_function"], Payload=json.dumps(payload).encode())
    body = json.loads(response["Payload"].read())
    if "FunctionError" in response:
        pytest.fail(f"The ingestion Lambda crashed: {str(body)[:300]}", pytrace=False)
    return body


def wait_for_alert(tables, stack, ts, lam, logs, since_ms):
    deadline = time.time() + ALERT_WAIT_S
    while time.time() < deadline:
        item = tables["alerts"].get_item(Key={"location_id": stack["location_id"], "reading_timestamp": ts}, ConsistentRead=True).get("Item")
        if item:
            return item
        check_evaluation_health(lam, logs, stack, since_ms)  # fail fast on a crash
        time.sleep(POLL_S)
    check_evaluation_health(lam, logs, stack, since_ms)
    return None


def assert_no_alert(tables, stack, ts, lam, logs, since_ms):
    time.sleep(QUIET_WAIT_S)  # stream delivery is normally well under this
    # A crashed evaluator also produces "no alert", so rule that out first.
    check_evaluation_health(lam, logs, stack, since_ms)
    got = tables["alerts"].get_item(Key={"location_id": stack["location_id"], "reading_timestamp": ts}, ConsistentRead=True)
    assert "Item" not in got


def test_threshold_is_seeded(tables, stack):
    item = tables["thresholds"].get_item(Key={"location_id": stack["location_id"]})["Item"]
    assert item["limit_m"] > 0


def test_f02_below_threshold_is_stored_and_not_alerted(lam, logs, tables, stack):
    since = now_ms()
    out = invoke(lam, stack, {"inject": 3.99})
    assert out["status"] == "stored"
    stored = tables["readings"].get_item(Key={"location_id": stack["location_id"], "timestamp": out["timestamp"]})["Item"]
    assert str(stored["level_m"]) == "3.99" and stored["written_at"]
    assert_no_alert(tables, stack, out["timestamp"], lam, logs, since)


@pytest.mark.parametrize("value", [4.00, 4.01])
def test_f03_f04_at_and_above_threshold_alert_and_f06_record(lam, logs, tables, stack, value):
    since = now_ms()
    out = invoke(lam, stack, {"inject": value})
    alert = wait_for_alert(tables, stack, out["timestamp"], lam, logs, since)
    assert alert, "no alert record appeared"
    assert alert["attempted_count"] >= 1, "no eligible subscribers: add some with scripts/add_subscribers.sh"
    assert alert["sent_at"] and alert["accepted_count"] >= 1
    assert len(alert["message_ids"]) == alert["accepted_count"]
    blob = json.dumps(alert, default=str)  # NFR-17: no address or number in the record
    assert "@" not in blob and "+" not in blob.replace("+00", "")
    expected_failures = int(os.environ.get("HG_R02_EXPECTED_FAILURES", "0"))
    failed = alert["attempted_count"] - alert["accepted_count"]
    assert failed == expected_failures, (  # R-02 when HG_R02_EXPECTED_FAILURES=1
        f"{failed} of {alert['attempted_count']} recipients failed (expected {expected_failures}); "
        f"SES error codes: {dict(alert.get('failure_codes', {}))}")


@pytest.mark.parametrize("event,reason", [({"inject": None}, "missing"), ({"inject": "abc"}, "non_numeric")])
def test_f09_malformed_reading_is_rejected_without_a_crash(lam, tables, stack, event, reason):
    before = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    assert invoke(lam, stack, event) == {"status": "rejected", "reason": reason}
    rows = tables["readings"].query(KeyConditionExpression=Key("location_id").eq(stack["location_id"]) & Key("timestamp").gte(before))
    assert rows["Count"] == 0


@pytest.mark.skipif(not os.environ.get("HG_F01_START"), reason="set HG_F01_START=<hour start, e.g. 2026-12-01T10:00:00.000000Z> after a full hour with the schedule on")
def test_f01_twelve_scheduled_readings_in_one_hour(tables, stack):
    start = datetime.fromisoformat(os.environ["HG_F01_START"].replace("Z", "+00:00"))
    end = start + timedelta(hours=1)
    fmt = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    rows = tables["readings"].query(KeyConditionExpression=Key("location_id").eq(stack["location_id"]) & Key("timestamp").between(fmt(start), fmt(end - timedelta(microseconds=1))))
    assert rows["Count"] == 12
