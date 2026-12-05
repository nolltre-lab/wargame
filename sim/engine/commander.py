from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

from .unit import Unit, Mission, MissionType, MissionStatus, UnitClass
from .objective import Objective
from .geo import haversine
from .combat import UNIT_TYPE_LIB, count_for_ammo_class
from . import ai as _ai_module
from . import terrain
from . import transport as _transport

REEVAL_INTERVAL = 5  # ticks between commander re-evaluations

# Enemy unit within this km of a goal's objective counts as "under pressure".
# When an objective is under pressure the commander adds 1 extra air slot.
OBJECTIVE_PRESSURE_RADIUS_KM = 80.0
PRESSURE_TRACK_MAX_AGE_MIN = 60.0

# Default unit allocations when the goal spec omits a count.
_DEFAULTS: Dict[str, Dict[str, int]] = {
    "hold":      {"ground_count": 1, "air_count": 2, "naval_count": 0},
    "capture":   {"ground_count": 2, "air_count": 1, "naval_count": 0},
    "intercept": {"ground_count": 0, "air_count": 2, "naval_count": 0},
    "patrol":    {"ground_count": 0, "air_count": 2, "naval_count": 1},
    "strike":    {"ground_count": 0, "air_count": 2, "naval_count": 1},
    # ISR coverage over an objective/area — filled only by surveillance assets
    # (AEW, MPA, SIGINT aircraft, ISR drones), which are kept out of every other goal.
    "surveil":   {"ground_count": 0, "air_count": 1, "naval_count": 0},
}


def _is_isr(unit: Unit) -> bool:
    return bool(UNIT_TYPE_LIB.get(unit.unit_type, {}).get("is_surveillance", False))


@dataclass
class SideGoal:
    type: str                       # "hold" | "capture" | "intercept" | "patrol" | "strike" | "surveil"
    priority: int = 1
    objective_id: Optional[str] = None
    area_lat: Optional[float] = None
    area_lon: Optional[float] = None
    ground_count: Optional[int] = None  # None → use _DEFAULTS for this goal type
    air_count: Optional[int] = None
    naval_count: Optional[int] = None
    nation: Optional[str] = None        # owning nation; None = coalition-wide goal (legacy)

    def effective_ground(self) -> int:
        return self.ground_count if self.ground_count is not None else _DEFAULTS.get(self.type, {}).get("ground_count", 0)

    def effective_air(self) -> int:
        return self.air_count if self.air_count is not None else _DEFAULTS.get(self.type, {}).get("air_count", 0)

    def effective_naval(self) -> int:
        return self.naval_count if self.naval_count is not None else _DEFAULTS.get(self.type, {}).get("naval_count", 0)

    def to_dict(self) -> dict:
        """Serialise with effective (default-resolved) counts for the frontend."""
        return {
            "type": self.type,
            "priority": self.priority,
            "objective_id": self.objective_id,
            "area_lat": self.area_lat,
            "area_lon": self.area_lon,
            "ground_count": self.effective_ground(),
            "air_count": self.effective_air(),
            "naval_count": self.effective_naval(),
            "nation": self.nation,
        }


def _set_pending_loadout_for_class(unit: Unit, ammo_class: str) -> None:
    """
    Set unit.pending_loadout to the preset that carries the most rounds of
    ammo_class (e.g. "as" for anti-ship, "aa" for air superiority).
    Handles both named weapon keys (via count_for_ammo_class) and legacy aa/ag/as keys.
    Does NOT change the current loadout — takes effect at next rearm.
    """
    presets = UNIT_TYPE_LIB.get(unit.unit_type, {}).get("loadout_presets", {})
    if len(presets) < 2:
        return
    best = max(presets, key=lambda k: count_for_ammo_class(presets[k].get("magazines", {}), ammo_class))
    if count_for_ammo_class(presets[best].get("magazines", {}), ammo_class) > 0:
        unit.pending_loadout = best


class Commander:
    def __init__(self, side: str) -> None:
        self.side = side
        self.goals: List[SideGoal] = []
        # This side's intel picture (engine/intel.py), set by the engine before
        # each evaluation; None = use ground truth (standalone/tests).
        self.tracks: Optional[dict] = None
        self.tick: int = 0
        self.tick_s: float = 60.0

    def set_goals(self, raw: List[dict]) -> None:
        self.goals = [SideGoal(**g) for g in raw]

    def set_goal_objects(self, goals: List[SideGoal]) -> None:
        """Engine-supplied merged view: this coalition's own goals plus every
        member nation's goals (rebuilt each evaluation, so goals follow a
        nation that changes coalition)."""
        self.goals = list(goals)

    # ── Goal–mission matching ─────────────────────────────────────────────────

    def _serves_goal(self, unit: Unit, goal: SideGoal) -> bool:
        """True if the unit's current mission is already contributing to this goal."""
        m = unit.mission
        if m is None or m.type == MissionType.RTB:
            return False
        # Ownership: a unit counts toward a nation's goal if it was assigned for
        # that nation, or (no recorded owner) belongs to that nation. Toward a
        # coalition-wide goal it counts unless it was assigned for a nation.
        owner = m.goal_owner
        if goal.nation is None:
            if owner is not None and owner != self.side:
                return False
        elif not (owner == goal.nation or (owner is None and unit.nation == goal.nation)):
            return False
        t = goal.type
        uc = unit.unit_class

        if t == "hold":
            if uc == UnitClass.GROUND:
                return m.type == MissionType.DEFEND and m.objective_id == goal.objective_id
            if uc == UnitClass.AIR:
                return m.type == MissionType.PATROL and m.objective_id == goal.objective_id
        elif t == "capture":
            if uc == UnitClass.GROUND:
                return m.type == MissionType.SECURE and m.objective_id == goal.objective_id
            if uc == UnitClass.AIR:
                return m.type == MissionType.PATROL and m.objective_id == goal.objective_id
        elif t == "intercept":
            if uc == UnitClass.AIR:
                return m.type == MissionType.INTERCEPT
        elif t == "patrol":
            return m.type in (MissionType.AREA_PATROL, MissionType.ESCORT)
        elif t == "surveil":
            return uc == UnitClass.AIR and _is_isr(unit) and m.type in (MissionType.AREA_PATROL, MissionType.PATROL)
        elif t == "strike":
            if uc == UnitClass.AIR:
                return m.type == MissionType.INTERCEPT
            if uc == UnitClass.NAVAL:
                return m.type in (MissionType.PATROL, MissionType.INTERCEPT)
        return False

    def _objective_under_pressure(
        self,
        goal: SideGoal,
        units: Dict[str, Unit],
        objectives: Dict[str, Objective],
    ) -> bool:
        """
        True when a known enemy is within OBJECTIVE_PRESSURE_RADIUS_KM of this
        goal's objective.  Triggers an extra air-unit allocation in evaluate().
        "Known" = in this side's intel picture (a track seen within
        PRESSURE_TRACK_MAX_AGE_MIN), not ground truth — when the engine supplies
        the picture. Without one (standalone use) it falls back to truth.
        """
        if not goal.objective_id:
            return False
        obj = objectives.get(goal.objective_id)
        if obj is None:
            return False
        if self.tracks is not None:
            max_age = PRESSURE_TRACK_MAX_AGE_MIN * 60.0 / max(1.0, self.tick_s)
            return any(
                not tr.destroyed and self.tick - tr.last_seen_tick <= max_age
                and haversine(tr.lat, tr.lon, obj.lat, obj.lon) <= OBJECTIVE_PRESSURE_RADIUS_KM
                for tr in self.tracks.values()
            )
        enemy_side = "red" if self.side == "blue" else "blue"
        return any(
            u for u in units.values()
            if not u.destroyed
            and u.side.value == enemy_side
            and haversine(u.lat, u.lon, obj.lat, obj.lon) <= OBJECTIVE_PRESSURE_RADIUS_KM
        )

    def _serves_any_goal(self, unit: Unit) -> bool:
        return any(self._serves_goal(unit, g) for g in self.goals)

    def _is_reassignable(self, unit: Unit) -> bool:
        """Commander may redirect this unit (not in critical single-use state)."""
        if unit.destroyed or unit.rearming or unit.awaiting_loadout or unit.side.value != self.side:
            return False
        # Transports only do lifts (engine/transport.py); battalions mid-lift stay on it.
        if _transport.is_transport(unit) or unit.lift_id or unit.embarked_on:
            return False
        # RTB and ESCORT are sticky — don't override a unit heading home or on explicit escort.
        if unit.mission is not None and unit.mission.type in (MissionType.RTB, MissionType.ESCORT):
            return False
        return True

    # ── Mission factory ───────────────────────────────────────────────────────

    def _make_mission(
        self, unit: Unit, goal: SideGoal, objectives: Dict[str, Objective]
    ) -> Optional[Mission]:
        m = self._make_mission_inner(unit, goal, objectives)
        if m is not None:
            m.goal_owner = goal.nation or self.side
        return m

    def _make_mission_inner(
        self, unit: Unit, goal: SideGoal, objectives: Dict[str, Objective]
    ) -> Optional[Mission]:
        t = goal.type
        uc = unit.unit_class

        if t in ("hold", "capture"):
            if uc == UnitClass.GROUND:
                mtype = MissionType.DEFEND if t == "hold" else MissionType.SECURE
                return Mission(type=mtype, objective_id=goal.objective_id, status=MissionStatus.EN_ROUTE)
            if uc == UnitClass.AIR:
                # Air provides CAP/cover over the objective for both hold and capture
                if goal.objective_id:
                    return Mission(type=MissionType.PATROL, objective_id=goal.objective_id, status=MissionStatus.EN_ROUTE)
                if goal.area_lat is not None and goal.area_lon is not None:
                    return Mission(type=MissionType.AREA_PATROL, patrol_lat=goal.area_lat, patrol_lon=goal.area_lon, status=MissionStatus.EN_ROUTE)

        elif t == "intercept":
            if uc == UnitClass.AIR:
                # Loadout determines which target class is hunted — no loadout override here.
                return Mission(type=MissionType.INTERCEPT, status=MissionStatus.EN_ROUTE)

        elif t in ("patrol", "surveil"):
            if t == "surveil" and not (uc == UnitClass.AIR and _is_isr(unit)):
                return None
            plat = goal.area_lat
            plon = goal.area_lon
            if plat is None and goal.objective_id:
                obj = objectives.get(goal.objective_id)
                if obj:
                    plat, plon = obj.lat, obj.lon
            if plat is not None and plon is not None:
                return Mission(type=MissionType.AREA_PATROL, patrol_lat=plat, patrol_lon=plon, status=MissionStatus.EN_ROUTE)

        elif t == "strike":
            if uc == UnitClass.AIR:
                # Strike is an intercept mission; loadout drives whether the unit hunts
                # ships, ground targets, or air — commander does not override loadout choice.
                return Mission(type=MissionType.INTERCEPT, status=MissionStatus.EN_ROUTE)
            if uc == UnitClass.NAVAL:
                return Mission(type=MissionType.PATROL, objective_id=goal.objective_id, status=MissionStatus.EN_ROUTE)

        return None

    # ── Main evaluation loop ──────────────────────────────────────────────────

    def evaluate(
        self,
        units: Dict[str, Unit],
        objectives: Dict[str, Objective],
        tick: int,
    ) -> List[dict]:
        if tick % REEVAL_INTERVAL != 0 or not self.goals:
            return []

        events: List[dict] = []
        friendly = [u for u in units.values() if u.side.value == self.side and not u.destroyed]

        # Two passes. Pass 1: coalition-wide goals draw from any member's units;
        # a nation's goals draw only from that nation's own units (sovereign
        # forces serve their own nation first). Pass 2: nation goals still
        # short are topped up from allies' units with no duty of their own.
        # Scenarios with only coalition goals never reach pass 2 (legacy behaviour).
        for pass_no in (1, 2):
            for goal in sorted(self.goals, key=lambda g: g.priority):
                if pass_no == 2 and goal.nation is None:
                    continue
                serving = [u for u in friendly if self._serves_goal(u, goal)]
                ground_gap = goal.effective_ground() - sum(1 for u in serving if u.unit_class == UnitClass.GROUND)
                air_gap    = goal.effective_air()    - sum(1 for u in serving if u.unit_class == UnitClass.AIR)
                naval_gap  = goal.effective_naval()  - sum(1 for u in serving if u.unit_class == UnitClass.NAVAL)

                # Threat priority: when an enemy force is near the objective, send one
                # extra air unit as emergency reinforcement even if the slot looks filled.
                if pass_no == 1 and self._objective_under_pressure(goal, units, objectives):
                    air_gap = max(air_gap, 1)

                if ground_gap <= 0 and air_gap <= 0 and naval_gap <= 0:
                    continue

                # Distance reference for sorting candidates
                ref_lat: Optional[float] = goal.area_lat
                ref_lon: Optional[float] = goal.area_lon
                if ref_lat is None and goal.objective_id:
                    obj = objectives.get(goal.objective_id)
                    if obj:
                        ref_lat, ref_lon = obj.lat, obj.lon

                def dist_to_ref(u: Unit) -> float:
                    if ref_lat is None:
                        return 0.0
                    return haversine(u.lat, u.lon, ref_lat, ref_lon)

                # Units not already serving any goal — first pick goes to higher-priority goals
                available = [u for u in friendly if self._is_reassignable(u) and not self._serves_any_goal(u)]
                if pass_no == 1 and goal.nation is not None:
                    available = [u for u in available if u.nation == goal.nation]

                obj_name: Optional[str] = None
                if goal.objective_id:
                    obj_r = objectives.get(goal.objective_id)
                    if obj_r:
                        obj_name = obj_r.name

                def assign_class(uc: UnitClass, gap: int) -> None:
                    nonlocal available
                    if gap <= 0:
                        return
                    candidates = sorted([u for u in available if u.unit_class == uc], key=dist_to_ref)
                    # Ground goals (hold/capture) need manoeuvre battalions — not
                    # emplaced air-defence batteries or units that can't move.
                    if uc == UnitClass.GROUND:
                        candidates = [u for u in candidates if u.max_speed > 0
                                      and not UNIT_TYPE_LIB.get(u.unit_type, {}).get("intercept_capable", False)]
                    # Ground units can only take objectives across water if the side has
                    # a transport that could carry them; those sort after units that can walk.
                    if uc == UnitClass.GROUND and goal.objective_id in objectives:
                        gobj = objectives[goal.objective_id]
                        walk = [u for u in candidates if terrain.same_landmass(u.lat, u.lon, gobj.lat, gobj.lon)]
                        eta = {u.id: _transport.best_lift_hours(units, u, gobj, objectives)
                               for u in candidates if u not in walk}
                        lift = sorted((u for u in candidates if eta.get(u.id) is not None),
                                      key=lambda u: eta[u.id])  # fastest delivery first
                        candidates = walk + lift
                    if uc == UnitClass.AIR:
                        candidates = [u for u in candidates if u.airborne]
                        # ISR assets serve only surveil goals; only ISR assets serve them
                        candidates = [u for u in candidates if _is_isr(u) == (goal.type == "surveil")]
                    # Skip units that don't have enough fuel to reach the goal and RTB.
                    # RTB-capable aircraft need sufficient margin; others (ground, naval)
                    # don't burn fuel quickly enough to worry at this granularity.
                    if ref_lat is not None and uc == UnitClass.AIR:
                        candidates = [
                            u for u in candidates
                            if u.fuel_pct >= _ai_module.fuel_roundtrip_pct(
                                u, ref_lat, ref_lon, objectives
                            )
                        ]
                    for unit in candidates[:gap]:
                        new_m = self._make_mission(unit, goal, objectives)
                        if new_m is None:
                            continue
                        unit.mission = new_m
                        unit.waypoints = []
                        unit.speed = 0.0
                        available = [u for u in available if u.id != unit.id]
                        events.append({
                            "type": "commander_assign",
                            "unit_id": unit.id,
                            "unit_name": unit.name,
                            "mission": new_m.type.value,
                            "goal_type": goal.type,
                            "objective": obj_name or goal.type,
                            "side": self.side,
                            "nation": goal.nation,
                            "tick": None,
                        })

                assign_class(UnitClass.GROUND, ground_gap)
                assign_class(UnitClass.AIR, air_gap)
                assign_class(UnitClass.NAVAL, naval_gap)

        # Suggest loadout for units in the selection window.
        # Commander picks based on highest-priority goal gap; player override (pending_loadout
        # already set) takes precedence — we only fill in when no selection has been made yet.
        waiting = [u for u in friendly if u.awaiting_loadout and not u.pending_loadout]
        if waiting:
            ammo = self._ammo_class_for_top_goal_gap(units)
            if ammo:
                for wu in waiting:
                    _set_pending_loadout_for_class(wu, ammo)

        return events

    # ── Loadout suggestion ────────────────────────────────────────────────────

    def _ammo_class_for_top_goal_gap(self, units: Dict[str, Unit]) -> Optional[str]:
        """
        Return the ammo class most needed by the highest-priority unfilled air goal.
        Excludes units currently in the selection window from 'already serving' counts
        so their pending slot is counted as a genuine gap.
        """
        _GOAL_AMMO: Dict[str, str] = {"strike": "as", "intercept": "aa", "capture": "ag"}
        active_friendly = [
            u for u in units.values()
            if u.side.value == self.side and not u.destroyed
            and not u.awaiting_loadout and not u.rearming
        ]
        for goal in sorted(self.goals, key=lambda g: g.priority):
            serving_air = sum(
                1 for u in active_friendly
                if u.unit_class == UnitClass.AIR and self._serves_goal(u, goal)
            )
            if serving_air < goal.effective_air():
                ammo = _GOAL_AMMO.get(goal.type)
                if ammo:
                    return ammo
        return None
