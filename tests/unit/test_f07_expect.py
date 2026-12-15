"""Unit tests for the F-07 expectation helper used by the integration test (tests/integration/f07_expect.py)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from tests.integration import f07_expect as fx

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
T = Decimal("4.00")


def item(minutes_ago, level="2.50"):
    return {"timestamp": (NOW - timedelta(minutes=minutes_ago)).strftime(fx.ISO), "level_m": Decimal(level)}


def api_body(it, status, last, limit=15, threshold="4.00", age=None):
    return {"reading": None if it is None else {"timestamp": it["timestamp"], "level_m": fx.m(it["level_m"])},
            "threshold_m": threshold, "status": status, "last_status": last, "stale_after_minutes": limit,
            "age_seconds": age}


def check(it, body, threshold=T, limit=15):
    return fx.latest_problems(body, fx.expected_latest(it, threshold, limit, NOW), limit)


def test_no_readings_expects_no_data():
    assert check(None, api_body(None, "no_data", None)) == []
    assert check(None, api_body(None, "normal", None))


def test_a_fresh_normal_reading():
    it = item(3)
    assert check(it, api_body(it, "normal", "normal", age=180)) == []
    assert check(it, api_body(it, "stale", "normal", age=180))


@pytest.mark.parametrize("level", ["4.00", "4.01", "9.99"])
def test_a_fresh_breach_including_the_boundary(level):
    it = item(2, level)
    assert check(it, api_body(it, "breach", "breach", age=120)) == []
    assert check(it, api_body(it, "normal", "breach", age=120))


def test_an_old_reading_must_be_stale_and_never_normal():
    it = item(16 * 60)  # the situation that broke the old F-07 test: schedule off, data hours old
    assert check(it, api_body(it, "stale", "normal", age=16 * 3600)) == []
    problems = check(it, api_body(it, "normal", "normal", age=16 * 3600))
    assert any("reported as normal" in p for p in problems)


def test_an_old_breach_is_stale_with_last_status_breach():
    it = item(60, "4.20")
    assert check(it, api_body(it, "stale", "breach", age=3600)) == []
    assert check(it, api_body(it, "stale", "normal", age=3600))


def test_right_at_the_limit_either_answer_is_accepted():
    it = item(15)  # exactly 900 s old: the API's clock may be a moment either side
    assert check(it, api_body(it, "normal", "normal", age=900)) == []
    assert check(it, api_body(it, "stale", "normal", age=905)) == []


def test_the_configured_limit_is_used_and_must_match_the_api():
    it = item(20)
    assert check(it, api_body(it, "normal", "normal", limit=30, age=1200), limit=30) == []
    assert check(it, api_body(it, "normal", "normal", limit=15, age=1200), limit=30)  # API reports a different limit


def test_mismatched_values_are_reported():
    it = item(3, "2.50")
    body = api_body(it, "normal", "normal", age=180)
    body["reading"]["level_m"] = "2.51"
    assert any("reading" in p for p in check(it, body))
    body = api_body(it, "normal", "normal", threshold="4.50", age=180)
    assert any("threshold_m" in p for p in check(it, body))
    assert any("age_seconds" in p for p in check(it, api_body(it, "normal", "normal", age=900)))


def test_missing_threshold_row_expects_no_data():
    assert check(item(3), api_body(None, "no_data", None, threshold=None), threshold=None) == []


def test_row_helpers_format_like_the_api():
    items = [item(5, "4.2"), item(10, "2.5")]
    assert fx.readings_rows_from_items(items) == [(items[0]["timestamp"], "4.20"), (items[1]["timestamp"], "2.50")]
    assert fx.alert_rows_from_items([{"reading_timestamp": "t", "attempted_count": Decimal(3), "accepted_count": Decimal(2)}]) == [("t", 3, 2)]
