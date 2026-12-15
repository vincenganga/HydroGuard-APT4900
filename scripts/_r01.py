"""R-01: the 72-hour reliability run (864 five-minute cycles, 72 scripted breaches = one in every 12th cycle).

    scripts/r01_run.sh start     enable the schedule, wait about 72 hours, then DISABLE it (always)
    scripts/r01_run.sh stop      disable it now (use this if the run was killed)
    scripts/r01_run.sh report    compute the R-01 result from DynamoDB

The schedule is switched with Terraform (single source of truth, no drift): `start` shows you the plan and
asks you to approve it; the disable step uses -auto-approve but is limited to module.ingestion and can only
turn the schedule OFF.

The schedule is ALWAYS switched off, in three layers:
  1. `finally` + signal handlers: normal end, Ctrl-C, errors, SIGTERM and SIGHUP all run the disable.
  2. If the AWS sign-in has expired (SSO lasts 4 hours, the run lasts 72) the disable fails; the script then
     tells you to run `aws sso login --profile hydroguard` and retries when you press Enter. Keep this terminal open.
  3. Even if the script is killed outright or the machine sleeps, the ingestion Lambda stops storing
     scheduled readings at `schedule_until` (set to start + 72 h by this script): the rule may stay ENABLED
     but nothing is stored and no email is sent. `stop` (or any later apply) then disables the rule.

SES: about 72 emails per day (24 breaches x 3 subscribers) for 3 days. NEVER run this on the same day as P-01/P-02
(about 120 emails); the sandbox allows 200 per 24 hours. Do not merge or deploy during the run: a deploy with the
default variables turns the schedule off. Output has counts and times only, never an address.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

CYCLE = timedelta(minutes=5)
CYCLES, BREACHES, MIN_COMPLETE = 864, 72, 0.99
RUN = CYCLES * CYCLE
STATE_FILE = "r01-state.local.json"  # git-ignored (*.local.*)
SES_EMAILS_PER_DAY_NEEDED, SES_CAP = 72, 200
ISO = "%Y-%m-%dT%H:%M:%S.%fZ"
UNTIL_FMT = "%Y-%m-%dT%H:%M:%SZ"

ENABLE = ["-chdir=infra", "apply", "-target=module.ingestion", "-var", "schedule_enabled=true"]
DISABLE = ["-chdir=infra", "apply", "-auto-approve", "-target=module.ingestion", "-var", "schedule_enabled=false", "-var", "schedule_until="]


def ceil_to_cycle(moment):
    epoch = int(moment.timestamp())
    step = int(CYCLE.total_seconds())
    return datetime.fromtimestamp(-(-epoch // step) * step, tz=timezone.utc)


def plan_window(now):
    """Stop time: the first tick at least 15 minutes from now (time to approve the apply) + exactly 72 hours."""
    return ceil_to_cycle(now + timedelta(minutes=15)) + RUN


def iso(moment):
    return moment.strftime(ISO)


# ------------------------------------------------------------------ switching the schedule
def terraform(args, runner=subprocess.run):
    return runner(["terraform", *args]).returncode


def disable_always(run=terraform, ask=input, say=print):
    """Turn the schedule off, retrying until it works or the user types 'skip'. Returns True when disabled."""
    while True:
        code = run(DISABLE)
        if code == 0:
            say("Schedule disabled.")
            return True
        say(f"Could not disable the schedule (terraform exit code {code}). This is usually the 4-hour AWS sign-in expiring.")
        say("Run in another terminal:  aws sso login --profile hydroguard   then press Enter here to retry.")
        say("Or type 'skip' to give up (the Lambda stops storing readings by itself at the stop time; run 'stop' later).")
        if ask("> ").strip().lower() == "skip":
            return False


def install_signal_handlers():
    def stop(signum, _frame):
        raise KeyboardInterrupt(f"signal {signum}")  # unwinds through `finally`, which disables the schedule
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)


def start(now=lambda: datetime.now(timezone.utc), run=terraform, sleep=time.sleep, ask=input, say=print, write_state=None, handlers=True):
    started = now()
    until = plan_window(started)
    state = {"started_at": iso(started), "until": until.strftime(UNTIL_FMT), "threshold_m": "4.00"}
    (write_state or write_state_file)(state)
    say(f"R-01 will run until {state['until']} (about 72 hours). Keep this terminal open and stay signed in.")
    say("SES: about 72 emails a day for 3 days. NEVER run P-01/P-02 on the same days.")
    if handlers:
        install_signal_handlers()
    disabled = False
    try:
        code = run([*ENABLE, "-var", f"schedule_until={state['until']}"])
        if code != 0:
            raise SystemExit("Enabling the schedule failed or was declined; nothing is running.")
        stop_at = until
        last_report = None
        while now() < stop_at:
            sleep(min(60, max(1, (stop_at - now()).total_seconds())))
            hour = int((now() - started).total_seconds() // 3600)
            if hour != last_report and hour % 6 == 0:
                say(f"... {hour} h of 72 h elapsed")
            last_report = hour
        say("72 hours are up.")
    except KeyboardInterrupt:
        say("Interrupted: switching the schedule off now.")
    finally:
        disabled = disable_always(run, ask, say)
    say("Next: scripts/r01_run.sh report" if disabled else "The schedule may still be enabled: run 'scripts/r01_run.sh stop'.")
    return disabled


def stop(run=terraform, ask=input, say=print):
    return disable_always(run, ask, say)


# ------------------------------------------------------------------ the result
def ts(item):
    return item["timestamp"]


def evaluate(started_at, readings, alerts, threshold):
    """readings: items with timestamp, level_m; alerts: items with reading_timestamp, attempted_count, accepted_count."""
    ordered = sorted((r for r in readings if r["timestamp"] >= started_at), key=ts)
    if not ordered:
        return {"test": "R-01", "pass": False, "reason": "no readings after the start time"}
    first = datetime.strptime(ordered[0]["timestamp"], ISO).replace(tzinfo=timezone.utc)
    end = iso(first + RUN)
    window = [r for r in ordered if r["timestamp"] < end]
    breach_ts = {r["timestamp"] for r in window if Decimal(str(r["level_m"])) >= threshold}
    window_alerts = [a for a in alerts if first <= datetime.strptime(a["reading_timestamp"], ISO).replace(tzinfo=timezone.utc) < first + RUN]
    alerted = {a["reading_timestamp"] for a in window_alerts}
    delivered = sum(1 for a in window_alerts if int(a["attempted_count"]) > 0 and int(a["accepted_count"]) == int(a["attempted_count"]))
    complete = len(window) / CYCLES
    result = {
        "test": "R-01", "window_start": iso(first), "window_end": end, "cycles_expected": CYCLES, "readings_stored": len(window),
        "completeness": round(complete, 4), "breaches_stored": len(breach_ts), "breaches_expected": BREACHES,
        "breaches_alerted": len(breach_ts & alerted), "alerts_fully_delivered": delivered,
        "false_alerts": len(alerted - breach_ts), "missing_alerts": len(breach_ts - alerted),
        "readings_after_window": len([r for r in ordered if r["timestamp"] >= end]),
    }
    result["pass"] = (complete >= MIN_COMPLETE and result["breaches_alerted"] == BREACHES and result["false_alerts"] == 0)
    return result


# ------------------------------------------------------------------ plumbing
def write_state_file(state, path=STATE_FILE):
    with open(path, "w") as handle:
        json.dump(state, handle)


def report_main():
    import boto3
    from boto3.dynamodb.conditions import Key
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "af-south-1"
    names = {k: v["value"] for k, v in json.loads(subprocess.run(["terraform", "-chdir=infra", "output", "-json"], check=True,
                                                                  capture_output=True, text=True).stdout).items()}
    state = json.load(open(STATE_FILE))
    db = boto3.resource("dynamodb", region_name=region)

    def query(table, key_name, lo, hi):
        items, kwargs = [], {"KeyConditionExpression": Key("location_id").eq(names["location_id"]) & Key(key_name).between(lo, hi)}
        while True:
            page = db.Table(table).query(**kwargs)
            items += page["Items"]
            if "LastEvaluatedKey" not in page:
                return items
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    hi = iso(datetime.strptime(state["until"], UNTIL_FMT).replace(tzinfo=timezone.utc) + timedelta(hours=1))
    readings = query(names["readings_table"], "timestamp", state["started_at"], hi)
    alerts = query(names["alerts_table"], "reading_timestamp", state["started_at"], hi)
    result = evaluate(state["started_at"], readings, alerts, Decimal(state["threshold_m"]))
    quota = boto3.client("ses", region_name=region).get_send_quota()
    result["ses_sent_last_24h"] = int(quota["SentLast24Hours"])
    os.makedirs("results", exist_ok=True)
    path = f"results/r01-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    json.dump(result, open(path, "w"), indent=2)
    print(json.dumps(result, indent=2))
    print("R-01:", "PASS" if result["pass"] else "FAIL", "| saved", path)
    return 0 if result["pass"] else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["start", "stop", "report"])
    args = ap.parse_args(argv)
    if args.command == "start":
        if input("Type YES to start the 72-hour run (Terraform will show its plan and ask again): ") != "YES":
            raise SystemExit("Cancelled (nothing changed).")
        sys.exit(0 if start() else 2)
    if args.command == "stop":
        sys.exit(0 if stop() else 2)
    sys.exit(report_main())


if __name__ == "__main__":
    main()
