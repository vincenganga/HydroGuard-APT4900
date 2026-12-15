"""ThresholdPolicy: validation for PUT /threshold (FR-14).

A finite number, greater than 0, at most 2 decimals, inside configurable bounds
(MIN_THRESHOLD_M / MAX_THRESHOLD_M). The bounds exist because a typo such as
400 would silently switch alerts off. The body is parsed with Decimal so
4.45 never becomes a binary float."""
import base64
import json
from decimal import Decimal

CENT = Decimal("0.01")


class ThresholdRejected(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _no_constants(name):  # NaN / Infinity / -Infinity are not valid JSON numbers for us
    raise ThresholdRejected("not_finite")


class ThresholdPolicy:
    def __init__(self, minimum: Decimal, maximum: Decimal):
        if not (Decimal(0) < minimum <= maximum):
            raise ValueError("threshold bounds must satisfy 0 < min <= max")
        self.minimum, self.maximum = minimum, maximum

    def parse_body(self, body, is_base64: bool = False) -> Decimal:
        """Return the new limit (Decimal, 2 dp) or raise ThresholdRejected(reason)."""
        if body is None or (isinstance(body, str) and not body.strip()):
            raise ThresholdRejected("missing_body")
        try:
            if is_base64:
                body = base64.b64decode(body).decode("utf-8")
            data = json.loads(body, parse_float=Decimal, parse_int=Decimal, parse_constant=_no_constants)
        except ThresholdRejected:
            raise
        except (ValueError, UnicodeDecodeError):
            raise ThresholdRejected("not_json")
        if not isinstance(data, dict) or set(data) != {"limit_m"}:
            raise ThresholdRejected("expected_only_limit_m")
        return self.check(data["limit_m"])

    def check(self, value) -> Decimal:
        if isinstance(value, bool) or not isinstance(value, Decimal):
            raise ThresholdRejected("not_a_number")
        if not value.is_finite():
            raise ThresholdRejected("not_finite")
        if value <= 0:
            raise ThresholdRejected("not_positive")
        if value < self.minimum:
            raise ThresholdRejected("below_min")
        if value > self.maximum:
            raise ThresholdRejected("above_max")
        if value != value.quantize(CENT):  # safe: value is within the bounds here
            raise ThresholdRejected("too_many_decimals")
        return value.quantize(CENT)
