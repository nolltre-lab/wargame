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

    # Facility quality for turnaround purposes. None = use the type default
    # (SimulationEngine._OBJECTIVE_TYPE_QUALITY) — lets a scenario author hand-tune
    # one specific base (e.g. a battle-damaged airfield, or a premier depot)
    # without redefining the whole type. 1.0 = baseline a unit's rearm_ticks is
    # calibrated against; >1.0 = better-equipped/faster, <1.0 = more austere/slower.
    # See SimulationEngine._complete_rearm's turnaround-time calc.
    base_quality: Optional[float] = None

    # Runway class for aircraft (transport.runway_min in unit_types.json):
    # "rough" (unpaved/short strip) < "paved" (~1 800 m) < "paved_long" (2 500 m+).
    # None = type default: airfield → "paved", anything else → no runway.
    runway: Optional[str] = None
