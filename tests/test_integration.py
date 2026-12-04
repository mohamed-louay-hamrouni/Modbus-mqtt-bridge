"""End-to-end: a real Modbus TCP server (the PLC simulator) and the bridge client."""
import asyncio
import json
import socket

import pytest
from pymodbus.client import AsyncModbusTcpClient
from pymodbus.server import ServerAsyncStop, StartAsyncTcpServer

from bridge.config import load_config
from bridge.core import Bridge, ModbusReader
from bridge.plc_sim import FC_HOLDING, TankProcess, build_context, init_registers, sync_from_registers


class RecordingPublisher:
    def __init__(self):
        self.messages = []

    def publish(self, topic, payload, retain=False):
        self.messages.append((topic, json.loads(payload)))

    def topics(self):
        return [t for t, _ in self.messages]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def plc_and_bridge():
    async def setup():
        port = free_port()
        context, dev = build_context()
        proc = TankProcess(seed=0)
        proc.level = 42.0
        init_registers(proc, dev)
        server = asyncio.create_task(StartAsyncTcpServer(context, address=("127.0.0.1", port)))
        await asyncio.sleep(0.3)
        config = load_config("config.toml")
        config.modbus.port = port
        client = AsyncModbusTcpClient("127.0.0.1", port=port)
        await client.connect()
        pub = RecordingPublisher()
        bridge = Bridge(config, ModbusReader(client, 1), pub)
        return server, client, dev, proc, bridge, pub

    async def teardown(server, client):
        client.close()
        await ServerAsyncStop()
        server.cancel()

    return setup, teardown


def test_poll_publishes_all_points_then_only_changes(plc_and_bridge):
    setup, teardown = plc_and_bridge

    async def scenario():
        server, client, dev, proc, bridge, pub = await setup()
        try:
            state = await bridge.poll_once()
            assert state["tank_level"] == pytest.approx(42.0)
            assert state["level_setpoint"] == pytest.approx(70.0)
            assert state["auto_mode"] == 1
            assert state["low_level_alarm"] is False
            first = set(pub.topics())
            assert "factory/line1/tank_level" in first and "factory/line1/state" in first

            pub.messages.clear()
            await bridge.poll_once()           # nothing changed on the PLC
            assert pub.topics() == ["factory/line1/state"]
        finally:
            await teardown(server, client)

    asyncio.run(scenario())


def test_mqtt_command_writes_setpoint_to_plc(plc_and_bridge):
    setup, teardown = plc_and_bridge

    async def scenario():
        server, client, dev, proc, bridge, pub = await setup()
        try:
            result = await bridge.handle_command("factory/line1/level_setpoint/set", "82.5")
            assert result.startswith("ok")
            assert dev.getValues(FC_HOLDING, 0, 1) == [825]
            sync_from_registers(proc, dev)
            assert proc.setpoint == pytest.approx(82.5)

            assert "read-only" in await bridge.handle_command("factory/line1/tank_level/set", "10")
            assert "unknown" in await bridge.handle_command("factory/line1/nope/set", "1")
            assert "rejected" in await bridge.handle_command("factory/line1/level_setpoint/set", "abc")
        finally:
            await teardown(server, client)

    asyncio.run(scenario())
