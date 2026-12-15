"""S-01 manual check: does API Gateway reject a REAL token once it has expired (after 60 minutes)?

    scripts/s01_token.sh save     sign in a TEST user and keep its ID token (git-ignored file, mode 600)
    scripts/s01_token.sh check    call the API with the saved token and print ONLY the HTTP status
    scripts/s01_token.sh clear    delete the saved token

The password is read with getpass (hidden, like `read -s`): never an argument, never in shell history, never
printed. Sign-in uses the test sign-in flow (enable_test_auth_flow = true) with AWS admin credentials, so use a
dedicated TEST user created with `scripts/create_staff_user.sh --permanent` (viewers is enough).
`check` needs no AWS sign-in (the API URL is stored with the token), so it still works after the 4-hour
AWS session has expired. Expected: 200 within 60 minutes of `save`, 401 after.
"""
import argparse
import getpass
import json
import os
import stat
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

TOKEN_FILE = "s01-token.local.txt"  # git-ignored (*.local.*)
EXPIRES_AFTER_MIN = 60


def write_private(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "w") as handle:
        json.dump(data, handle)
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)  # also fixes a pre-existing file with looser permissions


def sign_in(cognito, pool_id, client_id, username, password):
    try:
        result = cognito.admin_initiate_auth(UserPoolId=pool_id, ClientId=client_id, AuthFlow="ADMIN_USER_PASSWORD_AUTH",
                                             AuthParameters={"USERNAME": username, "PASSWORD": password})
    except Exception as exc:  # never echo the AWS message: it can contain the address
        raise SystemExit(f"Sign-in failed ({type(exc).__name__}). Is enable_test_auth_flow true, and is the password right?")
    if "AuthenticationResult" not in result:
        raise SystemExit("The user must set a permanent password first (create it with --permanent, or sign in once in the browser).")
    return result["AuthenticationResult"]["IdToken"]


def save(cognito, pool_id, client_id, api_url, ask=input, secret=getpass.getpass, path=TOKEN_FILE, now=lambda: datetime.now(timezone.utc), say=print):
    username = ask("Test user email: ").strip()
    password = secret("Password (hidden): ")
    token = sign_in(cognito, pool_id, client_id, username, password)
    saved = now()
    write_private(path, {"token": token, "api_url": api_url.rstrip("/"), "saved_at": saved.isoformat()})
    say(f"Token saved to {path} (mode 600, git-ignored) at {saved.strftime('%H:%M:%S')} UTC.")
    say(f"Run:  scripts/s01_token.sh check   now (expect 200) and again after {EXPIRES_AFTER_MIN} minutes (expect 401).")


def http_status(url, token, opener=urllib.request.urlopen, timeout=20):
    request = urllib.request.Request(url, headers={"Authorization": token})
    try:
        with opener(request, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as err:
        return err.code
    except Exception:
        return 0


def check(path=TOKEN_FILE, opener=urllib.request.urlopen, now=lambda: datetime.now(timezone.utc), out=print, err=lambda m: print(m, file=sys.stderr)):
    if not os.path.exists(path):
        raise SystemExit(f"No saved token ({path}). Run: scripts/s01_token.sh save")
    data = json.load(open(path))
    status = http_status(data["api_url"] + "/threshold", data["token"], opener)
    age = (now() - datetime.fromisoformat(data["saved_at"])).total_seconds() / 60
    if status == 0:
        err("No response from the API (network problem?).")
    elif age < EXPIRES_AFTER_MIN:
        err(f"(token is {age:.0f} minutes old: it should still be accepted until {EXPIRES_AFTER_MIN} minutes; try again later for the 401)")
    out(f"{status:03d}")  # the ONLY thing on stdout
    return status


def clear(path=TOKEN_FILE, say=print):
    if os.path.exists(path):
        os.remove(path)
    say("Saved token deleted.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["save", "check", "clear"])
    args = ap.parse_args(argv)
    if args.command == "check":
        check()
    elif args.command == "clear":
        clear()
    else:
        import boto3
        out = json.loads(subprocess.run(["terraform", "-chdir=infra", "output", "-json"], check=True, capture_output=True, text=True).stdout)
        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "af-south-1"
        save(boto3.client("cognito-idp", region_name=region), out["user_pool_id"]["value"], out["app_client_id"]["value"], out["api_url"]["value"])


if __name__ == "__main__":
    main()
