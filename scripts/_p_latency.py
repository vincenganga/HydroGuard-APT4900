"""P-01 and P-02: alert latency, from the reading's write time (`written_at`) to SES accepting the LAST
recipient's email (the `alert_latency` log line the evaluation Lambda already writes).

  P-01  30 breaches in a row on a WARM function.  Pass: median <= 5 s and p95 <= 10 s.
        "Back-to-back" is run as one breach after another with a short gap (default 5 s) so the function
        stays warm; a gap shorter than the ~3 s the 1-per-second SES sandbox pacing needs would measure
        queueing instead of latency.
  P-02  10 breaches, each after at least 30 minutes idle (cold start included). Pass: every run <= 15 s.
        It waits, so it takes about 5 hours. Ctrl-C prints what was measured and exits as INCOMPLETE.

SES sandbox: 200 emails per 24 hours and 1 per second. P-01 + P-02 is about 120 emails (3 subscribers).
NEVER run these on the same day as R-01 (about 72 emails a day for 3 days). Output has counts and timings only,
never an address. Reads the schedule state: the schedule must be OFF so ordinary ticks add no alerts.
"""
import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr, Key

SES_DAILY_CAP, SAFETY_MARGIN = 200, 10
ESSENTIALS_USD_PER_EMAIL = 0.00016  # $0.16 per 1,000 (SES pricing page, 2026)
P01 = {"runs": 30, "median_s": 5.0, "p95_s": 10.0}
P02 = {"runs": 10, "max_s": 15.0, "idle_min": 30}


def percentile(values, p):
    """Nearest-rank percentile."""
    ordered = sorted(values)
    return ordered[max(1, math.ceil(p / 100 * len(ordered))) - 1]


def summarise(values):
    return {"count": len(values), "min": min(values), "median": statistics.median(values),
            "p95": percentile(values, 95), "max": max(values)} if values else {"count": 0}


def evaluate_p01(latencies, runs=P01["runs"]):
    s = summarise(latencies)
    ok = s["count"] == runs and s["median"] <= P01["median_s"] and s["p95"] <= P01["p95_s"]
    return {"test": "P-01", "pass": ok, "complete": s["count"] == runs, **s}


def evaluate_p02(latencies, runs=P02["runs"]):
    s = summarise(latencies)
    ok = s["count"] == runs and s["max"] <= P02["max_s"]
    return {"test": "P-02", "pass": ok, "complete": s["count"] == runs, **s}


def parse_latency_events(events):
    """CloudWatch log events -> list of alert_latency dicts (the JSON object after the Lambda's text prefix)."""
    out = []
    for event in events:
        message = event.get("message", "")
        start = message.find("{")
        if start < 0:
            continue
        try:
            data = json.loads(message[start:])
        except ValueError:
            continue
        if data.get("event") == "alert_latency":
            out.append(data)
    return out


def match_latencies(parsed, written_ats):
    """Latency per run, matched on the exact written_at the ingestion Lambda returned (no guessing by time)."""
    by_written = {d["written_at"]: float(d["latency_s"]) for d in parsed}
    return [by_written[w] for w in written_ats if w in by_written]


def email_budget(sent_last_24h, cap, needed, margin=SAFETY_MARGIN):
    remaining = cap - sent_last_24h
    return remaining - needed >= margin, remaining


class Context:
    """AWS handles and names; replaced by fakes in the unit tests."""

    def __init__(self, names, lam, logs, ses, events, tables, sleep=time.sleep, now=time.time):
        self.n, self.lam, self.logs, self.ses, self.events, self.tables = names, lam, logs, ses, events, tables
        self.sleep, self.now = sleep, now


def count_active_email_subscribers(table, location_id):
    total, kwargs = 0, {"KeyConditionExpression": Key("location_id").eq(location_id), "Select": "COUNT",
                        "FilterExpression": Attr("status").eq("active") & Attr("channel").eq("email")}
    while True:  # counts only: no address is ever read into this program's output
        page = table.query(**kwargs)
        total += page["Count"]
        if "LastEvaluatedKey" not in page:
            return total
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def preflight(ctx, runs, inject, say=print):
    """Refuse to run when it would break the SES limits or when the schedule would interfere."""
    state = ctx.events.describe_rule(Name=ctx.n["schedule_rule"])["State"]
    if state != "DISABLED":
        raise SystemExit("The schedule rule is ENABLED. Disable it first (schedule_enabled = false) so ordinary ticks add no alerts.")
    limit = ctx.tables["thresholds"].get_item(Key={"location_id": ctx.n["location_id"]})["Item"]["limit_m"]
    if Decimal(str(inject)) < limit:
        raise SystemExit(f"--inject {inject} is below the current threshold ({limit} m): it would not alert. Restore the threshold first.")
    quota = ctx.ses.get_send_quota()
    subscribers = count_active_email_subscribers(ctx.tables["subscribers"], ctx.n["location_id"])
    needed = runs * subscribers
    ok, remaining = email_budget(int(quota["SentLast24Hours"]), int(quota["Max24HourSend"]), needed)
    say(f"SES today: sent {int(quota['SentLast24Hours'])} of {int(quota['Max24HourSend'])} in 24 h; this run needs {needed} "
        f"({runs} breaches x {subscribers} active email subscribers); about ${needed * ESSENTIALS_USD_PER_EMAIL:.3f} on the Essentials plan.")
    say("Reminder: P-01 plus P-02 is about 120 emails and R-01 is about 72 a day. NEVER schedule them on the same day.")
    if not ok:
        raise SystemExit(f"Not enough SES quota left today ({remaining} remaining, {needed} needed, margin {SAFETY_MARGIN}). Try again tomorrow.")
    return subscribers


def run_one(ctx, inject, wait_s=90, say=print):
    """Inject one breach; return (written_at, reading timestamp) once its alert record exists."""
    response = ctx.lam.invoke(FunctionName=ctx.n["ingestion_function"], Payload=json.dumps({"inject": inject}).encode())
    body = json.loads(response["Payload"].read())
    if "FunctionError" in response or body.get("status") != "stored":
        raise SystemExit(f"Injection failed: {str(body)[:200]}")
    deadline = ctx.now() + wait_s
    while ctx.now() < deadline:
        item = ctx.tables["alerts"].get_item(Key={"location_id": ctx.n["location_id"], "reading_timestamp": body["timestamp"]},
                                             ConsistentRead=True).get("Item")
        if item:
            return body["written_at"], body["timestamp"]
        ctx.sleep(2)
    raise SystemExit("No alert record appeared within 90 s: check the evaluation Lambda logs.")


def fetch_latencies(ctx, start_ms, written_ats, tries=6, pause=10):
    """alert_latency lines from CloudWatch Logs (FilterLogEvents: no Logs Insights scan charge)."""
    found = []
    for _ in range(tries):
        events, token = [], None
        while True:
            kwargs = {"logGroupName": ctx.n["evaluation_log_group"], "startTime": start_ms, "filterPattern": '"alert_latency"'}
            if token:
                kwargs["nextToken"] = token
            page = ctx.logs.filter_log_events(**kwargs)
            events += page["events"]
            token = page.get("nextToken")
            if not token:
                break
        found = match_latencies(parse_latency_events(events), written_ats)
        if len(found) == len(written_ats):
            break
        ctx.sleep(pause)  # log delivery can lag a few seconds
    return found


def run_test(ctx, test, runs, inject, interval_s, idle_min, say=print, initial_wait=True):
    start_ms = int(ctx.now() * 1000) - 5000
    written, interrupted = [], False
    try:
        for i in range(runs):
            if test == "p02" and (i > 0 or initial_wait):
                say(f"Waiting {idle_min} min so the function is idle (cold start) before run {i + 1} of {runs}...")
                ctx.sleep(idle_min * 60)
            w, _ = run_one(ctx, inject)
            written.append(w)
            say(f"run {i + 1} of {runs} stored and alerted")
            if test == "p01" and i < runs - 1:
                ctx.sleep(interval_s)
    except KeyboardInterrupt:
        interrupted = True
        say("Interrupted: reporting what was measured. The result is INCOMPLETE, not a pass.")
    latencies = fetch_latencies(ctx, start_ms, written)
    result = (evaluate_p01 if test == "p01" else evaluate_p02)(latencies, runs)
    result.update({"latencies_s": [round(x, 3) for x in latencies], "runs_requested": runs, "interrupted": interrupted})
    return result


def build_context(region):
    out = json.loads(subprocess.run(["terraform", "-chdir=infra", "output", "-json"], check=True, capture_output=True, text=True).stdout)
    names = {k: v["value"] for k, v in out.items()}
    db = boto3.resource("dynamodb", region_name=region)
    return Context(names, boto3.client("lambda", region_name=region), boto3.client("logs", region_name=region),
                   boto3.client("ses", region_name=region), boto3.client("events", region_name=region),
                   {"thresholds": db.Table(names["thresholds_table"]), "alerts": db.Table(names["alerts_table"]),
                    "subscribers": db.Table(names["subscribers_table"])})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("test", choices=["p01", "p02"])
    ap.add_argument("--runs", type=int)
    ap.add_argument("--inject", type=float, default=4.5, help="breach level in metres (must be at or above the threshold)")
    ap.add_argument("--interval", type=int, default=5, help="P-01: seconds between breaches")
    ap.add_argument("--idle-minutes", type=int, default=P02["idle_min"], help="P-02: idle time before each run")
    ap.add_argument("--no-initial-wait", action="store_true", help="P-02: skip the wait before run 1 (only if the stack has been idle 30+ minutes)")
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)
    runs = args.runs or (P01["runs"] if args.test == "p01" else P02["runs"])
    ctx = build_context(os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "af-south-1")
    preflight(ctx, runs, args.inject)
    if args.test == "p02":
        print(f"P-02 takes about {runs * args.idle_minutes / 60:.1f} hours (a {args.idle_minutes}-minute idle gap before every run). Keep AWS sign-in valid: aws sso login lasts 4 hours.")
    if not args.yes and input("Type YES to start: ") != "YES":
        raise SystemExit("Cancelled (nothing was sent).")
    result = run_test(ctx, args.test, runs, args.inject, args.interval, args.idle_minutes, initial_wait=not args.no_initial_wait)
    os.makedirs("results", exist_ok=True)
    path = f"results/{args.test}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    with open(path, "w") as handle:
        json.dump(result, handle, indent=2)
    keys = ("count", "median", "p95", "max") if args.test == "p01" else ("count", "max")
    print(result["test"], {k: result[k] for k in keys if k in result}, "PASS" if result["pass"] else ("INCOMPLETE" if not result["complete"] else "FAIL"))
    print("latencies (s):", result["latencies_s"], "| saved", path)
    sys.exit(0 if result["pass"] else 1)


if __name__ == "__main__":
    main()
