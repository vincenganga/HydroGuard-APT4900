import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

import _demo_backend as b

TOKEN = "eyJraWQiOiJ4In0.eyJzdWIiOiJ0ZXN0In0.SIGNATURE-must-never-print"
API = "https://abc123xyz.execute-api.af-south-1.amazonaws.com/v1"
NAMES = {"readings_table": "hydroguard-readings", "location_id": "MP-01", "api_url": API}
NOW = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
ITEMS = [{"location_id": "MP-01", "timestamp": "2026-12-15T08:55:00.000000Z", "level_m": Decimal("4.5"), "written_at": "2026-12-15T08:55:00.100000Z"},
         {"location_id": "MP-01", "timestamp": "2026-12-15T08:50:00.000000Z", "level_m": Decimal("2.5"), "written_at": "2026-12-15T08:50:00.100000Z"}]


class Table:
    def __init__(self, items):
        self.items, self.kw = items, None

    def query(self, **kw):
        self.kw = kw
        return {"Items": self.items[: kw["Limit"]]}


def api_view(items):
    return {"location_id": "MP-01", "window_hours": None,
            "readings": [{"timestamp": i["timestamp"], "level_m": f"{i['level_m']:.2f}", "written_at": i["written_at"]} for i in items]}


class Resp:
    def __init__(self, status, body):
        self.status, self.body = status, body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps(self.body).encode()


def opener(readings_body=None, latest_body=None, status=200, seen=None):
    def open_(request, timeout=0):
        if seen is not None:
            seen.append((request.full_url, request.get_header("Authorization")))
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(b"{}"))
        body = latest_body if request.full_url.endswith("/readings/latest") else readings_body
        return Resp(200, body)
    return open_


LATEST = {"reading": {"timestamp": ITEMS[0]["timestamp"], "level_m": "4.50"}, "status": "breach", "threshold_m": "4.00"}


def go(items=ITEMS, api_items=ITEMS, latest=LATEST, show_url=False, status=200, seen=None, names=NAMES):
    lines = []
    ok = b.run(names, Table(items), {"token": TOKEN, "api_url": API + "/", "saved_at": NOW.isoformat()}, limit=5, show_url=show_url,
               opener=opener(api_view(api_items), latest, status, seen), say=lines.append)
    return ok, "\n".join(lines)


def test_matching_data_passes_and_prints_all_three_parts():
    ok, text = go()
    assert ok and "(a) DynamoDB: table hydroguard-readings" in text and "(b) API Gateway" in text and "(c) Check" in text
    assert text.count("MATCH") >= 3 and "MISMATCH" not in text and "RESULT: PASS" in text
    assert '"level_m": "4.50"' in text and "status: breach" in text


def test_the_token_is_never_printed_but_is_sent_raw_in_the_header():
    seen = []
    ok, text = go(seen=seen)
    assert TOKEN not in text and "SIGNATURE" not in text and "<Cognito ID token, hidden>" in text
    assert seen and all(auth == TOKEN for _, auth in seen)  # raw ID token, no Bearer
    assert [u for u, _ in seen] == [API + "/readings?limit=5", API + "/readings/latest"]


def test_the_api_host_is_masked_unless_asked():
    _, text = go()
    assert "abc123xyz" not in text and "https://<api-id>.execute-api.af-south-1.amazonaws.com/v1/readings?limit=5" in text
    _, text = go(show_url=True)
    assert API + "/readings?limit=5" in text


def test_a_different_level_is_a_mismatch_and_fails():
    other = [dict(ITEMS[0], level_m=Decimal("4.6")), ITEMS[1]]
    ok, text = go(api_items=other)
    assert not ok and "MISMATCH" in text and "RESULT: FAIL" in text


def test_a_missing_row_is_a_mismatch():
    ok, text = go(api_items=ITEMS[:1])
    assert not ok and "MISMATCH" in text


def test_a_wrong_latest_reading_fails():
    ok, _ = go(latest={"reading": {"timestamp": ITEMS[1]["timestamp"], "level_m": "2.50"}, "status": "normal"})
    assert not ok


def test_dynamodb_query_is_newest_first_consistent_and_limited():
    table = Table(ITEMS)
    b.run(NAMES, table, {"token": TOKEN, "api_url": API, "saved_at": NOW.isoformat()}, limit=1,
          opener=opener(api_view(ITEMS[:1]), LATEST), say=lambda *_: None)
    assert table.kw["ScanIndexForward"] is False and table.kw["ConsistentRead"] is True and table.kw["Limit"] == 1


def test_expired_token_gives_a_clear_instruction():
    with pytest.raises(b.BackendError, match="s01_token.sh save"):
        go(status=401)


def test_token_for_another_api_is_refused():
    with pytest.raises(b.BackendError, match="different API"):
        go(names=dict(NAMES, api_url="https://other.execute-api.af-south-1.amazonaws.com/v1"))


def test_load_token_rules(tmp_path):
    path = tmp_path / "t.json"
    with pytest.raises(b.BackendError, match="s01_token.sh save"):
        b.load_token(str(path))
    path.write_text(json.dumps({"token": TOKEN, "api_url": API, "saved_at": (NOW - timedelta(minutes=61)).isoformat()}))
    with pytest.raises(b.BackendError, match="expired"):
        b.load_token(str(path), now=lambda: NOW)
    path.write_text(json.dumps({"token": TOKEN, "api_url": API, "saved_at": (NOW - timedelta(minutes=55)).isoformat()}))
    notes = []
    assert b.load_token(str(path), now=lambda: NOW, say=notes.append)["token"] == TOKEN and "55 minutes" in notes[0]
    assert TOKEN not in notes[0]


def test_contacts_never_reach_the_screen_even_if_the_api_returned_one():
    leaky = api_view(ITEMS)
    leaky["note"] = "contact someone@example.com or +254700000000"
    lines = []
    b.run(NAMES, Table(ITEMS), {"token": TOKEN, "api_url": API, "saved_at": NOW.isoformat()},
          opener=opener(leaky, LATEST), say=lines.append)
    text = "\n".join(lines)
    assert "someone@example.com" not in text and "+254700000000" not in text and "<contact hidden>" in text


def test_empty_table_says_what_to_do():
    ok, text = go(items=[], api_items=[], latest={"reading": None, "status": "no_data"})
    assert "demo_trigger.sh --clear" in text and ok
