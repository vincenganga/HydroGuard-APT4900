"""ThresholdEvaluator: the ONE place the breach rule lives (FR-06).

A level AT or ABOVE the threshold is a breach (a false alarm costs less than
a missed warning - Section 3.4)."""
from decimal import Decimal


class ThresholdEvaluator:
    @staticmethod
    def is_breach(level_m: Decimal, threshold_m: Decimal) -> bool:
        for value in (level_m, threshold_m):
            if not isinstance(value, Decimal):
                raise TypeError("levels and thresholds must be Decimal, not float")
        return level_m >= threshold_m
