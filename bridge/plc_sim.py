"""Simulated PLC: a water tank filling station exposed as a Modbus TCP server.

Register map (zero-based addresses)
  Input registers  0 tank level      0.1 %
                   1 water temp      0.1 degC
                   2 inflow          0.1 L/min
                   3 pump starts     counter
  Holding regs     0 level setpoint  0.1 %   (default 70.0 %)
                   1 mode            0 = manual, 1 = auto
  Coils            0 pump on         (written by the PLC in auto mode)
                   1 drain valve open
  Discrete inputs  0 high level alarm (> 95 %)
                   1 low level alarm  (< 10 %)

Run:  python -m bridge.plc_sim --port 5020
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import math
import random

from pymodbus.datastore import ModbusSequentialDataBlock, ModbusServerContext, ModbusSlaveContext
from pymodbus.server import StartAsyncTcpServer

log = logging.getLogger("plc_sim")

FC_COIL, FC_DISCRETE, FC_HOLDING, FC_INPUT = 1, 2, 3, 4

PUMP_FLOW = 60.0      # L/min when the pump runs
DRAIN_FLOW = 35.0     # L/min when the drain valve is open
TANK_LITRES = 500.0
HYSTERESIS = 2.0      # % around the setpoint


class TankProcess:
    """Physics + control logic. Kept separate from Modbus so it can be unit-tested."""

    def __init__(self, seed: int | None = None, drain_period: float | None = 20.0) -> None:
        self.drain_period = drain_period   # mean time between drain valve changes, None = never
        self.level = 50.0
        self.temperature = 18.0
        self.setpoint = 70.0
        self.auto = True
        self.pump = False
        self.drain = True
        self.pump_starts = 0
        self.t = 0.0
        self._rng = random.Random(seed)

    def step(self, dt: float) -> None:
        self.t += dt
        if self.auto:
            if self.level < self.setpoint - HYSTERESIS and not self.pump:
                self.pump = True
                self.pump_starts += 1
            elif self.level > self.setpoint + HYSTERESIS:
                self.pump = False
        if self.level >= 98.0:          # safety interlock, also in manual mode
            self.pump = False
        if self.drain_period and self._rng.random() < dt / self.drain_period:
            self.drain = not self.drain

        inflow = PUMP_FLOW if self.pump else 0.0
        outflow = DRAIN_FLOW if self.drain and self.level > 0 else 0.0
        self.level += (inflow - outflow) / 60 * dt / TANK_LITRES * 100
        self.level = min(100.0, max(0.0, self.level))
        self.temperature = 18 + 2 * math.sin(self.t / 300) + self._rng.gauss(0, 0.05)

    @property
    def inflow(self) -> float:
        return PUMP_FLOW if self.pump else 0.0


def build_context() -> tuple[ModbusServerContext, ModbusSlaveContext]:
    device = ModbusSlaveContext(
        co=ModbusSequentialDataBlock(0, [False] * 16),
        di=ModbusSequentialDataBlock(0, [False] * 16),
        hr=ModbusSequentialDataBlock(0, [0] * 16),
        ir=ModbusSequentialDataBlock(0, [0] * 16),
        zero_mode=True,
    )
    return ModbusServerContext(slaves=device, single=True), device


def sync_from_registers(proc: TankProcess, dev: ModbusSlaveContext) -> None:
    """Takes into account what a client (SCADA, bridge) wrote."""
    setpoint_raw, mode = dev.getValues(FC_HOLDING, 0, 2)
    proc.setpoint = min(95.0, setpoint_raw / 10)
    proc.auto = mode == 1
    if not proc.auto:
        proc.pump = bool(dev.getValues(FC_COIL, 0, 1)[0])
    proc.drain = bool(dev.getValues(FC_COIL, 1, 1)[0])


def sync_to_registers(proc: TankProcess, dev: ModbusSlaveContext) -> None:
    dev.setValues(FC_INPUT, 0, [round(proc.level * 10), round(proc.temperature * 10),
                                round(proc.inflow * 10), proc.pump_starts & 0xFFFF])
    dev.setValues(FC_COIL, 0, [proc.pump, proc.drain])
    dev.setValues(FC_DISCRETE, 0, [proc.level > 95, proc.level < 10])


def init_registers(proc: TankProcess, dev: ModbusSlaveContext) -> None:
    dev.setValues(FC_HOLDING, 0, [round(proc.setpoint * 10), 1 if proc.auto else 0])
    sync_to_registers(proc, dev)


async def run_process(proc: TankProcess, dev: ModbusSlaveContext, dt: float = 0.5,
                      speedup: float = 1.0) -> None:
    while True:
        sync_from_registers(proc, dev)
        proc.step(dt * speedup)
        sync_to_registers(proc, dev)
        await asyncio.sleep(dt)


async def serve(host: str, port: int, speedup: float) -> None:
    context, dev = build_context()
    proc = TankProcess()
    init_registers(proc, dev)
    asyncio.create_task(run_process(proc, dev, speedup=speedup))
    log.info("PLC simulator listening on %s:%d", host, port)
    await StartAsyncTcpServer(context, address=(host, port))


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulated water-tank PLC (Modbus TCP)")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=5020)
    parser.add_argument("--speedup", type=float, default=1.0, help="run the process faster")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(serve(args.host, args.port, args.speedup))


if __name__ == "__main__":
    main()
