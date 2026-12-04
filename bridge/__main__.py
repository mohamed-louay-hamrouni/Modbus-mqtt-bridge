"""python -m bridge --config config.toml"""
from __future__ import annotations

import argparse
import asyncio
import logging

from pymodbus.client import AsyncModbusTcpClient

from .config import load_config
from .core import Bridge, ModbusReader

log = logging.getLogger("bridge")


class PahoPublisher:
    def __init__(self, host: str, port: int, status_topic: str) -> None:
        import paho.mqtt.client as mqtt

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="modbus-mqtt-bridge")
        self.client.will_set(status_topic, "offline", qos=1, retain=True)
        self._status_topic = status_topic
        self.client.on_connect = self._on_connect
        self.client.connect_async(host, port)

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        log.info("MQTT connected (%s)", reason_code)
        client.publish(self._status_topic, "online", qos=1, retain=True)
        if self.on_connected:
            self.on_connected(client)

    on_connected = None

    def publish(self, topic: str, payload: str, retain: bool = False) -> None:
        self.client.publish(topic, payload, qos=0, retain=retain)


async def amain(config_path: str) -> None:
    config = load_config(config_path)
    client = AsyncModbusTcpClient(config.modbus.host, port=config.modbus.port,
                                  timeout=config.modbus.timeout)
    prefix = config.mqtt.prefix.rstrip("/")
    publisher = PahoPublisher(config.mqtt.host, config.mqtt.port, f"{prefix}/bridge/status")
    bridge = Bridge(config, ModbusReader(client, config.modbus.unit_id), publisher)
    loop = asyncio.get_running_loop()

    def on_message(_client, _userdata, msg):
        # paho runs callbacks in its own thread: hand the write over to the asyncio loop
        fut = asyncio.run_coroutine_threadsafe(
            bridge.handle_command(msg.topic, msg.payload.decode(errors="replace")), loop)
        fut.add_done_callback(lambda f: log.info("command %s -> %s", msg.topic,
                                                 f.exception() or f.result()))

    publisher.client.on_message = on_message
    publisher.on_connected = lambda c: c.subscribe(f"{prefix}/+/set", qos=1)
    publisher.client.loop_start()
    log.info("polling %s:%d every %.1f s, %d points in %d requests", config.modbus.host,
             config.modbus.port, config.modbus.poll_interval, len(config.points), len(bridge.blocks))
    await bridge.run()


def main() -> None:
    parser = argparse.ArgumentParser(description="Modbus TCP -> MQTT bridge")
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(amain(args.config))


if __name__ == "__main__":
    main()
