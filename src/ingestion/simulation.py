"""SimulationComponent (FR-02, FR-03): seeded baseline + small random variation
+ scripted rises that cross the threshold.

Deterministic: the level depends only on (seed, 5-minute cycle index), so any
scenario repeats exactly and no state is kept between invocations. Cycle index
= whole 5-minute periods since the epoch. In every 12th cycle (index % 12 == 11)
there is exactly one scripted breach: 864 cycles -> 72 breaches (R-01). The two
cycles before it ramp up but stay below 4.00 m, so there is no false alert.

The scripted breach levels assume the default 4.00 m threshold."""
import random
from datetime import datetime
from decimal import Decimal

from common.timeutil import cycle_index

BASELINE_M = 2.50
NOISE_M = 0.30
RAMP_M = {9: 3.20, 10: 3.60}  # cycle position -> level (plus +/-0.05 noise), always < 4.00
BREACH_POSITION = 11  # of every 12 cycles
BREACH_MIN_M = 4.20
BREACH_SPREAD_M = 0.30


class SimulationComponent:
    def __init__(self, seed: str = "hydroguard"):
        self._seed = seed

    @staticmethod
    def is_scripted_breach(index: int) -> bool:
        return index % 12 == BREACH_POSITION

    def generate(self, at: datetime) -> Decimal:
        index = cycle_index(at)
        rng = random.Random(f"{self._seed}:{index}")  # str seeds hash deterministically
        position = index % 12
        if position == BREACH_POSITION:
            level = BREACH_MIN_M + rng.uniform(0, BREACH_SPREAD_M)
        elif position in RAMP_M:
            level = RAMP_M[position] + rng.uniform(-0.05, 0.05)
        else:
            level = BASELINE_M + rng.uniform(-NOISE_M, NOISE_M)
        return Decimal(str(round(level, 2))).quantize(Decimal("0.01"))
