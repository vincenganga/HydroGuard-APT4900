"""Backend demonstration: the same readings, read (a) straight from DynamoDB and (b) through the
Cognito-protected API, then (c) checked against each other.

    scripts/s01_token.sh save          # once, within 60 minutes of recording: signs in a TEST user (password hidden)
    scripts/demo_backend.sh            # (a) DynamoDB  (b) GET /readings + GET /readings/latest  (c) match check
    scripts/demo_backend.sh --limit 10 --show-url

What is never printed: the ID token (only "<Cognito ID token, hidden>"), and any contact address (the
readings table holds none, and the output is scanned before printing). The API host is masked unless
--show-url is given, so the recording does not show the endpoint.
Exit code 0 = every row matches; 1 = a mismatch; 2 = could not run (no token, expired token, ...).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal

sys.path.insert(0, os.path.dirname(__file__))
import _s01_token  # noqa: E402  (reuses its token file and name)

CONTACT = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+|\+[1-9]\d{7,14}\b")
HOST = re.compile(r"https://[a-z0-9]+\.execute-api\.([a-z0-9-]+)\.amazonaws\.com")


class BackendError(SystemExit):
    pass


def m(value):
    return f"{Decimal(str(value)):.2f}"


def mask_url(url, show=False):
    return url if show else HOST.sub(r"https://<api-id>.execute-api.\1.amazonaws.com", url)


def safe(text, token):
    """Last line of defence before anything reaches the screen."""
    if token and token in text:
        text = text.replace(token, "<Cognito ID token, hidden>")
    return CONTACT.sub("<contact hidden>", text)


def load_token(path=_s01_token.TOKEN_FILE, now=lambda: datetime.now(timezone.utc), say=print):
    if not os.path.exists(path):
        raise BackendError(f"No saved token. Run first:  scripts/s01_token.sh save   (it signs in a test user; the password is hidden)")
    data = json.load(open(path))
    age_min = (now() - datetime.fromisoformat(data["saved_at"])).total_seconds() / 60
    if age_min >= 60:
        raise BackendError(f"The saved token is {age_min:.0f} minutes old and has expired (60 minutes). Run:  scripts/s01_token.sh save")
    if age_min >= 50:
        say(f"Note: the saved token is {age_min:.0f} minutes old; it expires at 60. Re-run scripts/s01_token.sh save if this fails.")
    return data


def dynamodb_rows(table, location_id, limit):
    from boto3.dynamodb.conditions import Key
    items = table.query(KeyConditionExpression=Key("location_id").eq(location_id), ScanIndexForward=False,
                        Limit=limit, ConsistentRead=True)["Items"]
    return [{"timestamp": i["timestamp"], "level_m": m(i["level_m"]), "written_at": i.get("written_at")} for i in items]


def api_get(url, token, opener=urllib.request.urlopen):
    request = urllib.request.Request(url, headers={"Authorization": token})
    try:
        with opener(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as err:
        return err.code, None
    except Exception as exc:
        raise BackendError(f"Could not reach the API ({type(exc).__name__}).")


def compare(db_rows, api_rows):
    """Row-by-row (timestamp, level) comparison in the same newest-first order."""
    lines, ok = [], len(db_rows) == len(api_rows)
    for i in range(max(len(db_rows), len(api_rows))):
        a = db_rows[i] if i < len(db_rows) else None
        b = api_rows[i] if i < len(api_rows) else None
        same = a is not None and b is not None and (a["timestamp"], a["level_m"]) == (b["timestamp"], b["level_m"])
        ok = ok and same
        lines.append(f"  {(a or b)['timestamp']:<29} {(a or {}).get('level_m', '-'):>8} {(b or {}).get('level_m', '-'):>8}   {'MATCH' if same else 'MISMATCH'}")
    return ok, lines


def run(names, table, token_data, limit=5, show_url=False, opener=urllib.request.urlopen, say=print):
    token, api = token_data["token"], token_data["api_url"].rstrip("/")
    if names.get("api_url") and names["api_url"].rstrip("/") != api:
        raise BackendError("The saved token belongs to a different API than the deployed one. Run:  scripts/s01_token.sh save")
    out = lambda text="": say(safe(text, token))

    out("=" * 78)
    out(f"(a) DynamoDB: table {names['readings_table']}, newest {limit} items")
    out(f"    Query  KeyConditionExpression: location_id = {names['location_id']}  ScanIndexForward=False  Limit={limit}")
    db_rows = dynamodb_rows(table, names["location_id"], limit)
    out(f"  {'timestamp (UTC)':<29} {'level_m':>8}   written_at")
    for r in db_rows:
        out(f"  {r['timestamp']:<29} {r['level_m']:>8}   {r['written_at']}")
    if not db_rows:
        out("  (no readings yet: run scripts/demo_trigger.sh --clear first)")

    out("=" * 78)
    url = f"{api}/readings?limit={limit}"
    out("(b) API Gateway (Cognito authoriser) -> API Lambda -> DynamoDB Query")
    out(f"    GET {mask_url(url, show_url)}")
    out("    Authorization: <Cognito ID token, hidden>")
    status, body = api_get(url, token, opener)
    out(f"    HTTP {status}")
    if status == 401:
        raise BackendError("API Gateway rejected the token (401): it has probably expired. Run:  scripts/s01_token.sh save")
    if status != 200 or body is None:
        raise BackendError(f"The API answered HTTP {status}.")
    out(json.dumps(body, indent=2))
    latest_url = f"{api}/readings/latest"
    l_status, latest = api_get(latest_url, token, opener)
    out(f"\n    GET {mask_url(latest_url, show_url)}   -> HTTP {l_status}")
    if l_status == 200 and latest is not None:
        out(json.dumps(latest, indent=2))

    out("=" * 78)
    out("(c) Check: DynamoDB vs API, newest first")
    out(f"  {'timestamp (UTC)':<29} {'DynamoDB':>8} {'API':>8}")
    ok, lines = compare(db_rows, [{"timestamp": r["timestamp"], "level_m": r["level_m"]} for r in body.get("readings", [])])
    for line in lines:
        out(line)
    if latest and latest.get("reading") and db_rows:
        same = (latest["reading"]["timestamp"], latest["reading"]["level_m"]) == (db_rows[0]["timestamp"], db_rows[0]["level_m"])
        ok = ok and same
        out(f"  latest reading via /readings/latest: {'MATCH' if same else 'MISMATCH'} (status: {latest.get('status')})")
    out(f"RESULT: {'PASS: the API returns exactly what is stored in DynamoDB' if ok else 'FAIL: see the MISMATCH rows'}")
    return ok


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=5, choices=range(1, 21), metavar="1-20")
    ap.add_argument("--show-url", action="store_true", help="print the full API URL instead of masking the host")
    args = ap.parse_args(argv)
    try:
        token_data = load_token()
        import boto3
        raw = subprocess.run(["terraform", "-chdir=infra", "output", "-json"], check=True, capture_output=True, text=True).stdout
        names = {k: v["value"] for k, v in json.loads(raw).items()}
        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "af-south-1"
        table = boto3.resource("dynamodb", region_name=region).Table(names["readings_table"])
        ok = run(names, table, token_data, args.limit, args.show_url)
    except BackendError as err:
        print(f"Stopped: {err}", file=sys.stderr)
        sys.exit(2)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
