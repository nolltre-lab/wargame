"""Setup advisor — first step: suggested goals for a side (roadmap B1).

Given the scenario's objectives, coalitions and the side's placed forces, propose
a goal set the player can accept or edit, instead of writing goals from scratch.

Stances:
  defensive  hold key own sites (ordered by threat axis), ISR, intercept, patrol
  balanced   defensive + strike the enemy's nearest naval base
  offensive  balanced + a capture sequence: seize the nearest enemy port first
             (gives RO-RO follow-on), then the nearest enemy airfield

Heuristics (deliberately simple and explainable — each goal comes with a reason):
  - Own sites = objectives the side controls, or whose country belongs to it.
    Threat axis = distance to the nearest enemy-held objective; closer = earlier.
  - Hold goals go to the owning nation (per-nation goals) when the site's
    country is a member, else coalition-wide.
  - Goal counts never exceed what the side has: manoeuvre battalions, fighters,
    ships, ISR assets, transports (classified from unit_types.json).
  - Offensive captures across water are only suggested if the side has lift
    that could carry a battalion there (transport types present); targets
    reachable over land need none (terrain.same_landmass on the current map —
    the caller selects the map).
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .combat import UNIT_TYPE_LIB
from .geo import haversine
from . import terrain

STANCES = ("defensive", "balanced", "offensive")
HOLD_CAP = {"defensive": 4, "balanced": 3, "offensive": 2}   # sites held → forces left for attack
SITE_WEIGHT = {"city": 3.0, "airfield": 2.5, "port": 2.5, "base": 1.5, "bridge": 0.5}


def _classify(units: List[dict]) -> Dict[str, int]:
    c = {"ground": 0, "fighter": 0, "naval": 0, "isr": 0, "lift": 0, "strike": 0}
    for u in units:
        lib = UNIT_TYPE_LIB.get(u.get("unit_type", ""), {})
        cls = u.get("unit_class") or lib.get("unit_class")
        if lib.get("transport"):
            c["lift"] += 1
        elif lib.get("is_surveillance"):
            c["isr"] += 1
        elif cls == "air":
            if lib.get("air_class") in ("fighter", "stealth"):
                c["fighter"] += 1
            else:
                c["strike"] += 1
        elif cls == "naval":
            c["naval"] += 1
        elif cls == "ground" and (lib.get("max_speed_kmh", 0) > 0 and not lib.get("intercept_capable")
                                  and "ground" in lib.get("valid_targets", [])):
            c["ground"] += 1
    return c


def suggest_goals(side: str, stance: str, objectives: List[dict], coalitions: Dict[str, List[str]],
                  units: List[dict]) -> Tuple[Dict[str, List[dict]], List[str]]:
    """Returns ({owner: [goal dicts]}, rationale lines). owner = side or nation id."""
    if stance not in STANCES:
        stance = "defensive"
    enemy = "red" if side == "blue" else "blue"
    members = {c.lower() for c in coalitions.get(side, [])}
    enemy_members = {c.lower() for c in coalitions.get(enemy, [])}

    def owner_side(o) -> Optional[str]:
        if o.get("controlling_side"):
            return o["controlling_side"]
        country = (o.get("country") or "").lower()
        return side if country in members else enemy if country in enemy_members else None

    own = [o for o in objectives if owner_side(o) == side and o.get("type") != "maritime"]
    hostile = [o for o in objectives if owner_side(o) == enemy and o.get("type") != "maritime"]
    maritime = [o for o in objectives if o.get("type") == "maritime"]
    forces = _classify([u for u in units if u.get("side") == side])
    goals: Dict[str, List[dict]] = {}
    why: List[str] = []
    prio = 0

    def add(owner: str, goal: dict, reason: str) -> None:
        nonlocal prio
        prio += 1
        goal["priority"] = prio
        goals.setdefault(owner, []).append(goal)
        why.append(f"P{prio} {goal['type'].upper()} — {reason}")

    def threat_dist(o) -> float:
        return min((haversine(o["lat"], o["lon"], h["lat"], h["lon"]) for h in hostile), default=1e9)

    # 1. Hold key own sites, most threatened (and most valuable) first
    ranked = sorted(own, key=lambda o: threat_dist(o) / SITE_WEIGHT.get(o.get("type"), 1.0))
    ground_left, air_left = forces["ground"], forces["fighter"]
    for o in ranked[: max(1, min(HOLD_CAP[stance], len(ranked)))]:
        g = 1 if ground_left > 0 else 0
        a = 1 if air_left > 1 and o.get("type") in ("city", "airfield") else 0
        if g == 0 and a == 0:
            continue
        ground_left -= g
        air_left -= a
        country = (o.get("country") or "").lower()
        owner = country if country in members else side
        add(owner, {"type": "hold", "objective_id": o["id"], "ground_count": g, "air_count": a, "naval_count": 0},
            f"{o['name']} ({o.get('type')}) is {threat_dist(o):.0f} km from the nearest enemy-held site")

    # 2. ISR over the most likely approach (maritime chokepoint nearest the enemy, else own front-line site)
    if forces["isr"] > 0:
        target = min(maritime, key=lambda m: min((haversine(m["lat"], m["lon"], h["lat"], h["lon"])
                                                  for h in hostile), default=1e9), default=None) or (ranked[0] if ranked else None)
        if target:
            add(side, {"type": "surveil", "objective_id": target["id"], "ground_count": 0,
                       "air_count": min(forces["isr"], 2), "naval_count": 0},
                f"watch the approach at {target['name']} with {min(forces['isr'], 2)} ISR asset(s)")

    # 3. Intercept enemy air with spare fighters
    if air_left > 0:
        add(side, {"type": "intercept", "objective_id": None, "ground_count": 0, "air_count": min(air_left, 2),
                   "naval_count": 0}, f"{min(air_left, 2)} fighter(s) free to intercept enemy air")
        air_left -= min(air_left, 2)

    # 4. Patrol own maritime approaches with ships
    if forces["naval"] > 0 and maritime:
        m = min(maritime, key=lambda m: min((haversine(m["lat"], m["lon"], o["lat"], o["lon"]) for o in own), default=1e9))
        add(side, {"type": "patrol", "objective_id": m["id"], "ground_count": 0, "air_count": 0, "naval_count": 1},
            f"naval patrol of {m['name']}, the sea approach nearest our coast")

    # 5. Strike (balanced/offensive): enemy naval base nearest to us
    enemy_ports = [h for h in hostile if h.get("type") == "port"]
    if stance in ("balanced", "offensive") and enemy_ports and (forces["strike"] + forces["naval"] + air_left) > 0:
        tgt = min(enemy_ports, key=lambda h: min((haversine(h["lat"], h["lon"], o["lat"], o["lon"]) for o in own), default=1e9))
        add(side, {"type": "strike", "objective_id": tgt["id"], "ground_count": 0,
                   "air_count": 1 if (forces["strike"] + air_left) > 0 else 0,
                   "naval_count": 1 if forces["naval"] > 1 else 0},
            f"strike the enemy fleet base at {tgt['name']}")

    # 6. Capture sequence (offensive): port first (RO-RO follow-on), then an airfield
    if stance == "offensive" and hostile:
        spare = max(0, ground_left)
        if spare == 0:
            why.append("offensive: no spare manoeuvre battalions left after defence — no capture suggested")
        else:
            def nearest(cands):
                return min(cands, key=lambda h: min((haversine(h["lat"], h["lon"], o["lat"], o["lon"]) for o in own), default=1e9), default=None)
            def by_land(h) -> bool:
                return any(terrain.same_landmass(o["lat"], o["lon"], h["lat"], h["lon"]) for o in own)
            port = nearest(enemy_ports)
            field_ = nearest([h for h in hostile if h.get("type") == "airfield"])
            seq = [x for x in (port, field_) if x is not None][:spare]
            for h in seq:
                land = by_land(h)
                if not land and forces["lift"] == 0:
                    why.append(f"offensive: {h['name']} is across water and the force has no sealift/airlift — add transports to make it possible")
                    continue
                reason = f"seize {h['name']}" + (" (reachable over land)" if land else " by sea/air lift")
                if h is port and not land:
                    reason += " first: a held port lets RO-RO ferries bring heavy follow-on forces"
                add(side, {"type": "capture", "objective_id": h["id"], "ground_count": 1, "air_count": 0, "naval_count": 0},
                    reason)

    if not goals:
        why.append("no goals suggested: this side has no objectives or no forces placed yet")
    return goals, why
