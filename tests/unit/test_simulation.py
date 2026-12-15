from datetime import datetime, timedelta, timezone
from decimal import Decimal

from common.timeutil import cycle_index
from ingestion.simulation import SimulationComponent

START = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)  # on a 5-minute boundary


def run(sim, cycles=864):
    return [(cycle_index(START + timedelta(minutes=5 * i)), sim.generate(START + timedelta(minutes=5 * i)))
            for i in range(cycles)]


def test_r01_exactly_72_breaches_in_864_cycles_and_no_false_alerts():
    readings = run(SimulationComponent("seed"))
    breaches = [(i, v) for i, v in readings if v >= Decimal("4.00")]
    assert len(breaches) == 72
    assert all(SimulationComponent.is_scripted_breach(i) for i, _ in breaches)
    assert max(v for i, v in readings if not SimulationComponent.is_scripted_breach(i)) < Decimal("4.00")


def test_one_breach_in_every_12th_cycle():
    readings = run(SimulationComponent("seed"), 12 * 5)
    for block in range(5):
        chunk = readings[block * 12:(block + 1) * 12]
        assert sum(1 for _, v in chunk if v >= Decimal("4.00")) == 1


def test_same_seed_repeats_exactly_and_seeds_differ():
    assert run(SimulationComponent("a"), 50) == run(SimulationComponent("a"), 50)
    assert run(SimulationComponent("a"), 50) != run(SimulationComponent("b"), 50)


def test_seconds_within_a_cycle_do_not_change_the_level():
    sim = SimulationComponent("seed")
    assert sim.generate(START) == sim.generate(START + timedelta(seconds=45))
