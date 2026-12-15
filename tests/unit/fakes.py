"""Stand-ins used by the unit tests (the Repository is the only DynamoDB code,
so replacing it is enough)."""
from decimal import Decimal

from botocore.exceptions import ClientError

from common.notification import AlertMessage, NotificationChannel, SendResult
from common.timeutil import utcnow

LOC = "MP-01"
CONTACT_A, CONTACT_B, CONTACT_C = "alice@example.test", "bob@example.test", "carol@example.test"


def sub(contact, channel="email", status="active", opted_in_at="2026-11-29T00:00:00.000000Z", audience="staff"):
    row = {"location_id": LOC, "contact": contact, "channel": channel, "status": status, "audience": audience}
    if opted_in_at is not None:
        row["opted_in_at"] = opted_in_at
    return row


class FakeRepo:
    def __init__(self, threshold="4.00", subscribers=None, existing_alerts=()):
        self.threshold = Decimal(threshold) if threshold is not None else None
        self.subscribers = subscribers if subscribers is not None else []
        self.alerts = {k: None for k in existing_alerts}
        self.readings = {}

    def put_reading(self, reading, written_at):
        key = (reading.location_id, reading.timestamp)
        if key in self.readings:
            return False
        self.readings[key] = (reading, written_at)
        return True

    def get_threshold(self, location_id):
        return self.threshold

    def alert_exists(self, location_id, ts):
        return ts in self.alerts

    def put_alert(self, record):
        if record.reading_timestamp in self.alerts:
            return False
        self.alerts[record.reading_timestamp] = record
        return True

    def list_subscribers(self, location_id):
        return list(self.subscribers)


class FakeChannel(NotificationChannel):
    name = "email"

    def __init__(self, reject=()):
        self.sent, self.reject = [], set(reject)

    def send(self, contact, message, deadline=None):
        if contact in self.reject:
            return SendResult(False, error_code="MessageRejected")
        self.sent.append((contact, message))
        return SendResult(True, message_id=f"id-{len(self.sent)}", accepted_at=utcnow())


def ses_error(code, message="boom containing alice@example.test"):
    return ClientError({"Error": {"Code": code, "Message": message}}, "SendEmail")


def stream_record(level, ts="2026-11-29T10:05:00.000000Z", event="INSERT", written_at="2026-11-29T10:05:00.100000Z"):
    image = {"location_id": {"S": LOC}, "timestamp": {"S": ts}, "written_at": {"S": written_at}}
    if level is not None:
        image["level_m"] = {"N": str(level)}
    return {"eventName": event, "dynamodb": {"NewImage": image}}


class ApiFakeRepo(FakeRepo):
    """FakeRepo plus the read/update methods the API uses."""

    def __init__(self, readings=(), alerts=(), threshold="4.00", **kw):
        super().__init__(threshold=threshold, **kw)
        self.reading_items, self.alert_items = list(readings), list(alerts)
        self.threshold_item = {"limit_m": Decimal(threshold), "last_changed": "2026-12-01T00:00:00.000000Z"} if threshold else None
        self.updates = []

    def latest_reading(self, location_id):
        return self.reading_items[0] if self.reading_items else None

    def list_readings(self, location_id, limit, since=None):
        items = [r for r in self.reading_items if since is None or r["timestamp"] >= since]
        return items[:limit]

    def list_alerts(self, location_id, limit):
        return self.alert_items[:limit]

    def get_threshold_item(self, location_id):
        return self.threshold_item

    def update_threshold(self, location_id, limit_m, changed_by, changed_at):
        old = self.threshold_item["limit_m"] if self.threshold_item else None
        self.threshold_item = {"limit_m": limit_m, "last_changed": changed_at, "changed_by": changed_by}
        self.updates.append((limit_m, changed_by, changed_at))
        return old


def api_event(method, resource, groups="responders", sub="sub-123", body=None, query=None, claims=True, b64=False):
    event = {"httpMethod": method, "resource": resource, "path": resource, "body": body,
             "queryStringParameters": query, "isBase64Encoded": b64, "requestContext": {}}
    if claims:
        event["requestContext"] = {"authorizer": {"claims": {"sub": sub, **({"cognito:groups": groups} if groups is not None else {})}}}
    return event
