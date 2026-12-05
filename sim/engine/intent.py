"""Indicators & warnings — reading an enemy's intent from what you observe.

Roadmap B6 (first cut, clash phase). Each side assesses every enemy nation
using ONLY its own intelligence picture (engine/intel.py tracks + satellite
indicator events), never ground truth:

  indicator                                   weight         kind
  ------------------------------------------  -------------  ----------
  troops seen loading (satellite)             4.0            memory
  amphibious ship at sea heading for us       3.0 each       current
  transport aircraft airborne heading for us  2.0 each       current
  RO-RO / merchant at sea heading for us      1.0 each       current
  amphibious ship in an enemy port            1.0 each       current
  battalion staged near an enemy port         0.5 each       current
  enemy combat aircraft near our objectives   0.3 each, ≤1.5 current

"current" indicators count while the track is fresh (seen within
CURRENT_MAX_AGE_MIN; port/staging sightings within STATIC_MAX_AGE_MIN, since
satellites revisit only every few hours). "memory" indicators decay with
MEMORY_HALF_LIFE_H. Score = Σcurrent + Σmemory → level:

  LOW < 2 ≤ ELEVATED < 4 ≤ HIGH < 7 ≤ IMMINENT

Likely target: the own objective that inbound transports are heading for
(nearest own objective within the heading cone), else the own port/airfield
nearest to the enemy's amphibious concentration.

Reaction (commander): at HIGH or above with a likely target, the side gets
two temporary top-priority coalition goals — hold the likely target and put
ISR over it — rebuilt every evaluation and dropped when the threat recedes.
Human decision prompts are B5.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple

from .geo import haversine, bearing
from .commander import SideGoal
from .combat import UNIT_TYPE_LIB

LEVELS = [("LOW", 0.0), ("ELEVATED", 2.0), ("HIGH", 4.0), ("IMMINENT", 7.0)]
LEVEL_RANK = {name: i for i, (name, _) in enumerate(LEVELS)}
CURRENT_MAX_AGE_MIN = 60.0
STATIC_MAX_AGE_MIN = 360.0
MEMORY_HALF_LIFE_H = 6.0
HEADING_CONE_DEG = 35.0
INBOUND_MAX_KM = 700.0
NEAR_PORT_KM = 20.0
AIR_THREAT_KM = 150.0
ANNOUNCE_WINDOW_H = 3.0     # don't re-announce a level already announced this recently
COMBAT_AIR = ("fighter", "stealth", "bomber")


def _level(score: float) -> str:
    name = LEVELS[0][0]
    for n, threshold in LEVELS:
        if score >= threshold:
            name = n
    return name


def _angle_diff(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


@dataclass
class Assessment:
    about: str                       # enemy nation id
    score: float = 0.0
    level: str = "LOW"
    likely_target: Optional[str] = None   # own objective id
    indicators: List[dict] = field(default_factory=list)


class IntentModel:
    def __init__(self) -> None:
        # side -> enemy nation -> list of memory indicators {kind, detail, weight, tick}
        self.memory: Dict[str, Dict[str, List[dict]]] = {"blue": {}, "red": {}}
        self.assessments: Dict[str, Dict[str, Assessment]] = {"blue": {}, "red": {}}
        # (side, nation) -> (highest level rank announced, tick) for hysteresis
        self.announced: Dict[Tuple[str, str], Tuple[int, int]] = {}

    def reset(self) -> None:
        self.__init__()

    # ── Inputs ───────────────────────────────────────────────────────────────

    def ingest_events(self, events: List[dict], tick: int) -> None:
        """Satellite indicator events → memory indicators for the observing side."""
        for e in events:
            if e.get("type") == "indicator" and e.get("indicator") == "troops_loading":
                side, nation = e.get("side"), e.get("nation")
                if side in self.memory and nation:
                    where = e.get("objective_name") or "?"
                    self.memory[side].setdefault(nation, []).append({
                        "kind": "troops_loading", "weight": 4.0, "tick": tick,
                        "detail": f"{e.get('unit_name')} loading troops at {where}",
                    })

    # ── Assessment ───────────────────────────────────────────────────────────

    def update(self, engine) -> List[dict]:
        tick, tick_s = engine.tick_count, engine.tick_duration
        events: List[dict] = []
        for side in ("blue", "red"):
            enemy_side = "red" if side == "blue" else "blue"
            own_objs = [o for o in engine.objectives.values() if o.controlling_side == side]
            # Embarkation happens at real ports (not inland army bases)
            enemy_ports = [o for o in engine.objectives.values()
                           if o.controlling_side == enemy_side and o.type.value == "port"]
            current: Dict[str, List[dict]] = {}
            inbound_votes: Dict[str, Dict[str, float]] = {}
            concentration: Dict[str, List[Tuple[float, float]]] = {}

            def add(nation, kind, weight, detail):
                current.setdefault(nation, []).append({"kind": kind, "weight": weight, "tick": tick, "detail": detail})

            air_threat: Dict[str, float] = {}
            for tr in engine.intel.tracks[side].values():
                if tr.destroyed or not tr.nation or tr.class_label is None:
                    continue
                age_min = (tick - tr.last_seen_tick) * tick_s / 60.0
                label, nation = tr.class_label, tr.nation
                fresh = age_min <= CURRENT_MAX_AGE_MIN
                name = (UNIT_TYPE_LIB.get(tr.unit_type, {}).get("display_name", tr.unit_type)
                        if tr.unit_type else f"unidentified {label}")
                moving = tr.speed_kmh > 5.0

                # Transports heading for us
                if fresh and moving and own_objs and label in ("amphibious", "transport", "merchant") \
                        and (tr.domain == "sea_surface" or tr.domain == "air"):
                    tgt = None
                    best = INBOUND_MAX_KM
                    for o in own_objs:
                        d = haversine(tr.lat, tr.lon, o.lat, o.lon)
                        if d <= best and _angle_diff(tr.heading, bearing(tr.lat, tr.lon, o.lat, o.lon)) <= HEADING_CONE_DEG:
                            best, tgt = d, o
                    if tgt is not None:
                        w = {"amphibious": 3.0, "transport": 2.0, "merchant": 1.0}[label]
                        add(nation, f"{label}_inbound", w, f"{name} heading for {tgt.name} ({best:.0f} km)")
                        inbound_votes.setdefault(nation, {})
                        inbound_votes[nation][tgt.id] = inbound_votes[nation].get(tgt.id, 0.0) + w
                        continue

                # Amphibious shipping gathered in an enemy port (satellite revisit → static window)
                if label == "amphibious" and tr.domain == "sea_surface" and age_min <= STATIC_MAX_AGE_MIN:
                    port = min(enemy_ports, key=lambda o: haversine(tr.lat, tr.lon, o.lat, o.lon), default=None)
                    if port and haversine(tr.lat, tr.lon, port.lat, port.lon) <= NEAR_PORT_KM:
                        add(nation, "amphibious_in_port", 1.0, f"{name} in {port.name}")
                        concentration.setdefault(nation, []).append((tr.lat, tr.lon))
                        continue

                # Battalions staged near an enemy port
                if tr.domain == "ground" and age_min <= STATIC_MAX_AGE_MIN and label in ("armor", "fixed") \
                        and (label == "armor" or tr.unit_type in ("infantry_light", "infantry_mech", "vdv_btg", "cv9040")):
                    port = min(enemy_ports, key=lambda o: haversine(tr.lat, tr.lon, o.lat, o.lon), default=None)
                    if port and haversine(tr.lat, tr.lon, port.lat, port.lon) <= NEAR_PORT_KM:
                        add(nation, "troops_staging", 0.5, f"{name} near {port.name}")
                        continue

                # Combat aircraft near our objectives
                if fresh and tr.domain == "air" and label in COMBAT_AIR and own_objs:
                    if min(haversine(tr.lat, tr.lon, o.lat, o.lon) for o in own_objs) <= AIR_THREAT_KM:
                        if air_threat.get(nation, 0.0) < 1.5:
                            air_threat[nation] = air_threat.get(nation, 0.0) + 0.3
                            add(nation, "air_activity", 0.3, f"{name} near our territory")

            nations = set(current) | set(self.memory[side]) | set(self.assessments[side])
            new: Dict[str, Assessment] = {}
            for nation in nations:
                mem = []
                for m in self.memory[side].get(nation, []):
                    age_h = (tick - m["tick"]) * tick_s / 3600.0
                    w = m["weight"] * 0.5 ** (age_h / MEMORY_HALF_LIFE_H)
                    if w >= 0.1:
                        mem.append({**m, "weight": round(w, 2)})
                self.memory[side][nation] = [m for m in self.memory[side].get(nation, [])
                                             if (tick - m["tick"]) * tick_s / 3600.0 < MEMORY_HALF_LIFE_H * 5]
                inds = current.get(nation, []) + mem
                score = round(sum(i["weight"] for i in inds), 2)
                a = Assessment(about=nation, score=score, level=_level(score),
                               indicators=sorted(inds, key=lambda i: -i["weight"])[:8])
                votes = inbound_votes.get(nation)
                if votes:
                    a.likely_target = max(votes, key=votes.get)
                elif concentration.get(nation) and own_objs:
                    lat = sum(p[0] for p in concentration[nation]) / len(concentration[nation])
                    lon = sum(p[1] for p in concentration[nation]) / len(concentration[nation])
                    cands = [o for o in own_objs if o.type.value in ("port", "airfield")] or own_objs
                    a.likely_target = min(cands, key=lambda o: haversine(lat, lon, o.lat, o.lon)).id
                prev = self.assessments[side].get(nation)
                rank = LEVEL_RANK[a.level]
                last_rank, last_tick = self.announced.get((side, nation), (0, -10**9))
                window = ANNOUNCE_WINDOW_H * 3600.0 / max(1.0, tick_s)
                if tick - last_tick > window:
                    last_rank = 0   # old announcement expired: a new rise is news again
                if rank > last_rank:
                    self.announced[(side, nation)] = (rank, tick)
                    tobj = engine.objectives.get(a.likely_target or "")
                    events.append({
                        "type": "threat_level", "side": side, "nation": nation, "level": a.level,
                        "score": score, "objective_name": tobj.name if tobj else None,
                        "detail": inds[0]["detail"] if inds else None, "tick": None,
                    })
                if a.score > 0 or prev is not None:
                    new[nation] = a
            self.assessments[side] = new
        return events

    # ── Reaction ─────────────────────────────────────────────────────────────

    def reactive_goals(self, side: str, objectives, gate=None) -> List[SideGoal]:
        """Temporary coalition goals for a side under HIGH+ threat with a likely target.

        `gate(key, make)` (engine.decisions) decides whether to react: "reinforce"
        (hold + ISR, the AI's recommendation), "monitor" (ISR only), "ignore", or
        None while a human player hasn't answered. Without a gate: reinforce."""
        goals: List[SideGoal] = []
        seen = set()
        for a in self.assessments.get(side, {}).values():
            if LEVEL_RANK[a.level] < LEVEL_RANK["HIGH"] or a.likely_target not in objectives \
                    or a.likely_target in seen:
                continue
            seen.add(a.likely_target)
            obj = objectives[a.likely_target]

            def make(a=a, obj=obj):
                return {
                    "title": f"Threat {a.level} from {a.about.title()}: likely target {obj.name}",
                    "detail": "; ".join(i["detail"] for i in a.indicators[:3]),
                    "options": [
                        ("reinforce", f"Reinforce {obj.name}", "top priority: hold (1 battalion, 1 fighter) + ISR over it"),
                        ("monitor", "Monitor only", "ISR over it, no forces moved"),
                        ("ignore", "Ignore", "no change to current goals"),
                    ],
                    "recommended": "reinforce",
                    "major": a.level == "IMMINENT",
                }
            choice = gate(f"{a.about}:{a.likely_target}", make) if gate else "reinforce"
            if choice == "reinforce":
                goals.append(SideGoal(type="hold", objective_id=a.likely_target, priority=0,
                                      ground_count=1, air_count=1))
            if choice in ("reinforce", "monitor"):
                goals.append(SideGoal(type="surveil", objective_id=a.likely_target, priority=0, air_count=1))
        return goals

    def to_state(self, side: str) -> List[dict]:
        return [asdict(a) for a in sorted(self.assessments[side].values(), key=lambda a: -a.score)]
