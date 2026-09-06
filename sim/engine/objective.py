from pydantic import BaseModel
from typing import Dict, Optional
from enum import Enum


class ObjectiveType(str, Enum):
    AIRFIELD = "airfield"
    PORT = "port"
    CITY = "city"
    BRIDGE = "bridge"
    MARITIME = "maritime"
    BASE = "base"


class Objective(BaseModel):
    id: str
    name: str
    lat: float
    lon: float
    type: ObjectiveType
    controlling_side: Optional[str] = None  # "blue" | "red" | None (neutral/contested)
    country: Optional[str] = None           # e.g. "estonia", "russia" — drives coalition assignment

    # Base inventory (Phase 2 supply chain). None = unlimited (default, backward
    # compatible with every scenario that doesn't opt in). Keys: a weapon_library
    # name (e.g. "meteor", "mk48"), a legacy generic "aa"/"ag"/"as" magazine key,
    # or "fuel" (abstract per-unit-class fuel pool — see
    # SimulationEngine._FUEL_CAPACITY_UNITS). Consumed on rearm, replenished by
    # SimulationEngine._resupply_bases() each tick, halved on capture.
    stores: Optional[Dict[str, float]] = None
    # Per-key replenishment rate, units/sim-hour. Omitted key = default trickle
    # (full refill over ~48 sim-hours). Ignored unless `stores` is set.
    resupply_rate: Optional[Dict[str, float]] = None
