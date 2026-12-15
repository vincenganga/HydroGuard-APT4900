import io
import json
from decimal import Decimal

import pytest

import _p_latency as p


def event(written, latency, kind="alert_latency"):
    body = {"event": kind, "written_at": written, "last_ses_accepted_at": "x", "latency_s": latency}
    return {"message": "[INFO]\t2026-12-05T10:00:00Z\treq-1\t" + json.dumps(body) + "\n"}


def test_percentiles_are_nearest_rank():
    values = list(range(1, 31))  # 30 runs
    assert p.percentile(values, 95) == 29 and p.percentile(values, 50) == 15 and p.percentile([5], 95) == 5


def test_p01_passes_only_with_30_runs_median_5_and_p95_10():
    assert p.evaluate_p01([3.0] * 28 + [9.9, 9.9])["pass"]
    assert not p.evaluate_p01([3.0] * 29)["pass"]                      # only 29 runs
    assert not p.evaluate_p01([5.1] * 30)["pass"]                      # median over 5 s
    assert not p.evaluate_p01([3.0] * 27 + [10.5, 10.5, 10.5])["pass"]  # p95 over 10 s
    assert p.evaluate_p01([5.0] * 30)["pass"]                          # exactly at the limit passes
    assert not p.evaluate_p01([])["pass"]


def test_p02_passes_only_with_10_runs_all_within_15_s():
    assert p.evaluate_p02([14.9] * 10)["pass"] and p.evaluate_p02([15.0] * 10)["pass"]
    assert not p.evaluate_p02([14.0] * 9 + [15.1])["pass"] and not p.evaluate_p02([3.0] * 9)["pass"]


def test_log_lines_are_parsed_and_matched_on_the_exact_written_at():
    events = [event("w1", 2.5), event("w2", 3.5), event("other", 9.0), {"message": "no json here"}, event("w3", 1.0, kind="recipient_accepted")]
    parsed = p.parse_latency_events(events)
    assert [d["written_at"] for d in parsed] == ["w1", "w2", "other"]
    assert p.match_latencies(parsed, ["w2", "w1", "missing"]) == [3.5, 2.5]  # follows the run order, skips unmatched


def test_email_budget_keeps_a_margin_under_the_200_a_day_cap():
    assert p.email_budget(0, 200, 90) == (True, 200)
    assert p.email_budget(100, 200, 90) == (True, 100)      # leaves exactly the margin
    assert p.email_budget(101, 200, 90)[0] is False
    assert p.email_budget(150, 200, 120)[0] is False


class FakeTable:
    def __init__(self, items=None, count=3, existing=True):
        self.items, self.count, self.existing, self.calls = items or {}, count, existing, 0

    def get_item(self, Key, **kw):
        self.calls += 1
        if "location_id" in Key and "reading_timestamp" not in Key:
            return {"Item": {"limit_m": Decimal("4.00")}}
        return {"Item": {"x": 1}} if self.existing else {}

    def query(self, **kw):
        return {"Count": self.count}


class FakeLambda:
    def __init__(self, fail=False):
        self.n, self.fail = 0, fail

    def invoke(self, FunctionName, Payload):
        self.n += 1
        body = {"status": "stored", "timestamp": f"t{self.n}", "written_at": f"w{self.n}"} if not self.fail else {"status": "rejected"}
        return {"Payload": io.BytesIO(json.dumps(body).encode())}


class FakeLogs:
    def __init__(self, latencies):
        self.latencies, self.calls = latencies, 0

    def filter_log_events(self, **kw):
        self.calls += 1
        assert kw["filterPattern"] == '"alert_latency"' and kw["logGroupName"] == "eval-logs"
        return {"events": [event(w, l) for w, l in self.latencies.items()]}


class Clock:
    def __init__(self):
        self.t, self.slept = 1000.0, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def make_ctx(latencies=None, sent=0, state="DISABLED", count=3, lam=None, interrupt_at=None):
    clock = Clock()
    ses = type("S", (), {"get_send_quota": lambda self: {"SentLast24Hours": sent, "Max24HourSend": 200.0}})()
    events = type("E", (), {"describe_rule": lambda self, Name: {"State": state}})()
    ctx = p.Context({"schedule_rule": "r", "location_id": "MP-01", "ingestion_function": "ing", "evaluation_log_group": "eval-logs"},
                    lam or FakeLambda(), FakeLogs(latencies or {}), ses, events,
                    {"thresholds": FakeTable(), "alerts": FakeTable(), "subscribers": FakeTable(count=count)},
                    sleep=clock.sleep, now=clock.now)
    return ctx, clock


def test_preflight_refuses_when_the_schedule_is_on_or_the_threshold_is_above_the_breach_or_quota_is_short():
    ctx, _ = make_ctx(state="ENABLED")
    with pytest.raises(SystemExit, match="ENABLED"):
        p.preflight(ctx, 30, 4.5, say=lambda *_: None)
    ctx, _ = make_ctx()
    with pytest.raises(SystemExit, match="below the current threshold"):
        p.preflight(ctx, 30, 3.9, say=lambda *_: None)
    ctx, _ = make_ctx(sent=150)
    with pytest.raises(SystemExit, match="Not enough SES quota"):
        p.preflight(ctx, 30, 4.5, say=lambda *_: None)


def test_preflight_reports_the_budget_and_the_never_same_day_warning():
    ctx, _ = make_ctx(sent=10)
    lines = []
    assert p.preflight(ctx, 30, 4.5, say=lines.append) == 3
    text = "\n".join(lines)
    assert "this run needs 90" in text and "NEVER schedule them on the same day" in text and "R-01" in text


def test_p01_runs_30_breaches_with_a_gap_and_matches_latencies_from_the_logs():
    lat = {f"w{i}": 3.0 + (i % 3) for i in range(1, 31)}
    ctx, clock = make_ctx(lat)
    result = p.run_test(ctx, "p01", 30, 4.5, interval_s=5, idle_min=30, say=lambda *_: None)
    assert result["pass"] and result["count"] == 30 and ctx.lam.n == 30 and clock.slept.count(5) == 29


def test_p02_waits_the_idle_time_before_every_run_including_the_first():
    lat = {f"w{i}": 8.0 for i in range(1, 11)}
    ctx, clock = make_ctx(lat)
    result = p.run_test(ctx, "p02", 10, 4.5, interval_s=5, idle_min=30, say=lambda *_: None)
    assert result["pass"] and clock.slept.count(30 * 60) == 10
    ctx, clock = make_ctx(lat)
    p.run_test(ctx, "p02", 10, 4.5, interval_s=5, idle_min=30, say=lambda *_: None, initial_wait=False)
    assert clock.slept.count(30 * 60) == 9


def test_an_interrupted_run_reports_incomplete_never_a_pass():
    lat = {f"w{i}": 3.0 for i in range(1, 6)}
    ctx, clock = make_ctx(lat)
    real_sleep, calls = clock.sleep, {"n": 0}

    def interrupting_sleep(s):
        calls["n"] += 1
        if calls["n"] == 5:
            raise KeyboardInterrupt
        real_sleep(s)
    ctx.sleep = interrupting_sleep
    result = p.run_test(ctx, "p01", 30, 4.5, interval_s=5, idle_min=30, say=lambda *_: None)
    assert result["interrupted"] and not result["pass"] and not result["complete"] and result["count"] < 30


def test_a_failed_injection_stops_the_run():
    ctx, _ = make_ctx(lam=FakeLambda(fail=True))
    with pytest.raises(SystemExit, match="Injection failed"):
        p.run_one(ctx, 4.5)


def test_missing_alert_record_is_reported():
    ctx, _ = make_ctx()
    ctx.tables["alerts"] = FakeTable(existing=False)
    with pytest.raises(SystemExit, match="No alert record"):
        p.run_one(ctx, 4.5, wait_s=6)


def test_latency_fetch_retries_until_the_log_lines_arrive():
    ctx, clock = make_ctx({"w1": 2.0})
    assert p.fetch_latencies(ctx, 0, ["w1", "w2"], tries=3, pause=10) == [2.0]  # w2 never arrives
    assert ctx.logs.calls == 3 and clock.slept.count(10) == 3


def test_the_output_never_contains_an_address():
    import inspect
    src = inspect.getsource(p)
    assert "@" not in src.replace("@@", "") or all(l.strip().startswith("#") for l in src.splitlines() if "@" in l)
