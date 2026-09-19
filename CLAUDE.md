# Wargame Simulation

Autonomous military simulation where sides pursue high-level goals without player micro-management. Player defines scenarios and goals; AI handles all tactical execution. Focus is on emergent outcomes, not RTS-style unit control.

## Architecture

```
wargame/
├── sim/                   # Python FastAPI backend
│   ├── main.py            # WebSocket server + REST endpoints
│   ├── requirements.txt
│   └── engine/
│       ├── simulation.py  # Tick engine (60s ticks, adjustable speed)
│       ├── unit.py        # Unit model (hp, mission, waypoints, destroyed)
│       ├── combat.py      # Detection + engagement resolution
│       ├── ai.py          # Mission execution AI (waypoint/patrol logic)
│       ├── objective.py   # Objective model
│       └── geo.py         # Haversine, bearing, destination
├── scenarios/
│   └── baltic_flashpoint.json   # NATO vs Russia / Estonia. 10 units, 9 objectives
└── ui/                    # React + Vite + TypeScript frontend
    └── src/
        ├── App.tsx
        ├── components/
        │   ├── MapView.tsx     # MapLibre GL + milsymbol NATO markers
        │   ├── UnitPanel.tsx   # Selected unit details + mission assignment
        │   └── EventLog.tsx    # Combat event feed
        ├── hooks/useSimSocket.ts
        ├── store/simStore.ts   # Zustand
        └── types/index.ts
```

## Running

```bash
# Backend (from sim/)
pip install -r requirements.txt
uvicorn main:app --reload

# Frontend (from ui/)
npm install
npm run dev
```

Backend: http://localhost:8000  
Frontend: http://localhost:5173

## Design Principles

- **Battalion minimum**: Ground forces are never controlled below battalion level
- **Goal-oriented**: Units receive goals ("protect X", "capture Y"), not move orders
- **No micro-management**: Player sets scenario goals; AI decomposes and executes
- **Learning**: Units and teams accumulate experience across runs of the same scenario

## Development Roadmap

Status markers: ✅ done · 🔄 in progress · ⬜ not started

---

### Phase 1 — Combat + Detection ✅

- [x] Unit type library (26 types, open-source data: sensor_km, weapon_km, attack_per_tick, max_speed_kmh)
- [x] HP, damage, destruction — units persist as `destroyed: true` for UI and future learning
- [x] Two-phase combat resolution per tick (collect attacks → apply simultaneously, no iteration bias)
- [x] Goal-oriented unit AI: secure, defend, patrol, intercept missions
- [x] WebSocket tick broadcast; Zustand store on frontend
- [x] MapLibre GL map with milsymbol NATO icons as GeoJSON symbol layers (pixel-exact positioning)
- [x] Toggleable sensor rings (air: forward cone; ground/naval: circle) and weapon rings
- [x] Missile shot animation (colour-coded by engagement type) → replaced by entity-based missile rendering
- [x] Event log feed (engagements + kills)
- [x] `./start.sh` one-shot launcher with stale-process cleanup
- [x] Baltic flashpoint scenario (10 units, 9 objectives, NATO vs Russia/Estonia)
- [x] Git repo initialised
- [x] Terrain-aware routing — global land/water model from real coastline data (Natural Earth 10m); ground units route around water, naval units route around land, via grid A* fallback when the direct line crosses the wrong domain; works on any theater, not just the Baltic
- [x] Objective capture — controlling side flips when ground unit holds objective uncontested; capture event in log
- [x] Scenario builder — place units on map per coalition, save/load/play
- [x] Theater base maps — Baltic Sea template (29 objectives); `/theaters` endpoints; map flies to theater on select

---

### Phase 2 — Autonomous Commander AI 🔄

- [x] **Air unit initial state** — `airborne` field on Unit; ground units wait for tasking; airborne units auto-fly a holding orbit when no mission active; builder snaps ground units to nearest airfield/base; builder toggle per unit
- [x] **Area patrol (non-targeted)** — `area_patrol` mission type with embedded `patrol_lat/lon`; no objective link; for CAP, naval patrol lanes, ASW sweeps; UnitPanel supports it
- [x] **Magazine depth + loadouts** — per-unit ammo pools (aa/ag/as rounds); loadout presets per type in unit_types.json; builder loadout picker; ammo consumed per engagement tick; `out_of_ammo` events in log
- [x] **Weapon variant loadouts** — `weapon_library` top-level key in unit_types.json with 53 named weapons (Meteor, AIM-120D, R-37M, JSM, RBS-15 Mk3/Mk4, P-800 Oniks, SM-6, Aster-30, PAC-3 MSE, 48N6E3, 9M317ME, Bofors 57mm, Phalanx, torpedoes, etc.) each with accurate range, speed, altitude, RCS, and target_classes; 22 unit types fully migrated to named magazines (jas39e/c, f16c, f35a, su27s/35s, mig29s/31bm, destroyer_arleigh, visby_corvette/mk2, slava_cg, iver_huitfeldt, sachsen_f124, gorshkov_22350, karakurt_corvette, s400_battery, patriot_pac3, nasams, iris_t_slm, buk_m3, pantsir_s1, iskander_m, himars); `_select_weapon()` in combat.py picks minimum-sufficient weapon (shortest range that still reaches target — conserves long-range assets for distant threats); `weapon_range()` dynamically falls back when magazines depleted; `weapon_variant` field on Missile entity; MissilePanel shows specific weapon name ("Meteor BVRAAM") instead of generic class
- [x] **Fuel model** — `fuel_pct` on all units; per-tick burn rates (moving vs idle) per unit type; `low_fuel` events in log; fuel bar in UnitPanel
- [x] **RTB / Rearm mission** — `rtb` mission type; air and naval route to nearest valid friendly base (dynamic: captured bases drop off the list automatically); ground and emplaced SAMs rearm in place; `rearming` state suppresses combat; `rtb_complete` event; RTB button in UnitPanel; air units set `airborne=False` on landing, `True` on new mission takeoff; `valid_base_types` in unit_types.json controls which objective types a unit class can use (air → airfield, naval → port/base)
- [x] Side-level goals in scenario JSON (`"goals": {"blue": [{"type": "hold", "objective_id": "amari_ab", "priority": 1}], "red": [...]}}`)
- [x] Commander AI per side: re-evaluates every 5 ticks (`REEVAL_INTERVAL`) and assigns/reassigns unit missions to fill goal gaps, never disrupting units already serving a goal or mid-RTB
- [x] Player interface: GoalsPanel UI — assign/reorder/remove goals per side via `/goals/{side}` REST endpoint, not missions to individual units
- [x] **Fuel optimization / transit speed** — units currently fly at `max_speed` at all times, burning full fuel on every leg; this dramatically reduces effective range and causes units to divert to neutral airbases. Fix: add a `cruise_speed_kmh` per unit type (~70% of max) and a `cruise_fuel_factor` (~0.5×); units fly at cruise speed during transit (en route to objective, RTB, ferry) and switch to max speed only for combat, evasion, or scramble. Bingo/roundtrip calculations must use routed distance (not straight-line) and the actual per-leg speed/burn rate. Pre-mission feasibility check should reject assignments when `fuel_roundtrip_pct > unit.fuel_pct`. Eliminates the Kaliningrad→Gulf-of-Finland Flanker divert problem and roughly doubles effective radius for transit-heavy sorties. **Altitude↔fuel tradeoff** (bundle here): high-altitude transit burns less (thinner air), low-level ingress burns more. Once per-leg fuel burn is implemented, altitude should be a factor — making the detection benefit of low-level flight a real cost in range. The `altitude_ingress_m` field and the phase-switching logic are already in place; only the fuel side is missing.
- [x] **Missile entities** — air/naval weapons create `Missile` objects that fly to target over multiple ticks (A-S: ~14 ticks at 860 km/h, A-A: 1–2 ticks); entity has altitude_m, RCS, speed for detection physics; damage applied on arrival; missiles broadcast in state and rendered as colored arrowhead icons on map with trail line; firing side always tracks own missiles; enemy side must detect via radar (altitude + RCS via existing `radar_horizon_km` formula — Kalibr at 10m vs frigate sensor at 35m: ~12km horizon-limited detection); ground direct fire still immediate
- [x] **Missile intercept / point defense** — SAMs and air-defense ships attempt to engage inbound missiles each tick: detection via `missile_detection_range()` (horizon + RCS), weapon range check, then PK roll modified by missile RCS and speed; `intercept_pk` per unit type (Patriot: 0.85, S-300V4: 0.80, NASAMS: 0.75, Arleigh Burke: 0.80, Buk-M3: 0.65, Pantsir-S1: 0.60, fighters: 0.35–0.45); JSM on F-35 uses ultra-low 0.01 m² RCS and 5m altitude; P-1000 Vulkan on Slava uses Mach 2.5 and 0.3 m² RCS; intercept events in log
- [x] **Missile FOW** — missiles only visible to opposing side if one of their radar units can detect it; firing side always knows own missile positions; `blue_detected_missiles`/`red_detected_missiles` in state; UI filters missile icons by perspective
- [x] **Missile non-direct routing** — AS cruise missiles route around land via terrain A* (`find_route("water")`); `waypoints` field on Missile entity; `_advance_missiles` follows waypoints; total_ticks recalculated from actual route length; AA and AG missiles still fly direct
- [x] **All missile types visible** — minimum 2 ticks enforced so fast AA missiles appear in at least one broadcast; SAM ground units with `intercept_capable=true` now create Missile entities when engaging air targets (so SAM launches are visible on map)
- [x] **Clickable missile stats panel** — click any missile icon to open MissilePanel showing ammo type, firer, target, altitude, speed, heading, RCS, ticks-to-impact; dashed line drawn from missile to its current target position; `selectedMissileId` in store; selecting a unit clears missile selection and vice versa
- [x] **Altitude-dependent detection** — already fully implemented via `radar_horizon_km()` in combat.py: detection range = `min(sensor_km, horizon) × rcs_scale`; horizon formula `4.12 × (√h_scanner + √h_target)` naturally limits surface radars to ~12 km for sea-skimming AS missiles (10 m altitude) and ~44 km for high-altitude F-35A (rcs=0.005); air units dynamically switch `altitude_m` between cruise and ingress values via `_set_altitude_phase()` in ai.py so low-level ingress actually reduces detectability in combat; ship radar heights in unit_types.json (30–35 m mast height) produce correct horizon limits
- [x] Reactive rules: fighters scramble when enemy air detected within sensor range
- [x] Basic threat priority: commander weighs which objectives are under pressure
- [x] Dispersed basing — `dispersed_basing: true` field added to unit_types.json; jas39e and jas39c set to true (Gripen roadside turnaround design); builder and AI need to honor the flag (snap to any flat road point, not just airfield objectives) — runtime enforcement not yet wired
- [ ] Multi-unit selection — select several units at once and assign them a shared goal; units coordinate to accomplish it as a group
- [x] **Poseidon/Il-38 ASW attack** — already fully functional, discovered as a side effect of the weapon-library/fire-control build-out: `mk48`/`t53`/`tp45` torpedoes already carry `"submarine"` in `target_classes` (with `subsurface` PK factors), P-8A/Il-38N already have `asw_capable`/`asw_sensor_km` and ship torpedoes in both default loadout presets (`anti_ship` mixes AShM + torpedoes; `asw` is pure torpedoes), detection already special-cases submarines via sonar range in `unit_detection_range()`, and `_flee_waypoints()` already excludes submarines from the surveillance-aircraft flee trigger (only enemy air / SAM threats cause MPA to flee). No `valid_targets` change was needed — submarine unit_class is `naval`, which MPA already targets; `naval_class: "submarine"` only gates weapon-class and detection specifics. Verified end-to-end: MPA vs. actively-emitting (`emcon=True`) Kilo-class sub → repeated torpedo launches, 80→29 HP over 12 ticks. Fire-control note: a silent/passive (`emcon=False`) sub gets a real cost/benefit discount from the shared investment-decision framework (`fire_control.py`) since torpedoes are weighted as scarce/hard-to-replace — this is intentional (mirrors why units don't waste missiles on marginal targets generally), not a gap to close.
- [x] **Baltic-theater unit types** — 36 new types added across all Baltic nations. Current + future variants for key platforms: **Aircraft** (jas39e, jas39c, fa18c, su35s, mig29s, mig31bm; future: su57); **Naval current** (visby_corvette, hamina_fac, iver_huitfeldt, sachsen_f124, karakurt_corvette, gotland_sub, type212a_sub, kilo_636); **Naval future** (visby_mk2 +BAMSE, fdi_frigate ~2030 Sweden, pohjanmaa_corvette ~2027 Finland, a26_sub ~2027 Sweden, miecznik_frigate ~2028 Poland, gorshkov_22350 Russia); **Ground current** (s400_battery, bastion_p, bal_battery, rbs15_battery, iris_t_slm, t72b3, k2_panther, leopard2a7, cv9040, archer_spg, pzh2000); **Ground future** (t14_armata, s500_prometheus). Key differentiators: Visby RCS 150m² vs Burke 5000m²; Gotland/Type212A RCS 10m²; Kilo 636.3 RCS 60m²; Bastion-P Mach 2.5 P-800. `dispersed_basing: true` on jas39e/jas39c.
- [x] **Weapon variant loadouts** — see entry above (fully implemented)
- [ ] **Carriers (CVN/CVBG)** — large naval unit with flight deck; can spawn/recover aircraft; acts as mobile airbase; very high HP and RCS; requires dedicated CVBG escort screen (Burke, frigate). High priority escort scenario target.
- [x] **Base-type turnaround modifiers** — `Objective.base_quality: Optional[float]` (None = use the type default via `SimulationEngine._OBJECTIVE_TYPE_QUALITY`: base 1.3, port 1.1, airfield 1.0 baseline, city 0.5, bridge 0.4 — a scenario author can hand-tune one specific base, e.g. battle damage, without redefining the whole type). Per-unit-type `base_quality_sensitivity` (unit_types.json, default 1.0) controls how much that quality actually moves the unit's `rearm_ticks`: `quality_mult = clamp(1.0 + (1.0 − quality) × sensitivity, 0.4, 3.0)`, applied where `_burn_resources()` computes `rearm_ticks_left`, using the base the unit is already attributed to via `unit.rearm_base_id` (from the base-inventory work above) — so quality=1.0/no base attributed reproduces the exact pre-existing baseline (verified: 0 behavior change on `baltic_flashpoint.json`). Differentiated per the Gripen/F-35 example: `jas39e`/`jas39c` get `base_quality_sensitivity: 0.15` and `valid_base_types: ["airfield", "city"]` (barely slower on an improvised strip, can actually use one); `f35a` gets `base_quality_sensitivity: 1.8` (stealth coating/avionics need a proper facility — nearly doubles its rearm time on a rough site, and gains the most from a premier depot). Verified end-to-end: at a "city"-type base, Gripen 15→16 min, F-35 45→86 min; at a premier "base"-type depot, Gripen 15→14 min, F-35 45→21 min. Map objective popup shows the resolved `base_quality_effective`.
- [x] **Escort AI improvements** — threat-axis positioning (escort interposes on bearing from nearest enemy air); proactive threat intercept (escort breaks away to INTERCEPT when charge comes under fire); multi-escort coordination not yet implemented.
- [x] **EMCON AI** — SAM batteries start passive (emcon=False) and activate only when a threat enters weapon_km×1.2 range; stealth aircraft (stealth_emcon=true) go radar-silent when data-link network provides coverage and reactivate when intercepting; EMCON bootstrap in load_scenario() ensures correct initial state.
- [x] **Base inventory / supply chain** — `Objective.stores: Optional[Dict[str, float]]` (weapon_library name, legacy `aa`/`ag`/`as`, or `"fuel"` → abstract per-class fuel units via `SimulationEngine._FUEL_CAPACITY_UNITS`); `None` = unlimited, fully backward compatible with every scenario that doesn't opt in. `Unit.rearm_base_id` tracks which objective is currently supplying a unit's rearm — set on RTB arrival (air/naval) and on entering rearm-in-place (ground/emplaced SAMs now attribute their in-place resupply to the nearest friendly base too, via `_nearest_friendly_base()`). `_complete_rearm()` draws fuel and each preset magazine key from that base's `stores` (a key absent from `stores` stays unlimited — lets a scenario author constrain only the munitions they care about); a shortfall issues what's available and emits a `partial_rearm` event alongside `rtb_complete`. `_resupply_bases()` trickles every tracked key back toward its load-time ceiling each tick (`obj.resupply_rate` per key, or a default full-refill-over-48-sim-hours) — the passive stand-in for convoys/airlifts. `_resolve_objective_control()` halves remaining stores on a capture flip (partial transfer, not full). UI: the map's objective popup shows a live STORES readout (current/cap, red at zero); UnitPanel's loadout picker fetches `/unit-types` and annotates any preset the current rearm base can't fully stock with a non-blocking `⚠ weapon short/need` hint — presets stay selectable either way, matching the partial-rearm mechanic. `baltic_flashpoint.json` has three worked examples: Ämari AB well-stocked, Paldiski explicitly zeroed on `harpoon_blk2`/`atacms` ("no anti-ship stores at all"), Pskov AB scarce on `r77` with a slow `resupply_rate` (supply-line disruption). Scenario Builder UI for editing stores deferred — set via scenario JSON for now (same as `goals` before their UI existed).
- [x] **Territorial boundaries + airspace / EEZ respecting** — the 12nm territorial-sea/airspace polygon system, `neutral_countries` obstacle routing, and the builder+sim-overlay toggleable layer were already mostly built from earlier terrain work; two real gaps closed it out. (1) `SimulationEngine.neutral_countries` was derived from `all_obj_countries - coalitions`, i.e. only countries with a scenario *objective* could ever be neutral — in `baltic_flashpoint.json` that computed to an **empty set** (only estonia/russia have objectives, and both are coalition-assigned), so the entire system was dead code in the shipped scenario despite the `coalitions` block deliberately listing 5 objective-less countries (latvia/lithuania/poland/finland/sweden) specifically to exempt them. Fixed: `terrain._load_countries(); self.neutral_countries = set(terrain._c_names) - set(country_to_side.keys())` — now correctly resolves to `{belarus, germany, denmark, norway}`. (2) Added the missing 200nm EEZ layer so naval routing respects it while air keeps the narrower 12nm airspace, per the roadmap split: `terrain._load_eez()`-equivalent logic (folded into `_load_countries()`, reusing its already-computed per-country land polygons) builds EEZ via **Voronoi median-line approximation** — seeds a Voronoi diagram from sampled coastline points tagged by owning country (`shapely.voronoi_polygons(..., ordered=True)`), groups cells by country, caps each at a 200nm buffer of its own coast, subtracts land. A raw 200nm-buffer union was rejected: in a sea this narrow every country's 200nm buffer overlaps almost the whole Baltic, so naive sequential claiming would badly over-allocate to small coastal countries; Voronoi seeding approximates the real median-line convention instead (verified: every country's EEZ area is 1.3–3.9× its 12nm zone, proportional to open-ocean coastline). `which_country_eez()`/`is_in_neutral_eez()` mirror the existing 12nm functions (with fallback to the 12nm check if EEZ data fails to build). `find_route_naval()` now uses a coarser dedicated grid (`_NAVAL_EEZ_GRID_DEG`/`_NAVAL_EEZ_PAD_DEG`, same reasoning as the air router's coarser grid — a 200nm obstacle dwarfs the fine coastal router's usual padding) and gained the destination-country exemption `find_route_air()` already had (a unit routing *to* a neutral country's own waters isn't blocked from arriving). `/territories` now returns both zones tagged `properties.zone` ("territorial"/"eez") in one FeatureCollection; the existing single "TERRITORY" toggle in both `MapView.tsx` and `BuilderMap.tsx` renders EEZ as a wider/lighter wash under a more opaque 12nm inner band — no new UI control needed. One-time cost at first `_load_countries()` call (process startup, not per scenario-load — cached via `_c_loaded`) grew from ~1.6s to ~3.1s (Voronoi + 200nm buffering on simplified coastlines); verified negligible per-tick/per-route cost even in the worst case (repeated re-routing around a real EEZ obstacle every tick during RTB: ~7ms/call). Known limitation carried over unchanged from the pre-existing 12nm system: the country polygon data and theater clip box are Baltic-specific, same as before — not a new limitation.
- [ ] **Neutrality-to-belligerent escalation** — each neutral country tracks an `outrage` score (0–100). Score increments: overflying their territory without objective (+5/incident), conducting combat in their airspace (+25), attacking their assets (+50), bombing their cities (+75). When `outrage >= 100` the country joins the coalition opposite the offending side; if both sides have offended, the country joins neither and activates its own SAMs/coast-defence. Requires: country definitions with territory polygons stored in theater JSON; `country_status` dict in SimulationEngine updated each tick; `coalition_change` event in log. Edge cases: attacked by two coalitions → remains non-aligned but hostile to both; scenario can mark countries as `forced_neutral: true` (Sweden/Finland if not at war) to prevent automatic joining.

---

### Phase 2.5 — Unified Entity Model ⬜

Pull forward if the current Unit/Missile split becomes a scalability bottleneck — e.g. when adding loitering munitions, sea drones with payloads, or carrier air wings.

**The problem:** `Unit` (persistent platform) and `Missile` (fire-and-forget munition) are separate models. This breaks down for:
- **Loitering munitions** (Shahed-136, Switchblade, Hero-120): navigate autonomously for minutes–hours, then dive like a missile. Not really a missile (too long-lived, has navigation AI) and not really a unit (consumed on contact).
- **Sea drones** (Magura V5 USV): loiters, can carry a small SAM payload, detonates on impact. Is it a unit or a missile?
- **Carrier air wings**: a CVN carries F/A-18s (units) which themselves carry missiles. The carrier is a unit carrying units — not currently modelled.
- **UCAVs**: loyal wingman acts like a fighter but is expendable and could dive like a kamikaze if damaged.

**Proposed unified `Entity` model** — every in-sim object shares one base:

| Property | Aircraft | Ship | Cruise Missile | Loitering Munition | Sea Drone |
|---|---|---|---|---|---|
| `entity_class` | air | naval | air | air | naval |
| `lifespan_ticks` | ∞ | ∞ | 5–20 | 100–500 | ∞ |
| `detonate_on_impact` | false | false | true | true | true |
| `carried_by` | carrier_id | — | firer_id | firer_id | — |
| `can_carry` | [] | [fighter] | [] | [] | [camm] |

**Migration path (pick up in order):**
- [ ] `loitering_munition` unit_class with `lifespan_ticks` and `detonate_on_impact: true` — covers Shahed/Switchblade without full merge; uses existing ai.py navigation
- [ ] `usv_strike` naval unit_class that detonates like a missile; has own magazines (e.g. 2× SAM)
- [ ] Merge `Unit` and `Missile` into `Entity`; `Missile` becomes `Entity` with short `lifespan_ticks`
- [ ] Carrier spawning: `Entity` with `can_carry` launches child entities on mission assignment; recovers them on RTB
- [ ] `ucav_attritable` air unit_class: acts like a fighter but `expendable: true` → AI may assign it as a kamikaze if crippled

---

### Phase 3 — Unit-level Learning ⬜

- [ ] After-action record saved per scenario run (unit survival, damage dealt/taken, mission outcomes)
- [ ] Experience weights stored per unit ID / scenario (JSON sidecar alongside scenario file)
- [ ] Weights bias tactical choices: standoff range, aggression, target priority
- [ ] Example: F-16 that died approaching a defended target learns to delay until SEAD complete
- [ ] Requires: `numpy` + `scipy` in sim/requirements.txt

---

### Phase 4 — Team-level Learning ⬜

- [ ] Side-level experience aggregated from all unit after-action records
- [ ] Commander AI reads team weights to adjust objective priority and unit assignment
- [ ] PyTorch MPS backend for weight updates (Apple Silicon GPU, never CUDA)
- [ ] Visible improvement: re-running the same scenario produces qualitatively different tactics
- [ ] Requires: `torch` (mps device) in sim/requirements.txt

---

### Phase 5 — Procurement Budget & Force Composition ⬜

Design question: what does a given budget actually buy you, and does a drone-heavy navy beat a frigate-heavy one in a Baltic scenario? Assign a side a fixed procurement budget and let the scenario builder spend it. Run the same scenario with different force compositions and compare outcomes.

- [ ] **Unit procurement cost** — `unit_cost_musd` field per unit type in `unit_types.json` (million USD, rough open-source estimates). Examples: F-35A ~80 M$, JAS 39E ~70 M$, Su-35S ~65 M$, Arleigh Burke DDG ~2 500 M$, FDI frigate ~1 500 M$, Visby corvette ~185 M$, Bayraktar TB3-class UCAV ~5 M$, Loyal Wingman-class ~3 M$, Type 212A sub ~500 M$, S-400 battery ~400 M$.
- [ ] **Weapon loadout cost** — `cost_musd` per weapon in `weapon_library` (total unit cost should include one full war-load). Loaded cost = base unit + loadout cost delta (e.g. 8×Meteor adds ~64 M$, 32×SM-6 adds ~1 000 M$). Makes loadout choice financially meaningful.
- [ ] **Scenario budget mode** — optional `"budget": {"blue": 5000, "red": 5000}` (M$) field in scenario JSON. When present, builder enforces a running spend total per side and prevents placing units that exceed the remaining budget.
- [ ] **Budget UI in Scenario Builder** — side-panel budget bar showing total allocated vs remaining per side; unit picker shows cost per unit next to the type name; placing a unit deducts the cost; removing it refunds; loadout changes update the delta in real time.
- [ ] **Force comparison mode** — save multiple scenario variants (same objectives, same budget, different force compositions) and replay all of them back-to-back; after-action summary shows win rate, objective hold time, unit survival per variant. Primary tool for answering "drone swarm vs FDI frigate" questions.
- [ ] **Future-force types** — add low-cost autonomous categories to `unit_types.json`: `ucav_attritable` (Loyal Wingman-class, ~3 M$), `usv_strike` (surface drone, ~2 M$), `uuv_torpedo` (underwater drone, ~5 M$), `loitering_munition_battery` (Shahed/Switchblade equivalent, ~0.5 M$/unit). These should have low HP, low RCS, and be available in large swarms within the same budget envelope as a handful of manned platforms.
- [ ] **Budget-aware Commander AI** — in future-force scenarios, Commander may dynamically reconstitute lost cheap units from a reserve pool (simulating production capacity) rather than treating every loss as permanent; manned platforms never reconstitute.

## Unit Types and Combat Capabilities

| unit_type  | sensor_km | weapon_km | attack/tick | default_hp |
|------------|-----------|-----------|-------------|------------|
| fighter    | 150       | 80        | 30          | 60         |
| armor      | 8         | 3         | 20          | 120        |
| artillery  | 15        | 80        | 40          | 80         |
| infantry   | 3         | 1         | 10          | 100        |
| frigate    | 50        | 30        | 25          | 150        |
| cruiser    | 80        | 50        | 35          | 200        |

Valid target classes:
- air → air, ground, naval
- ground → ground, naval
- naval → naval, ground, air

## Scenario Format

```json
{
  "name": "...",
  "start_time": "2024-06-15T04:00:00Z",
  "tick_duration_seconds": 60,
  "objectives": [ { "id": "...", "lat": ..., "lon": ..., "type": "airfield|port|city|base|maritime", "controlling_side": "blue|red|null" } ],
  "units": [ { "id": "...", "side": "blue|red", "unit_class": "air|ground|naval", "unit_type": "fighter|armor|artillery|infantry|frigate|cruiser", "sidc": "...", "lat": ..., "lon": ... } ]
}
```

## Target Hardware

MacBook Pro M1 Max, 64 GB unified RAM. Optimization notes:
- Phase 1-2: pure Python + asyncio is fine for hundreds of units
- Phase 3-4 (learning): use `numpy`/`scipy` for batch computation, avoid pure-Python loops over large experience sets
- ML backend: PyTorch with `mps` device (Apple Silicon GPU) — never CUDA. Import pattern: `device = torch.device("mps" if torch.backends.mps.is_available() else "cpu")`
- Prefer numpy Accelerate (ships with macOS) for linear algebra; add `numpy` and `scipy` to requirements when learning begins
- Sim can run 500+ units at 60s ticks in real-time on M1 Max before optimisation is needed

## Key Constraints

- Tick duration: 60 sim-seconds. Speed multiplier applied in real-time interval only.
- Units broadcast as full state each tick (no delta compression yet).
- Destroyed units remain in state with `destroyed: true` for UI and learning record.
- WebSocket at `ws://localhost:8000/ws`; REST at `http://localhost:8000`.
