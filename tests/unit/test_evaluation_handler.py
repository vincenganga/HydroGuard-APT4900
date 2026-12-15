import pytest

from common.alert_service import AlertService
from evaluation.handler import EvaluationHandler, ThresholdNotConfigured
from tests.unit.fakes import CONTACT_A, CONTACT_B, FakeChannel, FakeRepo, stream_record, sub


def build(threshold="4.00", subs=None, existing=()):
    repo = FakeRepo(threshold=threshold, subscribers=subs if subs is not None else [sub(CONTACT_A), sub(CONTACT_B)],
                    existing_alerts=existing)
    channel = FakeChannel()
    return EvaluationHandler(repo, AlertService(repo, {"email": channel}, "MP", True)), repo, channel


def run(handler, *records):
    return handler.handle({"Records": list(records)})["outcomes"]


@pytest.mark.parametrize("level,alert", [("3.99", False), ("4.00", True), ("4.01", True)])
def test_boundary_cases_f02_f03_f04(level, alert):
    handler, repo, channel = build()
    assert run(handler, stream_record(level)) == (["alerted"] if alert else ["no_breach"])
    assert bool(channel.sent) is alert and bool(repo.alerts) is alert


def test_f06_alert_record_has_timestamp_and_message_ids_but_no_contacts():
    handler, repo, _ = build()
    run(handler, stream_record("4.01"))
    item = next(iter(repo.alerts.values())).to_item()
    assert item["sent_at"] and item["message_ids"] == ["id-1", "id-2"]
    assert CONTACT_A not in repr(item)


def test_f08_raised_threshold_suppresses_the_alert():
    handler, _, channel = build(threshold="4.50")
    assert run(handler, stream_record("4.20")) == ["no_breach"] and channel.sent == []


def test_repeated_stream_record_alerts_only_once():
    handler, _, channel = build()
    assert run(handler, stream_record("4.01"), stream_record("4.01")) == ["alerted", "duplicate"]
    assert len(channel.sent) == 2  # two recipients, once


def test_non_insert_events_are_ignored():
    handler, _, channel = build()
    assert run(handler, stream_record("4.01", event="MODIFY"), stream_record("4.01", event="REMOVE")) == ["skipped", "skipped"]
    assert channel.sent == []


def test_malformed_record_is_rejected_without_crashing():
    handler, _, channel = build()
    assert run(handler, stream_record(None)) == ["rejected"] and channel.sent == []


def test_missing_threshold_raises_so_the_mapping_retries():
    handler, _, _ = build(threshold=None)
    with pytest.raises(ThresholdNotConfigured):
        run(handler, stream_record("4.01"))


def test_f06_breach_with_no_eligible_subscribers_still_writes_the_alert_record():
    handler, repo, channel = build(subs=[sub(CONTACT_A, status="opted_out")])
    assert run(handler, stream_record("4.01")) == ["alerted"]
    record = next(iter(repo.alerts.values()))
    assert record.attempted_count == 0 and channel.sent == []
