"""Repository: the ONLY code that calls DynamoDB (Table 4.7). Unit tests of
the handlers and AlertService replace it with a stand-in."""
import os

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from common.alert_record import AlertRecord
from common.reading import Reading


def _conditional_failed(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


# Each Lambda is given (and allowed to use) only the tables it needs, so a table
# name is looked up the first time that table is used, never at start-up.
_TABLE_ENV = {
    "readings": "READINGS_TABLE",
    "thresholds": "THRESHOLDS_TABLE",
    "alerts": "ALERTS_TABLE",
    "subscribers": "SUBSCRIBERS_TABLE",
}


class Repository:
    def __init__(self, dynamodb=None, readings=None, thresholds=None, alerts=None, subscribers=None):
        self._db = dynamodb or boto3.resource("dynamodb")
        self._names = {"readings": readings, "thresholds": thresholds, "alerts": alerts, "subscribers": subscribers}
        self._tables = {}

    def _table(self, key: str):
        if key not in self._tables:
            name = self._names[key] or os.environ.get(_TABLE_ENV[key])
            if not name:
                raise RuntimeError(f"{_TABLE_ENV[key]} is not set: this function was not given the {key} table")
            self._tables[key] = self._db.Table(name)
        return self._tables[key]

    # --- readings -------------------------------------------------------
    def put_reading(self, reading: Reading, written_at: str) -> bool:
        """Store a reading. False if that (location, timestamp) already exists
        (a duplicate scheduled invocation), so it is never stored twice."""
        try:
            self._table("readings").put_item(
                Item={
                    "location_id": reading.location_id,
                    "timestamp": reading.timestamp,
                    "level_m": reading.level_m,
                    "written_at": written_at,
                },
                ConditionExpression="attribute_not_exists(#ts)",
                ExpressionAttributeNames={"#ts": "timestamp"},
            )
            return True
        except ClientError as exc:
            if _conditional_failed(exc):
                return False
            raise

    def list_readings(self, location_id: str, limit: int, since: str = None) -> list:
        """Newest first, optionally only readings at or after `since` (ISO UTC text).
        Eventually consistent (half the read cost)."""
        condition = Key("location_id").eq(location_id)
        if since:
            condition = condition & Key("timestamp").gte(since)
        response = self._table("readings").query(KeyConditionExpression=condition, ScanIndexForward=False, Limit=limit)
        return response.get("Items", [])

    def latest_reading(self, location_id: str):
        """The newest reading (consistent read), or None."""
        response = self._table("readings").query(
            KeyConditionExpression=Key("location_id").eq(location_id), ScanIndexForward=False, Limit=1,
            ConsistentRead=True)
        items = response.get("Items", [])
        return items[0] if items else None

    # --- thresholds -----------------------------------------------------
    def get_threshold_item(self, location_id: str):
        """The whole threshold row (limit_m, last_changed, ...), or None."""
        return self._table("thresholds").get_item(Key={"location_id": location_id}, ConsistentRead=True).get("Item")

    def update_threshold(self, location_id: str, limit_m, changed_by: str, changed_at: str):
        """Set the limit. Returns the previous limit (Decimal) or None."""
        response = self._table("thresholds").update_item(
            Key={"location_id": location_id},
            UpdateExpression="SET limit_m = :l, last_changed = :t, changed_by = :c",
            ExpressionAttributeValues={":l": limit_m, ":t": changed_at, ":c": changed_by},
            ReturnValues="ALL_OLD",
        )
        return response.get("Attributes", {}).get("limit_m")

    def get_threshold(self, location_id: str):
        """Current limit in metres as Decimal, or None if not seeded."""
        response = self._table("thresholds").get_item(Key={"location_id": location_id}, ConsistentRead=True)
        item = response.get("Item")
        return item["limit_m"] if item else None

    # --- alerts ---------------------------------------------------------
    def alert_exists(self, location_id: str, reading_timestamp: str) -> bool:
        response = self._table("alerts").get_item(
            Key={"location_id": location_id, "reading_timestamp": reading_timestamp},
            ConsistentRead=True,
            ProjectionExpression="location_id",
        )
        return "Item" in response

    def list_alerts(self, location_id: str, limit: int) -> list:
        """Alert history, newest first."""
        response = self._table("alerts").query(
            KeyConditionExpression=Key("location_id").eq(location_id), ScanIndexForward=False, Limit=limit)
        return response.get("Items", [])

    def put_alert(self, record: AlertRecord) -> bool:
        """Write the alert record. False if one already exists."""
        try:
            self._table("alerts").put_item(
                Item=record.to_item(),
                ConditionExpression="attribute_not_exists(location_id)",
            )
            return True
        except ClientError as exc:
            if _conditional_failed(exc):
                return False
            raise

    # --- subscribers ----------------------------------------------------
    def list_subscribers(self, location_id: str) -> list:
        """All subscriber rows for a point (any channel/status). Callers must
        not log the rows: they hold contacts."""
        items, kwargs = [], {"KeyConditionExpression": Key("location_id").eq(location_id)}
        while True:
            page = self._table("subscribers").query(**kwargs)
            items.extend(page.get("Items", []))
            if "LastEvaluatedKey" not in page:
                return items
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
