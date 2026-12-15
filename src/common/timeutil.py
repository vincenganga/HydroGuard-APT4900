"""Time helpers. All timestamps are UTC ISO 8601 text with microseconds and a
trailing Z, so they sort in time order as plain strings (Table 4.9)."""
from datetime import datetime, timezone

CYCLE_SECONDS = 300  # the 5-minute schedule
ISO_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime(ISO_FORMAT)


def parse_iso(text: str) -> datetime:
    """Parse an ISO 8601 UTC timestamp (with or without fraction/Z)."""
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def cycle_index(moment: datetime) -> int:
    """Number of whole 5-minute cycles since the Unix epoch."""
    return int(moment.timestamp()) // CYCLE_SECONDS


def floor_to_cycle(moment: datetime) -> datetime:
    """Round down to the 5-minute boundary (EventBridge may fire a few
    seconds late; the boundary is the 'scheduled' time)."""
    return datetime.fromtimestamp(cycle_index(moment) * CYCLE_SECONDS, tz=timezone.utc)
