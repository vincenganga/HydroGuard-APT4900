"""One JSON object per log line, so CloudWatch Logs queries can measure the
tests (latency, rejected readings, rejected recipients).

RULE: never pass a contact (email/phone) or a raw exception message to these
helpers. SES error messages can contain the address, so callers log error
*codes* only."""
import json
import logging

logger = logging.getLogger("hydroguard")
logger.setLevel(logging.INFO)


def log(event: str, **fields) -> None:
    logger.info(json.dumps({"event": event, **fields}, default=str, sort_keys=True))


def log_warning(event: str, **fields) -> None:
    logger.warning(json.dumps({"event": event, **fields}, default=str, sort_keys=True))


def log_error(event: str, **fields) -> None:
    logger.error(json.dumps({"event": event, **fields}, default=str, sort_keys=True))
