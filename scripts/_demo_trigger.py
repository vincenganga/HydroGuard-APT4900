"""Demo trigger: one live reading, on demand, for the recorded demo.

    scripts/demo_trigger.sh                 inject a breach (default: threshold + 0.50 m) -> alert email -> dashboard
    scripts/demo_trigger.sh --level 4.80    inject this level (must be at or above the threshold)
    scripts/demo_trigger.sh --clear         inject a normal level (default 2.50 m, below the threshold): no email

It invokes the ingestion Lambda ONCE with {"inject": <level>}, the same test-injection path as F-02 to F-04.
No infrastructure changes, and the 5-minute schedule is never touched (its state is only printed).

A breach sends one email per active email subscriber (SES sandbox: 200 a day, about $0.00016 each on the
Essentials plan). The script checks the 24-hour SES count first and prints counts only: never an address.
The dashboard calls a reading older than 15 minutes "stale", so record the dashboard soon after triggering.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from decimal import Decimal

SES_MARGIN = 10
CLEAR_DEFAULT = Decimal("2.50")
BREACH_STEP = Decimal("0.50")
LEVEL_RE = re.compile(r"^\d{1,2}(\.\d{1,2})?$")


class DemoError(SystemExit):
    pass


def parse_level(text):
    if text is None:
        return None
    if not LEVEL_RE.match(text) or Decimal(text) <= 0:
        raise DemoError(f"--level must be a positive number with at most 2 decimals, e.g. 4.80 (got {text!r})")
    return Decimal(text).quantize(Decimal("0.01"))


def choose_level(threshold, requested, clear):
    """Breach: requested or threshold + 0.50, must be >= threshold. Clear: requested or 2.50, must be < threshold."""
    if clear:
        level = requested if requested is not None else min(CLEAR_DEFAULT, (threshold - Decimal("1.00")).quantize(Decimal("0.01")))
        if level >= threshold:
            raise DemoError(f"--clear needs a level below the threshold ({threshold} m); {level} m would be a breach.")
        if level <= 0:
            raise DemoError("The threshold is too low to pick a normal level automatically: pass --level.")
        return level
    level = requested if requested is not None else (threshold + BREACH_STEP).quantize(Decimal("0.01"))
    if level < threshold:
        raise DemoError(f"{level} m is below the threshold ({threshold} m): it would not alert. Use --clear for a normal reading.")
    return level


def outputs():
    raw = subprocess.run(["terraform", "-chdir=infra", "output", "-json"], check=True, capture_output=True, text=True).stdout
    return {k: v["value"] for k, v in json.loads(raw).items()}


def active_email_subscribers(table, location_id):
    from boto3.dynamodb.conditions import Attr, Key
    total, kwargs = 0, {"KeyConditionExpression": Key("location_id").eq(location_id), "Select": "COUNT",
                        "FilterExpression": Attr("status").eq("active") & Attr("channel").eq("email")}
    while True:  # COUNT only: no row (and so no address) is ever read
        page = table.query(**kwargs)
        total += page["Count"]
        if "LastEvaluatedKey" not in page:
            return total
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def run(names, aws, level_text=None, clear=False, wait_s=60, say=print, sleep=time.sleep, now=time.time):
    """aws: dict of clients/tables (lambda, events, ses, thresholds, alerts, subscribers). Returns a result dict."""
    loc = names["location_id"]
    rule = aws["events"].describe_rule(Name=names["schedule_rule"])["State"]
    say(f"5-minute schedule: {rule} (not changed by this script)")
    item = aws["thresholds"].get_item(Key={"location_id": loc}, ConsistentRead=True).get("Item")
    if not item:
        raise DemoError("No threshold row found: is the stack deployed?")
    threshold = Decimal(str(item["limit_m"]))
    level = choose_level(threshold, parse_level(level_text), clear)
    say(f"Danger threshold: {threshold:.2f} m | injecting: {level:.2f} m ({'NORMAL, no email' if clear else 'BREACH'})")

    if not clear:
        subscribers = active_email_subscribers(aws["subscribers"], loc)
        quota = aws["ses"].get_send_quota()
        sent, cap = int(quota["SentLast24Hours"]), int(quota["Max24HourSend"])
        say(f"Active email subscribers: {subscribers} | SES sent in the last 24 h: {sent} of {cap}")
        if subscribers == 0:
            say("WARNING: nobody is subscribed, so no email will be sent (the alert is still recorded).")
        if cap - sent - subscribers < SES_MARGIN:
            raise DemoError(f"Not enough SES quota left today ({cap - sent} remaining, {subscribers} needed, margin {SES_MARGIN}). Nothing was sent.")

    payload = json.dumps({"inject": float(level)}).encode()
    response = aws["lambda"].invoke(FunctionName=names["ingestion_function"], Payload=payload)
    body = json.loads(response["Payload"].read())
    if "FunctionError" in response or body.get("status") != "stored":
        raise DemoError(f"The ingestion Lambda did not store the reading: {str(body)[:200]}")
    say(f"Stored reading {body['level_m']} m at {body['timestamp']} (written_at {body['written_at']})")
    result = {"level_m": body["level_m"], "timestamp": body["timestamp"], "breach": not clear, "alert": None}

    if clear:
        say("No alert expected. Refresh the dashboard: status should read Normal.")
        return result

    deadline = now() + wait_s
    alert = None
    while now() < deadline:
        alert = aws["alerts"].get_item(Key={"location_id": loc, "reading_timestamp": body["timestamp"]}, ConsistentRead=True).get("Item")
        if alert:
            break
        sleep(2)
    if not alert:
        raise DemoError(f"No alert record within {wait_s} s. Check CloudWatch Logs for the evaluation function.")
    attempted, accepted = int(alert["attempted_count"]), int(alert["accepted_count"])
    codes = {k: int(v) for k, v in (alert.get("failure_codes") or {}).items()}
    say(f"Alert recorded: SES accepted {accepted} of {attempted} email(s), sent_at {alert['sent_at']}"
        + (f", failures {codes}" if codes else ""))
    say("Now: open the inbox (and the Spam folder: see D-25), then refresh the dashboard: status DANGER, the alert in the history.")
    if names.get("dashboard_url"):
        say(f"Dashboard: {names['dashboard_url']}")
    result["alert"] = {"attempted": attempted, "accepted": accepted, "failure_codes": codes}
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clear", action="store_true", help="inject a normal (below-threshold) level instead of a breach")
    ap.add_argument("--level", help="water level in metres, e.g. 4.80 (default: threshold + 0.50, or 2.50 with --clear)")
    args = ap.parse_args(argv)
    import boto3
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "af-south-1"
    names = outputs()
    db = boto3.resource("dynamodb", region_name=region)
    aws = {"lambda": boto3.client("lambda", region_name=region), "events": boto3.client("events", region_name=region),
           "ses": boto3.client("ses", region_name=region), "thresholds": db.Table(names["thresholds_table"]),
           "alerts": db.Table(names["alerts_table"]), "subscribers": db.Table(names["subscribers_table"])}
    try:
        run(names, aws, args.level, args.clear)
    except DemoError as err:
        print(f"Stopped: {err}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
