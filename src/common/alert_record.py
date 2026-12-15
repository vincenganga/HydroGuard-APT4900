"""AlertRecord: the alert-history item (FR-09, NFR-17).

Holds counts per channel and message IDs. NEVER any address or phone number."""
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class AlertRecord:
    location_id: str
    reading_timestamp: str
    level_m: Decimal
    threshold_m: Decimal
    sent_at: str  # UTC time SES accepted the last email (or record time if none)
    message_ids: tuple
    attempted_count: int
    accepted_count: int
    by_channel: dict = field(default_factory=dict)  # {"email": {"attempted": n, "accepted": m}}
    skipped: dict = field(default_factory=dict)  # {reason: count}
    failure_codes: dict = field(default_factory=dict)  # {SES error code: count}, never an address
    test_mode: bool = True

    def to_item(self) -> dict:
        return {
            "location_id": self.location_id,
            "reading_timestamp": self.reading_timestamp,
            "level_m": self.level_m,
            "threshold_m": self.threshold_m,
            "sent_at": self.sent_at,
            "message_ids": list(self.message_ids),
            "attempted_count": self.attempted_count,
            "accepted_count": self.accepted_count,
            "by_channel": self.by_channel,
            "skipped": self.skipped,
            "failure_codes": self.failure_codes,
            "test_mode": self.test_mode,
        }
