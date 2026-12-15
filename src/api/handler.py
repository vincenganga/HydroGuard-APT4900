"""ApiHandler (FR-10 to FR-14, NFR-17): Lambda proxy behind API Gateway.

GET /readings/latest   GET /readings   GET /alerts   GET /threshold   PUT /threshold

* API Gateway's Cognito authoriser (ID token, no scopes) rejects missing,
  malformed and expired tokens BEFORE this function runs.
* AccessGuard then checks the `cognito:groups` claim: responders read + change
  the threshold, viewers read only.
* NFR-17: responses are built from explicit allow-lists, and a final scan
  refuses to send anything that looks like an email address or phone number.
  This function has no access to the subscribers table or SES at all.
"""
import json
import os
import re
from decimal import Decimal

from botocore.exceptions import ClientError

from common.access_guard import AccessGuard, Forbidden, Unauthenticated
from common.logging_util import log, log_error
from common.threshold_evaluator import ThresholdEvaluator
from common.threshold_policy import ThresholdPolicy, ThresholdRejected
from datetime import timedelta

from common.timeutil import parse_iso, to_iso, utcnow

DEFAULT_READINGS, DEFAULT_ALERTS, MAX_LIMIT = 48, 20, 288  # 288 = 24 h of 5-minute readings
MAX_HOURS = 24
DEFAULT_STALE_S = 15 * 60
CONTACT_PATTERN = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+|\+[1-9]\d{7,14}\b")


def _m(value) -> str:
    """Metres as text with two decimals, exactly as in the alert emails."""
    return f"{Decimal(value):.2f}"


def _count(value) -> int:
    return int(value) if value is not None else 0


def reading_view(item) -> dict:
    return {"timestamp": item["timestamp"], "level_m": _m(item["level_m"]), "written_at": item.get("written_at")}


def alert_view(item) -> dict:
    by_channel = {str(ch): {"attempted": _count(v.get("attempted")), "accepted": _count(v.get("accepted"))}
                  for ch, v in (item.get("by_channel") or {}).items()}
    return {
        "reading_timestamp": item["reading_timestamp"], "level_m": _m(item["level_m"]),
        "threshold_m": _m(item["threshold_m"]), "sent_at": item.get("sent_at"),
        "attempted_count": _count(item.get("attempted_count")), "accepted_count": _count(item.get("accepted_count")),
        "by_channel": by_channel,
        "skipped": {str(k): _count(v) for k, v in (item.get("skipped") or {}).items()},
        "failure_codes": {str(k): _count(v) for k, v in (item.get("failure_codes") or {}).items()},
        "test_mode": bool(item.get("test_mode", False)),
    }


class ApiHandler:
    def __init__(self, repo, guard: AccessGuard, policy: ThresholdPolicy, location_id: str, cors_origin: str,
                 clock=utcnow, stale_after_s: int = DEFAULT_STALE_S):
        self._repo, self._guard, self._policy = repo, guard, policy
        self._location_id, self._origin, self._clock = location_id, cors_origin, clock
        self._stale_after_s = stale_after_s

    # -- plumbing ----------------------------------------------------------
    def _respond(self, status: int, body: dict) -> dict:
        text = json.dumps(body, sort_keys=True)
        if CONTACT_PATTERN.search(text):  # NFR-17 safety net: never send a contact
            log_error("response_blocked_contact_pattern", status=status)
            status, text = 500, json.dumps({"error": "internal"})
        return {"statusCode": status, "body": text, "headers": {
            "Content-Type": "application/json", "Access-Control-Allow-Origin": self._origin,
            "Vary": "Origin", "Cache-Control": "no-store"}}

    @staticmethod
    def _limit(event, default):
        raw = (event.get("queryStringParameters") or {}).get("limit")
        if raw is None:
            return default
        if not re.fullmatch(r"\d{1,4}", raw) or not 1 <= int(raw) <= MAX_LIMIT:
            raise ValueError("invalid_limit")
        return int(raw)

    def handle(self, event) -> dict:
        event = event if isinstance(event, dict) else {}
        method, route = event.get("httpMethod"), event.get("resource") or event.get("path")
        try:
            handler, action = {
                ("GET", "/readings/latest"): (self._latest, "read"), ("GET", "/readings"): (self._readings, "read"),
                ("GET", "/alerts"): (self._alerts, "read"), ("GET", "/threshold"): (self._threshold, "read"),
                ("PUT", "/threshold"): (self._set_threshold, "write"),
            }.get((method, route), (None, None))
            if handler is None:
                return self._respond(404, {"error": "not_found"})
            identity = self._guard.require(event, action)
            status, body = handler(event, identity)
            log("api_request", method=method, route=route, status=status, caller=identity.sub)
            return self._respond(status, body)
        except Unauthenticated:
            return self._respond(401, {"error": "unauthenticated"})
        except Forbidden:
            log("api_forbidden", method=method, route=route)
            return self._respond(403, {"error": "forbidden"})
        except ThresholdRejected as exc:
            return self._respond(400, {"error": "invalid_threshold", "reason": exc.reason,
                                       "min_m": _m(self._policy.minimum), "max_m": _m(self._policy.maximum)})
        except ValueError as exc:
            return self._respond(400, {"error": str(exc)})
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "ClientError")
            log_error("api_dynamodb_error", error_code=code)
            busy = code in ("ProvisionedThroughputExceededException", "ThrottlingException", "RequestLimitExceeded")
            return self._respond(503 if busy else 500, {"error": "busy" if busy else "internal"})
        except Exception as exc:  # never leak details; the type name is enough to debug
            log_error("api_unexpected_error", error_type=type(exc).__name__)
            return self._respond(500, {"error": "internal"})

    # -- endpoints ---------------------------------------------------------
    def _latest(self, event, identity):
        """status: breach | normal | stale | no_data. A reading older than the stale limit is NEVER
        reported as normal (passive health indicator; an alarm for a missing reading is design-only)."""
        reading = self._repo.latest_reading(self._location_id)
        item = self._repo.get_threshold_item(self._location_id)
        threshold = item["limit_m"] if item else None
        base = {"stale_after_minutes": self._stale_after_s // 60,
                "threshold_m": _m(threshold) if threshold is not None else None}
        if reading is None or threshold is None:
            return 200, {**base, "reading": None, "status": "no_data", "last_status": None, "age_seconds": None}
        last = "breach" if ThresholdEvaluator.is_breach(reading["level_m"], threshold) else "normal"
        try:
            age = max(0, int((self._clock() - parse_iso(reading["timestamp"])).total_seconds()))
        except (ValueError, TypeError):
            age = None  # freshness cannot be shown, so it must not be called normal
        status = "stale" if age is None or age > self._stale_after_s else last  # exactly at the limit is still fresh
        return 200, {**base, "reading": reading_view(reading), "status": status, "last_status": last, "age_seconds": age}

    @staticmethod
    def _hours(event):
        raw = (event.get("queryStringParameters") or {}).get("hours")
        if raw is None:
            return None
        if not re.fullmatch(r"\d{1,2}", raw) or not 1 <= int(raw) <= MAX_HOURS:
            raise ValueError("invalid_hours")
        return int(raw)

    def _readings(self, event, identity):
        """With ?hours=N only readings from the last N hours (a real time window, by the server's clock)."""
        hours = self._hours(event)
        limit = self._limit(event, MAX_LIMIT if hours else DEFAULT_READINGS)
        since = to_iso(self._clock() - timedelta(hours=hours)) if hours else None
        items = self._repo.list_readings(self._location_id, limit, since)
        return 200, {"location_id": self._location_id, "window_hours": hours, "readings": [reading_view(i) for i in items]}

    def _alerts(self, event, identity):
        items = self._repo.list_alerts(self._location_id, self._limit(event, DEFAULT_ALERTS))
        return 200, {"location_id": self._location_id, "alerts": [alert_view(i) for i in items]}

    def _threshold_body(self, item) -> dict:
        return {"limit_m": _m(item["limit_m"]) if item else None, "last_changed": (item or {}).get("last_changed"),
                "min_m": _m(self._policy.minimum), "max_m": _m(self._policy.maximum)}

    def _threshold(self, event, identity):
        return 200, self._threshold_body(self._repo.get_threshold_item(self._location_id))

    def _set_threshold(self, event, identity):
        new = self._policy.parse_body(event.get("body"), bool(event.get("isBase64Encoded")))
        changed_at = to_iso(self._clock())
        old = self._repo.update_threshold(self._location_id, new, identity.sub, changed_at)
        # changed_by is the Cognito sub (never an email). Old and new values are logged.
        log("threshold_changed", old_m=None if old is None else _m(old), new_m=_m(new), changed_by=identity.sub)
        return 200, self._threshold_body({"limit_m": new, "last_changed": changed_at})


_handler = None


def _build() -> ApiHandler:
    from common.repository import Repository

    policy = ThresholdPolicy(Decimal(os.environ["MIN_THRESHOLD_M"]), Decimal(os.environ["MAX_THRESHOLD_M"]))
    stale_minutes = int(os.environ["STALE_AFTER_MINUTES"])
    if not 1 <= stale_minutes <= 1440:
        raise ValueError("STALE_AFTER_MINUTES must be between 1 and 1440")
    return ApiHandler(Repository(), AccessGuard(), policy, os.environ["LOCATION_ID"], os.environ["CORS_ORIGIN"],
                      stale_after_s=stale_minutes * 60)


def lambda_handler(event, context):
    global _handler
    if _handler is None:
        _handler = _build()
    return _handler.handle(event)
