import base64
from decimal import Decimal

import pytest

from common.threshold_policy import ThresholdPolicy, ThresholdRejected

P = ThresholdPolicy(Decimal("0.50"), Decimal("10.00"))


def reason(body, **kw):
    with pytest.raises(ThresholdRejected) as err:
        P.parse_body(body, **kw)
    return err.value.reason


@pytest.mark.parametrize("body,expected", [
    ('{"limit_m": 4.5}', "4.50"), ('{"limit_m": 4.50}', "4.50"), ('{"limit_m": 4}', "4.00"),
    ('{"limit_m": 0.5}', "0.50"), ('{"limit_m": 10}', "10.00"), ('{"limit_m": 10.00}', "10.00"),
    ('{"limit_m": 3.99}', "3.99"), ('{"limit_m": 4.01}', "4.01"),
])
def test_valid_values_are_exact_decimals(body, expected):
    assert P.parse_body(body) == Decimal(expected) and str(P.parse_body(body)) == expected


@pytest.mark.parametrize("body,why", [
    ('{"limit_m": 400}', "above_max"), ('{"limit_m": 10.01}', "above_max"), ('{"limit_m": 0.49}', "below_min"),
    ('{"limit_m": 0}', "not_positive"), ('{"limit_m": -1}', "not_positive"), ('{"limit_m": 4.505}', "too_many_decimals"),
    ('{"limit_m": 4.123}', "too_many_decimals"), ('{"limit_m": "4.5"}', "not_a_number"), ('{"limit_m": true}', "not_a_number"),
    ('{"limit_m": null}', "not_a_number"), ('{"limit_m": [4]}', "not_a_number"), ('{"limit_m": NaN}', "not_finite"),
    ('{"limit_m": Infinity}', "not_finite"), ('{"limit_m": -Infinity}', "not_finite"), ('{"limit_m": 1e400}', "above_max"),
    ('{"limit_m": 1e-400}', "below_min"), ('{}', "expected_only_limit_m"), ('{"limit": 4}', "expected_only_limit_m"),
    ('{"limit_m": 4, "extra": 1}', "expected_only_limit_m"), ('[4]', "expected_only_limit_m"), ('4', "expected_only_limit_m"),
    ('not json', "not_json"), ('{"limit_m": ', "not_json"), ('', "missing_body"), ('   ', "missing_body"),
])
def test_invalid_values_are_rejected_with_a_reason(body, why):
    assert reason(body) == why


def test_missing_body_and_base64_bodies():
    assert reason(None) == "missing_body"
    assert P.parse_body(base64.b64encode(b'{"limit_m": 5.25}').decode(), is_base64=True) == Decimal("5.25")
    assert reason("!!!not-base64!!!", is_base64=True) == "not_json"


def test_bounds_are_configurable_and_validated():
    wide = ThresholdPolicy(Decimal("1"), Decimal("20"))
    assert wide.parse_body('{"limit_m": 15}') == Decimal("15.00")
    for lo, hi in ((Decimal("0"), Decimal("5")), (Decimal("-1"), Decimal("5")), (Decimal("6"), Decimal("5"))):
        with pytest.raises(ValueError):
            ThresholdPolicy(lo, hi)
