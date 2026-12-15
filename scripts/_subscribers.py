"""Admin tool behind add_subscribers.sh / remove_subscribers.sh.

Reads contacts from a git-ignored local CSV and maintains the `subscribers`
table (and, for email, the SES sandbox identities). It prints COUNTS only: a
contact is never printed, logged or written to Terraform state, and SES/AWS
error text (which may echo an address) is reduced to the error code.

CSV, one row per line (lines starting with # are ignored):
    contact,channel,audience        e.g.  someone@example.com,email,staff
channel = email | sms          audience = resident | staff
SMS rows are stored but never sent to: the SMS channel is design-only.
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
E164_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")
CHANNELS, AUDIENCES = ("email", "sms"), ("resident", "staff")
DEFAULT_FILE = "subscribers.local.csv"  # git-ignored (see .gitignore and tests/unit/test_gitignore.py)


def parse_rows(lines):
    """Return (rows, invalid_count). Validates format only; never echoes a value."""
    rows, invalid = [], 0
    for fields in csv.reader(line for line in lines if line.strip() and not line.lstrip().startswith("#")):
        fields = [f.strip() for f in fields]
        if len(fields) == 3 and fields[0].lower() == "contact":  # header row
            continue
        if len(fields) != 3:
            invalid += 1
            continue
        contact, channel, audience = fields
        channel, audience = channel.lower(), audience.lower()
        ok_contact = EMAIL_RE.match(contact) if channel == "email" else E164_RE.match(contact) if channel == "sms" else None
        if ok_contact and audience in AUDIENCES:
            rows.append({"contact": contact, "channel": channel, "audience": audience})
        else:
            invalid += 1
    return rows, invalid


def _code(exc):
    return exc.response.get("Error", {}).get("Code", "ClientError")


def add_rows(table, ses, location_id, rows, now=None):
    """Create subscriber rows (status active, opted_in_at = now) and start SES
    verification for email contacts. Existing rows are left untouched, which
    keeps their original opt-in time. Returns counts."""
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    counts = {"added": 0, "already_present": 0, "failed": 0, "verification_started": 0}
    for row in rows:
        try:
            table.put_item(
                Item={"location_id": location_id, "contact": row["contact"], "channel": row["channel"],
                      "audience": row["audience"], "opted_in_at": now, "status": "active"},
                ConditionExpression="attribute_not_exists(contact)",
            )
            counts["added"] += 1
        except ClientError as exc:
            counts["already_present" if _code(exc) == "ConditionalCheckFailedException" else "failed"] += 1
            if _code(exc) != "ConditionalCheckFailedException":
                continue
        if row["channel"] == "email":
            try:
                ses.verify_email_identity(EmailAddress=row["contact"])
                counts["verification_started"] += 1
            except ClientError:
                counts["failed"] += 1
    return counts


def remove_rows(table, ses, location_id, contacts_with_channel):
    counts = {"removed": 0, "failed": 0, "identities_deleted": 0}
    for contact, channel in contacts_with_channel:
        try:
            table.delete_item(Key={"location_id": location_id, "contact": contact})
            counts["removed"] += 1
        except ClientError:
            counts["failed"] += 1
            continue
        if channel == "email":
            try:
                ses.delete_identity(Identity=contact)
                counts["identities_deleted"] += 1
            except ClientError:
                counts["failed"] += 1
    return counts


def _outputs():
    """Table and location names from `terraform output` (no secrets in them)."""
    if os.environ.get("SUBSCRIBERS_TABLE") and os.environ.get("LOCATION_ID"):
        return os.environ["SUBSCRIBERS_TABLE"], os.environ["LOCATION_ID"]
    raw = subprocess.run(["terraform", "-chdir=infra", "output", "-json"], check=True, capture_output=True, text=True).stdout
    data = json.loads(raw)
    return data["subscribers_table"]["value"], data["location_id"]["value"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["add", "remove"])
    parser.add_argument("--file", default=DEFAULT_FILE)
    parser.add_argument("--all", action="store_true", help="remove: delete every subscriber row of the point (for teardown)")
    parser.add_argument("--yes", action="store_true", help="add: skip the consent confirmation prompt")
    args = parser.parse_args(argv)

    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "af-south-1"
    table_name, location_id = _outputs()
    table = boto3.resource("dynamodb", region_name=region).Table(table_name)
    ses = boto3.client("ses", region_name=region)

    if args.action == "add":
        with open(args.file, newline="") as handle:
            rows, invalid = parse_rows(handle.read().splitlines())
        print(f"{len(rows)} valid row(s), {invalid} invalid row(s) in {args.file}")
        if invalid or not rows:
            sys.exit("Fix the file first (nothing was changed).")
        if not args.yes and input("Type YES to confirm every contact has agreed to receive TEST alerts: ") != "YES":
            sys.exit("Cancelled (nothing was changed).")
        print(add_rows(table, ses, location_id, rows))
        print("Email contacts must click the SES verification link before they can receive alerts (sandbox).")
    else:
        if args.all:
            pairs, kwargs = [], {"KeyConditionExpression": boto3.dynamodb.conditions.Key("location_id").eq(location_id)}
            while True:
                page = table.query(**kwargs)
                pairs += [(i["contact"], i.get("channel", "")) for i in page["Items"]]
                if "LastEvaluatedKey" not in page:
                    break
                kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        else:
            with open(args.file, newline="") as handle:
                rows, invalid = parse_rows(handle.read().splitlines())
            pairs = [(r["contact"], r["channel"]) for r in rows]
        print(remove_rows(table, ses, location_id, pairs))


if __name__ == "__main__":
    main()
