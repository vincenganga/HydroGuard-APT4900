import boto3
import pytest
from moto import mock_aws

import _subscribers as tool


def test_parse_rows_validates_without_echoing_values():
    rows, invalid = tool.parse_rows([
        "# comment", "contact,channel,audience", "a@example.test,email,staff", "+254700000000,sms,resident",
        "not-an-email,email,staff", "a@example.test,email,boss", "a@example.test,fax,staff", "only,two",
    ])
    assert [r["channel"] for r in rows] == ["email", "sms"] and invalid == 4


@pytest.fixture
def aws():
    with mock_aws():
        db = boto3.resource("dynamodb", region_name="af-south-1")
        table = db.create_table(
            TableName="s", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "location_id", "KeyType": "HASH"}, {"AttributeName": "contact", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "location_id", "AttributeType": "S"}, {"AttributeName": "contact", "AttributeType": "S"}])
        yield table, boto3.client("ses", region_name="af-south-1")


def test_add_creates_active_opted_in_rows_and_keeps_original_consent_time(aws):
    table, ses = aws
    rows = [{"contact": "a@example.test", "channel": "email", "audience": "staff"},
            {"contact": "+254700000000", "channel": "sms", "audience": "resident"}]
    assert tool.add_rows(table, ses, "MP-01", rows, now="T1") == {
        "added": 2, "already_present": 0, "failed": 0, "verification_started": 1}
    again = tool.add_rows(table, ses, "MP-01", rows, now="T2")
    assert again["added"] == 0 and again["already_present"] == 2
    item = table.get_item(Key={"location_id": "MP-01", "contact": "a@example.test"})["Item"]
    assert (item["status"], item["opted_in_at"], item["channel"], item["audience"]) == ("active", "T1", "email", "staff")


def test_remove_deletes_rows_and_ses_identity(aws):
    table, ses = aws
    tool.add_rows(table, ses, "MP-01", [{"contact": "a@example.test", "channel": "email", "audience": "staff"}])
    counts = tool.remove_rows(table, ses, "MP-01", [("a@example.test", "email")])
    assert counts["removed"] == 1 and table.scan()["Count"] == 0
