"""IngestionHandler (FR-01 to FR-05): get a reading, validate it, store it.

Test injection (FR-03) works ONLY by direct invocation, e.g.
    {"inject": 4.00}   {"inject": null}   {"inject": "abc"}
An EventBridge scheduled event (source == "aws.events") can never inject: an
"inject" key on it is ignored. "No inject key" differs from {"inject": null}.
"""
import os

from common.logging_util import log, log_error, log_warning
from common.reading import Reading, ReadingError
from common.timeutil import floor_to_cycle, parse_iso, to_iso, utcnow
from ingestion.simulation import SimulationComponent


class IngestionHandler:
    def __init__(self, repo, simulation: SimulationComponent, location_id: str, clock=utcnow,
                 schedule_until=None, schedule_until_invalid: bool = False):
        self._repo, self._sim, self._location_id, self._clock = repo, simulation, location_id, clock
        # Hard stop for SCHEDULED runs only (safety net for the R-01 run): at or after this time
        # nothing is stored, even if the rule is still enabled. Direct invocations are unaffected.
        self._until, self._until_invalid = schedule_until, schedule_until_invalid

    def handle(self, event) -> dict:
        event = event if isinstance(event, dict) else {}
        now = self._clock()

        if event.get("source") == "aws.events":  # scheduled run (FR-01)
            if "inject" in event:
                log_warning("inject_ignored_on_scheduled_event")
            try:
                scheduled = parse_iso(event["time"])
            except (KeyError, ValueError, TypeError):
                log_warning("scheduled_time_missing_using_now")
                scheduled = now
            # Snap to the 5-minute boundary: EventBridge fires within the minute,
            # not on the 0th second, and a duplicate run must map to the same key.
            at = floor_to_cycle(scheduled)
            if self._until_invalid:  # fail closed: a garbled stop time must not become "run forever"
                log_error("schedule_until_invalid")
                return {"status": "skipped", "reason": "schedule_until_invalid"}
            if self._until is not None and at >= self._until:
                log("schedule_window_closed", scheduled=to_iso(at), until=to_iso(self._until))
                return {"status": "skipped", "reason": "schedule_window_closed"}
            raw, timestamp = self._sim.generate(at), to_iso(at)
        elif "inject" in event:  # direct test invocation (FR-03)
            raw, timestamp = event["inject"], to_iso(now)
        else:  # direct manual run with no injection
            raw, timestamp = self._sim.generate(now), to_iso(now)

        try:
            reading = Reading.parse(self._location_id, timestamp, raw)
        except ReadingError as exc:  # FR-05 / F-09: log, do not store, do not crash
            log_error("reading_rejected", reason=exc.reason, value_type=type(raw).__name__)
            return {"status": "rejected", "reason": exc.reason}

        written_at = to_iso(self._clock())  # start of the P-01/P-02 latency clock
        if not self._repo.put_reading(reading, written_at):
            log_warning("reading_duplicate_ignored", reading_timestamp=timestamp)
            return {"status": "duplicate", "timestamp": timestamp}
        log("reading_stored", location_id=self._location_id, reading_timestamp=timestamp,
            level_m=str(reading.level_m), written_at=written_at)
        return {"status": "stored", "timestamp": timestamp, "level_m": str(reading.level_m),
                "written_at": written_at}


_handler = None


def _build() -> IngestionHandler:
    from common.repository import Repository

    until_text, until, invalid = os.environ.get("SCHEDULE_UNTIL", "").strip(), None, False
    if until_text and until_text.lower() != "none":  # "" or "none" = no limit
        try:
            until = parse_iso(until_text)
        except ValueError:
            invalid = True
    return IngestionHandler(Repository(), SimulationComponent(os.environ.get("SIM_SEED", "hydroguard")),
                            os.environ["LOCATION_ID"], schedule_until=until, schedule_until_invalid=invalid)


def lambda_handler(event, context):
    global _handler
    if _handler is None:
        _handler = _build()
    return _handler.handle(event)
