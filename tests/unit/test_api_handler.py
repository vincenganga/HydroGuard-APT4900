import json
import logging
import re
from decimal import Decimal

import pytest

from api.handler import ApiHandler, CONTACT_PATTERN
from common.access_guard import AccessGuard
from common.threshold_policy import ThresholdPolicy
from tests.unit.fakes import LOC, ApiFakeRepo, api_event

ORIGIN = "https://d111.cloudfront.net"


def reading(ts, level):
    return {"location_id": LOC, "timestamp": ts, "level_m": Decimal(level), "written_at": ts}


def alert(ts, **extra):
    item = {"location_id": LOC, "reading_timestamp": ts, "level_m": Decimal("4.2"), "threshold_m": Decimal("4"),
            "sent_at": ts, "message_ids": ["id1", "id2"], "attempted_count": Decimal(3), "accepted_count": Decimal(2),
            "by_channel": {"email": {"attempted": Decimal(3), "accepted": Decimal(2)}}, "skipped": {"status_not_active": Decimal(1)},
            "failure_codes": {"AccessDenied": Decimal(1)}, "test_mode": True}
    item.update(extra)
    return item


READINGS = [reading("2026-12-01T10:05:00.000000Z", "4.2"), reading("2026-12-01T10:00:00.000000Z", "2.51")]


from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 12, 1, 10, 10, tzinfo=timezone.utc)  # 5 minutes after the newest reading


def make(repo=None, now=NOW, stale_after_s=900):
    repo = repo or ApiFakeRepo(readings=READINGS, alerts=[alert("2026-12-01T10:05:00.000000Z")])
    return ApiHandler(repo, AccessGuard(), ThresholdPolicy(Decimal("0.50"), Decimal("10.00")), LOC, ORIGIN,
                      clock=lambda: now, stale_after_s=stale_after_s), repo


def call(handler, *args, **kw):
    out = handler.handle(api_event(*args, **kw))
    return out["statusCode"], json.loads(out["body"]), out["headers"]


def test_latest_reading_with_status_f07():
    handler, _ = make()
    status, body, headers = call(handler, "GET", "/readings/latest", groups="viewers")
    assert status == 200 and body == {
        "reading": {"timestamp": "2026-12-01T10:05:00.000000Z", "level_m": "4.20", "written_at": "2026-12-01T10:05:00.000000Z"},
        "threshold_m": "4.00", "status": "breach", "last_status": "breach", "age_seconds": 300, "stale_after_minutes": 15}
    assert headers["Access-Control-Allow-Origin"] == ORIGIN and headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("level,status", [("3.99", "normal"), ("4.00", "breach"), ("4.01", "breach")])
def test_status_uses_the_single_breach_rule(level, status):
    handler, _ = make(ApiFakeRepo(readings=[reading("2026-12-01T10:05:00.000000Z", level)]))
    assert call(handler, "GET", "/readings/latest")[1]["status"] == status


def test_latest_with_no_data():
    handler, _ = make(ApiFakeRepo())
    assert call(handler, "GET", "/readings/latest")[1] == {"reading": None, "threshold_m": "4.00", "status": "no_data",
                                                           "last_status": None, "age_seconds": None, "stale_after_minutes": 15}


def test_readings_history_matches_the_table_newest_first_f07():
    handler, repo = make()
    _, body, _ = call(handler, "GET", "/readings", query={"limit": "2"})
    assert [r["timestamp"] for r in body["readings"]] == [r["timestamp"] for r in READINGS]
    assert [r["level_m"] for r in body["readings"]] == ["4.20", "2.51"]
    assert len(call(handler, "GET", "/readings", query={"limit": "1"})[1]["readings"]) == 1


@pytest.mark.parametrize("limit", ["0", "-1", "abc", "289", "99999", "1.5", ""])
def test_bad_limits_are_rejected(limit):
    handler, _ = make()
    assert call(handler, "GET", "/readings", query={"limit": limit})[0] == 400


def test_alert_history_is_projected_and_numeric():
    handler, _ = make()
    status, body, _ = call(handler, "GET", "/alerts")
    assert status == 200
    a = body["alerts"][0]
    assert (a["attempted_count"], a["accepted_count"]) == (3, 2) and isinstance(a["attempted_count"], int)
    assert a["by_channel"] == {"email": {"attempted": 3, "accepted": 2}} and a["failure_codes"] == {"AccessDenied": 1}
    assert a["level_m"] == "4.20" and a["threshold_m"] == "4.00" and "message_ids" not in a


def test_threshold_get_includes_bounds():
    handler, _ = make()
    assert call(handler, "GET", "/threshold", groups="viewers")[1] == {
        "limit_m": "4.00", "last_changed": "2026-12-01T00:00:00.000000Z", "min_m": "0.50", "max_m": "10.00"}


def test_responder_changes_threshold_and_it_records_changed_by_sub_and_logs_old_and_new(caplog):
    handler, repo = make()
    with caplog.at_level(logging.INFO, logger="hydroguard"):
        status, body, _ = call(handler, "PUT", "/threshold", groups="responders", sub="abc-sub", body='{"limit_m": 4.5}')
    assert status == 200 and body["limit_m"] == "4.50"
    assert repo.updates == [(Decimal("4.50"), "abc-sub", "2026-12-01T10:10:00.000000Z")]
    line = next(r.getMessage() for r in caplog.records if "threshold_changed" in r.getMessage())
    assert '"old_m": "4.00"' in line and '"new_m": "4.50"' in line and '"changed_by": "abc-sub"' in line
    assert "@" not in line


def test_f08_new_threshold_is_what_the_next_read_returns():
    handler, _ = make()
    call(handler, "PUT", "/threshold", body='{"limit_m": 4.5}')
    assert call(handler, "GET", "/threshold")[1]["limit_m"] == "4.50"
    assert call(handler, "GET", "/readings/latest")[1]["status"] == "normal"  # 4.20 < 4.50


def test_viewer_cannot_change_the_threshold_s01():
    handler, repo = make()
    status, body, _ = call(handler, "PUT", "/threshold", groups="viewers", body='{"limit_m": 9}')
    assert (status, body) == (403, {"error": "forbidden"}) and repo.updates == []


@pytest.mark.parametrize("body,reason", [('{"limit_m": 400}', "above_max"), ('{"limit_m": 0}', "not_positive"),
                                         ('{"limit_m": 4.555}', "too_many_decimals"), ('nope', "not_json")])
def test_invalid_thresholds_are_400_and_change_nothing(body, reason):
    handler, repo = make()
    status, out, _ = call(handler, "PUT", "/threshold", body=body)
    assert status == 400 and out["reason"] == reason and out["min_m"] == "0.50" and out["max_m"] == "10.00"
    assert repo.updates == []


def test_no_group_is_403_and_no_identity_is_401_on_every_route():
    handler, _ = make()
    for method, route in (("GET", "/readings/latest"), ("GET", "/readings"), ("GET", "/alerts"), ("GET", "/threshold"), ("PUT", "/threshold")):
        assert call(handler, method, route, groups=None, body='{"limit_m": 4}')[0] == 403
        assert call(handler, method, route, claims=False, body='{"limit_m": 4}')[0] == 401


def test_unknown_routes_and_methods_are_404():
    handler, _ = make()
    assert call(handler, "GET", "/subscribers")[0] == 404
    assert call(handler, "DELETE", "/threshold")[0] == 404
    assert call(handler, "POST", "/alerts")[0] == 404
    assert handler.handle("garbage")["statusCode"] == 404


# ----------------------------------------------------------------------------- NFR-17
LEAKY_ALERT = alert("2026-12-01T10:05:00.000000Z", contact="victim@example.test", email_address="v2@example.test",
                    phone="+254700000000", subscribers=[{"contact": "x@example.test"}], extra_note="reach me at a@example.test")


def test_nfr17_no_response_contains_a_contact_or_subscriber_row():
    repo = ApiFakeRepo(readings=READINGS, alerts=[LEAKY_ALERT],
                       subscribers=[{"location_id": LOC, "contact": "sub@example.test", "channel": "email", "status": "active"}])
    handler, _ = make(repo)
    for method, route in (("GET", "/readings/latest"), ("GET", "/readings"), ("GET", "/alerts"), ("GET", "/threshold")):
        status, body, headers = call(handler, method, route)
        text = json.dumps(body) + json.dumps(headers)
        assert status == 200
        assert not CONTACT_PATTERN.search(text), (route, text)
        for secret in ("example.test", "+2547", "contact", "email_address", "subscribers", "extra_note"):
            assert secret not in text, (route, secret)
    status, body, _ = call(handler, "PUT", "/threshold", body='{"limit_m": 5}')
    assert not CONTACT_PATTERN.search(json.dumps(body))


def test_nfr17_there_is_no_subscriber_route():
    handler, _ = make(ApiFakeRepo(subscribers=[{"contact": "a@example.test"}]))
    for path in ("/subscribers", "/subscriber", "/recipients", "/contacts"):
        status, body, _ = call(handler, "GET", path)
        assert status == 404 and "example.test" not in json.dumps(body)


def test_nfr17_the_safety_net_blocks_a_leak_even_if_a_view_function_regresses(monkeypatch, caplog):
    import api.handler as module
    monkeypatch.setattr(module, "alert_view", lambda item: {"oops": "leak@example.test"})
    handler, _ = make()
    with caplog.at_level(logging.ERROR, logger="hydroguard"):
        out = handler.handle(api_event("GET", "/alerts"))
    assert out["statusCode"] == 500 and out["body"] == '{"error": "internal"}'
    assert "response_blocked_contact_pattern" in caplog.text and "example.test" not in caplog.text


def test_internal_errors_do_not_leak_details(caplog):
    class Boom(ApiFakeRepo):
        def latest_reading(self, location_id):
            raise RuntimeError("secret detail a@example.test")
    with caplog.at_level(logging.ERROR, logger="hydroguard"):
        status, body, _ = call(make(Boom())[0], "GET", "/readings/latest")
    assert (status, body) == (500, {"error": "internal"}) and "secret" not in caplog.text and "RuntimeError" in caplog.text


def test_dynamodb_throttling_is_a_503():
    from botocore.exceptions import ClientError

    class Busy(ApiFakeRepo):
        def list_alerts(self, location_id, limit):
            raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "x"}}, "Query")
    assert call(make(Busy())[0], "GET", "/alerts")[:2] == (503, {"error": "busy"})


def test_the_pattern_itself_catches_emails_and_phones_but_not_timestamps_or_ids():
    assert CONTACT_PATTERN.search("a@b.test") and CONTACT_PATTERN.search("call +254700000000")
    assert not CONTACT_PATTERN.search("2026-12-01T10:05:00.000000Z 0100019a-b3c4 af-south-1_AbCdEf 4.20 m")


# ------------------------------------------------------------------ stale data (health indicator)
def latest_at(age_s, level="2.5", stale_after_s=900):
    ts = "2026-12-01T10:05:00.000000Z"
    now = datetime(2026, 12, 1, 10, 5, tzinfo=timezone.utc) + timedelta(seconds=age_s)
    handler, _ = make(ApiFakeRepo(readings=[reading(ts, level)]), now=now, stale_after_s=stale_after_s)
    return call(handler, "GET", "/readings/latest")[1]


def test_fresh_reading_is_normal_and_at_exactly_the_limit_it_is_still_fresh():
    for age in (0, 60, 899, 900):
        body = latest_at(age)
        assert body["status"] == "normal" and body["age_seconds"] == age and body["last_status"] == "normal", age


def test_a_reading_older_than_the_limit_is_stale_and_never_normal():
    for age in (901, 1620, 3600, 86400):
        body = latest_at(age)
        assert body["status"] == "stale" and body["status"] != "normal" and body["last_status"] == "normal", age
        assert body["reading"]["level_m"] == "2.50" and body["age_seconds"] == age  # the old value is still shown, with its age


def test_stale_data_that_was_a_breach_reports_stale_and_keeps_the_last_state():
    body = latest_at(1800, level="4.2")
    assert body["status"] == "stale" and body["last_status"] == "breach"


def test_a_breach_that_is_fresh_is_still_a_breach():
    assert latest_at(300, level="4.2")["status"] == "breach"


def test_the_stale_limit_is_configurable_and_reported():
    assert latest_at(301, stale_after_s=300)["status"] == "stale"
    assert latest_at(300, stale_after_s=300)["status"] == "normal"
    assert latest_at(0, stale_after_s=1800)["stale_after_minutes"] == 30


def test_a_future_timestamp_is_age_zero_not_negative():
    ts = "2026-12-01T10:30:00.000000Z"
    handler, _ = make(ApiFakeRepo(readings=[reading(ts, "2.5")]))
    body = call(handler, "GET", "/readings/latest")[1]
    assert body["age_seconds"] == 0 and body["status"] == "normal"


# ------------------------------------------------------------------ a real 24-hour window
def test_hours_filters_to_a_real_window_by_the_servers_clock():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    items = [reading("2026-12-02T11:55:00.000000Z", "2.6"), reading("2026-12-02T09:00:00.000000Z", "2.5"),
             reading("2026-12-01T12:00:00.000000Z", "2.4"),   # exactly 24 h old: included
             reading("2026-12-01T11:55:00.000000Z", "2.3"), reading("2026-11-30T00:00:00.000000Z", "2.2")]
    handler, _ = make(ApiFakeRepo(readings=items), now=now)
    status, body, _ = call(handler, "GET", "/readings", query={"hours": "24"})
    assert status == 200 and body["window_hours"] == 24
    assert [r["level_m"] for r in body["readings"]] == ["2.60", "2.50", "2.40"]
    assert [r["level_m"] for r in call(handler, "GET", "/readings", query={"hours": "1"})[1]["readings"]] == ["2.60"]
    assert call(handler, "GET", "/readings")[1]["window_hours"] is None and len(call(handler, "GET", "/readings")[1]["readings"]) == 5


def test_an_empty_window_is_an_empty_list_not_an_error():
    handler, _ = make(ApiFakeRepo(readings=[reading("2026-11-01T00:00:00.000000Z", "2.5")]))
    status, body, _ = call(handler, "GET", "/readings", query={"hours": "24"})
    assert status == 200 and body["readings"] == []


@pytest.mark.parametrize("hours", ["0", "25", "-1", "abc", "1.5", "100", ""])
def test_bad_hours_are_rejected(hours):
    handler, _ = make()
    assert call(handler, "GET", "/readings", query={"hours": hours})[:2] == (400, {"error": "invalid_hours"})


def test_an_unparsable_reading_time_is_stale_with_unknown_age_never_normal():
    handler, _ = make(ApiFakeRepo(readings=[reading("not-a-time", "2.5")]))
    status, body, _ = call(handler, "GET", "/readings/latest")
    assert status == 200 and body["status"] == "stale" and body["age_seconds"] is None and body["last_status"] == "normal"
