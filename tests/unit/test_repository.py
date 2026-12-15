"""Repository against moto's in-memory DynamoDB: keys, conditional writes, Decimal."""
from decimal import Decimal

import boto3
import pytest
from moto import mock_aws

from common.alert_record import AlertRecord
from common.reading import Reading
from common.repository import Repository


@pytest.fixture
def repo():
    with mock_aws():
        db = boto3.resource("dynamodb", region_name="af-south-1")
        for name, keys in {"r": ("location_id", "timestamp"), "t": ("location_id", None),
                           "a": ("location_id", "reading_timestamp"), "s": ("location_id", "contact")}.items():
            schema = [{"AttributeName": keys[0], "KeyType": "HASH"}]
            attrs = [{"AttributeName": keys[0], "AttributeType": "S"}]
            if keys[1]:
                schema.append({"AttributeName": keys[1], "KeyType": "RANGE"})
                attrs.append({"AttributeName": keys[1], "AttributeType": "S"})
            db.create_table(TableName=name, KeySchema=schema, AttributeDefinitions=attrs, BillingMode="PAY_PER_REQUEST")
        yield Repository(db, "r", "t", "a", "s"), db


def test_put_reading_is_idempotent_and_keeps_exact_decimals(repo):
    repository, db = repo
    reading = Reading("MP-01", "2026-11-29T10:05:00.000000Z", Decimal("3.99"))
    assert repository.put_reading(reading, "w1") is True
    assert repository.put_reading(reading, "w2") is False
    item = db.Table("r").get_item(Key={"location_id": "MP-01", "timestamp": reading.timestamp})["Item"]
    assert item["level_m"] == Decimal("3.99") and item["written_at"] == "w1"


def test_threshold_roundtrip_and_missing(repo):
    repository, db = repo
    assert repository.get_threshold("MP-01") is None
    db.Table("t").put_item(Item={"location_id": "MP-01", "limit_m": Decimal("4.00")})
    assert repository.get_threshold("MP-01") == Decimal("4.00")


def test_alert_exists_and_put_alert_once(repo):
    repository, _ = repo
    record = AlertRecord("MP-01", "ts", Decimal("4.01"), Decimal("4.00"), "sent", ("m1",), 3, 2,
                         {"email": {"attempted": 3, "accepted": 2}}, {"status_not_active": 1}, True)
    assert repository.alert_exists("MP-01", "ts") is False
    assert repository.put_alert(record) is True
    assert repository.alert_exists("MP-01", "ts") is True
    assert repository.put_alert(record) is False


def test_list_subscribers_returns_every_row_for_the_point(repo):
    repository, db = repo
    for contact, channel in (("a@x.test", "email"), ("+254700000000", "sms")):
        db.Table("s").put_item(Item={"location_id": "MP-01", "contact": contact, "channel": channel})
    db.Table("s").put_item(Item={"location_id": "OTHER", "contact": "z@x.test", "channel": "email"})
    assert len(repository.list_subscribers("MP-01")) == 2
