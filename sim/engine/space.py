"""Space-based ISR — satellite constellations (roadmap A7, step 2).

Satellites are not map units. A constellation belongs to a nation and makes
*passes* on a revisit schedule; each pass images a handful of sites and feeds
time-stamped observations into the owner side's IntelPicture. Between passes
there is no coverage — a fleet can sortie unseen.

Scenario JSON (optional; no constellations = no space ISR, e.g. Baltic today):

  "constellations": [
    {"id": "aur_eo", "name": "AURSAT-EO", "owner": "aurelia",
     "sensor": "optical",        # optical: daylight + cloud-free only | sar: all weather
     "id_level": "type",         # best identification a pass gives: contact | class | type
     "revisit_h": 6, "phase_h": 1.0,   # pass every revisit_h hours, offset phase_h
     "sites_per_pass": 4,        # enemy ports/airfields/bases imaged per pass (rotating)
     "site_radius_km": 25,       # footprint around each site
     "maritime_detect_prob": 0.0 # SAR wide-area mode: chance per enemy ship at sea of being imaged
    }
  ],
  "weather": {"cloud_cover": 0.4}   # chance a given site is clouded over on an optical pass

What a pass sees around a site: ships in port, aircraft on the ground (not
airborne — a snapshot misses fast movers), ground units in the open.
Embarked battalions are inside their transport and can't be seen, but a
transport caught *loading* (its battalion alongside) produces an
**indicator** event for the owner side: the first raw input for reading
intent (roadmap B6, indicators & warnings).

Randomness (clouds, maritime swath) uses its own RNG seeded per pass, so
adding satellites never perturbs the combat random stream.
"""
from __future__ import annotations

import random
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from .geo import haversine
from .unit import Unit, UnitClass, MissionType

SITE_TYPES = ("port", "airfield", "base")
SITE_PRIORITY = {"port": 0, "airfield": 1, "base": 2}   # tasking order within a rotation
DAYLIGHT_HOURS = (7.0, 18.0)                             # local solar time, optical only


@dataclass
class Constellation:
    id: str
    name: str
    owner: str                       # nation id
    sensor: str = "optical"          # optical | sar
    id_level: str = "type"
    revisit_h: float = 6.0
    phase_h: float = 0.0
    sites_per_pass: int = 4
    site_radius_km: float = 25.0
    maritime_detect_prob: float = 0.0
    _rotation: int = field(default=0, repr=False)


def _local_solar_hour(t: datetime, lon: float) -> float:
    return (t.hour + t.minute / 60.0 + lon / 15.0) % 24.0


class SpaceISR:
    def __init__(self) -> None:
        self.constellations: List[Constellation] = []
        self.cloud_cover: float = 0.4
        self.start_time: Optional[datetime] = None
        self.last_pass: Dict[str, dict] = {}      # constellation id -> summary of its latest pass

    def load(self, data: dict, start_time: datetime) -> None:
        self.constellations = []
        for c in data.get("constellations", []) or []:
            c = dict(c)
            c["owner"] = c["owner"].strip().lower()
            self.constellations.append(Constellation(**{k: v for k, v in c.items() if not k.startswith("_")}))
        self.cloud_cover = float((data.get("weather") or {}).get("cloud_cover", 0.4))
        self.start_time = start_time
        self.last_pass = {}

    # ── Scheduling ───────────────────────────────────────────────────────────

    def _passes_due(self, c: Constellation, t_prev: datetime, t_now: datetime) -> int:
        """Number of passes whose time falls in (t_prev, t_now]."""
        if self.start_time is None or c.revisit_h <= 0:
            return 0
        def k(t: datetime) -> int:
            hours = (t - self.start_time).total_seconds() / 3600.0 - c.phase_h
            return int(hours // c.revisit_h) if hours >= 0 else -1
        return max(0, k(t_now) - k(t_prev))

    def next_pass(self, c: Constellation, t_now: datetime) -> Optional[datetime]:
        if self.start_time is None or c.revisit_h <= 0:
            return None
        hours = (t_now - self.start_time).total_seconds() / 3600.0 - c.phase_h
        n = max(0, int(hours // c.revisit_h) + 1)
        return self.start_time + timedelta(hours=c.phase_h + n * c.revisit_h)

    # ── Per tick ─────────────────────────────────────────────────────────────

    def update(self, engine, t_prev: datetime, t_now: datetime) -> List[dict]:
        events: List[dict] = []
        for c in self.constellations:
            if self._passes_due(c, t_prev, t_now) == 0:
                continue
            side = engine.nations.coalition_of(c.owner)
            if side is None:
                continue  # owner neutral: no picture to feed (yet)
            events.extend(self._make_pass(engine, c, side, t_now))
        return events

    def _make_pass(self, engine, c: Constellation, side: str, t_now: datetime) -> List[dict]:
        enemy = "red" if side == "blue" else "blue"
        tick = engine.tick_count
        rng = random.Random(zlib.crc32(f"{c.id}:{tick}".encode()))
        sites = sorted(
            (o for o in engine.objectives.values() if o.type.value in SITE_TYPES and o.controlling_side == enemy),
            key=lambda o: (SITE_PRIORITY.get(o.type.value, 9), o.id),
        )
        tasked = []
        if sites:
            n = min(c.sites_per_pass, len(sites))
            tasked = [sites[(c._rotation + i) % len(sites)] for i in range(n)]
            c._rotation = (c._rotation + n) % len(sites)

        imaged_sites, clouded, dark = [], [], []
        seen: Dict[str, Unit] = {}
        enemy_units = [u for u in engine.units.values() if u.side.value == enemy and not u.destroyed]
        for site in tasked:
            if c.sensor == "optical":
                h = _local_solar_hour(t_now, site.lon)
                if not (DAYLIGHT_HOURS[0] <= h <= DAYLIGHT_HOURS[1]):
                    dark.append(site.name)
                    continue
                if rng.random() < self.cloud_cover:
                    clouded.append(site.name)
                    continue
            imaged_sites.append(site.name)
            for u in enemy_units:
                if u.unit_class == UnitClass.AIR and u.airborne:
                    continue  # a snapshot doesn't catch aircraft in flight
                if haversine(u.lat, u.lon, site.lat, site.lon) <= c.site_radius_km:
                    seen[u.id] = u
        # SAR wide-area maritime mode: ships at sea anywhere, by chance of swath coverage
        if c.sensor == "sar" and c.maritime_detect_prob > 0:
            for u in enemy_units:
                if u.domain == "sea_surface" and u.id not in seen and rng.random() < c.maritime_detect_prob:
                    seen[u.id] = u

        for u in seen.values():
            engine.intel.record(side, u, "satellite", c.id_level, tick)

        self.last_pass[c.id] = {
            "tick": tick, "time": t_now.isoformat(), "side": side,
            "imaged": imaged_sites, "clouded": clouded, "dark": dark, "contacts": len(seen),
        }
        events = [{
            "type": "satellite_pass", "side": side, "constellation": c.name,
            "imaged": imaged_sites, "clouded": clouded, "dark": dark,
            "contacts": len(seen), "tick": None,
        }]
        # Indicators: transports caught loading troops (I&W raw input)
        for u in seen.values():
            m = u.mission
            if m is not None and m.type == MissionType.LIFT and m.lift_phase == "loading":
                site = min(tasked, key=lambda o: haversine(u.lat, u.lon, o.lat, o.lon), default=None)
                events.append({
                    "type": "indicator", "side": side, "indicator": "troops_loading",
                    "unit_id": u.id, "unit_name": u.name, "nation": u.nation,
                    "objective_name": site.name if site else None,
                    "constellation": c.name, "tick": None,
                })
        return events

    def to_state(self, engine) -> List[dict]:
        out = []
        for c in self.constellations:
            nxt = self.next_pass(c, engine.sim_time)
            out.append({
                "id": c.id, "name": c.name, "owner": c.owner, "sensor": c.sensor,
                "side": engine.nations.coalition_of(c.owner),
                "revisit_h": c.revisit_h,
                "next_pass": nxt.isoformat() if nxt else None,
                "last_pass": self.last_pass.get(c.id),
            })
        return out
