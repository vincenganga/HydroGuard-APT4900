"""F-07 expectations: what GET /readings/latest, /readings and /alerts SHOULD return, worked out
independently from the DynamoDB items. Pure functions (no AWS), so they are unit-tested in
tests/unit/test_f07_expect.py and work whatever readings exist: none, one, stale, fresh, a breach.

The API reports status = breach | normal | stale | no_data (D-37). A reading older than the stale
limit is "stale", never "normal"; within `slack_s` of the limit either answer is accepted, because the
API's clock and this test's clock read the time a moment apart.
"""
from datetime import datetime, timezone
from decimal import Decimal

ISO = "%Y-%m-%dT%H:%M:%S.%fZ"


def m(value):
    """Metres as the API formats them: two decimals."""
    return f"{Decimal(str(value)):.2f}"


def parse(ts):
    return datetime.strptime(ts, ISO).replace(tzinfo=timezone.utc)


def expected_latest(newest, threshold, stale_after_minutes, now, slack_s=30):
    """newest: the newest readings item (dict) or None. threshold: Decimal or None.
    Returns the fields the API must report, with `statuses` = the set of acceptable `status` values."""
    if newest is None or threshold is None:
        return {"reading": None, "threshold_m": None if threshold is None else m(threshold),
                "statuses": {"no_data"}, "last_status": None, "age_s": None}
    last = "breach" if Decimal(str(newest["level_m"])) >= Decimal(str(threshold)) else "normal"
    try:
        age = max(0.0, (now - parse(newest["timestamp"])).total_seconds())
    except (ValueError, TypeError):
        return {"reading": {"timestamp": newest["timestamp"], "level_m": m(newest["level_m"])}, "threshold_m": m(threshold),
                "statuses": {"stale"}, "last_status": last, "age_s": None}
    limit = stale_after_minutes * 60
    if age > limit + slack_s:
        statuses = {"stale"}
    elif age < limit - slack_s:
        statuses = {last}
    else:  # right at the limit: the API may have answered either way
        statuses = {last, "stale"}
    return {"reading": {"timestamp": newest["timestamp"], "level_m": m(newest["level_m"])}, "threshold_m": m(threshold),
            "statuses": statuses, "last_status": last, "age_s": age}


def latest_problems(body, expected, stale_after_minutes, slack_s=30):
    """Differences between the API's /readings/latest body and the expectation (empty list = match)."""
    problems = []
    if body.get("status") not in expected["statuses"]:
        problems.append(f"status {body.get('status')!r} not in {sorted(expected['statuses'])}")
    if body.get("status") == "normal" and "stale" in expected["statuses"] and len(expected["statuses"]) == 1:
        problems.append("an old reading was reported as normal")
    if body.get("threshold_m") != expected["threshold_m"]:
        problems.append(f"threshold_m {body.get('threshold_m')!r} != {expected['threshold_m']!r}")
    if body.get("stale_after_minutes") != stale_after_minutes:
        problems.append(f"stale_after_minutes {body.get('stale_after_minutes')!r} != configured {stale_after_minutes}")
    if expected["reading"] is None:
        if body.get("reading") is not None:
            problems.append("API returned a reading but DynamoDB has none")
        return problems
    reading = body.get("reading") or {}
    if (reading.get("timestamp"), reading.get("level_m")) != (expected["reading"]["timestamp"], expected["reading"]["level_m"]):
        problems.append(f"reading {(reading.get('timestamp'), reading.get('level_m'))} != {(expected['reading']['timestamp'], expected['reading']['level_m'])}")
    if body.get("last_status") != expected["last_status"]:
        problems.append(f"last_status {body.get('last_status')!r} != {expected['last_status']!r}")
    if expected["age_s"] is not None:
        if body.get("age_seconds") is None or abs(body["age_seconds"] - expected["age_s"]) > slack_s:
            problems.append(f"age_seconds {body.get('age_seconds')!r} differs from {expected['age_s']:.0f} by more than {slack_s} s")
    return problems


def readings_rows(api_readings):
    return [(r["timestamp"], r["level_m"]) for r in api_readings]


def readings_rows_from_items(items):
    return [(i["timestamp"], m(i["level_m"])) for i in items]


def alert_rows(api_alerts):
    return [(a["reading_timestamp"], int(a["attempted_count"]), int(a["accepted_count"])) for a in api_alerts]


def alert_rows_from_items(items):
    return [(a["reading_timestamp"], int(a["attempted_count"]), int(a["accepted_count"])) for a in items]
