import logging
from datetime import datetime, timezone
from unittest import mock
from decimal import Decimal

import pytest

from common.timeutil import utcnow
from ingestion.handler import IngestionHandler
from ingestion.simulation import SimulationComponent
from tests.unit.fakes import LOC, FakeRepo

FIXED = datetime(2026, 11, 29, 10, 7, 31, 250000, tzinfo=timezone.utc)


@pytest.fixture
def repo():
    return FakeRepo()


def handler(repo):
    return IngestionHandler(repo, SimulationComponent("s"), LOC, clock=lambda: FIXED)


@pytest.mark.parametrize("value", [3.99, 4.00, 4.01])
def test_injected_numbers_are_stored_exactly_f02_f03_f04(repo, value):
    out = handler(repo).handle({"inject": value})
    assert out["status"] == "stored"
    (reading, written_at), = repo.readings.values()
    assert reading.level_m == Decimal(str(value)) and isinstance(reading.level_m, Decimal)
    assert written_at.endswith("Z")


@pytest.mark.parametrize("event,reason", [({"inject": None}, "missing"), ({"inject": "abc"}, "non_numeric")])
def test_f09_malformed_is_logged_not_stored_no_crash(repo, caplog, event, reason):
    with caplog.at_level(logging.ERROR, logger="hydroguard"):
        out = handler(repo).handle(event)
    assert out == {"status": "rejected", "reason": reason}
    assert repo.readings == {}
    assert "reading_rejected" in caplog.text


def test_no_inject_key_generates_a_reading_but_null_does_not(repo):
    assert handler(repo).handle({})["status"] == "stored"
    assert handler(FakeRepo()).handle({"inject": None})["status"] == "rejected"


def test_scheduled_event_can_never_inject(repo, caplog):
    event = {"source": "aws.events", "detail-type": "Scheduled Event", "time": "2026-11-29T10:05:03Z", "inject": 9.99}
    with caplog.at_level(logging.WARNING, logger="hydroguard"):
        out = handler(repo).handle(event)
    assert out["status"] == "stored" and out["level_m"] != "9.99"
    assert "inject_ignored_on_scheduled_event" in caplog.text


def test_scheduled_timestamp_snaps_to_cycle_and_duplicates_are_ignored(repo):
    h = handler(repo)
    first = h.handle({"source": "aws.events", "time": "2026-11-29T10:05:03Z"})
    again = h.handle({"source": "aws.events", "time": "2026-11-29T10:05:41Z"})
    assert first["timestamp"] == "2026-11-29T10:05:00.000000Z"
    assert again["status"] == "duplicate" and len(repo.readings) == 1


def test_non_dict_event_does_not_crash(repo):
    assert handler(repo).handle("garbage")["status"] == "stored"


def test_real_clock_default_is_utc():
    assert utcnow().tzinfo is not None


# ------------------------------------------------------------------ SCHEDULE_UNTIL (R-01 safety net)
from common.timeutil import parse_iso

UNTIL = parse_iso("2026-11-29T10:10:00Z")


def with_until(repo, until=UNTIL, invalid=False):
    return IngestionHandler(repo, SimulationComponent("s"), LOC, clock=lambda: FIXED,
                            schedule_until=until, schedule_until_invalid=invalid)


def scheduled(time):
    return {"source": "aws.events", "time": time}


def test_scheduled_runs_before_the_stop_time_store_and_at_or_after_it_do_not(caplog):
    repo = FakeRepo()
    h = with_until(repo)
    assert h.handle(scheduled("2026-11-29T10:05:03Z"))["status"] == "stored"
    with caplog.at_level(logging.INFO, logger="hydroguard"):
        for t in ("2026-11-29T10:10:02Z", "2026-11-29T10:15:00Z", "2026-11-30T00:00:00Z"):
            assert h.handle(scheduled(t)) == {"status": "skipped", "reason": "schedule_window_closed"}
    assert len(repo.readings) == 1 and "schedule_window_closed" in caplog.text


def test_the_last_tick_before_the_stop_is_the_864th_cycle():
    repo = FakeRepo()
    h = with_until(repo, until=parse_iso("2026-12-04T10:00:00Z"))
    from datetime import timedelta
    start, stored = parse_iso("2026-12-01T10:00:00Z"), 0
    for i in range(870):
        out = h.handle(scheduled((start + timedelta(minutes=5 * i)).strftime("%Y-%m-%dT%H:%M:%SZ")))
        stored += out["status"] == "stored"
    assert stored == 864  # 72 hours of 5-minute ticks, then it stops by itself


def test_direct_invocations_ignore_the_stop_time():
    repo = FakeRepo()
    assert with_until(repo, until=parse_iso("2020-01-01T00:00:00Z")).handle({"inject": 4.01})["status"] == "stored"


def test_a_garbled_stop_time_fails_closed_for_scheduled_runs_only(caplog):
    repo = FakeRepo()
    h = with_until(repo, until=None, invalid=True)
    with caplog.at_level(logging.ERROR, logger="hydroguard"):
        assert h.handle(scheduled("2026-11-29T10:05:03Z")) == {"status": "skipped", "reason": "schedule_until_invalid"}
    assert "schedule_until_invalid" in caplog.text and repo.readings == {}
    assert h.handle({"inject": 3.99})["status"] == "stored"


def test_no_stop_time_means_no_limit():
    assert with_until(FakeRepo(), until=None).handle(scheduled("2030-01-01T00:00:00Z"))["status"] == "stored"


def test_build_parses_the_environment(monkeypatch):
    import ingestion.handler as module
    for text, until, invalid in (("", None, False), ("none", None, False), ("NONE", None, False), ("2026-12-20T10:00:00Z", parse_iso("2026-12-20T10:00:00Z"), False), ("garbage", None, True)):
        with mock.patch.dict("os.environ", {"LOCATION_ID": LOC, "READINGS_TABLE": "r", "SCHEDULE_UNTIL": text,
                                            "AWS_DEFAULT_REGION": "af-south-1", "AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "x"}, clear=True):
            built = module._build()
            assert (built._until, built._until_invalid) == (until, invalid)
