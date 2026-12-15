"""Admin tool behind create_staff_user.sh: creates STAFF dashboard users in the
Cognito user pool and puts them in `responders` or `viewers`.

Invitation method (no paid service, no email at all):
  * the user is created with the email marked verified and Cognito's invitation
    email SUPPRESSED (so nothing lands in spam, and no email service is used);
  * a random password is generated per user and written to a git-ignored file
    (never printed);
  * default: the password is TEMPORARY, so Cognito's hosted UI makes the user
    choose their own at first sign-in;
  * --permanent: the generated password is set as PERMANENT (the admin-set
    fallback: no forced change; hand it over securely, then ask them to change it).

Reads staff.local.csv (git-ignored):  email,group   (group = responders | viewers).
Prints COUNTS only: addresses and passwords are never printed or logged, and
AWS error text (which can echo an address) is reduced to the error code.
Residents are NOT created here: they are subscriber rows, with no accounts.
"""
import argparse
import csv
import json
import os
import re
import secrets
import stat
import string
import subprocess
import sys

import boto3
from botocore.exceptions import ClientError

DEFAULT_FILE = "staff.local.csv"                    # git-ignored (staff*, /*.csv, *.local.*)
CREDENTIALS_FILE = "staff-credentials.local.txt"    # git-ignored, created with mode 600
GROUPS = ("responders", "viewers")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
SYMBOLS = "!@#%^*-_=+"


def parse_rows(lines):
    """Return (rows, invalid_count). Never echoes a value."""
    rows, invalid = [], 0
    for fields in csv.reader(line for line in lines if line.strip() and not line.lstrip().startswith("#")):
        fields = [f.strip() for f in fields]
        if len(fields) == 2 and fields[0].lower() == "email":  # header row
            continue
        if len(fields) == 2 and EMAIL_RE.match(fields[0]) and fields[1].lower() in GROUPS:
            rows.append({"email": fields[0], "group": fields[1].lower()})
        else:
            invalid += 1
    return rows, invalid


def generate_password(length=16):
    """Random, meets the pool policy (12+ chars, upper, lower, number, symbol)."""
    pools = [string.ascii_uppercase, string.ascii_lowercase, string.digits, SYMBOLS]
    chars = [secrets.choice(p) for p in pools] + [secrets.choice("".join(pools)) for _ in range(length - 4)]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _code(exc):
    return exc.response.get("Error", {}).get("Code", "ClientError")


def create_users(cognito, pool_id, rows, permanent=False):
    """Returns (counts, credentials) where credentials = [(email, password)] for NEW users only."""
    counts = {"created": 0, "already_present": 0, "added_to_group": 0, "failed": 0}
    credentials = []
    for row in rows:
        email, group = row["email"], row["group"]
        password = generate_password()
        try:
            cognito.admin_create_user(
                UserPoolId=pool_id, Username=email,
                UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}],
                TemporaryPassword=password, MessageAction="SUPPRESS",  # no invitation email
            )
            if permanent:
                cognito.admin_set_user_password(UserPoolId=pool_id, Username=email, Password=password, Permanent=True)
            counts["created"] += 1
            credentials.append((email, password))
        except ClientError as exc:
            if _code(exc) != "UsernameExistsException":
                counts["failed"] += 1
                continue
            counts["already_present"] += 1
        try:
            cognito.admin_add_user_to_group(UserPoolId=pool_id, Username=email, GroupName=group)
            counts["added_to_group"] += 1
        except ClientError:
            counts["failed"] += 1
    return counts, credentials


def write_credentials(path, credentials):
    """Append to a private file (mode 600). Contents are never printed."""
    if not credentials:
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "a") as handle:
        for email, password in credentials:
            handle.write(f"{email},{password}\n")
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def _pool_id():
    if os.environ.get("USER_POOL_ID"):
        return os.environ["USER_POOL_ID"]
    raw = subprocess.run(["terraform", "-chdir=infra", "output", "-json"], check=True, capture_output=True, text=True).stdout
    return json.loads(raw)["user_pool_id"]["value"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--file", default=DEFAULT_FILE)
    parser.add_argument("--permanent", action="store_true", help="set the generated password as permanent (no forced change)")
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    args = parser.parse_args(argv)

    with open(args.file, newline="") as handle:
        rows, invalid = parse_rows(handle.read().splitlines())
    print(f"{len(rows)} valid row(s), {invalid} invalid row(s) in {args.file}")
    if invalid or not rows:
        sys.exit("Fix the file first (nothing was changed).")
    if not args.yes and input("Type YES to create these STAFF accounts (staff only; residents get no accounts): ") != "YES":
        sys.exit("Cancelled (nothing was changed).")

    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "af-south-1"
    counts, credentials = create_users(boto3.client("cognito-idp", region_name=region), _pool_id(), rows, args.permanent)
    write_credentials(CREDENTIALS_FILE, credentials)
    print(counts)
    if credentials:
        kind = "PERMANENT" if args.permanent else "TEMPORARY (they must change it at first sign-in)"
        print(f"{len(credentials)} new password(s) ({kind}) written to {CREDENTIALS_FILE} (mode 600, git-ignored). Hand them over securely, then delete the file.")


if __name__ == "__main__":
    main()
