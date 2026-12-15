import logging
from decimal import Decimal

from common.alert_service import AlertService
from common.reading import Reading
from tests.unit.fakes import CONTACT_A, CONTACT_B, CONTACT_C, LOC, FakeChannel, FakeRepo, sub

TS = "2026-11-29T10:05:00.000000Z"
READING = Reading(LOC, TS, Decimal("4.01"))
THRESHOLD = Decimal("4.00")


def service(repo, channel, test_mode=True):
    return AlertService(repo, {"email": channel}, "Simulated monitoring point 1", test_mode)


def three():
    return [sub(CONTACT_A), sub(CONTACT_B), sub(CONTACT_C)]


def test_one_message_per_subscriber():
    channel = FakeChannel()
    record = service(FakeRepo(subscribers=three()), channel).dispatch(READING, THRESHOLD)
    assert [c for c, _ in channel.sent] == [CONTACT_A, CONTACT_B, CONTACT_C]
    assert record.attempted_count == record.accepted_count == 3
    assert record.by_channel == {"email": {"attempted": 3, "accepted": 3}}


def test_opted_out_rows_are_skipped():
    channel = FakeChannel()
    repo = FakeRepo(subscribers=[sub(CONTACT_A), sub(CONTACT_B, status="opted_out")])
    record = service(repo, channel).dispatch(READING, THRESHOLD)
    assert [c for c, _ in channel.sent] == [CONTACT_A] and record.skipped == {"status_not_active": 1}


def test_inactive_status_rows_are_skipped():
    channel = FakeChannel()
    record = service(FakeRepo(subscribers=[sub(CONTACT_A, status="inactive")]), channel).dispatch(READING, THRESHOLD)
    assert channel.sent == [] and record.skipped == {"status_not_active": 1}


def test_sms_channel_rows_are_skipped():
    channel = FakeChannel()
    repo = FakeRepo(subscribers=[sub("+254700000000", channel="sms"), sub(CONTACT_A)])
    record = service(repo, channel).dispatch(READING, THRESHOLD)
    assert [c for c, _ in channel.sent] == [CONTACT_A] and record.skipped == {"channel_not_supported": 1}


def test_rows_without_opt_in_are_skipped():
    channel = FakeChannel()
    repo = FakeRepo(subscribers=[sub(CONTACT_A, opted_in_at=None), sub(CONTACT_B, opted_in_at="  ")])
    record = service(repo, channel).dispatch(READING, THRESHOLD)
    assert channel.sent == [] and record.skipped == {"not_opted_in": 2}


def test_r02_rejected_recipient_does_not_stop_the_rest(caplog):
    channel = FakeChannel(reject={CONTACT_B})
    with caplog.at_level(logging.INFO, logger="hydroguard"):
        record = service(FakeRepo(subscribers=three()), channel).dispatch(READING, THRESHOLD)
    assert [c for c, _ in channel.sent] == [CONTACT_A, CONTACT_C]
    assert (record.attempted_count, record.accepted_count) == (3, 2)
    assert record.failure_codes == {"MessageRejected": 1}
    assert record.to_item()["failure_codes"] == {"MessageRejected": 1}
    assert "recipient_rejected" in caplog.text and "MessageRejected" in caplog.text


def test_no_contact_ever_reaches_logs_or_the_record(caplog):
    channel = FakeChannel(reject={CONTACT_B})
    with caplog.at_level(logging.DEBUG, logger="hydroguard"):
        record = service(FakeRepo(subscribers=three() + [sub("+254700000000", channel="sms")]), channel).dispatch(
            READING, THRESHOLD, written_at="2026-11-29T10:05:00.100000Z")
    blob = caplog.text + repr(record.to_item())
    for secret in (CONTACT_A, CONTACT_B, CONTACT_C, "example.test", "+2547"):
        assert secret not in blob


def test_existing_alert_means_nothing_is_sent():
    channel = FakeChannel()
    repo = FakeRepo(subscribers=three(), existing_alerts=[TS])
    assert service(repo, channel).dispatch(READING, THRESHOLD) is None and channel.sent == []


def test_alert_is_recorded_even_if_everyone_fails_or_nobody_is_eligible():
    record = service(FakeRepo(subscribers=[sub(CONTACT_A)]), FakeChannel(reject={CONTACT_A})).dispatch(READING, THRESHOLD)
    assert record.accepted_count == 0 and record.attempted_count == 1
    assert service(FakeRepo(), FakeChannel()).dispatch(READING, THRESHOLD).attempted_count == 0


def test_f05_message_has_all_fields_and_test_label():
    msg = service(FakeRepo(), FakeChannel(), test_mode=True).build_message(READING, THRESHOLD)
    for needle in ("Simulated monitoring point 1", "4.01 m", "4.00 m", "2026-11-29 10:05:00 UTC", "TEST"):
        assert needle in msg.subject + msg.body
    assert msg.subject.startswith("[TEST]")
    live = service(FakeRepo(), FakeChannel(), test_mode=False).build_message(READING, THRESHOLD)
    assert "TEST" not in live.subject + live.body


def test_levels_are_formatted_to_two_decimals():
    msg = service(FakeRepo(), FakeChannel()).build_message(Reading(LOC, TS, Decimal("4")), Decimal("4"))
    assert "4.00 m" in msg.body


def test_no_eligible_subscribers_is_logged_at_error_and_still_recorded(caplog):
    channel = FakeChannel()
    repo = FakeRepo(subscribers=[sub(CONTACT_A, status="opted_out"), sub("+254700000000", channel="sms")])
    with caplog.at_level(logging.INFO, logger="hydroguard"):
        record = service(repo, channel).dispatch(READING, THRESHOLD)
    errors = [r for r in caplog.records if r.levelno == logging.ERROR and "no_eligible_subscribers" in r.getMessage()]
    assert len(errors) == 1
    assert record.attempted_count == 0 and record.accepted_count == 0 and record.message_ids == ()
    assert record.skipped == {"status_not_active": 1, "channel_not_supported": 1}
    assert CONTACT_A not in caplog.text and "+2547" not in caplog.text


def test_everyone_rejected_is_logged_at_error(caplog):
    with caplog.at_level(logging.INFO, logger="hydroguard"):
        service(FakeRepo(subscribers=[sub(CONTACT_A)]), FakeChannel(reject={CONTACT_A})).dispatch(READING, THRESHOLD)
    assert any(r.levelno == logging.ERROR and "no_recipient_accepted" in r.getMessage() for r in caplog.records)


def test_partial_failure_does_not_log_the_all_rejected_error(caplog):
    with caplog.at_level(logging.INFO, logger="hydroguard"):
        service(FakeRepo(subscribers=three()), FakeChannel(reject={CONTACT_B})).dispatch(READING, THRESHOLD)
    assert not any("no_recipient_accepted" in r.getMessage() for r in caplog.records)


def test_failure_codes_are_counted_per_code_without_addresses(caplog):
    class Mixed(FakeChannel):
        def send(self, contact, message, deadline=None):
            from common.notification import SendResult
            code = "AccessDenied" if contact in (CONTACT_A, CONTACT_B) else "MessageRejected"
            return SendResult(False, error_code=code)

    with caplog.at_level(logging.INFO, logger="hydroguard"):
        record = service(FakeRepo(subscribers=three()), Mixed()).dispatch(READING, THRESHOLD)
    assert record.failure_codes == {"AccessDenied": 2, "MessageRejected": 1}
    rejected = [r.getMessage() for r in caplog.records if "recipient_rejected" in r.getMessage()]
    assert len(rejected) == 3 and sum("AccessDenied" in m for m in rejected) == 2  # one log line per rejected recipient
    assert "example.test" not in caplog.text + repr(record.to_item())


def test_clean_run_has_empty_failure_codes():
    record = service(FakeRepo(subscribers=three()), FakeChannel()).dispatch(READING, THRESHOLD)
    assert record.failure_codes == {}
