"""Reading: one water-level observation (location, timestamp, level in metres).

Levels are Decimal everywhere. boto3 rejects float for DynamoDB, and the
boundary tests (3.99 / 4.00 / 4.01) must never be affected by binary rounding.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from boto3.dynamodb.types import TypeDeserializer


class ReadingError(ValueError):
    """The raw value is not a usable reading. `reason` is safe to log."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Reading:
    location_id: str
    timestamp: str  # ISO 8601 UTC text
    level_m: Decimal

    @classmethod
    def parse(cls, location_id: str, timestamp: str, raw) -> "Reading":
        """Validate a raw value. Accepts int, float or Decimal only."""
        if raw is None:
            raise ReadingError("missing")
        if isinstance(raw, bool) or not isinstance(raw, (int, float, Decimal)):
            raise ReadingError("non_numeric")
        try:
            # str() of a float gives its shortest repr (3.99 -> "3.99"),
            # so no binary-float noise reaches DynamoDB.
            level = raw if isinstance(raw, Decimal) else Decimal(str(raw))
        except InvalidOperation:  # pragma: no cover - defensive
            raise ReadingError("non_numeric")
        if not level.is_finite():
            raise ReadingError("not_finite")
        return cls(location_id=location_id, timestamp=timestamp, level_m=level)

    @classmethod
    def from_stream_image(cls, image: dict) -> "Reading":
        """Build a Reading from a DynamoDB Streams NewImage (DynamoDB JSON)."""
        deserializer = TypeDeserializer()
        item = {key: deserializer.deserialize(value) for key, value in image.items()}
        location_id, timestamp = item.get("location_id"), item.get("timestamp")
        if not isinstance(location_id, str) or not isinstance(timestamp, str):
            raise ReadingError("bad_key")
        return cls.parse(location_id, timestamp, item.get("level_m"))
