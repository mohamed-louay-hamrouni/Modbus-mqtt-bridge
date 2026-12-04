"""Loads the TOML configuration file."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .points import Point, Table


@dataclass
class ModbusConfig:
    host: str = "127.0.0.1"
    port: int = 5020
    unit_id: int = 1
    poll_interval: float = 1.0
    timeout: float = 2.0


@dataclass
class MqttConfig:
    host: str = "localhost"
    port: int = 1883
    prefix: str = "factory/line1"


@dataclass
class Config:
    modbus: ModbusConfig = field(default_factory=ModbusConfig)
    mqtt: MqttConfig = field(default_factory=MqttConfig)
    points: list[Point] = field(default_factory=list)


def parse_config(data: dict) -> Config:
    points = []
    for p in data.get("points", []):
        p = dict(p)
        p["table"] = Table(p["table"])
        points.append(Point(**p))
    names = [p.name for p in points]
    duplicates = {n for n in names if names.count(n) > 1}
    if duplicates:
        raise ValueError(f"duplicate point names: {sorted(duplicates)}")
    if not points:
        raise ValueError("no points configured")
    return Config(
        modbus=ModbusConfig(**data.get("modbus", {})),
        mqtt=MqttConfig(**data.get("mqtt", {})),
        points=points,
    )


def load_config(path: str | Path) -> Config:
    with open(path, "rb") as f:
        return parse_config(tomllib.load(f))
