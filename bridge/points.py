"""Data points: which Modbus register is read, how it is scaled and where it is published."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Table(str, Enum):
    COIL = "coil"            # read/write bits      (FC1 / FC5)
    DISCRETE = "discrete"    # read-only bits       (FC2)
    HOLDING = "holding"      # read/write registers (FC3 / FC6)
    INPUT = "input"          # read-only registers  (FC4)

    @property
    def is_bit(self) -> bool:
        return self in (Table.COIL, Table.DISCRETE)

    @property
    def is_writable(self) -> bool:
        return self in (Table.COIL, Table.HOLDING)


@dataclass(frozen=True)
class Point:
    name: str
    table: Table
    address: int
    scale: float = 1.0
    unit: str = ""
    signed: bool = False
    writable: bool = False
    deadband: float = 0.0     # publish only if the value moved more than this

    def __post_init__(self) -> None:
        if not 0 <= self.address <= 0xFFFF:
            raise ValueError(f"{self.name}: address out of range")
        if self.writable and not self.table.is_writable:
            raise ValueError(f"{self.name}: {self.table.value} table is read-only")
        if self.scale == 0:
            raise ValueError(f"{self.name}: scale cannot be 0")

    def decode(self, raw: int | bool) -> int | float | bool:
        if self.table.is_bit:
            return bool(raw)
        value = int(raw)
        if self.signed and value >= 0x8000:
            value -= 0x10000
        if self.scale == 1:
            return value                      # counters, modes: keep integers
        return round(value * self.scale, 6)

    def encode(self, value: float | bool) -> int | bool:
        """Engineering value -> raw register value (for writes)."""
        if self.table.is_bit:
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "on")
            return bool(value)
        raw = round(float(value) / self.scale)
        low, high = (-0x8000, 0x7FFF) if self.signed else (0, 0xFFFF)
        if not low <= raw <= high:
            raise ValueError(f"{self.name}: {value} is out of range")
        return raw & 0xFFFF


@dataclass(frozen=True)
class Block:
    """Contiguous range read with a single Modbus request."""
    table: Table
    start: int
    count: int


def plan_reads(points: list[Point], max_gap: int = 8, max_count: int = 100) -> list[Block]:
    """Groups points into as few Modbus requests as possible.

    Two addresses of the same table are merged when the hole between them is small,
    because one bigger request is cheaper than two round trips on a field network.
    """
    blocks: list[Block] = []
    for table in Table:
        addrs = sorted({p.address for p in points if p.table == table})
        if not addrs:
            continue
        start = prev = addrs[0]
        for addr in addrs[1:]:
            if addr - prev > max_gap or addr - start + 1 > max_count:
                blocks.append(Block(table, start, prev - start + 1))
                start = addr
            prev = addr
        blocks.append(Block(table, start, prev - start + 1))
    return blocks


class ChangeFilter:
    """Remembers the last published values and tells if a new value is worth publishing."""

    def __init__(self) -> None:
        self._last: dict[str, float | bool] = {}

    def changed(self, point: Point, value: float | bool) -> bool:
        last = self._last.get(point.name)
        if last is None or isinstance(value, bool) or point.deadband == 0:
            is_new = last is None or value != last
        else:
            is_new = abs(float(value) - float(last)) > point.deadband
        if is_new:
            self._last[point.name] = value
        return is_new
