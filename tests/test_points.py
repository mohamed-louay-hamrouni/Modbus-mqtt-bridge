import pytest

from bridge.config import parse_config
from bridge.plc_sim import TankProcess
from bridge.points import Block, ChangeFilter, Point, Table, plan_reads


def test_scaling_and_signed_values():
    p = Point("temp", Table.INPUT, 0, scale=0.1, signed=True)
    assert p.decode(235) == pytest.approx(23.5)
    assert p.decode(0xFFF6) == pytest.approx(-1.0)       # two's complement
    assert p.encode(-1.0) == 0xFFF6


def test_bit_points():
    p = Point("pump", Table.COIL, 0, writable=True)
    assert p.decode(1) is True
    assert p.encode("on") is True and p.encode("false") is False


def test_write_out_of_range_is_rejected():
    p = Point("sp", Table.HOLDING, 0, scale=0.1, writable=True)
    with pytest.raises(ValueError):
        p.encode(7000.0)                                  # 70000 > 0xFFFF


def test_read_only_table_cannot_be_writable():
    with pytest.raises(ValueError):
        Point("level", Table.INPUT, 0, writable=True)


def test_plan_reads_merges_close_addresses_and_splits_far_ones():
    pts = [Point(f"p{a}", Table.HOLDING, a) for a in (0, 1, 5, 40, 41)]
    pts.append(Point("c", Table.COIL, 3))
    assert plan_reads(pts) == [
        Block(Table.COIL, 3, 1),
        Block(Table.HOLDING, 0, 6),
        Block(Table.HOLDING, 40, 2),
    ]


def test_change_filter_uses_deadband():
    p = Point("level", Table.INPUT, 0, deadband=0.5)
    f = ChangeFilter()
    assert f.changed(p, 50.0)        # first value always published
    assert not f.changed(p, 50.3)    # inside the deadband
    assert f.changed(p, 50.6)
    b = Point("alarm", Table.DISCRETE, 0)
    assert f.changed(b, False) and not f.changed(b, False) and f.changed(b, True)


def test_config_rejects_duplicates():
    data = {"points": [{"name": "a", "table": "input", "address": 0},
                       {"name": "a", "table": "input", "address": 1}]}
    with pytest.raises(ValueError, match="duplicate"):
        parse_config(data)


def test_tank_controller_keeps_level_near_setpoint():
    proc = TankProcess(seed=1)
    proc.setpoint = 60.0
    levels = []
    for _ in range(4000):                 # 2000 simulated seconds
        proc.step(0.5)
        levels.append(proc.level)
    tail = levels[-1000:]
    assert 55.0 < min(tail) and max(tail) < 65.0
    assert proc.pump_starts > 1


def test_safety_interlock_in_manual_mode():
    proc = TankProcess(seed=2, drain_period=None)
    proc.auto, proc.pump, proc.drain, proc.level = False, True, False, 97.9
    for _ in range(100):
        proc.step(0.5)
    assert proc.pump is False and proc.level < 100.0


def test_unscaled_registers_stay_integers():
    p = Point("count", Table.INPUT, 3)
    assert p.decode(7) == 7 and isinstance(p.decode(7), int)
