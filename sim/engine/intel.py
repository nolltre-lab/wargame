"""Per-side intelligence picture (ISR, roadmap A7 — step 1: track quality).

Detection used to be binary and instantaneous: in sensor range → known
exactly, out of range → gone. Real ISR keeps *tracks*: what a side last saw,
when, how sure it is of where the unit is now, and how well it identified it.

Each side's IntelPicture holds one Track per enemy unit it has ever observed:
  - last observed position / heading / speed, and the tick it was seen
  - source of the last observation: "radar" | "esm" | "sonar" (later: satellite,
    sigint, drone, humint — see roadmap A7)
  - identification level, never decreasing once achieved:
      "contact" (only the domain: something in the air / on the sea / ground)
      "class"   (fighter, frigate, armour, SAM ...)
      "type"    (exact unit type)
  - position uncertainty (km): sensor error + last known speed × time since seen
Tracks unseen for longer than TRACK_EXPIRY_H[domain] are dropped. A unit destroyed
while unobserved stays as a stale track until it expires — the side doesn't
know it's gone.

Step 1 is observation only: combat still needs a live detection to fire
(combat.py). The picture drives what each side's perspective shows and is the
base for later steps (more sources, AI planning from stale tracks, I&W).
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Dict, List, Optional

from .combat import (UNIT_TYPE_LIB, _radar_range, unit_detection_range, sensor_range, ESM_FACTOR,
                     radar_horizon_km, _effective_altitude)
from .geo import haversine
from .unit import Unit

# How long an unseen track is kept, by domain: a fighter contact is worthless
# after an hour (it could be ~600 km away); a ship or battalion moves slowly.
TRACK_EXPIRY_H = {"air": 1.0, "subsurface": 3.0, "sea_surface": 12.0, "ground": 12.0}
MAX_UNCERTAINTY_KM = {"air": 300.0, "subsurface": 60.0, "sea_surface": 200.0, "ground": 100.0}
ID_RANK = {"contact": 0, "class": 1, "type": 2}
SOURCE_ERROR_KM = {"radar": 0.5, "esm": 8.0, "sonar": 3.0, "satellite": 0.2, "sigint": 5.0}
# Dedicated SIGINT/ELINT (unit_types `sigint_km`): passive, long range, only
# against units whose radar is on (emcon=True), line-of-sight limited.
# Emitter fingerprinting gives the type inside this fraction of sigint_km.
SIGINT_TYPE_FRACTION = 0.5
# ELINT only hears actual radars: a unit whose sensor is a radar of at least
# this range (not infantry eyes, not a passive station). COMINT on battalion
# radio traffic is a separate, coarser source (roadmap).
EMITTER_MIN_SENSOR_KM = 20.0
# Inside this fraction of the detecting sensor's range the observation is good
# enough to identify the exact type (radar/ESM); beyond it, only the class.
TYPE_ID_FRACTION = 0.6


@dataclass
class Track:
    target_id: str
    domain: str                      # air | ground | sea_surface | subsurface
    lat: float
    lon: float
    heading: float
    speed_kmh: float
    last_seen_tick: int
    first_seen_tick: int
    source: str
    id_level: str                    # contact | class | type
    unit_class: Optional[str] = None  # known from "class" upward
    unit_type: Optional[str] = None   # known only at "type"
    class_label: Optional[str] = None  # e.g. "fighter", "corvette", "armour"
    destroyed: bool = False           # observed destroyed
    nation: Optional[str] = None      # known from "class" upward (markings, emitter fingerprint)


def _class_label(unit: Unit) -> str:
    lib = UNIT_TYPE_LIB.get(unit.unit_type, {})
    for key in ("air_class", "naval_class", "ground_class"):
        if lib.get(key):
            return str(lib[key])
    return unit.unit_class.value


def _sigint(scanner: Unit, target: Unit, dist: float) -> Optional[tuple]:
    sig = float(UNIT_TYPE_LIB.get(scanner.unit_type, {}).get("sigint_km", 0.0))
    if sig <= 0 or not target.emcon or dist > sig:
        return None
    if float(UNIT_TYPE_LIB.get(target.unit_type, {}).get("sensor_km", 0)) < EMITTER_MIN_SENSOR_KM:
        return None
    if scanner.unit_class.value == "air" and not scanner.airborne:
        return None
    if dist > radar_horizon_km(_effective_altitude(scanner), _effective_altitude(target)):
        return None
    return "sigint", ("type" if dist <= sig * SIGINT_TYPE_FRACTION else "class")


def _observe(scanner: Unit, target: Unit) -> Optional[tuple]:
    """(source, id_level) if scanner detects target this tick, else None."""
    dist = haversine(scanner.lat, scanner.lon, target.lat, target.lon)
    det = unit_detection_range(scanner, target)
    if det <= 0 or dist > det:
        return _sigint(scanner, target, dist)
    if UNIT_TYPE_LIB.get(target.unit_type, {}).get("is_submarine", False):
        return "sonar", "class"
    radar = _radar_range(scanner, target)
    if dist <= radar:
        return "radar", ("type" if dist <= radar * TYPE_ID_FRACTION else "class")
    # Detected beyond radar range → passive ESM on the target's emissions.
    esm = min(sensor_range(scanner), sensor_range(target) * ESM_FACTOR)
    return "esm", ("type" if dist <= esm * TYPE_ID_FRACTION else "class")


class IntelPicture:
    def __init__(self) -> None:
        self.tracks: Dict[str, Dict[str, Track]] = {"blue": {}, "red": {}}

    def reset(self) -> None:
        self.tracks = {"blue": {}, "red": {}}

    def update(self, units: Dict[str, Unit], tick: int, tick_duration_s: float) -> None:
        active = [u for u in units.values() if not u.destroyed]
        enemy = {"blue": "red", "red": "blue"}
        for side in ("blue", "red"):
            book = self.tracks[side]
            scanners = [u for u in active if u.side.value == side]
            for target in units.values():
                if target.side.value != enemy[side]:
                    continue
                best = None
                if not target.destroyed:
                    for s in scanners:
                        obs = _observe(s, target)
                        if obs and (best is None or ID_RANK[obs[1]] > ID_RANK[best[1]]
                                    or (obs[1] == best[1] and obs[0] == "radar")):
                            best = obs
                            if obs == ("radar", "type"):
                                break
                elif target.id in book and not book[target.id].destroyed:
                    # Destruction is only known if a friendly sensor covers the spot.
                    if any(haversine(s.lat, s.lon, target.lat, target.lon) <= sensor_range(s) for s in scanners):
                        book[target.id].destroyed = True
                        book[target.id].last_seen_tick = tick
                    continue
                if best is None:
                    continue
                self.record(side, target, best[0], best[1], tick)
            # Expire old tracks
            ticks_per_h = 3600.0 / max(1.0, tick_duration_s)
            for tid in [k for k, t in book.items()
                        if tick - t.last_seen_tick > TRACK_EXPIRY_H.get(t.domain, 6.0) * ticks_per_h]:
                del book[tid]

    def record(self, side: str, target: Unit, source: str, level: str, tick: int) -> Track:
        """Add/refresh a track from one observation (any source: own sensors,
        satellites, later SIGINT/drones/HUMINT)."""
        book = self.tracks[side]
        tr = book.get(target.id)
        if tr is None:
            tr = Track(target_id=target.id, domain=target.domain, lat=target.lat, lon=target.lon,
                       heading=target.heading, speed_kmh=target.speed, last_seen_tick=tick,
                       first_seen_tick=tick, source=source, id_level=level)
            book[target.id] = tr
        tr.lat, tr.lon, tr.heading, tr.speed_kmh = target.lat, target.lon, target.heading, target.speed
        tr.last_seen_tick, tr.source, tr.domain = tick, source, target.domain
        if ID_RANK[level] > ID_RANK[tr.id_level]:
            tr.id_level = level
        if ID_RANK[tr.id_level] >= 1:
            tr.unit_class, tr.class_label = target.unit_class.value, _class_label(target)
            tr.nation = target.nation
        if tr.id_level == "type":
            tr.unit_type = target.unit_type
        return tr

    def age_minutes(self, tr: Track, tick: int, tick_duration_s: float) -> float:
        return (tick - tr.last_seen_tick) * tick_duration_s / 60.0

    def uncertainty_km(self, tr: Track, tick: int, tick_duration_s: float) -> float:
        hours = (tick - tr.last_seen_tick) * tick_duration_s / 3600.0
        if tr.destroyed:
            return SOURCE_ERROR_KM.get(tr.source, 2.0)
        return min(MAX_UNCERTAINTY_KM.get(tr.domain, 200.0),
                   SOURCE_ERROR_KM.get(tr.source, 2.0) + max(0.0, tr.speed_kmh) * hours)

    def to_state(self, side: str, tick: int, tick_duration_s: float) -> List[dict]:
        out = []
        for tr in self.tracks[side].values():
            d = asdict(tr)
            d["age_min"] = round(self.age_minutes(tr, tick, tick_duration_s), 1)
            d["live"] = tr.last_seen_tick == tick
            d["uncertainty_km"] = round(self.uncertainty_km(tr, tick, tick_duration_s), 1)
            out.append(d)
        return out
