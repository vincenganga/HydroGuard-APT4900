"""EvaluationHandler (FR-06, FR-07): DynamoDB stream record -> threshold check
-> alert service -> alert record. Coordinates only; logic lives in the shared
components. Stream delivery is at-least-once, hence the existing-alert check."""
import os
import time

from common.logging_util import log, log_error
from common.reading import Reading, ReadingError
from common.threshold_evaluator import ThresholdEvaluator


class ThresholdNotConfigured(RuntimeError):
    """No threshold row for the location: raise so the stream mapping retries."""


class EvaluationHandler:
    def __init__(self, repo, alert_service, evaluator=ThresholdEvaluator):
        self._repo, self._service, self._evaluator = repo, alert_service, evaluator

    def handle(self, event: dict, deadline=None) -> dict:
        outcomes = []
        for record in event.get("Records", []):
            outcomes.append(self._handle_record(record, deadline))
        return {"outcomes": outcomes}

    def _handle_record(self, record: dict, deadline) -> str:
        if record.get("eventName") != "INSERT":  # the mapping filters too
            log("record_skipped", reason="not_insert")
            return "skipped"
        try:
            reading = Reading.from_stream_image(record.get("dynamodb", {}).get("NewImage") or {})
        except ReadingError as exc:
            log_error("stream_record_rejected", reason=exc.reason)
            return "rejected"

        threshold = self._repo.get_threshold(reading.location_id)
        if threshold is None:
            raise ThresholdNotConfigured(reading.location_id)

        if not self._evaluator.is_breach(reading.level_m, threshold):
            log("no_breach", reading_timestamp=reading.timestamp, level_m=str(reading.level_m),
                threshold_m=str(threshold))
            return "no_breach"

        written_at = record["dynamodb"]["NewImage"].get("written_at", {}).get("S")
        alert = self._service.dispatch(reading, threshold, written_at=written_at, deadline=deadline)
        if alert is None:
            return "duplicate"
        if not self._repo.put_alert(alert):
            log("alert_record_exists", reading_timestamp=reading.timestamp)
            return "duplicate"
        log("alert_recorded", reading_timestamp=reading.timestamp, accepted=alert.accepted_count,
            attempted=alert.attempted_count)
        return "alerted"


_handler = None


def _build() -> EvaluationHandler:
    import boto3
    from botocore.config import Config

    from common.alert_service import AlertService
    from common.notification import EmailChannel
    from common.repository import Repository

    # max_attempts=1: retries are done by EmailChannel, within the time budget.
    ses = boto3.client("ses", config=Config(retries={"max_attempts": 1, "mode": "standard"},
                                           connect_timeout=3, read_timeout=5))
    repo = Repository()
    channels = {"email": EmailChannel(ses, os.environ["SENDER_ADDRESS"])}
    service = AlertService(repo, channels, os.environ.get("LOCATION_NAME", "Monitoring point"),
                           test_mode=os.environ.get("TEST_MODE", "true").lower() == "true")
    return EvaluationHandler(repo, service)


def lambda_handler(event, context):
    global _handler
    if _handler is None:
        _handler = _build()
    # Leave 5 s spare so SES retries can never run the function into its timeout.
    deadline = time.monotonic() + max(context.get_remaining_time_in_millis() / 1000.0 - 5.0, 0.0)
    return _handler.handle(event, deadline)
