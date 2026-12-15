from decimal import Decimal

import pytest

from common.reading import Reading, ReadingError


@pytest.mark.parametrize("raw,expected", [(3.99, "3.99"), (4.0, "4.0"), (4, "4"), (Decimal("4.01"), "4.01")])
def test_valid_numbers_become_exact_decimals(raw, expected):
    assert Reading.parse("MP-01", "t", raw).level_m == Decimal(expected)


@pytest.mark.parametrize("raw,reason", [
    (None, "missing"), ("abc", "non_numeric"), ("4.00", "non_numeric"), (True, "non_numeric"),
    ([], "non_numeric"), (float("nan"), "not_finite"), (float("inf"), "not_finite"),
])
def test_invalid_values_are_rejected(raw, reason):
    with pytest.raises(ReadingError) as err:
        Reading.parse("MP-01", "t", raw)
    assert err.value.reason == reason


def test_from_stream_image_uses_decimal():
    image = {"location_id": {"S": "MP-01"}, "timestamp": {"S": "t"}, "level_m": {"N": "4.01"}}
    assert Reading.from_stream_image(image).level_m == Decimal("4.01")


def test_from_stream_image_missing_level_is_rejected():
    with pytest.raises(ReadingError):
        Reading.from_stream_image({"location_id": {"S": "MP-01"}, "timestamp": {"S": "t"}})
