from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional
import asyncio
import json
import re

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from engine.simulation import SimulationEngine

SCENARIOS_DIR = Path(__file__).parent.parent / "scenarios"
THEATERS_DIR = SCENARIOS_DIR / "theaters"
DEFAULT_SCENARIO = SCENARIOS_DIR / "baltic_flashpoint.json"
UNIT_TYPES_FILE = Path(__file__).parent / "data" / "unit_types.json"

sim = SimulationEngine()
clients: List[WebSocket] = []
sim_task: Optional[asyncio.Task] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    sim.load_scenario(str(DEFAULT_SCENARIO))
    yield


app = FastAPI(title="Wargame Sim Engine", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


async def broadcast(data: dict) -> None:
    msg = json.dumps(data)
    dead = []
    for ws in clients:
        try:
            await ws.send_text(msg)
        except Exception:
            dead.append(ws)
    for ws in dead:
        clients.remove(ws)


async def _run_sim() -> None:
    while sim.running:
        sim.tick()
        await broadcast(sim.get_state())
        interval = sim.tick_duration / sim.speed_multiplier
        await asyncio.sleep(max(0.05, interval))


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    clients.append(websocket)
    await websocket.send_text(json.dumps(sim.get_state()))
    try:
        while True:
            raw = await websocket.receive_text()
            msg = json.loads(raw)
            action = msg.get("type")

            if action == "assign_mission":
                sim.assign_mission(
                    msg["unit_id"],
                    msg["mission_type"],
                    msg.get("objective_id"),
                    msg.get("patrol_lat"),
                    msg.get("patrol_lon"),
                    msg.get("target_unit_id"),
                )
                await broadcast(sim.get_state())

            elif action == "clear_mission":
                sim.clear_mission(msg["unit_id"])
                await broadcast(sim.get_state())

    except WebSocketDisconnect:
        if websocket in clients:
            clients.remove(websocket)


class SimControl(BaseModel):
    speed: Optional[float] = None


@app.post("/sim/start")
async def start_sim(control: SimControl = SimControl()) -> dict:
    global sim_task
    if control.speed is not None:
        sim.speed_multiplier = control.speed
        sim.tick_duration = float(control.speed)  # tick covers speed sim-seconds → interval = 1s
    sim.decisions.paused_for_decision = False
    if not sim.running:
        sim.running = True
        sim_task = asyncio.create_task(_run_sim())
    return {"status": "running", "speed": sim.speed_multiplier}


@app.post("/sim/pause")
async def pause_sim() -> dict:
    sim.running = False
    if sim_task:
        sim_task.cancel()
    await broadcast(sim.get_state())
    return {"status": "paused"}


@app.post("/sim/speed/{multiplier}")
async def set_speed(multiplier: float) -> dict:
    multiplier = max(1.0, multiplier)
    sim.speed_multiplier = multiplier
    sim.tick_duration = multiplier  # tick covers `multiplier` sim-seconds → interval = 1s always
    return {"speed": sim.speed_multiplier}


@app.get("/state")
async def get_state() -> dict:
    return sim.get_state()


# ── Scenario builder endpoints ────────────────────────────────────────────────

@app.get("/unit-types")
async def get_unit_types() -> dict:
    """Return the full unit type capability library (omits _comment and weapon_library)."""
    with open(UNIT_TYPES_FILE) as f:
        data = json.load(f)
    return {k: v for k, v in data.items() if not k.startswith("_") and k != "weapon_library"}


@app.get("/weapon_library")
async def get_weapon_library() -> dict:
    """Return the named weapon library (key → specs with range_km, speed_kmh, etc.)."""
    with open(UNIT_TYPES_FILE) as f:
        data = json.load(f)
    return data.get("weapon_library", {})


@app.get("/scenarios")
async def list_scenarios() -> list:
    """List all scenario JSON files available on disk."""
    return sorted(p.name for p in SCENARIOS_DIR.glob("*.json"))


@app.get("/scenarios/{name}")
async def get_scenario(name: str) -> dict:
    """Load and return a scenario file by name."""
    safe = re.sub(r"[^a-zA-Z0-9_\-.]", "_", name)
    path = SCENARIOS_DIR / safe
    if not path.exists() or path.suffix != ".json":
        raise HTTPException(status_code=404, detail="Scenario not found")
    with open(path) as f:
        return json.load(f)


@app.post("/scenarios/{name}")
async def save_scenario(name: str, data: dict) -> dict:
    """Save a scenario dict to disk. Filename is sanitized."""
    # Allow dots so that a name already ending in .json is preserved correctly
    safe = re.sub(r"[^a-zA-Z0-9_\-.]", "_", name)
    if not safe.endswith(".json"):
        safe += ".json"
    with open(SCENARIOS_DIR / safe, "w") as f:
        json.dump(data, f, indent=2)
    return {"saved": safe}


# ── Theater template endpoints ────────────────────────────────────────────────

@app.get("/theaters")
async def list_theaters() -> list:
    """Return metadata (id, name, description) for all available theater templates."""
    result = []
    for p in sorted(THEATERS_DIR.glob("*.json")):
        with open(p) as f:
            data = json.load(f)
        result.append({
            "id": data.get("id", p.stem),
            "name": data.get("name", p.stem),
            "description": data.get("description", ""),
            "map": data.get("map", "earth"),
        })
    return result


@app.get("/theaters/{theater_id}")
async def get_theater(theater_id: str) -> dict:
    """Return a full theater template including objectives."""
    safe = re.sub(r"[^a-zA-Z0-9_\-]", "_", theater_id)
    path = THEATERS_DIR / f"{safe}.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Theater not found")
    with open(path) as f:
        return json.load(f)


# ── Map endpoints (real Earth vs fictional maps) ─────────────────────────────

@app.get("/maps")
async def list_maps() -> list:
    """Available map ids: "earth" (real coastline) plus fictional maps."""
    from engine import terrain
    return terrain.available_maps()


@app.get("/maps/{map_id}")
async def get_map(map_id: str) -> dict:
    """A fictional map's land GeoJSON (with id/name/bounds/center/zoom) for
    the frontend to draw. "earth" has no file — the basemap already shows it."""
    from engine import terrain
    path = terrain.map_path(map_id)
    if path is None:
        raise HTTPException(status_code=404, detail="Map not found")
    with open(path) as f:
        return json.load(f)


# ── Territory boundary overlay ────────────────────────────────────────────────

@app.get("/territories")
async def get_territories(map: Optional[str] = None) -> dict:
    """
    Return 12nm territorial-sea and 200nm EEZ polygons (offshore only, land
    excluded) as a single GeoJSON FeatureCollection, tagged by
    properties.zone ("territorial" | "eez") alongside properties.name.
    Landlocked countries produce no "eez" feature. The frontend colours each
    zone by coalition based on its own objective/coalition state, and styles
    the two zones differently (territorial = narrower/more opaque band, eez =
    wider/lighter wash). Routing code uses the full land+sea territory (air)
    or the EEZ (naval) internally; this endpoint is display-only.

    `?map=<id>` returns zones for another map (e.g. the builder previewing a
    fictional theater) without disturbing the running sim: the switch and
    switch-back happen synchronously (no await in between), and per-map
    caching keeps both cheap after first use.
    """
    from engine import terrain as t

    previous = t.current_map
    try:
        t.set_map(map or previous)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    try:
        return _territories_fc(t)
    finally:
        t.set_map(previous)


def _territories_fc(t) -> dict:
    from shapely.geometry import mapping as shapely_mapping

    t._load_countries()
    features = []
    # EEZ features first so they render underneath the narrower, more opaque
    # 12nm territorial band drawn on top of them (both share one fill/line
    # layer pair on the frontend; render order follows feature order here).
    for i, poly in enumerate(t._c_eez_polys):
        if poly.is_empty:
            continue
        features.append({
            "type": "Feature",
            "geometry": shapely_mapping(poly),
            "properties": {"name": t._c_eez_names[i], "zone": "eez"},
        })
    for i, poly in enumerate(t._c_sea_polys):
        if poly.is_empty:
            continue
        features.append({
            "type": "Feature",
            "geometry": shapely_mapping(poly),
            "properties": {"name": t._c_names[i], "zone": "territorial"},
        })
    return {"type": "FeatureCollection", "features": features}


# ── Commander goals endpoints ─────────────────────────────────────────────────

@app.get("/goals")
async def get_goals() -> dict:
    """Current goals per coalition (merged: coalition-wide + member nations', each tagged with `nation`)."""
    return {side: [g.to_dict() for g in sim.goals_for_coalition(side)] for side in sim.commanders}


class GoalsRequest(BaseModel):
    goals: list  # list of SideGoal dicts


@app.post("/goals/{owner}")
async def set_goals(owner: str, req: GoalsRequest) -> dict:
    """Replace all goals of one owner: a coalition ("blue"/"red") or a nation id."""
    if not sim.update_goals(owner, req.goals):
        raise HTTPException(status_code=400, detail="owner must be 'blue', 'red' or a known nation id")
    await broadcast(sim.get_state())
    key = owner.strip().lower()
    return {"owner": key, "goals": [g.to_dict() for g in sim.goals_by_owner.get(key, [])]}


class LoadoutRequest(BaseModel):
    loadout: str


@app.post("/unit/{unit_id}/loadout")
async def set_pending_loadout(unit_id: str, req: LoadoutRequest) -> dict:
    """Set the loadout to apply when the unit next completes a rearm cycle."""
    unit = sim.units.get(unit_id)
    if unit is None:
        raise HTTPException(status_code=404, detail="Unit not found")
    unit.pending_loadout = req.loadout
    await broadcast(sim.get_state())
    return {"unit_id": unit_id, "pending_loadout": req.loadout}


# ── Nations endpoints (Shared Foundation) ────────────────────────────────────

@app.get("/nations")
async def get_nations() -> dict:
    """Every known nation and its current coalition ("blue" | "red" | null)."""
    return sim.nations.to_state()


class CoalitionRequest(BaseModel):
    coalition: Optional[str] = None  # "blue" | "red" | null (neutral)


@app.post("/nations/{nation_id}/coalition")
async def set_nation_coalition(nation_id: str, req: CoalitionRequest) -> dict:
    """Move a nation to another coalition (or neutral). Its units switch side."""
    try:
        events = sim.set_nation_coalition(nation_id, req.coalition)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    await broadcast(sim.get_state())
    return {"nation": nation_id.lower(), "coalition": req.coalition, "events": events}


# ── Relations endpoints (Shared Foundation — data only) ─────────────────────

def _nation_ids(csv: Optional[str]) -> List[str]:
    if not csv:
        return sim.relations.nations()
    ids = [n.strip().lower() for n in csv.split(",") if n.strip()]
    unknown = [n for n in ids if sim.nations.get(n) is None]
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown nation(s): {', '.join(unknown)}")
    return ids


@app.get("/relations")
async def get_relations(nations: Optional[str] = None) -> dict:
    """Directed opinion matrix {a: {b: how a views b}} and public reputations.
    `?nations=estonia,russia` limits to those nations."""
    ids = _nation_ids(nations)
    return {"opinion": sim.relations.matrix(ids), "reputation": sim.relations.reputations(ids)}


@app.get("/relations/log")
async def get_relations_log(since_tick: int = 0) -> list:
    """Every opinion/reputation change since `since_tick` (oldest first)."""
    return [e for e in sim.relations.log if e["tick"] >= since_tick]


class OpinionAdjust(BaseModel):
    from_nation: str
    to_nation: str
    delta: float
    reason: str = "manual"
    mutual: bool = False


@app.post("/relations/opinion")
async def adjust_opinion(req: OpinionAdjust) -> dict:
    """Manual/debug adjustment of how one nation views another."""
    _nation_ids(f"{req.from_nation},{req.to_nation}")
    value = sim.relations.adjust_opinion(req.from_nation, req.to_nation, req.delta,
                                         req.reason, sim.tick_count, mutual=req.mutual)
    return {"from": req.from_nation.lower(), "to": req.to_nation.lower(), "value": value}


class ReputationAdjust(BaseModel):
    nation: str
    kind: str
    delta: float
    reason: str = "manual"


@app.post("/relations/reputation")
async def adjust_reputation(req: ReputationAdjust) -> dict:
    """Manual/debug adjustment of a nation's public reputation."""
    _nation_ids(req.nation)
    try:
        value = sim.relations.adjust_reputation(req.nation, req.kind, req.delta, req.reason, sim.tick_count)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"nation": req.nation.lower(), "kind": req.kind, "value": value}


# ── Setup advisor (B1, first step: suggested goals) ──────────────────────────

class GoalSuggestRequest(BaseModel):
    side: str
    stance: str = "defensive"          # defensive | balanced | offensive
    objectives: list
    coalitions: dict = {}
    units: list = []
    map: Optional[str] = None          # "earth" (default) or a fictional map id


@app.post("/advisor/goals")
async def advisor_goals(req: GoalSuggestRequest) -> dict:
    """Suggest a goal set for a side from the scenario being built (objectives,
    coalitions, placed units). Returns {goals: {owner: [...]}, rationale: [...]}."""
    from engine.advisor import suggest_goals
    from engine import terrain as t
    if req.side not in ("blue", "red"):
        raise HTTPException(status_code=400, detail="side must be 'blue' or 'red'")
    # Land-reachability needs the scenario's map; switch and restore synchronously
    # (no await in between) so a running sim is undisturbed.
    previous = t.current_map
    try:
        t.set_map(req.map or "earth")
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    try:
        goals, why = suggest_goals(req.side, req.stance, req.objectives, req.coalitions, req.units)
    finally:
        t.set_map(previous)
    return {"goals": goals, "rationale": why}


# ── Delegation / decisions (clash phase) ─────────────────────────────────────

@app.get("/decisions")
async def get_decisions() -> dict:
    """Pending decisions for human sides, delegation policy and recent history."""
    return sim.decisions.to_state()


class DecisionAnswer(BaseModel):
    option: str


@app.post("/decisions/{decision_id}")
async def answer_decision(decision_id: str, req: DecisionAnswer) -> dict:
    try:
        res = sim.decisions.resolve(sim, decision_id, req.option)
    except KeyError:
        raise HTTPException(status_code=404, detail="Decision not found (already answered or timed out)")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    await broadcast(sim.get_state())
    return res


class DelegationRequest(BaseModel):
    human: Optional[bool] = None
    auto_pause: Optional[bool] = None
    levels: Optional[dict] = None     # {category: ask|ask_major|inform|auto}


@app.post("/delegation/{side}")
async def set_delegation(side: str, req: DelegationRequest) -> dict:
    if side not in ("blue", "red"):
        raise HTTPException(status_code=400, detail="side must be 'blue' or 'red'")
    sim.decisions.configure(side, req.human, req.levels, req.auto_pause)
    await broadcast(sim.get_state())
    return sim.decisions.to_state()["policy"][side]


class LoadRequest(BaseModel):
    scenario: str


@app.post("/sim/load")
async def load_scenario(req: LoadRequest) -> dict:
    """Stop the sim and reload it with a different scenario file."""
    global sim_task
    sim.running = False
    if sim_task:
        sim_task.cancel()
        sim_task = None
    safe = re.sub(r"[^a-zA-Z0-9_\-.]", "_", req.scenario)
    path = SCENARIOS_DIR / safe
    if not path.exists():
        raise HTTPException(status_code=404, detail="Scenario not found")
    sim.load_scenario(str(path))
    await broadcast(sim.get_state())
    return {"loaded": safe}
