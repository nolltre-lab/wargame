from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional
import json
import math
import random
from pathlib import Path

from .unit import Unit, Mission, MissionType, MissionStatus, UnitClass, Side
from .missile import Missile
from .objective import Objective
from .geo import haversine, bearing, destination
from .ai import resolve_missions
from .combat import (
    resolve_combat, build_detection_picture, default_hp, sensor_range,
    weapon_range, valid_targets as unit_vtargets, UNIT_TYPE_LIB, WEAPON_LIB,
    missile_detection_range, compute_pk, FIRE_PK_THRESHOLD, effective_missile_pk,
)
from .fire_control import FireContext
from .commander import Commander, SideGoal
from .nation import NationRegistry
from .relations import RelationsModel
from . import transport
from .intel import IntelPicture
from .space import SpaceISR
from .intent import IntentModel
from .decisions import DecisionManager
from . import terrain


class SimulationEngine:
    def __init__(self) -> None:
        self.units: Dict[str, Unit] = {}
        self.objectives: Dict[str, Objective] = {}
        self.missiles: Dict[str, Missile] = {}
        # Ground battalions aboard a transport (engine/transport.py). Kept out of
        # self.units so combat, detection and capture ignore them while in transit.
        self.embarked: Dict[str, Unit] = {}
        # Per-side intelligence picture (tracks with age/uncertainty/ID level)
        self.intel = IntelPicture()
        # Satellite constellations feeding the intel picture on a revisit schedule
        self.space = SpaceISR()
        # Indicators & warnings: each side's read of each enemy nation's intent
        self.intent = IntentModel()
        # Delegation: which AI decisions a human side is asked about (all auto by default)
        self.decisions = DecisionManager()
        self.sim_time: datetime = datetime.utcnow()
        self.tick_duration: float = 60.0
        self.speed_multiplier: float = 1.0
        self.running: bool = False
        self.tick_count: int = 0
        self._recent_events: List[dict] = []
        # Events raised between ticks (e.g. coalition changes via REST) — merged into the next tick's events
        self._pending_events: List[dict] = []
        self._detection_picture: Dict[str, set] = {"blue": set(), "red": set()}
        self._gci_picture: Dict[str, set] = {"blue": set(), "red": set()}
        self._missile_detection: Dict[str, set] = {"blue": set(), "red": set()}
        self.commanders: Dict[str, Commander] = {
            "blue": Commander("blue"),
            "red":  Commander("red"),
        }
        # Nations and their coalition membership (Shared Foundation). unit.side
        # is derived from this; change sides only via set_nation_coalition().
        self.nations = NationRegistry()
        # Directed opinions + public reputations between nations (data only;
        # dynamics are Track B / Integration). Seeded at scenario load.
        self.relations = RelationsModel()
        # Goals keyed by owner: a coalition ("blue"/"red") for coalition-wide
        # goals, or a nation id. Each coalition commander gets the merged view
        # (own goals + member nations' goals) via _refresh_commander_goals().
        self.goals_by_owner: Dict[str, List[SideGoal]] = {}
        # Countries not in any coalition — air units must route around their airspace
        self.neutral_countries: set = set()
        # Replenishment ceiling per objective (snapshot of its initial `stores`
        # at load time). Internal — not part of the persisted Objective model.
        self._stores_max: Dict[str, Dict[str, float]] = {}

    def load_scenario(self, path: str) -> None:
        data = json.loads(Path(path).read_text())
        # Map first: everything below (terrain snapping, nation registry,
        # neutral routing) queries the land/country model. Missing = real Earth.
        terrain.set_map(data.get("map"))
        self.sim_time = datetime.fromisoformat(data["start_time"].replace("Z", "+00:00"))
        self.tick_duration = float(data.get("tick_duration_seconds", 60.0))
        self.objectives = {o["id"]: Objective(**o) for o in data.get("objectives", [])}
        self._stores_max = {
            oid: dict(o.stores) for oid, o in self.objectives.items() if o.stores
        }

        # Nation registry: every country the terrain system knows (neutral by
        # default) plus objective countries, then the scenario's `coalitions`
        # map (side -> [country]) assigns membership. Built before units so a
        # unit can specify only `nation` and get its side from it.
        terrain._load_countries()
        coalitions = data.get("coalitions", {})
        self.nations.build(coalitions, terrain._c_names)
        for obj in self.objectives.values():
            if obj.country:
                self.nations.ensure(obj.country)

        units: Dict[str, Unit] = {}
        for u in data["units"]:
            u = dict(u)
            if u.get("nation"):
                u["nation"] = u["nation"].strip().lower()
            if "side" not in u:
                side_from_nation = self.nations.coalition_of(u.get("nation"))
                if side_from_nation is None:
                    raise ValueError(
                        f"unit {u.get('id')}: no side given and nation "
                        f"{u.get('nation')!r} is not in any coalition"
                    )
                u["side"] = side_from_nation
            unit = Unit(**u)
            self._resolve_unit_nation(unit)
            # Set HP from unit type library if not explicitly provided in scenario
            if "hp" not in u or "max_hp" not in u:
                hp = default_hp(unit)
                unit.hp = u.get("hp", hp)
                unit.max_hp = u.get("max_hp", hp)
            # Set max_speed from library if not explicitly provided
            if "max_speed" not in u and unit.unit_type:
                lib = UNIT_TYPE_LIB.get(unit.unit_type)
                if lib and "max_speed_kmh" in lib:
                    unit.max_speed = lib["max_speed_kmh"]
            # Initialize magazines from loadout preset
            # Auto-assign first preset if loadout not set (covers old/incomplete scenarios)
            if unit.unit_type:
                lib = UNIT_TYPE_LIB.get(unit.unit_type, {})
                presets = lib.get("loadout_presets", {})
                if presets and not unit.loadout:
                    unit.loadout = next(iter(presets))
                if unit.loadout and unit.loadout in presets:
                    preset = presets[unit.loadout]
                    if preset.get("magazines"):
                        unit.magazines = dict(preset["magazines"])
                    if "weapon_km" in preset:
                        unit.weapon_km_override = float(preset["weapon_km"])

            # Stamp data_link, altitude_m, rcs from library (not settable in scenario JSON)
            if unit.unit_type:
                lib_entry = UNIT_TYPE_LIB.get(unit.unit_type, {})
                unit.data_link = bool(lib_entry.get("data_link", False))
                unit.is_surveillance = bool(lib_entry.get("is_surveillance", False))
                arc = lib_entry.get("sensor_arc_deg")
                unit.sensor_arc_deg = int(arc) if arc is not None else None
                unit.sensor_bi_cone = bool(lib_entry.get("sensor_bi_cone", False))
                unit.altitude_m = float(lib_entry.get("altitude_m", 100.0))
                unit.rcs = float(lib_entry.get("rcs", 5.0))
            # Derive domain from unit_class + is_submarine flag
            lib_entry = UNIT_TYPE_LIB.get(unit.unit_type, {})
            if unit.unit_class.value == "air":
                unit.domain = "air"
            elif unit.unit_class.value == "ground":
                unit.domain = "ground"
            elif lib_entry.get("is_submarine", False):
                unit.domain = "subsurface"
            else:
                unit.domain = "sea_surface"

            # Snap to correct terrain domain at load time — a ground unit
            # spawning in water or a ship spawning on land is a scenario
            # placement error; move the unit to the nearest valid cell.
            if unit.domain == "ground":
                snapped = terrain.snap_to_domain(unit.lat, unit.lon, need_land=True)
                if snapped != (unit.lat, unit.lon):
                    unit.lat, unit.lon = snapped
            elif unit.domain == "sea_surface":
                snapped = terrain.snap_to_domain(unit.lat, unit.lon, need_land=False)
                if snapped != (unit.lat, unit.lon):
                    unit.lat, unit.lon = snapped
            # Loaded missions always start EN_ROUTE so the unit begins executing immediately
            if unit.mission:
                unit.mission.status = MissionStatus.EN_ROUTE
            unit.emcon = True  # all units actively emitting; AI will manage EMCON later

            # Always start at full fuel, not rearming
            unit.fuel_pct = 100.0
            unit.rearming = False
            unit.rearm_ticks_left = 0

            units[unit.id] = unit
        self.units = units
        self.embarked = {}
        self.intel.reset()
        self.intent.reset()

        # Apply coalition assignments: objectives whose controlling_side is still
        # null get a side from the scenario's coalitions map (country → side).
        # Explicit controlling_side values in the JSON are never overridden.
        for obj in self.objectives.values():
            if obj.controlling_side is None and obj.country:
                obj.controlling_side = self.nations.coalition_of(obj.country)

        # Neutral countries = every country the terrain system has territory data
        # for, minus whichever ones the scenario's `coalitions` map assigns to a
        # side. Deliberately NOT limited to countries that happen to have a
        # scenario objective — a scenario author can (and baltic_flashpoint.json
        # does) declare a country's coalition purely to exempt it from
        # neutral-territory routing avoidance even though it has no objectives
        # of its own (e.g. Latvia/Lithuania/Poland/Finland/Sweden are all listed
        # under "blue" for exactly this reason). Countries left off the map
        # entirely (Belarus, Germany, Denmark, Norway in the Baltic theater data)
        # are real neutral territory that air/naval routing steers around.
        self.neutral_countries = self.nations.neutral()

        # Relations: seeded from coalitions as they stand at load (allies
        # friendly, opposing coalitions hostile, neutrals indifferent), then
        # optional scenario overrides `relations` {a: {b: opinion}} (directed)
        # and `reputations` {nation: {kind: value}}.
        self.relations.seed(
            {n.id: n.coalition for n in self.nations.nations.values()},
            data.get("relations"),
            data.get("reputations"),
        )

        # Space ISR: optional satellite constellations per nation
        self.space.load(data, self.sim_time)
        # Human sides and delegation levels (default: no human side → all auto)
        self.decisions.load(data)

        # Load side goals and initialise commanders
        # Keys of `goals` are coalitions (coalition-wide goals) or nation ids.
        self.goals_by_owner = {}
        for owner, raw in data.get("goals", {}).items():
            self.update_goals(owner, raw)
        self._refresh_commander_goals()

        # EMCON bootstrap: SAM/ground-intercept batteries start passive so they
        # don't immediately illuminate on scenario load — the EMCON AI activates
        # them reactively each tick when threats enter sensor range.
        # Stealth aircraft start passive when not already on an intercept mission.
        for _u in self.units.values():
            _lib = UNIT_TYPE_LIB.get(_u.unit_type, {})
            if _lib.get("intercept_capable", False) and _u.unit_class == UnitClass.GROUND:
                _u.emcon = False
            elif _lib.get("stealth_emcon", False) and _u.unit_class == UnitClass.AIR:
                if not _u.mission or _u.mission.type != MissionType.INTERCEPT:
                    _u.emcon = False
            elif _lib.get("is_submarine", False):
                _u.emcon = False   # submarines start passive/silent — no radar emissions

        self.missiles = {}
        self._recent_events = []
        self._pending_events = []
        self.tick_count = 0
        self.running = False

    def _resolve_unit_nation(self, unit: Unit) -> None:
        """Give every unit a nation consistent with its side.

        Explicit nation: registered if new. A nation not yet in any coalition
        joins the unit's side (e.g. "usa" units placed on blue without listing
        usa in `coalitions`). A nation in the *other* coalition is a scenario
        error — warn and keep the explicit side.

        Missing nation (all pre-nation scenarios): the coalition-member
        country whose territory/EEZ the unit sits in, else the country of the
        nearest same-side objective, else the side's first listed member.
        """
        side = unit.side.value
        if unit.nation:
            nat = self.nations.ensure(unit.nation)
            if nat.coalition is None:
                nat.coalition = side
            elif nat.coalition != side:
                print(f"[nation] warning: unit {unit.id} is {side} but nation "
                      f"{nat.id} is in coalition {nat.coalition}")
            return

        for country in (terrain.which_country(unit.lat, unit.lon),
                        terrain.which_country_eez(unit.lat, unit.lon)):
            if country and self.nations.coalition_of(country) == side:
                unit.nation = country
                return

        best, best_d = None, float("inf")
        for obj in self.objectives.values():
            if obj.country and self.nations.coalition_of(obj.country) == side:
                d = haversine(unit.lat, unit.lon, obj.lat, obj.lon)
                if d < best_d:
                    best, best_d = obj.country.lower(), d
        if best:
            unit.nation = best
            return

        members = self.nations.members(side)
        unit.nation = members[0] if members else None

    def set_nation_coalition(self, nation_id: str, coalition: Optional[str]) -> List[dict]:
        """Move a nation to another coalition (or neutral). The single entry
        point for side changes — future diplomacy (Track B, B4) calls this.

        Effects: the nation's living units switch side and drop their current
        mission/waypoints (the new commander re-tasks them); objectives in the
        nation's own country still held by its old coalition follow it;
        neutral-country routing is recomputed. Missiles already in flight keep
        their firing side. A nation with living units cannot go neutral yet —
        the clash sim has no third side to put them on.
        """
        nat = self.nations.get(nation_id)
        if nat is None:
            raise ValueError(f"unknown nation {nation_id!r}")
        if coalition not in (None, "blue", "red"):
            raise ValueError(f"invalid coalition {coalition!r}")
        old = nat.coalition
        if old == coalition:
            return []
        living = [u for u in list(self.units.values()) + list(self.embarked.values())
                  if u.nation == nat.id and not u.destroyed]
        if coalition is None and living:
            raise ValueError(f"{nat.id} has {len(living)} active units; cannot go neutral")

        nat.coalition = coalition
        for u in living:
            u.side = Side(coalition)
            u.mission = None
            u.previous_mission = None
            u.waypoints = []
        for obj in self.objectives.values():
            if obj.country and obj.country.lower() == nat.id and obj.controlling_side == old:
                obj.controlling_side = coalition
        self.neutral_countries = self.nations.neutral()
        event = {
            "type": "coalition_change",
            "nation": nat.id,
            "from_coalition": old,
            "to_coalition": coalition,
            "units_switched": len(living),
            "tick": self.tick_count,
        }
        self._pending_events.append(event)
        return [event]

    # Fuel burn defaults (% per tick) when not specified in unit_types.json
    _FUEL_MOVING = {"air": 1.5, "ground": 0.1, "naval": 0.2}
    _FUEL_IDLE   = {"air": 0.2, "ground": 0.02, "naval": 0.05}
    _REARM_TICKS = {"air": 30, "ground": 30, "naval": 180}  # sim-minutes

    # Default turnaround-quality factor per objective type when the objective
    # doesn't set its own `base_quality`. 1.0 = the baseline every unit's
    # rearm_ticks in unit_types.json is calibrated against (a standard airfield).
    # >1.0 = better-equipped/faster; <1.0 = more austere/slower.
    _OBJECTIVE_TYPE_QUALITY: Dict[str, float] = {
        "base": 1.3,      # full depot — dedicated ordnance/fuel handling, best-equipped
        "port": 1.1,      # naval yard — good but naval turnaround is slower in absolute terms anyway
        "airfield": 1.0,  # standard military airfield — the calibration baseline
        "city": 0.5,      # improvised (civilian strip / roadside dispersal) — no proper facility
        "bridge": 0.4,    # ad-hoc — barely a base at all
        "maritime": 1.0,  # not used for basing; neutral fallback
    }
    # Turnaround-time bounds regardless of how extreme a quality/sensitivity
    # combination gets — keeps a bad scenario config from producing a
    # near-instant or effectively-infinite rearm.
    _QUALITY_MULT_MIN = 0.4
    _QUALITY_MULT_MAX = 3.0

    def _base_quality(self, obj: Optional[Objective]) -> float:
        if obj is None:
            return 1.0  # no base attributed (unlimited/legacy path) — baseline
        if obj.base_quality is not None:
            return obj.base_quality
        return self._OBJECTIVE_TYPE_QUALITY.get(obj.type.value, 1.0)

    def tick(self) -> None:
        self._detection_picture = build_detection_picture(self.units)
        self.decisions.tick(self)
        self.intel.update(self.units, self.tick_count, self.tick_duration)

        # Pre-tick inbound survival: ∏(1−pk_i) per target for missiles already in flight.
        # This snapshot is visible to ALL units (they can observe launches by radio or visual).
        # Data-linked units additionally get within-tick updates inside resolve_combat as
        # network peers fire — non-data-linked units stay on this frozen snapshot.
        preexisting: Dict[str, Dict[str, float]] = {}
        for missile in self.missiles.values():
            if missile.intercepted or missile.ticks_remaining <= 0:
                continue
            firer = self.units.get(missile.firer_id)
            target = self.units.get(missile.target_id)
            if firer is None or target is None:
                continue
            side = firer.side.value
            # Use intercept-adjusted PK: a single missile against a defended ship
            # has lower effective PK so the AI fires more to saturate the defence.
            eff_pk = effective_missile_pk(missile.weapon_variant, target, self.units)
            side_dict = preexisting.setdefault(side, {})
            side_dict[missile.target_id] = side_dict.get(missile.target_id, 1.0) * (1.0 - eff_pk)

        ctx = FireContext(
            friendly_units=self.units,
            objectives=self.objectives,
            tick=self.tick_count,
        )
        events, ground_under_fire, new_missiles = resolve_combat(
            self.units, self.tick_duration, ctx, preexisting
        )
        resource_events = self._burn_resources()
        for e in events + resource_events:
            if e["type"] in ("destroyed", "out_of_ammo", "low_fuel", "rtb_complete", "partial_rearm", "fuel_exhausted"):
                e["tick"] = self.tick_count
        self._recent_events = self._pending_events + events + resource_events
        self._pending_events = []

        # Satellite passes due this tick → intel picture (+ indicator events)
        space_events = self.space.update(
            self, self.sim_time - timedelta(seconds=self.tick_duration), self.sim_time)
        for e in space_events:
            e["tick"] = self.tick_count
        self._recent_events.extend(space_events)

        # Indicators & warnings from each side's own picture (not ground truth)
        self.intent.ingest_events(space_events, self.tick_count)
        threat_events = self.intent.update(self)
        for e in threat_events:
            e["tick"] = self.tick_count
        self._recent_events.extend(threat_events)

        # Register new missiles; route AS missiles around land (sea-skimming path)
        for m in new_missiles:
            self.missiles[m.id] = m
            if m.ammo_type == "as":
                try:
                    wps = terrain.find_route(
                        m.origin_lat, m.origin_lon,
                        m.target_lat, m.target_lon,
                        "water",
                    )
                    if len(wps) > 1:
                        m.waypoints = list(wps)
                        pts = [(m.origin_lat, m.origin_lon)] + list(wps)
                        route_dist = sum(
                            haversine(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
                            for i in range(len(pts) - 1)
                        )
                        km_per_tick = m.speed_kmh * (self.tick_duration / 3600.0)
                        m.total_ticks = max(2, math.ceil(route_dist / km_per_tick))
                        m.ticks_remaining = m.total_ticks
                except Exception:
                    pass  # fall back to direct flight if routing fails

        # Augment under_fire with units targeted by any in-flight missile
        under_fire = dict(ground_under_fire)
        for m in self.missiles.values():
            if not m.intercepted:
                under_fire.setdefault(m.target_id, []).append(m.firer_id)

        # Troop lifts first: assigns transports and sets their (and their
        # battalions') waypoints; mission AI then leaves those units alone.
        lift_events = transport.update(self)
        for e in lift_events:
            e["tick"] = self.tick_count
        self._recent_events.extend(lift_events)

        mission_events = resolve_missions(
            self.units, self.objectives, under_fire, self.tick_count,
            self.neutral_countries,
            intel_tracks=self.intel.tracks, tick_s=self.tick_duration,
        )
        for e in mission_events:
            e["tick"] = self.tick_count
        self._recent_events.extend(mission_events)

        # Commander AI: re-evaluate goals and assign missions to available units
        self._refresh_commander_goals()
        for commander in self.commanders.values():
            commander.tracks = self.intel.tracks.get(commander.side)
            commander.tick, commander.tick_s = self.tick_count, self.tick_duration
            # Embarked battalions are included so goals they're in transit for count as served
            cmd_events = commander.evaluate({**self.units, **self.embarked}, self.objectives, self.tick_count)
            for e in cmd_events:
                e["tick"] = self.tick_count
            self._recent_events.extend(cmd_events)

        capture_events = self._resolve_objective_control()
        self._recent_events.extend(capture_events)

        self._resupply_bases()

        for unit in self.units.values():
            if not unit.destroyed and unit.waypoints and unit.speed > 0:
                self._advance_unit(unit)

        # Process in-flight missiles (advance → intercept check → impact)
        self._advance_missiles()
        intercept_events, new_interceptors = self._process_missile_intercepts()
        for m in new_interceptors:
            self.missiles[m.id] = m
        impact_events = self._apply_missile_impacts()
        for e in intercept_events + impact_events:
            e["tick"] = self.tick_count
        self._recent_events.extend(intercept_events + impact_events)

        # Update missile visibility picture for FOW
        self._missile_detection = self._build_missile_detection()

        self.sim_time += timedelta(seconds=self.tick_duration)
        self.tick_count += 1

    def _burn_resources(self) -> List[dict]:
        events: List[dict] = []
        for unit in self.units.values():
            if unit.destroyed:
                continue

            if unit.awaiting_loadout:
                unit.loadout_selection_ticks_left = max(0, unit.loadout_selection_ticks_left - 1)
                if unit.loadout_selection_ticks_left == 0:
                    unit.awaiting_loadout = False
                    lib = UNIT_TYPE_LIB.get(unit.unit_type, {})
                    base_rearm = lib.get("rearm_ticks", self._REARM_TICKS.get(unit.unit_class.value, 30))
                    # Base-type turnaround modifier: how much this unit's rearm time
                    # is stretched/compressed by the quality of the base it's using.
                    # sensitivity=1.0 (default) tracks quality 1:1 off the airfield
                    # baseline; a low-sensitivity type (e.g. dispersed-basing Gripen)
                    # barely notices a rough site, a high-sensitivity type (e.g. a
                    # stealth jet needing hangar-level avionics/coating care) is
                    # punished hard away from a proper facility.
                    base_obj = self.objectives.get(unit.rearm_base_id) if unit.rearm_base_id else None
                    quality = self._base_quality(base_obj)
                    sensitivity = lib.get("base_quality_sensitivity", 1.0)
                    quality_mult = 1.0 + (1.0 - quality) * sensitivity
                    quality_mult = max(self._QUALITY_MULT_MIN, min(self._QUALITY_MULT_MAX, quality_mult))
                    # rearm_ticks is in sim-minutes; scale to current tick resolution
                    unit.rearm_ticks_left = max(1, round(base_rearm * quality_mult * 60.0 / self.tick_duration))
                    unit.rearming = True
                continue  # no fuel burn during selection window

            if unit.rearming:
                unit.rearm_ticks_left = max(0, unit.rearm_ticks_left - 1)
                if unit.rearm_ticks_left == 0:
                    unit.rearming = False
                    events.extend(self._complete_rearm(unit))
                continue  # no fuel burn while being serviced

            lib = UNIT_TYPE_LIB.get(unit.unit_type, {})
            tick_scale = self.tick_duration / 60.0  # burn rates calibrated at 60s tick
            was_above_20 = unit.fuel_pct > 20.0
            if unit.speed > 0:
                base_burn = lib.get("fuel_burn_per_tick",
                                    self._FUEL_MOVING.get(unit.unit_class.value, 0.5))
                # Apply cruise factor when not at max speed (transit, patrol, RTB).
                # Threshold: 95% of max so rounding/float drift doesn't suppress it.
                if unit.max_speed > 0 and unit.speed < unit.max_speed * 0.95:
                    cruise_factor = lib.get(
                        "cruise_fuel_factor",
                        0.35 if unit.unit_class.value == "air" else
                        0.40 if unit.unit_class.value == "naval" else 1.0
                    )
                    burn = base_burn * cruise_factor * tick_scale
                else:
                    burn = base_burn * tick_scale
            else:
                burn = lib.get("fuel_idle_per_tick",
                               self._FUEL_IDLE.get(unit.unit_class.value, 0.1)) * tick_scale
            unit.fuel_pct = max(0.0, unit.fuel_pct - burn)

            # Flameout: an aircraft that runs dry in the air is lost (crash /
            # ejection / ditching). Ships drift dead in the water and ground
            # units halt instead (_advance_unit stops anything at 0 fuel).
            if (unit.fuel_pct <= 0.0 and unit.unit_class == UnitClass.AIR
                    and unit.airborne):
                unit.destroyed = True
                unit.hp = 0.0
                unit.speed = 0.0
                unit.waypoints = []
                events.append({
                    "type": "fuel_exhausted",
                    "unit_id": unit.id,
                    "unit_name": unit.name,
                    "side": unit.side.value,
                    "tick": None,
                })
                continue

            if was_above_20 and unit.fuel_pct <= 20.0:
                events.append({
                    "type": "low_fuel",
                    "unit_id": unit.id,
                    "unit_name": unit.name,
                    "side": unit.side.value,
                    "tick": None,
                })
        return events

    # Abstract full-tank size per unit class, in the same "fuel units" that
    # Objective.stores["fuel"] is denominated in. Not real tonnage — just a
    # consistent scale so naval units (big tanks, infrequent refuel) draw down
    # a depot's fuel store faster per stop than a fighter does.
    _FUEL_CAPACITY_UNITS = {"air": 6.0, "naval": 25.0, "ground": 3.0}

    def _complete_rearm(self, unit: Unit) -> List[dict]:
        from .unit import UnitClass

        base = self.objectives.get(unit.rearm_base_id) if unit.rearm_base_id else None
        stores = base.stores if (base is not None and base.stores is not None) else None
        partial = False

        if stores is not None and "fuel" in stores:
            capacity = self._FUEL_CAPACITY_UNITS.get(unit.unit_class.value, 6.0)
            needed = max(0.0, (100.0 - unit.fuel_pct) / 100.0 * capacity)
            granted = min(needed, stores["fuel"])
            stores["fuel"] = max(0.0, stores["fuel"] - granted)
            if capacity > 0:
                unit.fuel_pct = min(100.0, unit.fuel_pct + (granted / capacity) * 100.0)
            if granted < needed - 1e-6:
                partial = True
        else:
            unit.fuel_pct = 100.0  # unlimited — existing behavior

        if not unit.refuel_only:
            lib = UNIT_TYPE_LIB.get(unit.unit_type, {})
            presets = lib.get("loadout_presets", {})
            # Apply pending loadout change if the player or commander requested one
            if unit.pending_loadout and unit.pending_loadout in presets:
                unit.loadout = unit.pending_loadout
                # Also update weapon_km_override from the new preset
                new_preset = presets[unit.loadout]
                if "weapon_km" in new_preset:
                    unit.weapon_km_override = float(new_preset["weapon_km"])
                else:
                    unit.weapon_km_override = None
            unit.pending_loadout = None  # always clear regardless
            preset = presets.get(unit.loadout, {})
            mags = preset.get("magazines", {})
            if mags:
                if stores is not None:
                    issued: Dict[str, int] = {}
                    for wname, want in mags.items():
                        avail = stores.get(wname)
                        if avail is None:
                            issued[wname] = want  # untracked at this base — unlimited for this weapon
                            continue
                        got = min(want, int(avail))
                        stores[wname] = max(0.0, avail - got)
                        issued[wname] = got
                        if got < want:
                            partial = True
                    unit.magazines = issued
                else:
                    unit.magazines = dict(mags)  # unlimited — existing behavior
        else:
            unit.pending_loadout = None  # clear even on refuel-only stops
        unit.refuel_only = False  # clear flag regardless
        unit.rearm_base_id = None

        # Restore previous mission so the unit resumes without player action.
        # Ground units never change their mission during rearm, so leave it as-is.
        if unit.unit_class != UnitClass.GROUND:
            prev = unit.previous_mission
            if prev is not None:
                prev = prev.model_copy()  # don't mutate the stored object
                prev.status = MissionStatus.EN_ROUTE  # always restart fresh — avoids stale ON_STATION
            unit.mission = prev
            if unit.unit_class == UnitClass.AIR and unit.mission is not None:
                unit.airborne = True  # take off
        unit.previous_mission = None
        unit.waypoints = []
        unit.speed = 0.0

        events = [{
            "type": "rtb_complete",
            "unit_id": unit.id,
            "unit_name": unit.name,
            "side": unit.side.value,
            "tick": None,
        }]
        if partial:
            events.append({
                "type": "partial_rearm",
                "unit_id": unit.id,
                "unit_name": unit.name,
                "side": unit.side.value,
                "tick": None,
            })
        return events

    def _resupply_bases(self) -> None:
        """Trickle-replenish each objective's stores toward its load-time ceiling."""
        hours = self.tick_duration / 3600.0
        for obj in self.objectives.values():
            if not obj.stores:
                continue
            cap_map = self._stores_max.get(obj.id, {})
            rates = obj.resupply_rate or {}
            for key, current in list(obj.stores.items()):
                cap = cap_map.get(key, current)
                if current >= cap:
                    continue
                rate = rates.get(key)
                if rate is None:
                    rate = cap / 48.0 if cap > 0 else 0.0  # default: full refill over ~48 sim-hours
                obj.stores[key] = min(cap, current + rate * hours)

    def _resolve_objective_control(self) -> List[dict]:
        """Flip objective controlling_side when a side holds it uncontested."""
        from .unit import UnitClass

        CAPTURE_RADIUS_KM = 5.0
        events: List[dict] = []

        for obj in self.objectives.values():
            if obj.type.value == "maritime":
                continue  # maritime objectives are not captured by ground forces

            blue_present = any(
                u for u in self.units.values()
                if not u.destroyed
                and u.side.value == "blue"
                and u.unit_class == UnitClass.GROUND
                and haversine(u.lat, u.lon, obj.lat, obj.lon) <= CAPTURE_RADIUS_KM
            )
            red_present = any(
                u for u in self.units.values()
                if not u.destroyed
                and u.side.value == "red"
                and u.unit_class == UnitClass.GROUND
                and haversine(u.lat, u.lon, obj.lat, obj.lon) <= CAPTURE_RADIUS_KM
            )

            new_side: str | None
            if blue_present and not red_present:
                new_side = "blue"
            elif red_present and not blue_present:
                new_side = "red"
            else:
                continue  # contested or nobody present — no change

            if new_side != obj.controlling_side:
                obj.controlling_side = new_side
                if obj.stores:
                    # Partial transfer: half the stock is destroyed/looted in the
                    # fighting, the rest now serves whichever side controls the base.
                    obj.stores = {k: v * 0.5 for k, v in obj.stores.items()}
                events.append({
                    "type": "captured",
                    "objective_id": obj.id,
                    "objective_name": obj.name,
                    "side": new_side,
                    "tick": self.tick_count,
                })

        return events

    def _advance_missiles(self) -> None:
        """Move each in-flight missile one tick toward its target."""
        for missile in self.missiles.values():
            if missile.intercepted or missile.ticks_remaining <= 0:
                continue
            dist_this_tick = missile.speed_kmh * (self.tick_duration / 3600.0)

            if missile.waypoints:
                # Waypoint-guided (AS missiles routed around land)
                remaining = dist_this_tick
                while remaining > 0 and missile.waypoints:
                    wp_lat, wp_lon = missile.waypoints[0]
                    d = haversine(missile.lat, missile.lon, wp_lat, wp_lon)
                    if remaining >= d:
                        missile.lat, missile.lon = wp_lat, wp_lon
                        missile.waypoints.pop(0)
                        remaining -= d
                    else:
                        hdg = bearing(missile.lat, missile.lon, wp_lat, wp_lon)
                        missile.heading = hdg
                        missile.lat, missile.lon = destination(missile.lat, missile.lon, hdg, remaining)
                        remaining = 0
                missile.ticks_remaining = max(0, missile.ticks_remaining - 1)
                if not missile.waypoints:
                    missile.ticks_remaining = 0  # last waypoint was the target
            else:
                # Direct flight (AA, AG, ground direct fire)
                dist_to_target = haversine(missile.lat, missile.lon, missile.target_lat, missile.target_lon)
                if dist_this_tick >= dist_to_target:
                    missile.lat = missile.target_lat
                    missile.lon = missile.target_lon
                    if missile.damage > 0.0:
                        missile.ticks_remaining = 0  # real missile: impact immediately
                    else:
                        # Visual-only (interceptor): freeze at target position, count down
                        missile.ticks_remaining = max(0, missile.ticks_remaining - 1)
                else:
                    hdg = bearing(missile.lat, missile.lon, missile.target_lat, missile.target_lon)
                    missile.heading = hdg
                    missile.lat, missile.lon = destination(missile.lat, missile.lon, hdg, dist_this_tick)
                    missile.ticks_remaining -= 1

    def _process_missile_intercepts(self) -> tuple[List[dict], List[Missile]]:
        """
        Defensive units attempt to shoot down in-flight enemy missiles using the
        same weapon target_class + EFFECTIVENESS system as normal combat.

        Each weapon in a unit's magazine lists which missile_class values it can
        engage via its target_classes field (e.g. camm targets ["air","cruise_missile"]).
        The EFFECTIVENESS table provides a base PK:
            ("sam", "cruise_missile") = 0.80
            ("gun", "cruise_missile") = 0.55
        RCS and speed modifiers scale the final PK continuously.

        Ammo is tracked per named weapon (shortest-range weapon that can reach is
        selected first — minimum-sufficient ammo conservation).

        A visual Missile entity (damage=0) flies from firer to intercept point for
        at least 6 ticks so the launch is visible on the map at all speed settings.
        """
        import uuid as _uuid
        events: List[dict] = []
        new_interceptors: List[Missile] = []
        enemy_of: Dict[str, str] = {"blue": "red", "red": "blue"}

        for missile in list(self.missiles.values()):
            if missile.intercepted or missile.ticks_remaining <= 0:
                continue
            if not missile.missile_class:   # skip generic ground-attack and torpedo missiles
                continue
            # Torpedoes can only be defeated by countermeasures (not modelled yet)
            if missile.missile_class == "torpedo":
                continue
            interceptor_side = enemy_of[missile.side]

            for unit in self.units.values():
                if unit.destroyed or unit.rearming:
                    continue
                if unit.side.value != interceptor_side:
                    continue
                lib = UNIT_TYPE_LIB.get(unit.unit_type, {})

                # Detection gate: can this unit see the inbound missile?
                det_range = missile_detection_range(unit, missile.altitude_m, missile.rcs)
                dist = haversine(unit.lat, unit.lon, missile.lat, missile.lon)
                if dist > det_range:
                    continue

                # ── Select minimum-sufficient named weapon ──────────────────────
                # Pick the shortest-range weapon that (a) targets this missile_class
                # and (b) can physically reach the missile.  Conserves long-range assets.
                selected_key: str = ""
                selected_w: dict = {}
                best_range = float("inf")
                has_named_intercept = False   # any named weapon capable of this missile class

                for wname, count in (unit.magazines or {}).items():
                    if wname not in WEAPON_LIB:
                        continue
                    w = WEAPON_LIB[wname]
                    if missile.missile_class not in w.get("target_classes", []):
                        continue
                    has_named_intercept = True
                    if count == 0:
                        continue                # exhausted
                    if w["range_km"] < dist:
                        continue                # out of range
                    if w["range_km"] < best_range:
                        best_range = w["range_km"]
                        selected_key = wname
                        selected_w = w

                # ── Generic fallback (fighters / legacy units with "aa" ammo) ──
                use_generic = False
                if not selected_key and not has_named_intercept:
                    # No named intercept weapon — fall back to unit-level intercept_capable flag
                    if not lib.get("intercept_capable", False):
                        continue
                    if unit.magazines and unit.magazines.get("aa", -1) == 0:
                        continue
                    gen_range = weapon_range(unit, "air")
                    if dist > gen_range:
                        continue
                    use_generic = True
                elif not selected_key:
                    continue   # has named weapons but none can reach / all exhausted

                # ── Consume ammo ───────────────────────────────────────────────
                if use_generic:
                    if unit.magazines and "aa" in unit.magazines:
                        unit.magazines["aa"] = max(0, unit.magazines["aa"] - 1)
                    weapon_class_for_pk = "sam"   # generic aa = SAM for PK lookup
                    weapon_label = lib.get("loadout_presets", {}).get("aaw", {}).get("label", "SAM Interceptor")
                    speed_kmh = float(lib.get("intercept_missile_speed_kmh", 4500))
                else:
                    unit.magazines[selected_key] = max(0, unit.magazines[selected_key] - 1)
                    weapon_class_for_pk = selected_w.get("weapon_class", "sam")
                    weapon_label = selected_w.get("label", selected_key.upper())
                    speed_kmh = float(selected_w.get("speed_kmh", 4500))

                # ── Create visible interceptor entity ──────────────────────────
                km_per_tick = speed_kmh * (self.tick_duration / 3600.0)
                total_ticks = max(6, math.ceil(dist / km_per_tick))   # ≥6 for visibility
                new_interceptors.append(Missile(
                    id=f"i_{_uuid.uuid4().hex[:8]}",
                    firer_id=unit.id,
                    firer_name=unit.name,
                    target_id=missile.id,      # missile ID — won't match any unit
                    target_name=f"{missile.firer_name} {missile.missile_class}",
                    side=unit.side.value,
                    ammo_type="aa",            # icon key: always "aa" for interceptors
                    missile_class="",           # interceptors themselves aren't targets
                    weapon_label=weapon_label,
                    weapon_variant=selected_key,
                    lat=unit.lat,
                    lon=unit.lon,
                    origin_lat=unit.lat,
                    origin_lon=unit.lon,
                    target_lat=missile.lat,
                    target_lon=missile.lon,
                    heading=bearing(unit.lat, unit.lon, missile.lat, missile.lon),
                    speed_kmh=speed_kmh,
                    altitude_m=9000.0,
                    rcs=0.02,
                    damage=0.0,                # interceptors cause no unit damage
                    ticks_remaining=total_ticks,
                    total_ticks=total_ticks,
                ))

                # ── PK roll using compute_pk ───────────────────────────────────
                if use_generic:
                    # Generic intercept path: no weapon_library entry; use unit intercept_pk
                    # with simple RCS + speed modifiers matching the old formula.
                    base_pk = lib.get("intercept_pk", 0.4)
                    rcs_mod = min(1.5, (missile.rcs / 0.05) ** 0.25)
                    speed_mod = max(0.3, 1.0 - (missile.speed_kmh - 800) / 5000)
                    final_pk = base_pk * rcs_mod * speed_mod
                else:
                    final_pk = compute_pk(
                        selected_w,
                        missile.missile_class,      # target category
                        missile.rcs,
                        missile.speed_kmh,
                        dist,
                    )
                if random.random() < final_pk:
                    missile.intercepted = True
                    events.append({
                        "type": "missile_intercept",
                        "interceptor_id": unit.id,
                        "interceptor_name": unit.name,
                        "firer_id": missile.firer_id,
                        "firer_name": missile.firer_name,
                        "missile_type": missile.ammo_type,
                        "side": unit.side.value,
                        "tick": None,
                    })
                    break   # one kill per inbound missile per tick
        return events, new_interceptors

    def _apply_missile_impacts(self) -> List[dict]:
        """Apply damage for missiles that have reached their targets; remove completed missiles."""
        events: List[dict] = []
        for mid, missile in list(self.missiles.items()):
            if missile.intercepted:
                del self.missiles[mid]
                continue
            if missile.ticks_remaining > 0:
                continue
            # Impact — interceptor missiles (damage=0) targeting other missiles
            # won't find a unit in self.units and are just removed silently.
            target = self.units.get(missile.target_id)
            if target and not target.destroyed and missile.damage > 0:
                target.hp = max(0.0, target.hp - missile.damage)
                from .combat import _apply_damage_state
                ds_event = _apply_damage_state(target)
                if ds_event:
                    events.append(ds_event)
                events.append({
                    "type": "engagement",
                    "attacker_id": missile.firer_id,
                    "attacker_name": missile.firer_name,
                    "target_id": target.id,
                    "target_name": target.name,
                    "damage": missile.damage,
                    "target_hp": target.hp,
                    "target_max_hp": target.max_hp,
                    "tick": None,
                })
                if target.hp <= 0.0:
                    target.destroyed = True
                    target.speed = 0.0
                    target.waypoints = []
                    target.mission = None
                    events.append({
                        "type": "destroyed",
                        "unit_id": target.id,
                        "unit_name": target.name,
                        "side": target.side.value,
                        "tick": None,
                    })

            del self.missiles[mid]
        return events

    def _build_missile_detection(self) -> Dict[str, set]:
        """
        For each side, the set of missile IDs they can see:
        - the firing side always tracks their own missiles
        - the opposing side can see a missile if any of their units can detect it
        """
        detected: Dict[str, set] = {"blue": set(), "red": set()}
        enemy_of: Dict[str, str] = {"blue": "red", "red": "blue"}
        active = [u for u in self.units.values() if not u.destroyed]

        for missile in self.missiles.values():
            if missile.intercepted:
                continue
            # Firing side always knows where their own missiles are
            detected[missile.side].add(missile.id)
            # Enemy side must detect via radar
            e_side = enemy_of[missile.side]
            for scanner in active:
                if scanner.side.value != e_side:
                    continue
                det_range = missile_detection_range(scanner, missile.altitude_m, missile.rcs)
                if haversine(scanner.lat, scanner.lon, missile.lat, missile.lon) <= det_range:
                    detected[e_side].add(missile.id)
                    break
        return detected

    def _advance_unit(self, unit: Unit) -> None:
        if not unit.waypoints:
            return
        if unit.fuel_pct <= 0.0:
            unit.speed = 0.0
            unit.waypoints = []
            return
        wp_lat, wp_lon = unit.waypoints[0]
        dist_to_wp = haversine(unit.lat, unit.lon, wp_lat, wp_lon)
        dist_this_tick = unit.speed * (self.tick_duration / 3600.0)

        if dist_this_tick >= dist_to_wp:
            unit.lat, unit.lon = wp_lat, wp_lon
            unit.waypoints.pop(0)
        else:
            hdg = bearing(unit.lat, unit.lon, wp_lat, wp_lon)
            unit.heading = hdg
            unit.lat, unit.lon = destination(unit.lat, unit.lon, hdg, dist_this_tick)

        # Terrain guard: if the unit has somehow moved onto the wrong domain
        # (e.g. coastline rounding error), snap it back silently.
        if unit.domain == "ground" and not terrain.is_land(unit.lat, unit.lon):
            unit.lat, unit.lon = terrain.snap_to_domain(unit.lat, unit.lon, need_land=True)
        elif unit.domain == "sea_surface" and terrain.is_land(unit.lat, unit.lon):
            unit.lat, unit.lon = terrain.snap_to_domain(unit.lat, unit.lon, need_land=False)

    def assign_mission(
        self,
        unit_id: str,
        mission_type: str,
        objective_id: str | None,
        patrol_lat: float | None = None,
        patrol_lon: float | None = None,
        target_unit_id: str | None = None,
    ) -> bool:
        from .unit import UnitClass
        unit = self.units.get(unit_id)
        if unit is None or unit.destroyed:
            return False
        unit.waypoints = []
        unit.speed = 0.0
        unit.rearming = False  # cancel any in-progress rearm if re-tasked
        unit.rearm_base_id = None
        new_mission = Mission(
            type=MissionType(mission_type),
            objective_id=objective_id,
            patrol_lat=patrol_lat,
            patrol_lon=patrol_lon,
            target_unit_id=target_unit_id,
            status=MissionStatus.EN_ROUTE,
        )
        if MissionType(mission_type) == MissionType.RTB:
            unit.previous_mission = unit.mission  # will be restored after rearm
        else:
            unit.previous_mission = None  # explicit new mission clears the saved one
        unit.mission = new_mission
        # Air units taking off for any non-RTB mission become airborne
        if unit.unit_class == UnitClass.AIR and mission_type != MissionType.RTB:
            unit.airborne = True
        return True

    def _goal_owner_key(self, owner: str) -> Optional[str]:
        """Normalise a goal owner: a coalition name or a known nation id; None if invalid."""
        key = owner.strip().lower()
        if key in self.commanders:
            return key
        return key if self.nations.get(key) else None

    def update_goals(self, owner: str, goals: list) -> bool:
        """Replace all goals of one owner (coalition or nation)."""
        key = self._goal_owner_key(owner)
        if key is None:
            return False
        nation = None if key in self.commanders else key
        parsed = []
        for g in goals:
            g = dict(g)
            g["nation"] = nation
            parsed.append(SideGoal(**g))
        self.goals_by_owner[key] = parsed
        self._refresh_commander_goals()
        return True

    def goals_for_coalition(self, side: str) -> List[SideGoal]:
        """Coalition-wide goals plus the goals of every current member nation."""
        merged = list(self.goals_by_owner.get(side, []))
        for nation_id in self.nations.members(side):
            merged.extend(self.goals_by_owner.get(nation_id, []))
        return merged

    def _refresh_commander_goals(self) -> None:
        # Player/scenario goals plus temporary reactive goals from the side's
        # threat assessment (hold + ISR over a likely invasion target at HIGH+).
        # Reactive goals aren't stored or shown as player goals.
        for side, cmd in self.commanders.items():
            gate = (lambda key, make, side=side:
                    self.decisions.gate(self, side, "indicator_response", key, make))
            cmd.set_goal_objects(self.goals_for_coalition(side)
                                 + self.intent.reactive_goals(side, self.objectives, gate))

    def clear_mission(self, unit_id: str) -> bool:
        unit = self.units.get(unit_id)
        if unit is None:
            return False
        unit.mission = None
        unit.waypoints = []
        unit.speed = 0.0
        return True

    def _objective_state(self, o: Objective) -> Dict[str, Any]:
        d = o.model_dump()
        d["stores_max"] = self._stores_max.get(o.id)
        d["base_quality_effective"] = self._base_quality(o)
        return d

    def get_state(self) -> Dict[str, Any]:
        unit_states = []
        # Embarked battalions are broadcast too (embarked_on set, positioned with
        # their transport) so the UI can list cargo; the map hides them.
        for u in list(self.units.values()) + list(self.embarked.values()):
            d = u.model_dump()
            d["sensor_km"] = sensor_range(u)
            d["weapon_km"] = weapon_range(u)
            d["valid_targets"] = unit_vtargets(u)
            d["loadout_presets"] = list(UNIT_TYPE_LIB.get(u.unit_type, {}).get("loadout_presets", {}).keys())
            # Per-weapon breakdown for the UI weapon-ring selector (sorted longest range first)
            d["weapons"] = sorted(
                [
                    {
                        "key": wname,
                        "label": WEAPON_LIB[wname]["label"],
                        "range_km": WEAPON_LIB[wname]["range_km"],
                        "count": count,
                        "category": WEAPON_LIB[wname].get("category", "ag"),
                        "target_classes": WEAPON_LIB[wname].get("target_classes", []),
                    }
                    for wname, count in (u.magazines or {}).items()
                    if wname in WEAPON_LIB
                ],
                key=lambda x: x["range_km"],
                reverse=True,
            )
            unit_states.append(d)
        return {
            "sim_time": self.sim_time.isoformat(),
            "tick": self.tick_count,
            "running": self.running,
            "units": unit_states,
            "objectives": [self._objective_state(o) for o in self.objectives.values()],
            "events": self._recent_events,
            "intel": {
                # tick_count has already advanced past the tick the picture was built in
                side: self.intel.to_state(side, max(0, self.tick_count - 1), self.tick_duration)
                for side in ("blue", "red")
            },
            "blue_detected": list(self._detection_picture["blue"]),
            "red_detected": list(self._detection_picture["red"]),
            "map": terrain.current_map,
            "constellations": self.space.to_state(self),
            "assessments": {side: self.intent.to_state(side) for side in ("blue", "red")},
            "decisions": self.decisions.to_state(),
            "nations": self.nations.to_state(),
            "goals": {
                side: [g.to_dict() for g in self.goals_for_coalition(side)]
                for side in self.commanders
            },
            "missiles": [m.model_dump() for m in self.missiles.values() if not m.intercepted],
            "blue_detected_missiles": list(self._missile_detection["blue"]),
            "red_detected_missiles": list(self._missile_detection["red"]),
            "tick_duration_s": self.tick_duration,
            "speed_multiplier": self.speed_multiplier,
        }
