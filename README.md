# Modbus → MQTT Bridge

![CI](https://github.com/mohamed-louay-hamrouni/modbus-mqtt-bridge/actions/workflows/ci.yml/badge.svg)

A small **Industry 4.0** gateway: it polls a PLC over **Modbus TCP**, converts raw registers into engineering values and publishes them over **MQTT**. It also accepts write commands from MQTT (for example a new setpoint) and sends them back to the PLC.

The repository includes a **simulated PLC** (a water tank filling station with a pump, a drain valve and alarms), so everything runs on a laptop.

```
┌──────────────┐  Modbus TCP   ┌──────────────────────────┐   MQTT    ┌──────────────┐
│ PLC          │◄─────────────►│ bridge                   │◄─────────►│ broker       │──► SCADA, dashboards,
│ (simulated   │  poll / write │ read planning, scaling,  │  publish  │ (Mosquitto)  │    databases...
│  water tank) │               │ deadband, commands       │ subscribe │              │
└──────────────┘               └──────────────────────────┘           └──────────────┘
```

## Features

- **Configuration in TOML**: each data point = table (coil, discrete input, holding or input register), address, scale, unit, signed or not, writable or not
- **Read planning**: neighbouring addresses are merged into one request (10 points → 4 Modbus requests in the example)
- **Report by exception**: a value is published only when it changes by more than its deadband, plus a full `state` message at every poll
- **Writes from MQTT** on `<prefix>/<point>/set`, with checks (unknown point, read-only point, out-of-range value)
- **Bridge status** with an MQTT *last will*: `online` / `offline`, retained
- Automatic reconnection to the PLC and to the broker

## MQTT topics

| Topic | Direction | Example |
|---|---|---|
| `factory/line1/tank_level` | bridge → broker | `{"value": 68.2, "unit": "%", "ts": 1733300000.8}` |
| `factory/line1/state` | bridge → broker | all values in one JSON object |
| `factory/line1/level_setpoint/set` | broker → bridge | `75.5` |
| `factory/line1/pump_on/set` | broker → bridge | `true` (manual mode only) |
| `factory/line1/bridge/status` | bridge → broker | `online` / `offline` |

## Simulated PLC register map

| Table | Address | Point | Scale |
|---|---|---|---|
| Input register | 0 | tank level | 0.1 % |
| Input register | 1 | water temperature | 0.1 °C |
| Input register | 2 | inflow | 0.1 L/min |
| Input register | 3 | pump starts | counter |
| Holding register | 0 | level setpoint (R/W) | 0.1 % |
| Holding register | 1 | mode: 0 manual, 1 auto (R/W) | — |
| Coil | 0 | pump on (R/W in manual mode) | — |
| Coil | 1 | drain valve open | — |
| Discrete input | 0 / 1 | high level alarm (> 95 %) / low level alarm (< 10 %) | — |

In auto mode the PLC starts the pump below *setpoint − 2 %* and stops it above *setpoint + 2 %*. A safety interlock stops the pump at 98 %, even in manual mode.

## Run it

With Docker:

```bash
docker compose up --build
mosquitto_sub -h localhost -t 'factory/line1/#' -v
mosquitto_pub -h localhost -t factory/line1/level_setpoint/set -m 40
```

Without Docker (needs a local Mosquitto broker):

```bash
pip install -r requirements.txt
python -m bridge.plc_sim --port 5020 --speedup 20   # terminal 1: simulated PLC, 20x faster
python -m bridge --config config.toml               # terminal 2: bridge
mosquitto_sub -t 'factory/line1/#' -v               # terminal 3: watch the data
```

Sample output after sending a setpoint of 40 % (the pump stops and the level goes down):

```
factory/line1/tank_level {"value": 69.8, "unit": "%", "ts": 1796408913.816}
factory/line1/level_setpoint {"value": 40.0, "unit": "%", "ts": 1796408914.817}
factory/line1/tank_level {"value": 68.3, "unit": "%", "ts": 1796408915.819}
```

To connect a real PLC, change `[modbus]` and the `[[points]]` in `config.toml` to match its register map.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -v
```

12 tests: scaling and signed values, read planning, deadband, configuration checks, the tank controller and its safety interlock, and two end-to-end tests that start a real Modbus TCP server.

## Project structure

```
bridge/
  points.py     data points, scaling, read planning, change filter
  config.py     TOML configuration
  core.py       polling loop, MQTT publishing, write commands
  plc_sim.py    simulated PLC (Modbus TCP server + tank process)
  __main__.py   command line, MQTT client
config.toml     example configuration for the simulated PLC
tests/
```

## Possible improvements

- Modbus RTU (RS-485) in addition to TCP
- 32-bit values and floats spread over two registers
- OPC UA server as a second output
- Sparkplug B payloads for SCADA systems
