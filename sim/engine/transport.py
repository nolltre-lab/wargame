"""Amphibious and airborne troop transport.

A ground battalion whose SECURE/DEFEND objective is on another landmass can't
walk there. This module pairs it with a transport of its side and runs the
lift as a LIFT mission on the transport:

    to_pickup  → transport heads to the pickup point (friendly port/beach for
                 ships, friendly airfield for aircraft); the battalion moves to
                 the matching embark point on land. Both must arrive.
    loading    → `load_ticks` (aircraft sit on the ground).
                 Battalion is EMBARKED: removed from engine.units into
                 engine.embarked, so combat, detection and capture ignore it.
    to_drop    → transport heads to the drop point.
    unloading  → `unload_ticks` (2 for a paradrop). Battalion is put back on
                 the map ashore and resumes its mission on foot; the transport
                 RTBs.

Landing modes (unit_types transport.landing, ships): "anywhere" (small assault
craft, e.g. CB90: any coast), "beach" (LST: mapped beaches only), "well_deck"
(LPD: mapped beaches, ship stands off ~6 km and lands by landing craft),
"port" (RO-RO: only into a port its side holds; heavy lift, offload speed =
port quality). Aircraft need a runway of at least transport.runway_min
("rough" < "paved" < "paved_long") at pickup and air-landing site.

Methods: "beach" (ships, landing site chosen by terrain.landing_site),
"port" (RO-RO into a held port),
"airland" (aircraft land at a friendly/neutral-held airfield on the target
landmass, or the target itself if it is such an airfield), "paradrop"
(airborne-capable battalions only, near the objective, 10% HP dispersal loss).

If the transport is destroyed with the battalion aboard, the battalion is lost.
If it diverts home (e.g. bingo fuel) with cargo, the battalion disembarks at
the base it lands at and is re-planned.

Unit-type data (unit_types.json):
  transports: "transport": {"mode": "air"|"naval", "capacity": 1,
               "carries": ["light","medium","heavy"], "load_ticks", "unload_ticks",
               "paradrop": bool}
              load_ticks/unload_ticks are sim-minutes (like rearm_ticks), converted
              to ticks with the current tick duration so speed multipliers work.
  ground:     "transport_class": "light"|"medium"|"heavy" (default heavy),
              "airborne_capable": bool (may paradrop)
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Dict, List, Optional, Tuple

from .combat import UNIT_TYPE_LIB
from .geo import haversine, bearing, destination
from .unit import Mission, MissionStatus, MissionType, Unit, UnitClass
from . import terrain

if TYPE_CHECKING:
    from .objective import Objective

ARRIVE_KM = {"air": 6.0, "naval": 6.0, "ground": 3.0}
PARADROP_OFFSET_KM = 10.0      # drop zone this far short of the objective
PARADROP_UNLOAD_MIN = 2         # sim-minutes
PARADROP_HP_LOSS = 0.10        # dispersal/landing casualties
PORT_TYPES = ("port", "base")
COASTAL_KM = 10.0              # a "base" objective counts as a port only this close to the sea


# ── Unit-type queries ────────────────────────────────────────────────────────

def transport_spec(unit: Unit) -> Optional[dict]:
    return UNIT_TYPE_LIB.get(unit.unit_type, {}).get("transport")


def is_transport(unit: Unit) -> bool:
    return transport_spec(unit) is not None


def transport_class(unit: Unit) -> str:
    return UNIT_TYPE_LIB.get(unit.unit_type, {}).get("transport_class", "heavy")


def airborne_capable(unit: Unit) -> bool:
    return bool(UNIT_TYPE_LIB.get(unit.unit_type, {}).get("airborne_capable", False))


def is_liftable(unit: Unit) -> bool:
    """Manoeuvre battalions only: not air-defence batteries (intercept_capable),
    not units that can't move, and only units that fight ground targets."""
    lib = UNIT_TYPE_LIB.get(unit.unit_type, {})
    return (unit.unit_class == UnitClass.GROUND and unit.max_speed > 0
            and not lib.get("intercept_capable", False)
            and "ground" in lib.get("valid_targets", []))


def can_carry(transport: Unit, cargo: Unit) -> bool:
    spec = transport_spec(transport)
    return bool(spec) and is_liftable(cargo) and transport_class(cargo) in spec.get("carries", [])


def mission_objective(unit: Unit, objectives: Dict[str, "Objective"]) -> Optional["Objective"]:
    m = unit.mission
    if m is None or m.type not in (MissionType.SECURE, MissionType.DEFEND):
        return None
    return objectives.get(m.objective_id or "")


def needs_lift(unit: Unit, objectives: Dict[str, "Objective"]) -> bool:
    """Ground unit tasked to an objective it can't reach on foot."""
    if unit.unit_class != UnitClass.GROUND or unit.destroyed or unit.embarked_on:
        return False
    obj = mission_objective(unit, objectives)
    return obj is not None and not terrain.same_landmass(unit.lat, unit.lon, obj.lat, obj.lon)


# ── Planning ─────────────────────────────────────────────────────────────────

def _nearest(objs, lat: float, lon: float):
    return min(objs, key=lambda o: haversine(lat, lon, o.lat, o.lon), default=None)


RUNWAY_RANK = {"rough": 0, "paved": 1, "paved_long": 2}
WELL_DECK_STANDOFF_KM = 6.0


def landing_mode(transport: Unit) -> str:
    """Naval: anywhere | beach | well_deck | port. Air transports: "airfield"."""
    spec = transport_spec(transport) or {}
    if spec.get("mode") == "air":
        return "airfield"
    return spec.get("landing", "beach")


def runway_of(obj: "Objective") -> Optional[str]:
    if obj.runway:
        return obj.runway
    return "paved" if obj.type.value == "airfield" else None


def runway_ok(transport: Unit, obj: "Objective") -> bool:
    rw = runway_of(obj)
    need = (transport_spec(transport) or {}).get("runway_min", "paved")
    return rw is not None and RUNWAY_RANK.get(rw, -1) >= RUNWAY_RANK.get(need, 1)


ROUTE_FACTOR = {"naval": 1.3, "air": 1.05}   # straight line → routed distance
FUEL_RESERVE_PCT = 10.0


def _fuel_per_km(transport: Unit) -> float:
    """% fuel per km at cruise (burn rates are calibrated per 60 s tick)."""
    lib = UNIT_TYPE_LIB.get(transport.unit_type, {})
    cruise = float(lib.get("cruise_speed_kmh", transport.max_speed)) or 1.0
    burn = float(lib.get("fuel_burn_per_tick", 0.2)) * float(lib.get("cruise_fuel_factor", 1.0))
    return burn / (cruise / 60.0)


def _in_range(transport: Unit, plan: dict, objectives: Dict[str, "Objective"]) -> bool:
    """Can the transport fly/sail to pickup, to the drop, and back to a friendly
    base on its fuel (with a reserve)? Rejects e.g. a CB90 squadron (≈445 km
    range) for a 250 km open-sea crossing it couldn't return from."""
    from .ai import _usable_base
    side = transport.side.value
    bases = [o for o in objectives.values()
             if o.controlling_side == side and _usable_base(transport, o)]
    home = _nearest(bases, *plan["drop"])
    if home is None:
        return False
    km = (haversine(transport.lat, transport.lon, *plan["pickup"])
          + haversine(*plan["pickup"], *plan["drop"])
          + haversine(*plan["drop"], home.lat, home.lon))
    km *= ROUTE_FACTOR.get((transport_spec(transport) or {}).get("mode", "naval"), 1.3)
    return km * _fuel_per_km(transport) <= transport.fuel_pct - FUEL_RESERVE_PCT


def plan_lift(transport: Unit, cargo: Unit, obj: "Objective",
              objectives: Dict[str, "Objective"]) -> Optional[dict]:
    plan = _plan_geometry(transport, cargo, obj, objectives)
    if plan is None or not _in_range(transport, plan, objectives):
        return None
    return plan


def _plan_geometry(transport: Unit, cargo: Unit, obj: "Objective",
                   objectives: Dict[str, "Objective"]) -> Optional[dict]:
    """Pickup/drop geometry for carrying `cargo` to `obj`, or None if this
    transport can't do it: wrong cargo class, nowhere it may land (no mapped
    beach for beach/well-deck craft, no port its side holds for a RO-RO, no
    runway it can use for an aircraft), or no embark point."""
    spec = transport_spec(transport)
    if not spec or not can_carry(transport, cargo):
        return None
    side = cargo.side.value
    enemy = "red" if side == "blue" else "blue"
    cargo_mass = terrain.landmass_id(cargo.lat, cargo.lon)
    target_mass = terrain.landmass_id(obj.lat, obj.lon)
    if cargo_mass is None or target_mass is None:
        return None

    def on_mass(o, mass) -> bool:
        return terrain.landmass_id(o.lat, o.lon) == mass

    if spec["mode"] == "naval":
        mode = landing_mode(transport)

        def coastal(o) -> bool:
            if o.type.value == "port":
                return True
            w = terrain.snap_to_domain(o.lat, o.lon, need_land=False, max_search_deg=0.2)
            return not terrain.is_land(*w) and haversine(o.lat, o.lon, *w) <= COASTAL_KM

        def held_ports(mass):
            return [o for o in objectives.values() if o.type.value in PORT_TYPES
                    and o.controlling_side == side and on_mass(o, mass) and coastal(o)]

        def port_points(port):
            return (terrain.snap_to_domain(port.lat, port.lon, need_land=False),
                    terrain.snap_to_domain(port.lat, port.lon, need_land=True))

        # Embark: a held port if there is one; otherwise over the shore (not RO-RO).
        port = _nearest(held_ports(cargo_mass), cargo.lat, cargo.lon)
        pickup_port = None
        if port is not None:
            pickup, embark = port_points(port)
            pickup_port = port.id
        elif mode == "port":
            return None
        else:
            site = terrain.landing_site(cargo.lat, cargo.lon, obj.lat, obj.lon,
                                        beach_only=(mode != "anywhere"))
            if site is None:
                return None
            pickup, embark = site

        # Land: RO-RO only into a port its side holds on the target landmass;
        # landing craft over a suitable shore near the objective.
        if mode == "port":
            dest = _nearest(held_ports(target_mass), obj.lat, obj.lon)
            if dest is None:
                return None
            drop, land = port_points(dest)
            return {"method": "port", "pickup": pickup, "embark": embark, "drop": drop,
                    "land": land, "port_id": dest.id, "pickup_port_id": pickup_port}
        site = terrain.landing_site(obj.lat, obj.lon, pickup[0], pickup[1],
                                    beach_only=(mode != "anywhere"),
                                    standoff_km=WELL_DECK_STANDOFF_KM if mode == "well_deck" else 0.0)
        if site is None:
            return None
        drop, land = site
        return {"method": "beach", "pickup": pickup, "embark": embark, "drop": drop,
                "land": land, "pickup_port_id": pickup_port}

    # Air transport: needs a runway it can use at both ends (except paradrop).
    airfields = [o for o in objectives.values() if runway_of(o) is not None]
    origin = _nearest([o for o in airfields if o.controlling_side == side and on_mass(o, cargo_mass)
                       and runway_ok(transport, o)], cargo.lat, cargo.lon)
    if origin is None:
        return None
    pickup = embark = (origin.lat, origin.lon)
    if runway_of(obj) is not None and obj.controlling_side != enemy and runway_ok(transport, obj):
        return {"method": "airland", "pickup": pickup, "embark": embark,
                "drop": (obj.lat, obj.lon), "land": (obj.lat, obj.lon)}
    if airborne_capable(cargo) and spec.get("paradrop", False):
        brg = bearing(obj.lat, obj.lon, origin.lat, origin.lon)
        dz = destination(obj.lat, obj.lon, brg, PARADROP_OFFSET_KM)
        dz = terrain.snap_to_domain(dz[0], dz[1], need_land=True)
        if terrain.landmass_id(dz[0], dz[1]) != target_mass:
            dz = terrain.snap_to_domain(obj.lat, obj.lon, need_land=True)
        return {"method": "paradrop", "pickup": pickup, "embark": embark, "drop": dz, "land": dz}
    dest = _nearest([o for o in airfields if o.controlling_side != enemy and on_mass(o, target_mass)
                     and runway_ok(transport, o)], obj.lat, obj.lon)
    if dest is None:
        return None
    return {"method": "airland", "pickup": pickup, "embark": embark,
            "drop": (dest.lat, dest.lon), "land": (dest.lat, dest.lon)}


def lift_hours(transport: Unit, cargo: Unit, plan: dict) -> float:
    """Rough time to deliver: battalion's march to the embark point (in
    parallel with the transport's run to pickup), then the crossing."""
    to_pickup = max(
        haversine(cargo.lat, cargo.lon, *plan["embark"]) / max(1.0, cargo.max_speed),
        haversine(transport.lat, transport.lon, *plan["pickup"]) / max(1.0, transport.max_speed),
    )
    return to_pickup + haversine(*plan["pickup"], *plan["drop"]) / max(1.0, transport.max_speed)


def best_lift_hours(units: Dict[str, Unit], cargo: Unit, obj: "Objective",
                    objectives: Dict[str, "Objective"]) -> Optional[float]:
    """Fastest delivery any (living) transport of the cargo's side could make,
    or None if none can carry it there at all. Used by the commander to decide
    whether — and which — battalion to send across water."""
    best = None
    for t in units.values():
        if t.destroyed or t.side != cargo.side or not is_transport(t):
            continue
        plan = plan_lift(t, cargo, obj, objectives)
        if plan is not None:
            h = lift_hours(t, cargo, plan)
            best = h if best is None else min(best, h)
    return best


def lift_possible(units: Dict[str, Unit], cargo: Unit, obj: "Objective",
                  objectives: Dict[str, "Objective"]) -> bool:
    return best_lift_hours(units, cargo, obj, objectives) is not None


def _transport_available(t: Unit) -> bool:
    if t.destroyed or t.rearming or t.awaiting_loadout or t.cargo:
        return False
    return t.mission is None


# ── Per-tick update ──────────────────────────────────────────────────────────

def _go(unit: Unit, lat: float, lon: float, neutral: set) -> None:
    """Route a unit to a point unless it is already heading there."""
    from .ai import _route_to, _transit_speed
    if unit.waypoints and haversine(unit.waypoints[-1][0], unit.waypoints[-1][1], lat, lon) < 1.0:
        return
    unit.waypoints = _route_to(unit, lat, lon, neutral)
    unit.speed = _transit_speed(unit)


def _ticks(engine, minutes: float) -> int:
    """Sim-minutes → ticks at the current tick duration (min 1)."""
    return max(1, int(round(minutes * 60.0 / max(1.0, engine.tick_duration))))


def _port_speed(engine, port_id: Optional[str]) -> float:
    """Loading/offload speed factor at a port = its facility quality (the same
    base_quality used for rearm turnaround; a damaged port is slower). 1.0 off a beach."""
    obj = engine.objectives.get(port_id or "")
    return max(0.2, engine._base_quality(obj)) if obj is not None else 1.0


def _arrived(unit: Unit, lat: float, lon: float) -> bool:
    return haversine(unit.lat, unit.lon, lat, lon) <= ARRIVE_KM[unit.unit_class.value]


def _event(kind: str, transport: Unit, cargo: Optional[Unit], **extra) -> dict:
    e = {"type": kind, "unit_id": transport.id, "unit_name": transport.name,
         "side": transport.side.value, "tick": None}
    if cargo is not None:
        e["target_id"], e["target_name"] = cargo.id, cargo.name
    e.update(extra)
    return e


def _end_lift(transport: Unit) -> None:
    """Transport is done (or the lift was cancelled): head home."""
    transport.mission = Mission(type=MissionType.RTB, status=MissionStatus.EN_ROUTE)
    transport.waypoints = []
    if transport.unit_class == UnitClass.AIR:
        transport.airborne = True


def _disembark(engine, transport: Unit, cargo: Unit, lat: float, lon: float) -> None:
    engine.embarked.pop(cargo.id, None)
    cargo.lat, cargo.lon = terrain.snap_to_domain(lat, lon, need_land=True)
    cargo.embarked_on = None
    cargo.lift_id = None
    cargo.waypoints = []
    cargo.speed = 0.0
    if cargo.mission is not None:
        cargo.mission.status = MissionStatus.EN_ROUTE
    engine.units[cargo.id] = cargo
    transport.cargo = [c for c in transport.cargo if c != cargo.id]


def update(engine) -> List[dict]:
    """Run once per tick before mission AI: assign lifts, advance them, settle losses."""
    units: Dict[str, Unit] = engine.units
    embarked: Dict[str, Unit] = engine.embarked
    objectives = engine.objectives
    neutral = engine.neutral_countries
    events: List[dict] = []

    # 1. Losses: battalions aboard destroyed transports are lost with them.
    for cargo in list(embarked.values()):
        t = units.get(cargo.embarked_on or "")
        if t is None or t.destroyed:
            embarked.pop(cargo.id)
            cargo.destroyed, cargo.hp = True, 0.0
            cargo.embarked_on = cargo.lift_id = None
            if t is not None:
                cargo.lat, cargo.lon = t.lat, t.lon
                t.cargo = []
            units[cargo.id] = cargo
            events.append({"type": "lost_in_transit", "unit_id": cargo.id, "unit_name": cargo.name,
                           "side": cargo.side.value, "target_name": t.name if t else "?", "tick": None})

    # 2. Battalions waiting for a transport that is gone / no longer lifting them.
    for u in units.values():
        if u.lift_id:
            t = units.get(u.lift_id)
            if (t is None or t.destroyed or t.mission is None or t.mission.type != MissionType.LIFT
                    or t.mission.target_unit_id != u.id):
                u.lift_id = None

    # 3. Transports that diverted (bingo fuel etc.) with cargo: unload at the base.
    for t in list(units.values()):
        if t.cargo and (t.mission is None or t.mission.type != MissionType.LIFT) and t.rearming:
            for cid in list(t.cargo):
                cargo = embarked.get(cid)
                if cargo is not None:
                    _disembark(engine, t, cargo, t.lat, t.lon)
                    events.append(_event("troops_landed", t, cargo, method="diverted"))

    # 4. Assign transports to battalions that need a lift.
    for cargo in [u for u in units.values() if not u.lift_id and needs_lift(u, objectives)]:
        obj = mission_objective(cargo, objectives)
        best: Optional[Tuple[float, Unit, dict]] = None
        for t in units.values():
            if t.side != cargo.side or not is_transport(t) or not _transport_available(t):
                continue
            plan = plan_lift(t, cargo, obj, objectives)
            if plan is None:
                continue
            cost = lift_hours(t, cargo, plan)
            if best is None or cost < best[0]:
                best = (cost, t, plan)
        if best is None:
            continue  # nothing can carry it right now; it waits
        _, t, plan = best
        # Launching a cross-water operation is an escalation step: a human side
        # may want to approve it (engine.decisions, category "invasion").
        how = {"beach": "amphibious landing", "port": "sealift into port",
               "airland": "air-landing", "paradrop": "airborne assault"}.get(plan["method"], plan["method"])

        def make(cargo=cargo, t=t, obj=obj, how=how):
            return {
                "title": f"Launch {how}: {cargo.name} to {obj.name}",
                "detail": f"{t.name} carries {cargo.name} ({transport_class(cargo)}) to {obj.name}.",
                "options": [("approve", "Launch", "the transport sails/flies now"),
                            ("hold", "Hold", "the battalion waits; asked again later")],
                "recommended": "approve",
                "major": True,
            }
        if engine.decisions.gate(engine, cargo.side.value, "invasion", obj.id, make) != "approve":
            continue
        t.mission = Mission(
            type=MissionType.LIFT, status=MissionStatus.EN_ROUTE,
            target_unit_id=cargo.id, objective_id=obj.id, goal_owner=cargo.mission.goal_owner,
            lift_phase="to_pickup", lift_method=plan["method"],
            pickup_lat=plan["pickup"][0], pickup_lon=plan["pickup"][1],
            embark_lat=plan["embark"][0], embark_lon=plan["embark"][1],
            drop_lat=plan["drop"][0], drop_lon=plan["drop"][1],
            land_lat=plan["land"][0], land_lon=plan["land"][1],
            port_id=plan.get("port_id"), pickup_port_id=plan.get("pickup_port_id"),
        )
        t.waypoints = []
        cargo.lift_id = t.id
        events.append(_event("lift_assigned", t, cargo, method=plan["method"], objective=obj.name))

    # 5. Advance every lift.
    for t in list(units.values()):
        m = t.mission
        if t.destroyed or m is None or m.type != MissionType.LIFT or t.rearming:
            continue
        spec = transport_spec(t) or {}
        cargo = units.get(m.target_unit_id or "") or embarked.get(m.target_unit_id or "")
        if cargo is None or cargo.destroyed:
            _end_lift(t)
            continue
        aboard = cargo.id in t.cargo

        # Battalion re-tasked before boarding → cancel; after boarding → keep going.
        if not aboard and (cargo.mission is None or cargo.mission.objective_id != m.objective_id):
            cargo.lift_id = None
            _end_lift(t)
            continue

        if m.lift_phase == "to_pickup":
            t_ready = _arrived(t, m.pickup_lat, m.pickup_lon)
            c_ready = _arrived(cargo, m.embark_lat, m.embark_lon)
            if t_ready:
                t.waypoints, t.speed = [], 0.0
            else:
                if t.unit_class == UnitClass.AIR:
                    t.airborne = True
                _go(t, m.pickup_lat, m.pickup_lon, neutral)
            if c_ready:
                cargo.waypoints, cargo.speed = [], 0.0
            else:
                _go(cargo, m.embark_lat, m.embark_lon, neutral)
            if t_ready and c_ready:
                m.lift_phase = "loading"
                m.lift_ticks_left = _ticks(engine, spec.get("load_ticks", 20)
                                           / _port_speed(engine, m.pickup_port_id))
                if t.unit_class == UnitClass.AIR:
                    t.airborne = False

        elif m.lift_phase == "loading":
            m.lift_ticks_left -= 1
            if m.lift_ticks_left <= 0:
                units.pop(cargo.id, None)
                embarked[cargo.id] = cargo
                cargo.embarked_on = t.id
                cargo.waypoints, cargo.speed = [], 0.0
                t.cargo = [cargo.id]
                m.lift_phase = "to_drop"
                if t.unit_class == UnitClass.AIR:
                    t.airborne = True
                events.append(_event("embarked", t, cargo, method=m.lift_method))

        elif m.lift_phase == "to_drop":
            if _arrived(t, m.drop_lat, m.drop_lon):
                t.waypoints, t.speed = [], 0.0
                m.lift_phase = "unloading"
                if m.lift_method == "paradrop":
                    m.lift_ticks_left = _ticks(engine, PARADROP_UNLOAD_MIN)
                else:
                    m.lift_ticks_left = _ticks(engine, spec.get("unload_ticks", 20)
                                               / _port_speed(engine, m.port_id))
                    if t.unit_class == UnitClass.AIR:
                        t.airborne = False
            else:
                _go(t, m.drop_lat, m.drop_lon, neutral)

        elif m.lift_phase == "unloading":
            m.lift_ticks_left -= 1
            if m.lift_ticks_left <= 0:
                _disembark(engine, t, cargo, m.land_lat, m.land_lon)
                if m.lift_method == "paradrop":
                    cargo.hp = max(1.0, cargo.hp * (1.0 - PARADROP_HP_LOSS))
                events.append(_event("troops_landed", t, cargo, method=m.lift_method,
                                     objective=objectives[m.objective_id].name if m.objective_id in objectives else None))
                _end_lift(t)

    # 6. Keep embarked battalions positioned with their transport (UI/log only).
    for cargo in embarked.values():
        t = units.get(cargo.embarked_on or "")
        if t is not None:
            cargo.lat, cargo.lon, cargo.heading = t.lat, t.lon, t.heading

    return events
