from decimal import Decimal

import pytest

from common.threshold_evaluator import ThresholdEvaluator

T = Decimal("4.00")


@pytest.mark.parametrize("level,breach", [("3.99", False), ("4.00", True), ("4.01", True), ("4", True), ("0.00", False)])
def test_boundaries_f02_f03_f04(level, breach):
    assert ThresholdEvaluator.is_breach(Decimal(level), T) is breach


def test_new_threshold_is_used_f08():
    assert ThresholdEvaluator.is_breach(Decimal("4.20"), Decimal("4.50")) is False
    assert ThresholdEvaluator.is_breach(Decimal("4.50"), Decimal("4.50")) is True


def test_float_is_refused():
    with pytest.raises(TypeError):
        ThresholdEvaluator.is_breach(4.0, T)
