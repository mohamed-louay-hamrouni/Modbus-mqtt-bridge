"""Polls the PLC over Modbus TCP and publishes the values over MQTT.

Topics (prefix = factory/line1 by default)
  <prefix>/<point>          {"value": 71.3, "unit": "%", "ts": 1733300000.1}   on change
  <prefix>/state            all values in one JSON object                      every poll
  <prefix>/<point>/set      write request, payload = value ("75.5", "true")     subscribed
  <prefix>/bridge/status    "online" / "offline" (retained, offline = MQTT last will)
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Protocol

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException

from .config import Config
from .points import ChangeFilter, Point, Table, plan_reads

log = logging.getLogger("bridge")


class Publisher(Protocol):
    def publish(self, topic: str, payload: str, retain: bool = False) -> None: ...


class ModbusReader:
    def __init__(self, client: AsyncModbusTcpClient, unit_id: int) -> None:
        self.client = client
        self.unit_id = unit_id

    async def read_block(self, table: Table, start: int, count: int) -> list[int | bool]:
        c, kw = self.client, {"count": count, "slave": self.unit_id}
        if table == Table.COIL:
            rr = await c.read_coils(start, **kw)
        elif table == Table.DISCRETE:
            rr = await c.read_discrete_inputs(start, **kw)
        elif table == Table.HOLDING:
            rr = await c.read_holding_registers(start, **kw)
        else:
            rr = await c.read_input_registers(start, **kw)
        if rr.isError():
            raise ModbusException(f"read {table.value} {start}+{count} failed: {rr}")
        return list(rr.bits[:count]) if table.is_bit else list(rr.registers)

    async def write(self, point: Point, raw: int | bool) -> None:
        if point.table == Table.COIL:
            rr = await self.client.write_coil(point.address, bool(raw), slave=self.unit_id)
        else:
            rr = await self.client.write_register(point.address, int(raw), slave=self.unit_id)
        if rr.isError():
            raise ModbusException(f"write {point.name} failed: {rr}")


class Bridge:
    def __init__(self, config: Config, reader: ModbusReader, publisher: Publisher) -> None:
        self.config = config
        self.reader = reader
        self.publisher = publisher
        self.points = {p.name: p for p in config.points}
        self.blocks = plan_reads(config.points)
        self.filter = ChangeFilter()
        self.state: dict[str, float | bool] = {}
        self.prefix = config.mqtt.prefix.rstrip("/")

    async def poll_once(self) -> dict[str, float | bool]:
        """Reads every block, decodes the points, publishes the changes. Returns the values."""
        raw: dict[tuple[Table, int], int | bool] = {}
        for block in self.blocks:
            values = await self.reader.read_block(block.table, block.start, block.count)
            for i, v in enumerate(values):
                raw[(block.table, block.start + i)] = v

        now = round(time.time(), 3)
        for point in self.config.points:
            value = point.decode(raw[(point.table, point.address)])
            self.state[point.name] = value
            if self.filter.changed(point, value):
                payload = {"value": value, "unit": point.unit, "ts": now}
                self.publisher.publish(f"{self.prefix}/{point.name}", json.dumps(payload))
        self.publisher.publish(f"{self.prefix}/state", json.dumps({**self.state, "ts": now}))
        return dict(self.state)

    async def handle_command(self, topic: str, payload: str) -> str:
        """Handles '<prefix>/<point>/set'. Returns a short result message (also logged)."""
        parts = topic[len(self.prefix) + 1:].split("/")
        if len(parts) != 2 or parts[1] != "set":
            return f"ignored topic {topic}"
        point = self.points.get(parts[0])
        if point is None:
            return f"unknown point {parts[0]}"
        if not point.writable:
            return f"{point.name} is read-only"
        try:
            value: float | bool | str = payload if point.table.is_bit else float(payload)
            raw = point.encode(value)
        except ValueError as exc:
            return f"rejected: {exc}"
        await self.reader.write(point, raw)
        log.info("wrote %s = %s (raw %s)", point.name, payload, raw)
        return f"ok {point.name}={payload}"

    async def run(self) -> None:
        interval = self.config.modbus.poll_interval
        while True:
            started = time.monotonic()
            try:
                if not self.reader.client.connected:
                    await self.reader.client.connect()
                await self.poll_once()
            except (ModbusException, ConnectionError, OSError) as exc:
                log.warning("poll failed: %s", exc)
            await asyncio.sleep(max(0.0, interval - (time.monotonic() - started)))
