import signal
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

import _r01 as r
from ingestion.simulation import SimulationComponent

UTC = timezone.utc


class Clock:
    def __init__(self, start):
        self.t = start

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += timedelta(seconds=seconds)


def test_the_window_is_72_hours_after_the_first_tick_at_least_15_minutes_away():
    assert r.ceil_to_cycle(datetime(2026, 12, 10, 10, 2, 30, tzinfo=UTC)) == datetime(2026, 12, 10, 10, 5, tzinfo=UTC)
    assert r.ceil_to_cycle(datetime(2026, 12, 10, 10, 5, tzinfo=UTC)) == datetime(2026, 12, 10, 10, 5, tzinfo=UTC)
    until = r.plan_window(datetime(2026, 12, 10, 10, 2, 30, tzinfo=UTC))
    assert until == datetime(2026, 12, 13, 10, 20, tzinfo=UTC)  # 10:17:30 -> 10:20, +72 h
    assert (until - r.ceil_to_cycle(datetime(2026, 12, 10, 10, 17, 30, tzinfo=UTC))) == timedelta(hours=72)


def test_the_enable_command_needs_approval_and_the_disable_command_can_only_turn_it_off():
    assert "-auto-approve" not in r.ENABLE and "schedule_enabled=true" in r.ENABLE and "-target=module.ingestion" in r.ENABLE
    assert "-auto-approve" in r.DISABLE and "schedule_enabled=false" in r.DISABLE and "-target=module.ingestion" in r.DISABLE
    assert "schedule_until=" in r.DISABLE and "schedule_enabled=true" not in r.DISABLE


# ------------------------------------------------------------------ ALWAYS disables
def run_start(codes, asks=(), interrupt_at=None, handlers=False, until_hours=None):
    clock = Clock(datetime(2026, 12, 10, 10, 2, 30, tzinfo=UTC))
    calls, said, state = [], [], {}
    answers = iter(asks)
    outcomes = iter(codes)
    sleeps = {"n": 0}

    def run(args):
        calls.append(args)
        return next(outcomes)

    def sleep(seconds):
        sleeps["n"] += 1
        if interrupt_at and sleeps["n"] == interrupt_at:
            raise KeyboardInterrupt
        clock.sleep(seconds)

    result = r.start(now=clock.now, run=run, sleep=sleep, ask=lambda _: next(answers), say=said.append,
                     write_state=state.update, handlers=handlers)
    return result, calls, said, state


def disables(calls):
    return [c for c in calls if c == r.DISABLE]


def test_a_complete_run_enables_waits_72_hours_then_disables_once():
    result, calls, said, state = run_start([0, 0])
    assert result is True and len(calls) == 2 and calls[0][:5] == r.ENABLE[:5] and len(disables(calls)) == 1
    assert state["until"] == "2026-12-13T10:20:00Z" and f"schedule_until={state['until']}" in calls[0]
    assert any("72 hours are up" in s for s in said)


def test_ctrl_c_disables():
    result, calls, said, _ = run_start([0, 0], interrupt_at=50)
    assert result is True and len(disables(calls)) == 1 and any("Interrupted" in s for s in said)


def test_a_failed_or_declined_enable_still_runs_the_disable():
    with pytest.raises(SystemExit):
        run_start([1, 0])
    # (the failed enable raised SystemExit; the disable ran in `finally`)
    clock_calls = []

    def run(args):
        clock_calls.append(args)
        return 1 if args[1] == "apply" and "schedule_enabled=true" in args else 0
    with pytest.raises(SystemExit):
        r.start(now=lambda: datetime(2026, 12, 10, tzinfo=UTC), run=run, sleep=lambda s: None, ask=lambda _: "", say=lambda *_: None,
                write_state=lambda s: None, handlers=False)
    assert len([c for c in clock_calls if c == r.DISABLE]) == 1


def test_an_unexpected_error_during_the_wait_still_disables():
    clock = Clock(datetime(2026, 12, 10, 10, 2, 30, tzinfo=UTC))
    calls = []

    def sleep(_):
        raise RuntimeError("laptop woke up confused")
    with pytest.raises(RuntimeError):
        r.start(now=clock.now, run=lambda a: calls.append(a) or 0, sleep=sleep, ask=lambda _: "", say=lambda *_: None,
                write_state=lambda s: None, handlers=False)
    assert len(disables(calls)) == 1


def test_an_expired_sso_login_prompts_and_retries_until_it_works():
    result, calls, said, _ = run_start([0, 255, 255, 0], asks=["", ""])
    assert result is True and len(disables(calls)) == 3
    text = "\n".join(said)
    assert "aws sso login --profile hydroguard" in text and "4-hour" in text


def test_the_user_can_give_up_and_is_told_the_lambda_stops_on_its_own():
    result, calls, said, _ = run_start([0, 255], asks=["skip"])
    assert result is False and len(disables(calls)) == 1
    text = "\n".join(said)
    assert "stops storing readings by itself" in text and "scripts/r01_run.sh stop" in text


def test_sigterm_and_sighup_unwind_through_the_disable():
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        r.install_signal_handlers()
        for sig in (signal.SIGTERM, signal.SIGHUP):
            with pytest.raises(KeyboardInterrupt):
                signal.raise_signal(sig)
    finally:
        for s, h in old.items():
            signal.signal(s, h)


def test_stop_disables_with_the_same_retry_behaviour():
    calls = []
    assert r.stop(run=lambda a: calls.append(a) or 0, ask=lambda _: "", say=lambda *_: None) is True and calls == [r.DISABLE]


def test_the_state_file_is_written_before_anything_is_changed():
    order, clock = [], Clock(datetime(2026, 12, 13, 10, 30, tzinfo=UTC))
    r.start(now=clock.now, run=lambda a: order.append("terraform") or 0, sleep=clock.sleep, ask=lambda _: "", say=lambda *_: None,
            write_state=lambda s: order.append("state"), handlers=False)
    assert order[0] == "state" and order[1] == "terraform"


# ------------------------------------------------------------------ the R-01 result
def simulate(start, cycles=864, drop=(), extra_after=0):
    sim, readings, alerts = SimulationComponent("hydroguard"), [], []
    for i in range(cycles + extra_after):
        t = start + timedelta(minutes=5 * i)
        if i in drop:
            continue
        stamp = t.strftime(r.ISO)
        level = sim.generate(t)
        readings.append({"timestamp": stamp, "level_m": level})
        if level >= Decimal("4.00"):
            alerts.append({"reading_timestamp": stamp, "attempted_count": 3, "accepted_count": 3})
    return readings, alerts


def non_breach_cycles(start):
    sim = SimulationComponent("hydroguard")
    return [i for i in range(1, 864) if sim.generate(start + timedelta(minutes=5 * i)) < Decimal("4.00")]


START = datetime(2026, 12, 10, 10, 20, tzinfo=UTC)
STARTED = (START - timedelta(minutes=17)).strftime(r.ISO)


@pytest.mark.parametrize("offset_minutes", [0, 5, 35, 60, 7 * 5])
def test_a_perfect_run_has_exactly_72_breaches_whatever_the_start_time(offset_minutes):
    start = START + timedelta(minutes=offset_minutes)
    readings, alerts = simulate(start)
    res = r.evaluate((start - timedelta(minutes=17)).strftime(r.ISO), readings, alerts, Decimal("4.00"))
    assert res["readings_stored"] == 864 and res["breaches_stored"] == 72 and res["breaches_alerted"] == 72
    assert res["false_alerts"] == 0 and res["alerts_fully_delivered"] == 72 and res["pass"] is True


def test_readings_after_the_window_are_ignored_not_counted():
    readings, alerts = simulate(START, extra_after=3)
    res = r.evaluate(STARTED, readings, alerts, Decimal("4.00"))
    assert res["readings_stored"] == 864 and res["readings_after_window"] == 3 and res["pass"]


def test_completeness_needs_at_least_99_percent_of_cycles():
    calm = non_breach_cycles(START)
    ok_readings, ok_alerts = simulate(START, drop=set(calm[:8]))      # 856 of 864 = 99.07 %
    assert r.evaluate(STARTED, ok_readings, ok_alerts, Decimal("4.00"))["pass"] is True
    bad_readings, bad_alerts = simulate(START, drop=set(calm[:9]))   # 855 of 864 = 98.96 %
    res = r.evaluate(STARTED, bad_readings, bad_alerts, Decimal("4.00"))
    assert res["pass"] is False and res["completeness"] < 0.99


def test_every_breach_must_alert_and_there_must_be_no_false_alert():
    readings, alerts = simulate(START)
    missing = r.evaluate(STARTED, readings, alerts[:-1], Decimal("4.00"))
    assert not missing["pass"] and missing["missing_alerts"] == 1 and missing["breaches_alerted"] == 71
    false = alerts + [{"reading_timestamp": readings[1]["timestamp"], "attempted_count": 3, "accepted_count": 3}]
    res = r.evaluate(STARTED, readings, false, Decimal("4.00"))
    assert not res["pass"] and res["false_alerts"] == 1


def test_a_missing_breach_reading_fails_72_of_72():
    readings, alerts = simulate(START)
    breach_index = next(i for i, x in enumerate(readings) if x["level_m"] >= Decimal("4.00") and i > 5)
    del readings[breach_index]
    alerts = [a for a in alerts if a["reading_timestamp"] != r.iso(START + timedelta(minutes=5 * breach_index))]
    res = r.evaluate(STARTED, readings, alerts, Decimal("4.00"))
    assert res["breaches_alerted"] == 71 and res["pass"] is False


def test_an_alert_that_reached_nobody_is_not_counted_as_delivered():
    readings, alerts = simulate(START)
    alerts[0] = {**alerts[0], "accepted_count": 0}
    assert r.evaluate(STARTED, readings, alerts, Decimal("4.00"))["alerts_fully_delivered"] == 71


def test_no_readings_is_a_clear_failure():
    assert r.evaluate(STARTED, [], [], Decimal("4.00")) == {"test": "R-01", "pass": False, "reason": "no readings after the start time"}


def test_the_boundary_value_counts_as_a_breach():
    readings = [{"timestamp": START.strftime(r.ISO), "level_m": Decimal("4.00")}]
    res = r.evaluate(STARTED, readings, [], Decimal("4.00"))
    assert res["breaches_stored"] == 1 and res["missing_alerts"] == 1
