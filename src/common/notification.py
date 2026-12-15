"""Notification channels. Only EmailChannel (SES) is built; SmsChannel is an
unwired design-only stub (no SMS/SNS/End User Messaging resources exist)."""
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from botocore.exceptions import BotoCoreError, ClientError

from common.timeutil import utcnow

# SES sandbox: 1 email/second (docs: Service quotas in Amazon SES).
MIN_SEND_INTERVAL_S = 1.1
MAX_SEND_ATTEMPTS = 4
THROTTLE_CODES = {"Throttling", "ThrottlingException", "TooManyRequestsException", "RequestLimitExceeded"}


@dataclass(frozen=True)
class AlertMessage:
    subject: str
    body: str


@dataclass(frozen=True)
class SendResult:
    accepted: bool
    message_id: Optional[str] = None
    error_code: Optional[str] = None  # a code only: SES messages can contain the address
    accepted_at: Optional[datetime] = None


class NotificationChannel(ABC):
    """One way of delivering an alert to one contact."""

    name: str

    @abstractmethod
    def send(self, contact: str, message: AlertMessage, deadline: Optional[float] = None) -> SendResult:
        """Send to ONE contact. Must not raise for a delivery failure; return
        SendResult(accepted=False). `deadline` is a time.monotonic() value."""


class EmailChannel(NotificationChannel):
    """SES v1 SendEmail through the API (SMTP is not available in af-south-1).

    Bounded in-function retries for SES throttling, plus pacing to stay under
    the sandbox's 1 email/second, so throttling never becomes a stream retry."""

    name = "email"

    def __init__(self, ses_client, sender: str, sleep=time.sleep, monotonic=time.monotonic):
        self._ses, self._sender = ses_client, sender
        self._sleep, self._monotonic = sleep, monotonic
        self._last_attempt: Optional[float] = None  # persists across warm invocations

    def _wait(self, seconds: float, deadline: Optional[float]) -> bool:
        """Sleep if it fits inside the time budget; False if it does not."""
        if seconds <= 0:
            return True
        if deadline is not None and self._monotonic() + seconds > deadline:
            return False
        self._sleep(seconds)
        return True

    def _pace(self, deadline: Optional[float]) -> bool:
        if self._last_attempt is None:
            return True
        return self._wait(MIN_SEND_INTERVAL_S - (self._monotonic() - self._last_attempt), deadline)

    def send(self, contact: str, message: AlertMessage, deadline: Optional[float] = None) -> SendResult:
        attempt = 0
        while True:
            if not self._pace(deadline):
                return SendResult(False, error_code="TimeBudgetExceeded")
            attempt += 1
            self._last_attempt = self._monotonic()
            try:
                response = self._ses.send_email(
                    Source=self._sender,
                    Destination={"ToAddresses": [contact]},
                    Message={
                        "Subject": {"Data": message.subject, "Charset": "UTF-8"},
                        "Body": {"Text": {"Data": message.body, "Charset": "UTF-8"}},
                    },
                )
                return SendResult(True, message_id=response["MessageId"], accepted_at=utcnow())
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "ClientError")
                retryable = code in THROTTLE_CODES
            except BotoCoreError as exc:  # connection problems etc.
                code, retryable = type(exc).__name__, True
            except Exception as exc:  # never let one recipient stop the loop
                return SendResult(False, error_code=type(exc).__name__)
            if not retryable or attempt >= MAX_SEND_ATTEMPTS:
                return SendResult(False, error_code=code)
            if not self._wait(MIN_SEND_INTERVAL_S * 2 ** (attempt - 1), deadline):
                return SendResult(False, error_code=code)


class SmsChannel(NotificationChannel):
    """DESIGN ONLY - not wired, not built, no AWS resources or permissions.

    Planned: SMS to opted-in subscribers whose channel is "sms" and whose
    contact is an E.164 number. Blocked by cost (SMS has no free tier) and by
    Kenya's sender-ID registration rules. Listed in IMPLEMENTED_VS_PLANNED.md.
    """

    name = "sms"

    def send(self, contact: str, message: AlertMessage, deadline: Optional[float] = None) -> SendResult:
        raise NotImplementedError("SmsChannel is a design-only stub")
