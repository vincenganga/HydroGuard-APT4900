import io
import json
from decimal import Decimal

import pytest

import _demo_trigger as d

NAMES = {"location_id": "MP-01", "schedule_rule": "hydroguard-every-5-minutes", "ingestion_function": "hydroguard-ingestion",
         "dashboard_url": "https://d111.cloudfront.net"}


class Table:
    def __init__(self, item=None, count=3, appear_after=0):
        self.item, self.count, self.appear_after, self.gets = item, count, appear_after, 0

    def get_item(self, **kw):
        self.gets += 1
        return {"Item": self.item} if self.item and self.gets > self.appear_after else {}

    def query(self, **kw):
        assert kw["Select"] == "COUNT"  # never reads rows (and so never an address)
        return {"Count": self.count}


class Lambda:
    def __init__(self, status="stored", error=False):
        self.payloads, self.status, self.error = [], status, error

    def invoke(self, FunctionName, Payload):
        self.payloads.append(json.loads(Payload))
        level = json.loads(Payload)["inject"]
        body = {"status": self.status, "timestamp": "2026-12-15T09:00:00.000000Z", "level_m": f"{level:.2f}" if isinstance(level, float) else str(level),
                "written_at": "2026-12-15T09:00:00.100000Z"}
        out = {"Payload": io.BytesIO(json.dumps(body).encode())}
        if self.error:
            out["FunctionError"] = "Unhandled"
        return out


class Events:
    def __init__(self, state="DISABLED"):
        self.state, self.calls = state, []

    def describe_rule(self, Name):
        self.calls.append(Name)
        return {"State": self.state}

    def __getattr__(self, name):  # any write call (enable/disable/put) would fail the test
        raise AssertionError(f"the demo must not call events.{name}")


class Ses:
    def __init__(self, sent=10):
        self.sent = sent

    def get_send_quota(self):
        return {"SentLast24Hours": float(self.sent), "Max24HourSend": 200.0, "MaxSendRate": 1.0}


ALERT = {"attempted_count": Decimal(3), "accepted_count": Decimal(3), "sent_at": "2026-12-15T09:00:03.000000Z", "failure_codes": {}}


def make(threshold="4.00", alert=ALERT, sent=10, subscribers=3, lam=None, events=None, appear_after=0):
    return {"lambda": lam or Lambda(), "events": events or Events(), "ses": Ses(sent),
            "thresholds": Table({"location_id": "MP-01", "limit_m": Decimal(threshold)}),
            "alerts": Table(alert, appear_after=appear_after), "subscribers": Table(count=subscribers)}


def go(aws, **kw):
    lines = []
    result = d.run(NAMES, aws, say=lines.append, sleep=lambda s: None, **kw)
    return result, "\n".join(lines)


def test_default_breach_is_threshold_plus_half_a_metre_and_reports_the_alert():
    aws = make()
    result, text = go(aws)
    assert aws["lambda"].payloads == [{"inject": 4.5}]
    assert result["breach"] and result["alert"] == {"attempted": 3, "accepted": 3, "failure_codes": {}}
    assert "SES accepted 3 of 3" in text and "Spam" in text and "https://d111.cloudfront.net" in text


def test_breach_follows_a_changed_threshold():
    aws = make(threshold="4.50")
    go(aws)
    assert aws["lambda"].payloads == [{"inject": 5.0}]


def test_clear_injects_a_normal_level_and_waits_for_no_alert():
    aws = make()
    result, text = go(aws, clear=True)
    assert aws["lambda"].payloads == [{"inject": 2.5}] and result["alert"] is None
    assert aws["alerts"].gets == 0 and "Normal" in text


def test_clear_with_a_low_threshold_stays_below_it():
    aws = make(threshold="2.00")
    go(aws, clear=True)
    assert aws["lambda"].payloads == [{"inject": 1.0}]


@pytest.mark.parametrize("level,clear,ok", [("4.80", False, True), ("4.00", False, True), ("3.99", False, False),
                                            ("3.00", True, True), ("4.00", True, False), ("9.99", True, False)])
def test_explicit_levels_are_checked_against_the_threshold(level, clear, ok):
    aws = make()
    if ok:
        go(aws, level_text=level, clear=clear)
        assert aws["lambda"].payloads == [{"inject": float(level)}]
    else:
        with pytest.raises(d.DemoError):
            go(aws, level_text=level, clear=clear)
        assert aws["lambda"].payloads == []  # nothing was injected


@pytest.mark.parametrize("bad", ["abc", "4.555", "-1", "0", "100", "4,5", ""])
def test_bad_level_text_is_refused_before_anything_happens(bad):
    aws = make()
    with pytest.raises(d.DemoError):
        go(aws, level_text=bad)
    assert aws["lambda"].payloads == []


def test_the_schedule_is_only_read_never_changed():
    events = Events(state="ENABLED")
    _, text = go(make(events=events))
    assert events.calls == ["hydroguard-every-5-minutes"] and "ENABLED (not changed by this script)" in text


def test_refuses_when_the_ses_quota_is_nearly_used_up():
    aws = make(sent=190)
    with pytest.raises(d.DemoError, match="Not enough SES quota"):
        go(aws)
    assert aws["lambda"].payloads == []


def test_clear_does_not_need_ses_quota():
    aws = make(sent=199)
    go(aws, clear=True)
    assert aws["lambda"].payloads == [{"inject": 2.5}]


def test_waits_for_the_alert_record_to_appear():
    aws = make(appear_after=3)
    result, _ = go(aws)
    assert result["alert"]["accepted"] == 3 and aws["alerts"].gets == 4


def test_no_alert_record_is_a_clear_error():
    clock = iter(range(0, 1000, 5))
    with pytest.raises(d.DemoError, match="No alert record"):
        d.run(NAMES, make(alert=None), say=lambda *_: None, sleep=lambda s: None, now=lambda: next(clock), wait_s=20)


def test_failed_ingestion_is_reported():
    with pytest.raises(d.DemoError, match="did not store"):
        go(make(lam=Lambda(error=True)))
    with pytest.raises(d.DemoError, match="did not store"):
        go(make(lam=Lambda(status="rejected")))


def test_failure_codes_are_shown_and_zero_subscribers_warns():
    alert = {**ALERT, "accepted_count": Decimal(2), "failure_codes": {"MessageRejected": Decimal(1)}}
    _, text = go(make(alert=alert))
    assert "SES accepted 2 of 3" in text and "MessageRejected" in text
    _, text = go(make(subscribers=0, alert={**ALERT, "attempted_count": Decimal(0), "accepted_count": Decimal(0)}))
    assert "nobody is subscribed" in text


def test_the_output_never_contains_an_address():
    _, text = go(make())
    assert "@" not in text
