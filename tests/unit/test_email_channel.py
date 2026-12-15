import pytest

from common.notification import MAX_SEND_ATTEMPTS, MIN_SEND_INTERVAL_S, AlertMessage, EmailChannel, SmsChannel
from tests.unit.fakes import ses_error

MSG = AlertMessage("subject", "body")


class FakeSes:
    def __init__(self, outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def send_email(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return {"MessageId": outcome}


class Clock:
    def __init__(self):
        self.now, self.slept = 100.0, []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def channel(outcomes):
    clock, ses = Clock(), FakeSes(outcomes)
    return EmailChannel(ses, "sender@example.test", sleep=clock.sleep, monotonic=clock.monotonic), ses, clock


def test_success_calls_ses_once_with_one_destination():
    ch, ses, _ = channel(["m1"])
    result = ch.send("a@example.test", MSG)
    assert result.accepted and result.message_id == "m1"
    assert ses.calls[0]["Destination"] == {"ToAddresses": ["a@example.test"]}


def test_back_to_back_sends_are_paced_below_one_per_second():
    ch, _, clock = channel(["m1", "m2"])
    ch.send("a@example.test", MSG)
    ch.send("b@example.test", MSG)
    assert clock.slept and clock.slept[0] == pytest.approx(MIN_SEND_INTERVAL_S)


def test_throttle_is_retried_inside_the_function():
    ch, ses, clock = channel([ses_error("Throttling"), ses_error("Throttling"), "m3"])
    assert ch.send("a@example.test", MSG).accepted and len(ses.calls) == 3


def test_throttle_retries_are_bounded_and_return_a_failure_not_an_exception():
    ch, ses, _ = channel([ses_error("Throttling")] * 10)
    result = ch.send("a@example.test", MSG)
    assert not result.accepted and result.error_code == "Throttling" and len(ses.calls) == MAX_SEND_ATTEMPTS


def test_rejection_is_not_retried_and_error_message_is_not_kept():
    ch, ses, _ = channel([ses_error("MessageRejected", "Email address is not verified: a@example.test")])
    result = ch.send("a@example.test", MSG)
    assert (result.accepted, result.error_code, len(ses.calls)) == (False, "MessageRejected", 1)
    assert "example.test" not in repr(result)


def test_time_budget_stops_retries():
    ch, ses, _ = channel([ses_error("Throttling")] * 10)
    result = ch.send("a@example.test", MSG, deadline=100.5)  # budget ends before the first back-off
    assert not result.accepted and len(ses.calls) == 1


def test_unexpected_exception_becomes_a_failed_result():
    ch, _, _ = channel([ValueError("secret a@example.test")])
    result = ch.send("a@example.test", MSG)
    assert result.error_code == "ValueError" and "example" not in repr(result)


def test_sms_stub_is_not_usable():
    with pytest.raises(NotImplementedError):
        SmsChannel().send("+254700000000", MSG)
