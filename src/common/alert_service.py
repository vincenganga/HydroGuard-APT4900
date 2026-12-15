"""AlertService: skip a reading that already has an alert, choose eligible
subscribers, build the message, send ONE message per subscriber, return the
AlertRecord (FR-07, FR-08, FR-09, NFR-05, NFR-17)."""
from collections import Counter
from typing import Mapping, Optional

from common.alert_record import AlertRecord
from common.logging_util import log, log_error
from common.notification import AlertMessage, NotificationChannel
from common.timeutil import parse_iso, to_iso, utcnow

# Only email is built. SMS rows are stored but never sent to.
SENDABLE_CHANNELS = ("email",)


class AlertService:
    def __init__(self, repo, channels: Mapping[str, NotificationChannel], location_name: str,
                 test_mode: bool = True, clock=utcnow):
        self._repo, self._channels = repo, channels
        self._location_name, self._test_mode, self._clock = location_name, test_mode, clock

    # -- selection --------------------------------------------------------
    @staticmethod
    def select_recipients(subscribers: list):
        """Return (eligible_rows, skipped_counts). Eligible = status active,
        opted_in_at set, channel email, non-empty contact. Counts only: no
        contact ever reaches a log or the alert record."""
        eligible, skipped = [], Counter()
        for row in subscribers:
            if row.get("status") != "active":
                skipped["status_not_active"] += 1
            elif not (isinstance(row.get("opted_in_at"), str) and row["opted_in_at"].strip()):
                skipped["not_opted_in"] += 1
            elif row.get("channel") not in SENDABLE_CHANNELS:
                skipped["channel_not_supported"] += 1
            elif not (isinstance(row.get("contact"), str) and row["contact"].strip()):
                skipped["invalid_contact"] += 1
            else:
                eligible.append(row)
        return eligible, dict(skipped)

    # -- message ----------------------------------------------------------
    def build_message(self, reading, threshold) -> AlertMessage:
        """Fields draw on CAP (area, event, time) but this is not a CAP feed."""
        tag = "[TEST] " if self._test_mode else ""
        observed = parse_iso(reading.timestamp).strftime("%Y-%m-%d %H:%M:%S UTC")
        lines = []
        if self._test_mode:
            lines += ["TEST MESSAGE - this is not a real flood warning.", ""]
        lines += [
            "FLOOD ALERT - water level at or above the danger threshold",
            "",
            f"Location: {self._location_name}",
            f"Reading: {reading.level_m:.2f} m",
            f"Danger threshold: {threshold:.2f} m",
            f"Observed (UTC): {observed}",
            "",
            "You are receiving this because you opted in to alerts for this monitoring point.",
            "To stop receiving alerts, contact the system administrator.",
            "Prototype system using simulated data.",
        ]
        return AlertMessage(subject=f"{tag}Flood alert: {self._location_name} at {reading.level_m:.2f} m",
                            body="\n".join(lines))

    # -- dispatch ---------------------------------------------------------
    def dispatch(self, reading, threshold, written_at: Optional[str] = None,
                 deadline: Optional[float] = None) -> Optional[AlertRecord]:
        """Returns the record to store, or None if an alert already exists."""
        if self._repo.alert_exists(reading.location_id, reading.timestamp):
            log("alert_already_exists", location_id=reading.location_id, reading_timestamp=reading.timestamp)
            return None

        eligible, skipped = self.select_recipients(self._repo.list_subscribers(reading.location_id))
        log("recipients_selected", eligible=len(eligible), skipped=skipped)
        if not eligible:
            # A breach nobody can be told about is a failure: make it visible.
            # The alert record is still written (attempted=0) so F-06 can see it.
            log_error("no_eligible_subscribers", location_id=reading.location_id,
                      reading_timestamp=reading.timestamp, skipped=skipped)

        message = self.build_message(reading, threshold)
        stats = {name: {"attempted": 0, "accepted": 0} for name in SENDABLE_CHANNELS}
        message_ids, last_accepted = [], None
        failure_codes = Counter()  # error CODE -> how many recipients (never an address)
        for index, row in enumerate(eligible, start=1):
            channel_name = row["channel"]
            channel = self._channels.get(channel_name)
            stats[channel_name]["attempted"] += 1
            if channel is None:  # defensive: channel not wired
                failure_codes["ChannelNotWired"] += 1
                log_error("recipient_rejected", channel=channel_name, recipient_number=index, error_code="ChannelNotWired")
                continue
            result = channel.send(row["contact"], message, deadline)
            if result.accepted:
                stats[channel_name]["accepted"] += 1
                message_ids.append(result.message_id)
                last_accepted = result.accepted_at
                log("recipient_accepted", channel=channel_name, recipient_number=index,
                    ses_accepted_at=to_iso(result.accepted_at))
            else:
                # NFR-05: log the failure (code only), carry on with the rest.
                failure_codes[result.error_code or "Unknown"] += 1
                log_error("recipient_rejected", channel=channel_name, recipient_number=index,
                          error_code=result.error_code)

        attempted = sum(s["attempted"] for s in stats.values())
        accepted = sum(s["accepted"] for s in stats.values())
        sent_at = last_accepted or self._clock()
        if last_accepted is not None and written_at:
            latency = (last_accepted - parse_iso(written_at)).total_seconds()
            # P-01 / P-02: reading write time -> SES accepting the LAST email.
            log("alert_latency", written_at=written_at, last_ses_accepted_at=to_iso(last_accepted),
                latency_s=round(latency, 3))
        if attempted and not accepted:
            log_error("no_recipient_accepted", attempted=attempted, reading_timestamp=reading.timestamp)
        log("alert_dispatched", attempted=attempted, accepted=accepted, by_channel=stats)
        return AlertRecord(
            location_id=reading.location_id, reading_timestamp=reading.timestamp,
            level_m=reading.level_m, threshold_m=threshold, sent_at=to_iso(sent_at),
            message_ids=tuple(message_ids), attempted_count=attempted, accepted_count=accepted,
            by_channel=stats, skipped=skipped, failure_codes=dict(failure_codes), test_mode=self._test_mode,
        )
