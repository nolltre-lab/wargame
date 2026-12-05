# Wargame Simulation

Autonomous military simulation where sides pursue high-level goals without player micro-management. Player defines scenarios and goals; AI handles all tactical execution. Focus is on emergent outcomes, not RTS-style unit control.

## Vision / End Goal

**"Civilization meets DCS"**: a grand-strategy simulation centred on military strategy, with detailed engagement modelling underneath. It is simulation-first and graphics-light. It's something to **watch**: the human steps in only by pausing and adjusting macro or micro goals, never by moving units.

**Game loop**

1. **Starting position**: the player picks a nation and optionally which other nations it is in a coalition with. Today's real-world alliances and conflicts are the defaults (NATO, CSTO, Russia–Ukraine and so on).
2. **Start date**: can be the present or the future. A future date gives forces *projected* to that point, from announced procurement (e.g. GlobalEye, A26, FDI) plus economic capacity.
3. **Goals**: each nation defines its own end goal (hold, capture, defend and prosper, etc.). AI nations set their own goals, and **the human player doesn't see them**.
4. **Build-up phase** (heavily accelerated time, months to years): an **economic engine** (GDP/PPP, growing or shrinking depending on choices such as defence spending share, war damage and sanctions) funds procurement. Each nation's AI builds its force composition from its budget and its goals.
5. **Strategic decision**: each AI nation decides **whether and when** to attack. It may attack because conquest is part of its goal, or because a preemptive strike looks like the best defence. War isn't a given.
6. **Clash phase** (less accelerated, 60 s ticks): the existing detailed sim of sensors, missiles, logistics and commander AI.
7. **Diplomacy throughout**: nations can join, leave or break alliances and coalitions while the game runs.

**Winning**: you win if your nation achieves its goal. It isn't zero-sum: if every nation's goal is "defend and prosper" and nobody attacks, everyone can win.

**Learning**: experience builds up **per coalition, across runs and across scenarios**, so repeated runs make each side better. A **fresh run** option plays without loading memory. That memory isn't wiped, only left unused for that run.

**Players**: at first, one human (a nation or a coalition) and every other nation played by AI. Multiplayer with several humans comes later.

**Scope**: Baltic / Arctic theater for now. Global is the long-term target.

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
├── sim/data/maps/         # Fictional maps (GeoJSON land, one feature per nation)
├── sim/tools/             # Generators (gen_tri_islands.py)
├── scenarios/
│   ├── baltic_flashpoint.json   # NATO vs Russia / Estonia. 15 units, 9 objectives
│   ├── tri_islands_test.json    # Fictional 3-island test scenario (contained)
│   └── theaters/                # Theater templates for the builder (baltic_sea, tri_islands)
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
- **Learning**: Coalitions accumulate experience across runs and scenarios; a fresh run can play without loading memory
- **Hidden intent**: AI nations' goals are not visible to the human player
- **Non-zero-sum victory**: each nation wins by achieving its own goal; several can win at once
- **Simulation over graphics**: the human watches and steers through goals, pausing to adjust

## Development Roadmap

Status markers: ✅ done · 🔄 in progress · ⬜ not started

The roadmap is split into **two tracks that can progress independently**, plus a shared foundation both depend on and an integration section where they meet:

- **Track A — Conflict**: the detailed clash-phase sim (60 s ticks): units, sensors, missiles, logistics, commander AI, learning.
- **Track B — Strategy**: the nation-level build-up phase (accelerated strategic ticks): economy, defence industry, arms trade, diplomacy, strategic AI.
- **Shared Foundation**: data-model changes both tracks need. Do these first.
- **Integration**: wiring the two tracks together (time handover, forces ↔ units, results ↔ economy/relations).

Work can alternate between tracks. Each track should stay runnable and testable on its own.

---

## Shared Foundation ⬜

- [x] **Side → nation refactor** — `engine/nation.py`: `NationRegistry` of `Nation(id, name, coalition)`, built at scenario load from every terrain-known country (neutral by default) + objective countries + the scenario's `coalitions` map. `Unit.nation` (lowercase id, e.g. `"sweden"`). A unit may give only `nation` and its `side` is derived from the nation's coalition. A unit with a nation not in any coalition makes that nation join the unit's side (e.g. `"usa"` units on blue without listing usa). Missing nation (all older scenarios) is inferred: the coalition-member country whose territory/EEZ the unit sits in, else the nearest same-side objective's country, else the side's first listed member. Position-based inference is only a fallback (a Swedish AWACS orbiting over Finnish waters infers as Finland), so set `nation` explicitly where it matters. `baltic_flashpoint.json` now does (usa, sweden, united_kingdom, netherlands, estonia, russia). `SimulationEngine.set_nation_coalition(nation, coalition)` is the **single entry point for side changes** (future B4 diplomacy): the nation's living units switch side and drop mission/waypoints so the new commander re-tasks them, home-country objectives held by the old coalition follow, neutral routing is recomputed, and a `coalition_change` event goes out with the next tick. In-flight missiles keep their firing side. Clash-phase code still keys on `unit.side` (fast, unchanged). `neutral_countries` now comes from the registry (same result as before). REST: `GET /nations`, `POST /nations/{id}/coalition {"coalition": "blue"|"red"|null}`. State broadcast includes `nations`. UI: nation shown in UnitPanel header, NATION picker (blank = auto) in the builder's unit config, `coalition_change` rendered in EventLog. Verified: seeded 40-tick run of `baltic_flashpoint.json` produces identical unit state before/after the refactor. **Known limits**: still exactly two coalitions (blue/red), so a nation with living units cannot go neutral (rejected with 400) and there is no third, independently hostile side yet. (Commander goals per nation: done, see next item.)
- [x] **Per-nation goals** — goals have an owner: a coalition (`"blue"`/`"red"`, coalition-wide, the legacy behaviour) or a nation id. `SimulationEngine.goals_by_owner` stores them, and each coalition `Commander` gets a merged view (its coalition-wide goals plus every current member nation's goals) rebuilt before each evaluation, so **goals follow a nation that changes coalition**. `SideGoal.nation` tags the owner; `Mission.goal_owner` records who the commander assigned a unit for. Assignment runs in two passes: pass 1 fills coalition-wide goals from any member's units and a nation's goals **only from that nation's own units** (sovereign forces serve their own nation first); pass 2 tops up nation goals that are still short with allies' units that have no duty of their own. A unit counts toward a nation goal if assigned for that nation, or (no recorded owner) belongs to it; toward a coalition goal unless assigned for a nation. Scenario JSON: `goals` keys may be coalitions or nation ids (`{"blue": [...], "estonia": [...], "usa": [...]}`). REST: `POST /goals/{owner}` (coalition or nation); `GET /goals` and the state broadcast return per-coalition merged lists with each goal's `nation`. GoalsPanel has an OWNER selector (coalition-wide or a member nation, with goal counts). Verified: seeded 120-tick run of `baltic_flashpoint.json` (coalition goals only) is identical before/after; a test with Estonia/USA/Sweden goals shows Estonia's infantry holding for Estonia, the Dutch frigate filling Sweden's naval patrol slot in pass 2 (Sweden has no ships), and Sweden's goal moving to red when Sweden switches coalition. Goals are not yet hidden from the player (that's B1).
- [x] **Relations & reputation data model** — `engine/relations.py` `RelationsModel` (on `SimulationEngine.relations`). **Opinion is directed**: `opinion(a, b)` = how a views b, in [-100, 100] (directed because views aren't symmetric, and B4 veto fallout needs "how much does X sympathise with Y"). Seeded at scenario load from coalitions as they stand then: same coalition +50, opposing −60, either neutral 0. Seeds materialise lazily on first read, using the coalitions at load time, so a later coalition switch doesn't rewrite how nations felt at the start. **Reputation** is public per nation per kind, in [0, 100]. `REPUTATION_KINDS` currently has only `supplier_reliability` (default 50); add kinds there. Every change goes to `relations.log` (tick, applied delta after clamping, new value, reason; capped at 5000 entries), the raw material for B5's time series. API: `opinion`, `adjust_opinion(a, b, delta, reason, tick, mutual=False)`, `set_opinion`, `reputation`, `adjust_reputation`, `matrix`, `reputations`. Scenario JSON overrides: `"relations": {"estonia": {"russia": -90}}` (directed), `"reputations": {"usa": {"supplier_reliability": 70}}`. REST: `GET /relations[?nations=a,b]`, `GET /relations/log[?since_tick=N]`, `POST /relations/opinion` and `POST /relations/reputation` (manual/debug adjustments). **Data only**: nothing in the sim moves these numbers yet (that's B4 and Integration), and they aren't in the per-tick broadcast (fetch via REST; B5 adds the UI). Verified: no change to sim behaviour (seeded 120-tick run identical).
- [x] **Fictional test map ("Tri-Islands")** — a contained alternative to the multi-nation Baltic for testing. Three island nations in an empty patch of the South Pacific (no real land in the box, so the real basemap shows open ocean): **Aurelia** (W, ~34 000 km², blue), **Borvia** (E, ~34 000 km², red), **Calder** (N, ~6 900 km², neutral, tests neutral airspace/EEZ routing between the belligerents). The A–B sea gap is ~245 km. Generated deterministically by `sim/tools/gen_tri_islands.py` (re-run after tweaking), which writes `sim/data/maps/tri_islands.geojson`, `scenarios/theaters/tri_islands.json` (15 objectives: capital, naval base, 2 airfields, army base per big island; town, harbour, airfield on Calder; 2 maritime chokepoints) and `scenarios/tri_islands_test.json` (6 units per side, per-nation goals). **Map switching**: `terrain.set_map(id)` swaps the land/water + country/EEZ model between `"earth"` (Natural Earth + Baltic country data, default) and a fictional map file (GeoJSON FeatureCollection, `properties.name` = nation, top-level `bounds`/`center`/`zoom`), which serves as both the land model and the country model. All lazily-built structures are cached per map, so switching back is instant. Scenario/theater JSON field `"map"` (missing = earth); `load_scenario` calls `set_map` first. State broadcast includes `map`. REST: `GET /maps`, `GET /maps/{id}` (land GeoJSON), `GET /territories?map=<id>` (switches and restores synchronously, so the builder can preview without disturbing a running sim), and `/theaters` entries carry `map`. UI: `ui/src/lib/fictionalMap.ts` draws the land under all overlays; MapView flies there when the loaded scenario's map changes; the builder takes the map from the theater/loaded scenario and saves it into the scenario. Verified: loading Tri-Islands then Baltic in one process reproduces the Baltic baseline exactly; 120 ticks of the test scenario produce air, naval and SAM engagements; checked visually in browser (sim view + builder). **Known limit**: ground units can't cross water and there is no amphibious/airborne transport, so `capture` goals against another island are impossible. Air, naval and missile combat work.
- [x] **Unit procurement cost** — every unit type in `unit_types.json` has `unit_size` (`{count, label}`: a sim unit is a formation, e.g. 12-aircraft squadron, 44-tank battalion, 6-vehicle Pantsir battery, single hull), `platform_cost_musd`, `unit_cost_musd` (= count × platform), `cost_note` (basis) and `cost_basis: "estimate"`. Figures are rough open-source values (budget documents, published contract value ÷ quantity, defence press), recalled rather than freshly verified online, so **±30–50%**; legacy platforms are priced at a replacement-equivalent or legacy value as noted. Examples per unit: Gripen E sqn ~$1.0bn, F-35A sqn ~$1.0bn, Patriot battery $500M + interceptors, Arleigh Burke $2.2bn, Visby $185M, Leopard 2A7 bn $660M, CB90 sqn $60M. `engine/costs.py`: `unit_cost(type, loadout)` → platform / loadout / total, `force_cost(units)` per side. Builder: cost per unit in the picker (hover: unit size + basis), cost line in the unit config (unit + loadout), and a running **FORCE** total per side (Tri-Islands: Aurelia ~$5.0bn, Borvia ~$2.7bn). Not enforced yet (that's budget mode). Known abstraction: magazines are per unit and often small, so air-unit munition cost is understated.
- [x] **Weapon loadout cost** — every `weapon_library` entry has `cost_musd` per round + `cost_note` (e.g. Meteor ~$2.5M, AIM-120D ~$1.2M, PAC-3 MSE ~$4.1M, SM-6 ~$4.3M, JSM/NSM ~$2.2M, Mk 48 ~$4M; gun rounds in thousandths). Loaded cost = unit cost + Σ magazine × round cost.
- [ ] **Real order of battle ("now")** — when a scenario uses real nations at the present date, starting forces come from what is publicly known to exist: per-nation OOB data files (`sim/data/oob/<nation>.json`: unit type → count, home bases, readiness notes) compiled from open sources (official defence ministry publications, parliamentary reports, Wikipedia equipment lists, reputable defence press; IISS Military Balance is paywalled, so cite only what is freely checkable), each entry with a `source` and `as_of` date. Aggregated to the sim's unit sizes (battalion minimum for ground, squadron/flight for air, single hull for ships). Feeds the setup advisor (B1) and the future-date projection (B2), which starts from this baseline. Baltic/Arctic nations first.
- [ ] **Budget-constrained force composition** — for fictional nations, or what-if setups, the setup advisor and builder enforce a procurement budget (unit + loadout costs from the cost items above; A6 budget mode) so a recommended force is affordable, not a wish list. Real nations at "now" use the real OOB instead; a budget then only applies to *changes* (what can be bought or reactivated before the start date).
- [ ] **Origin data** — `origin_nation` per unit type and weapon, plus a component bill of origin for key subsystems (engine, radar, seeker). Feeds B3 exports/vetoes and supplier dependency.

---

## Track A — Conflict (Clash Phase)

---

### A1 — Combat + Detection ✅ *(formerly Phase 1)*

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

### A2 — Autonomous Commander AI 🔄 *(formerly Phase 2)*

- [x] **Air unit initial state** — `airborne` field on Unit; ground units wait for tasking; airborne units auto-fly a holding orbit when no mission active; builder snaps ground units to nearest airfield/base; builder toggle per unit
- [x] **Area patrol (non-targeted)** — `area_patrol` mission type with embedded `patrol_lat/lon`; no objective link; for CAP, naval patrol lanes, ASW sweeps; UnitPanel supports it
- [x] **Magazine depth + loadouts** — per-unit ammo pools (aa/ag/as rounds); loadout presets per type in unit_types.json; builder loadout picker; ammo consumed per engagement tick; `out_of_ammo` events in log
- [x] **Weapon variant loadouts** — `weapon_library` top-level key in unit_types.json with 53 named weapons (Meteor, AIM-120D, R-37M, JSM, RBS-15 Mk3/Mk4, P-800 Oniks, SM-6, Aster-30, PAC-3 MSE, 48N6E3, 9M317ME, Bofors 57mm, Phalanx, torpedoes, etc.) each with accurate range, speed, altitude, RCS, and target_classes; 22 unit types fully migrated to named magazines (jas39e/c, f16c, f35a, su27s/35s, mig29s/31bm, destroyer_arleigh, visby_corvette/mk2, slava_cg, iver_huitfeldt, sachsen_f124, gorshkov_22350, karakurt_corvette, s400_battery, patriot_pac3, nasams, iris_t_slm, buk_m3, pantsir_s1, iskander_m, himars); `_select_weapon()` in combat.py picks minimum-sufficient weapon (shortest range that still reaches target — conserves long-range assets for distant threats); `weapon_range()` dynamically falls back when magazines depleted; `weapon_variant` field on Missile entity; MissilePanel shows specific weapon name ("Meteor BVRAAM") instead of generic class
- [x] **Fuel model** — `fuel_pct` on all units; per-tick burn rates (moving vs idle) per unit type; `low_fuel` events in log; fuel bar in UnitPanel
- [x] **RTB / Rearm mission** — `rtb` mission type; air and naval route to nearest valid friendly base (dynamic: captured bases drop off the list automatically); ground and emplaced SAMs rearm in place; `rearming` state suppresses combat; `rtb_complete` event; RTB button in UnitPanel; air units set `airborne=False` on landing, `True` on new mission takeoff; `valid_base_types` in unit_types.json controls which objective types a unit class can use (air → airfield, naval → port/base)
- [x] Side-level goals in scenario JSON (`"goals": {"blue": [{"type": "hold", "objective_id": "amari_ab", "priority": 1}], "red": [...]}}`)
- [x] Commander AI per side: re-evaluates every 5 ticks (`REEVAL_INTERVAL`) and assigns/reassigns unit missions to fill goal gaps, never disrupting units already serving a goal or mid-RTB
- [x] Player interface: GoalsPanel UI — assign/reorder/remove goals per side via `/goals/{side}` REST endpoint, not missions to individual units
- [x] **Fuel exhaustion & damaged-formation speed** — an aircraft that hits 0% fuel while airborne is lost (`fuel_exhausted` event, destroyed; a transport takes its cargo with it); ships at 0% drift dead in the water and ground units halt. Previously such aircraft hung in the air, stationary, forever. Root causes of running dry fixed: (1) `_transit_speed` scaled air formations by `damage_state`, which for air is the fraction of aircraft remaining, so a mauled squadron crawled home at ~30% speed and ran out short of base; air now transits at normal speed (ships and battalions still slow when damaged); (2) surveillance aircraft fled threats even while on RTB, bouncing between flee and home until they flamed out; flee is now skipped on RTB, like evasion. Verified: 0 flameouts across 5 Baltic seeds × 400 ticks and in Tri-Islands; the Baltic MiG-29 and ASC 890, which previously never completed RTB, now land and cycle sorties. Baltic seeded baseline intentionally changed by this fix.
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
- [x] **Amphibious & airborne transport** — `engine/transport.py`. A ground battalion whose SECURE/DEFEND objective is on another landmass (`terrain.landmass_id`/`same_landmass`; works on Earth too, e.g. Gotland vs Stockholm) is paired with a transport of its side, which runs a `LIFT` mission: `to_pickup` (ship → friendly port, or a coastal `base` within 10 km of the sea, else a beach; aircraft → friendly airfield on the battalion's landmass; the battalion marches to the matching embark point) → `loading` → **embarked** (battalion moved from `engine.units` to `engine.embarked`, so combat/detection/capture ignore it) → `to_drop` → `unloading` → battalion put ashore, resumes its mission on foot; transport RTBs. Methods: **beach** (`terrain.landing_site`: nearest coast to the objective on its landmass, mild preference for the approach side), **airland** (target airfield if not enemy-held, else nearest non-enemy airfield on the target landmass), **paradrop** (airborne-capable only, 10 km short of the objective, 10% HP loss). Transport destroyed with cargo → battalion lost (`lost_in_transit`); transport diverted home (bingo) → battalion offloaded at the base and re-planned. Load/unload times are sim-minutes scaled by tick duration. Data: `transport` block on transport types (`mode`, `carries` classes, `load_ticks`/`unload_ticks`, `paradrop`); ground `transport_class` light/medium/heavy (default heavy) and `airborne_capable`. New types: `c130j_transport` (light), `il76md_transport` (light+medium), `lpd_rotterdam`, `ropucha_lst` (all classes; realistic low fuel burn). Only manoeuvre battalions are liftable (not SAMs/emplaced units). **Commander**: never uses transports for combat goals; never reassigns battalions mid-lift; sends a ground unit across water only if some transport could carry it, choosing the battalion with the fastest estimated delivery (march + crossing). Mission AI never routes a ground unit across water. Events: `lift_assigned`, `embarked`, `troops_landed`, `lost_in_transit`. UI: embarked battalions hidden on the map; UnitPanel shows CARGO / EMBARKED ON / AWAITING LIFT and lift phase/method; EventLog renders the events. Tri-Islands test scenario now has an LPD + C-130J (Aurelia) and an LST + Il-76MD + VDV BTG (Borvia), each with a cross-island `capture` goal. Verified (seed 2): Aurelia's marines land by LPD and take Sudovo AB (T+1430); the unescorted Il-76 carrying the VDV is shot down (VDV lost), the commander falls back to the LST and the T-72 battalion lands and takes Northcape AB (T+1603); with Aurelia's air defence removed the VDV paradrops and takes Northcape AB at T+81. Also fixed a pre-existing routing bug found here: land/naval A* emitted the start/goal *cell centres* as waypoints, which can sit in the wrong domain (a ship in a narrow bay) and pin the unit against the terrain guard forever. Baltic baseline unchanged. **Not yet**: transports don't wait for escort/air superiority (unescorted airlift into an air defence is simply shot down); one battalion per transport; no reinforcement/resupply runs.
- [x] **Landing-point acceptance (what can land where)** — transport type `transport.landing`: `anywhere` (**CB90** squadron, `cb90_squadron`: any coast incl. rocky shore, light only, fast, short range), `beach` (Ropucha LST: mapped beaches only), `well_deck` (Rotterdam LPD: mapped beaches, stands off 6 km and lands by landing craft), `port` (**RO-RO** ferry, `roro_ferry`: only into a port its side holds, at both ends; carries heavy battalions; load/offload time ÷ port quality, i.e. the existing `base_quality`, so a damaged port is slower). **Beaches**: a fictional map may list beach stretches (top-level `beaches`, coordinate lines); `terrain.is_beach()` within 4 km. A map without beach data, **including Earth for now**, treats every coast as a beach (Baltic unchanged; a real coast classification is a later data task). **Runways**: `Objective.runway` = `rough` < `paved` < `paved_long` (default: airfield → paved, others none); transport aircraft `transport.runway_min` (C-130J `rough`, Il-76MD `paved`) is checked at pickup and air-landing site. **Range check**: a lift is only planned if the transport can go to pickup → drop → nearest usable friendly base on its fuel (cruise burn per km, routing factor, 10% reserve). So a CB90 (~445 km range) is never sent on the 250 km Tri-Islands crossing it couldn't return from. Tri-Islands now has beaches (drawn yellow on the map), runway classes (Sudovo AB is a rough strip: C-130 yes, Il-76 no), and Aurelia gets a CB90 squadron, a RO-RO and a second armoured battalion with a **staged invasion**: capture Borvograd port (P4) then Sudovo AB (P5). Verified (seed 2): marines land by LPD and take the port at T+1306; one tick later the commander assigns the RO-RO, which offloads the Leopards in the captured port (T+2098); they take Sudovo AB (T+2258). Also fixed two pre-existing RTB problems found here: (1) RTB re-planned its route every tick (now only when there's no route or the base changed; 3.4× faster on this scenario); (2) ships counted inland army `base` objectives as home ports and sailed for them forever (naval bases must now be a `port` or a `base` within 10 km of water). Baltic seeded runs identical at 120 and 400 ticks.
- [x] **Builder goals + suggested goals** — the scenario builder now edits and **saves goals** (previously a built scenario had none): a GOALS section for the active side lists coalition-wide and per-nation goals (sorted by priority), add/remove by owner/type/objective, loaded from and saved to the scenario's `goals`. **✦ SUGGEST** with a stance (`defensive` / `balanced` / `offensive`) calls `POST /advisor/goals` (`engine/advisor.py`): holds the side's key sites ordered by threat axis (distance to the nearest enemy-held site ÷ site value; up to 4/3/2 sites by stance, freeing forces for attack), assigning holds to the owning nation; ISR (`surveil`) on the maritime approach nearest the enemy if ISR assets exist; intercept with spare fighters; naval patrol of the nearest sea approach; strike the nearest enemy naval base (balanced/offensive); and for offensive a capture sequence, nearest enemy **port first** (RO-RO follow-on) then an airfield, only if reachable over land (`terrain.same_landmass` on the scenario's map) or the force has sealift/airlift, otherwise a rationale line telling you to add transports. Goal counts never exceed the side's forces. Each goal comes with a one-line reason shown in the builder. Suggesting replaces only the active side's goals.
- [ ] **Posture as an explicit setting** — per nation (with per-unit overrides): **readiness** (peacetime / heightened / war: sortie and reaction times, share of forces available, fuel/munitions loaded), **dispersal** (aircraft at main bases vs. dispersed road strips, Gripen `dispersed_basing`; ships in port vs. at sea), **EMCON policy** (radars on / restricted / silent, overriding today's automatic EMCON), **rules of engagement** (weapons hold / tight / free; fire only when fired upon). Posture changes are themselves **observable indicators** for the other side (B6): raising readiness or dispersing aircraft signals intent and can escalate.
- [ ] **Carriers (CVN/CVBG)** — large naval unit with flight deck; can spawn/recover aircraft; acts as mobile airbase; very high HP and RCS; requires dedicated CVBG escort screen (Burke, frigate). High priority escort scenario target.
- [x] **Base-type turnaround modifiers** — `Objective.base_quality: Optional[float]` (None = use the type default via `SimulationEngine._OBJECTIVE_TYPE_QUALITY`: base 1.3, port 1.1, airfield 1.0 baseline, city 0.5, bridge 0.4 — a scenario author can hand-tune one specific base, e.g. battle damage, without redefining the whole type). Per-unit-type `base_quality_sensitivity` (unit_types.json, default 1.0) controls how much that quality actually moves the unit's `rearm_ticks`: `quality_mult = clamp(1.0 + (1.0 − quality) × sensitivity, 0.4, 3.0)`, applied where `_burn_resources()` computes `rearm_ticks_left`, using the base the unit is already attributed to via `unit.rearm_base_id` (from the base-inventory work above) — so quality=1.0/no base attributed reproduces the exact pre-existing baseline (verified: 0 behavior change on `baltic_flashpoint.json`). Differentiated per the Gripen/F-35 example: `jas39e`/`jas39c` get `base_quality_sensitivity: 0.15` and `valid_base_types: ["airfield", "city"]` (barely slower on an improvised strip, can actually use one); `f35a` gets `base_quality_sensitivity: 1.8` (stealth coating/avionics need a proper facility — nearly doubles its rearm time on a rough site, and gains the most from a premier depot). Verified end-to-end: at a "city"-type base, Gripen 15→16 min, F-35 45→86 min; at a premier "base"-type depot, Gripen 15→14 min, F-35 45→21 min. Map objective popup shows the resolved `base_quality_effective`.
- [x] **Escort AI improvements** — threat-axis positioning (escort interposes on bearing from nearest enemy air); proactive threat intercept (escort breaks away to INTERCEPT when charge comes under fire); multi-escort coordination not yet implemented.
- [x] **EMCON AI** — SAM batteries start passive (emcon=False) and activate only when a threat enters weapon_km×1.2 range; stealth aircraft (stealth_emcon=true) go radar-silent when data-link network provides coverage and reactivate when intercepting; EMCON bootstrap in load_scenario() ensures correct initial state.
- [x] **Base inventory / supply chain** — `Objective.stores: Optional[Dict[str, float]]` (weapon_library name, legacy `aa`/`ag`/`as`, or `"fuel"` → abstract per-class fuel units via `SimulationEngine._FUEL_CAPACITY_UNITS`); `None` = unlimited, fully backward compatible with every scenario that doesn't opt in. `Unit.rearm_base_id` tracks which objective is currently supplying a unit's rearm — set on RTB arrival (air/naval) and on entering rearm-in-place (ground/emplaced SAMs now attribute their in-place resupply to the nearest friendly base too, via `_nearest_friendly_base()`). `_complete_rearm()` draws fuel and each preset magazine key from that base's `stores` (a key absent from `stores` stays unlimited — lets a scenario author constrain only the munitions they care about); a shortfall issues what's available and emits a `partial_rearm` event alongside `rtb_complete`. `_resupply_bases()` trickles every tracked key back toward its load-time ceiling each tick (`obj.resupply_rate` per key, or a default full-refill-over-48-sim-hours) — the passive stand-in for convoys/airlifts. `_resolve_objective_control()` halves remaining stores on a capture flip (partial transfer, not full). UI: the map's objective popup shows a live STORES readout (current/cap, red at zero); UnitPanel's loadout picker fetches `/unit-types` and annotates any preset the current rearm base can't fully stock with a non-blocking `⚠ weapon short/need` hint — presets stay selectable either way, matching the partial-rearm mechanic. `baltic_flashpoint.json` has three worked examples: Ämari AB well-stocked, Paldiski explicitly zeroed on `harpoon_blk2`/`atacms` ("no anti-ship stores at all"), Pskov AB scarce on `r77` with a slow `resupply_rate` (supply-line disruption). Scenario Builder UI for editing stores deferred — set via scenario JSON for now (same as `goals` before their UI existed).
- [x] **Territorial boundaries + airspace / EEZ respecting** — the 12nm territorial-sea/airspace polygon system, `neutral_countries` obstacle routing, and the builder+sim-overlay toggleable layer were already mostly built from earlier terrain work; two real gaps closed it out. (1) `SimulationEngine.neutral_countries` was derived from `all_obj_countries - coalitions`, i.e. only countries with a scenario *objective* could ever be neutral — in `baltic_flashpoint.json` that computed to an **empty set** (only estonia/russia have objectives, and both are coalition-assigned), so the entire system was dead code in the shipped scenario despite the `coalitions` block deliberately listing 5 objective-less countries (latvia/lithuania/poland/finland/sweden) specifically to exempt them. Fixed: `terrain._load_countries(); self.neutral_countries = set(terrain._c_names) - set(country_to_side.keys())` — now correctly resolves to `{belarus, germany, denmark, norway}`. (2) Added the missing 200nm EEZ layer so naval routing respects it while air keeps the narrower 12nm airspace, per the roadmap split: `terrain._load_eez()`-equivalent logic (folded into `_load_countries()`, reusing its already-computed per-country land polygons) builds EEZ via **Voronoi median-line approximation** — seeds a Voronoi diagram from sampled coastline points tagged by owning country (`shapely.voronoi_polygons(..., ordered=True)`), groups cells by country, caps each at a 200nm buffer of its own coast, subtracts land. A raw 200nm-buffer union was rejected: in a sea this narrow every country's 200nm buffer overlaps almost the whole Baltic, so naive sequential claiming would badly over-allocate to small coastal countries; Voronoi seeding approximates the real median-line convention instead (verified: every country's EEZ area is 1.3–3.9× its 12nm zone, proportional to open-ocean coastline). `which_country_eez()`/`is_in_neutral_eez()` mirror the existing 12nm functions (with fallback to the 12nm check if EEZ data fails to build). `find_route_naval()` now uses a coarser dedicated grid (`_NAVAL_EEZ_GRID_DEG`/`_NAVAL_EEZ_PAD_DEG`, same reasoning as the air router's coarser grid — a 200nm obstacle dwarfs the fine coastal router's usual padding) and gained the destination-country exemption `find_route_air()` already had (a unit routing *to* a neutral country's own waters isn't blocked from arriving). `/territories` now returns both zones tagged `properties.zone` ("territorial"/"eez") in one FeatureCollection; the existing single "TERRITORY" toggle in both `MapView.tsx` and `BuilderMap.tsx` renders EEZ as a wider/lighter wash under a more opaque 12nm inner band — no new UI control needed. One-time cost at first `_load_countries()` call (process startup, not per scenario-load — cached via `_c_loaded`) grew from ~1.6s to ~3.1s (Voronoi + 200nm buffering on simplified coastlines); verified negligible per-tick/per-route cost even in the worst case (repeated re-routing around a real EEZ obstacle every tick during RTB: ~7ms/call). Known limitation carried over unchanged from the pre-existing 12nm system: the country polygon data and theater clip box are Baltic-specific, same as before — not a new limitation.
- [ ] **Neutrality-to-belligerent escalation** — moved to **B4** (relations side) and **Integration** (clash-phase incident detection).

---

### A3 — Unified Entity Model ⬜ *(formerly Phase 2.5)*

Pull forward within Track A if the current Unit/Missile split becomes a scalability bottleneck — e.g. when adding loitering munitions, sea drones with payloads, or carrier air wings.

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

### A4 — Unit-level Learning ⬜ *(formerly Phase 3)*

- [ ] After-action record saved per scenario run (unit survival, damage dealt/taken, mission outcomes)
- [ ] Experience weights stored per unit ID / scenario (JSON sidecar alongside scenario file)
- [ ] Weights bias tactical choices: standoff range, aggression, target priority
- [ ] Example: F-16 that died approaching a defended target learns to delay until SEAD complete
- [ ] Requires: `numpy` + `scipy` in sim/requirements.txt

---

### A5 — Team-level Learning ⬜ *(formerly Phase 4)*

- [ ] Experience stored **per coalition** and carried **across scenarios** (not only repeated runs of the same one)
- [ ] "Fresh run" toggle — play a scenario without loading learned memory (memory is kept, just not used)
- [ ] Side-level experience aggregated from all unit after-action records
- [ ] Commander AI reads team weights to adjust objective priority and unit assignment
- [ ] PyTorch MPS backend for weight updates (Apple Silicon GPU, never CUDA)
- [ ] Visible improvement: re-running the same scenario produces qualitatively different tactics
- [ ] Requires: `torch` (mps device) in sim/requirements.txt

---

### A6 — Force Composition Testing ⬜ *(formerly Phase 5)*

> A standalone test bench for the clash phase: hand-built forces on a fixed budget, without the strategic layer. Track B's economy later replaces the fixed budget with a dynamic one. The cost data (`unit_cost_musd`, weapon `cost_musd`) has moved to the Shared Foundation, since both tracks need it.

Design question: what does a given budget actually buy you, and does a drone-heavy navy beat a frigate-heavy one in a Baltic scenario? Assign a side a fixed procurement budget and let the scenario builder spend it. Run the same scenario with different force compositions and compare outcomes.

- [ ] **Scenario budget mode** — optional `"budget": {"blue": 5000, "red": 5000}` (M$) field in scenario JSON. When present, builder enforces a running spend total per side and prevents placing units that exceed the remaining budget.
- [ ] **Budget UI in Scenario Builder** — side-panel budget bar showing total allocated vs remaining per side; unit picker shows cost per unit next to the type name; placing a unit deducts the cost; removing it refunds; loadout changes update the delta in real time.
- [ ] **Force comparison mode** — save multiple scenario variants (same objectives, same budget, different force compositions) and replay all of them back-to-back; after-action summary shows win rate, objective hold time, unit survival per variant. Primary tool for answering "drone swarm vs FDI frigate" questions.
- [ ] **Future-force types** — add low-cost autonomous categories to `unit_types.json`: `ucav_attritable` (Loyal Wingman-class, ~3 M$), `usv_strike` (surface drone, ~2 M$), `uuv_torpedo` (underwater drone, ~5 M$), `loitering_munition_battery` (Shahed/Switchblade equivalent, ~0.5 M$/unit). These should have low HP, low RCS, and be available in large swarms within the same budget envelope as a handful of manned platforms.
- [ ] **Budget-aware Commander AI** — in future-force scenarios, Commander may dynamically reconstitute lost cheap units from a reserve pool (simulating production capacity) rather than treating every loss as permanent; manned platforms never reconstitute.

### A7 — ISR & Intelligence Picture ⬜

Today detection is binary and instant (radar/visual/sonar/ESM: in range → perfectly known, out of range → unknown). Real ISR is layered, delayed, uncertain and costly.

- [x] **Track quality instead of yes/no** (step 1) — `engine/intel.py` `IntelPicture` on `SimulationEngine.intel`, updated every tick. Each side keeps a `Track` per enemy unit it has observed: last-seen position/heading/speed and tick, source of the last fix (`radar` / `esm` / `sonar`), and an identification level that never decreases: `contact` (domain only) → `class` (e.g. fighter, corvette) → `type` (exact type). Radar or ESM inside 60% of the detecting range identifies the type; sonar only the class. Position uncertainty = sensor error (radar 0.5 km, ESM 8 km, sonar 3 km) + last speed × time since seen, capped per domain. Unseen tracks expire per domain (air 1 h, subs 3 h, ships/ground 12 h). Destruction is only known if a friendly sensor covers the spot, otherwise the dead unit stays as a stale track until it expires. State: `intel.{blue,red}` list of tracks with `age_min`, `live`, `uncertainty_km`. **UI**: BLUE/RED perspective now draws the enemy from that side's tracks, not the truth. Live type-identified contacts appear as before. Class/contact-level contacts get a generic hostile symbol for their domain with no sensor/weapon rings. Stale tracks are faded ghosts at the last-known position with a dashed uncertainty ring and an age label. Clicking an enemy in a side view shows the track (status, ID level, source, ±km, last speed/heading), not its true HP/loadout. Also added the six transport types to the frontend NATO symbol table (they were missing). **Combat is unchanged** (still needs a live detection to fire); Baltic seeded baseline identical. Not yet: AI/commander don't use the picture (they still see live truth within their detection), no non-sensor sources.
- [ ] **Additional ISR sources** beyond own-platform sensors (satellites ✅ step 2, SIGINT ✅ step 4, drones ✅ step 3; remaining: HUMINT/OSINT, COMINT, coastal radar chains):
  - [x] **SIGINT/ELINT** (step 4) — unit_types `sigint_km`: passive, line-of-sight-limited (radar horizon from both altitudes) detection of enemy units **with a real radar switched on** (`emcon=True` and sensor ≥ 20 km; infantry eyes and passive stations aren't emitters). Class-level ID, type inside 50% of `sigint_km`, ±5 km position. Feeds the intel picture only (not fire control). New types: `rc135w_rivet_joint` (500 km), `il20m_coot` (400 km), `sigint_station` (ground, 40 m mast, 250 km but horizon-limited to ~50 km vs. surface emitters, far more vs. aircraft). EMCON discipline now matters: a passive SAM or a ship with radar off stays out of the enemy's SIGINT picture. Not yet: COMINT on battalion radio traffic.
  - **Satellites**: optical (no cloud/night) and SAR (all-weather) imagery on a revisit schedule per side (passes every N hours over a region), seeing ships in port, aircraft on airfields, ground units in the open. Some nations own them, others rely on allies (ties to relations/dependency).
  - **SIGINT/ELINT**: long-range detection and rough location of emitters (radars, comms) — extends the existing ESM idea to dedicated platforms and ground stations. EMCON discipline becomes a real counter.
  - **Dedicated ISR platforms**: MALE/HALE drones (MQ-9, RQ-4), MPA, AEW (already present), coastal surveillance radars.
  - **HUMINT/OSINT** (abstract, strategic layer): coarse, delayed reports of mobilisation, port activity, unit movements.
- [x] **ISR drone unit types** (step 3) — `mq9b_seaguardian` (MALE, 300 km maritime radar, ~30 h), `rq4b_global_hawk` (HALE, 17 km altitude, 400 km), `orion_uav` (Russian MALE, slow, 120 km). Surveillance-flagged (GMTI vs ground, GCI cueing) with `expendable: true`: drones don't flee fighters like crewed AEW/MPA/SIGINT aircraft do (they still keep their orbit outside known SAM envelopes). New commander goal **`surveil`** (objective or area, default 1 air): filled **only** by surveillance assets (AEW, MPA, SIGINT, drones), which are no longer drafted into any other goal. Previously an AWACS could be assigned a patrol or intercept slot. GoalsPanel offers SURVEIL (ISR). Armed drone variants: still A3. Not yet: drones can't be on the ground at dispersed strips; no small tactical UAVs.
- [x] **Satellites as constellations, not map units** (step 2) — `engine/space.py` `SpaceISR` on `SimulationEngine.space`. Scenario `constellations`: per-nation `{id, name, owner, sensor: optical|sar, id_level, revisit_h, phase_h, sites_per_pass, site_radius_km, maritime_detect_prob}` plus `weather.cloud_cover`. Each pass (on the revisit schedule from scenario start) images `sites_per_pass` enemy-held ports/airfields/bases (rotating, ports first) and records into the owner side's intel picture as `source: "satellite"` (±0.2 km): ships in port, aircraft on the ground (not airborne), ground units within the footprint. **Optical** needs local daylight (solar time from longitude, 07–18) and no cloud (per-site roll vs. `cloud_cover`). **SAR** works in any weather, and with `maritime_detect_prob` also sweeps the open sea for ships. A transport caught **loading troops** raises an `indicator` event (`troops_loading`) for the owner side: the first raw input for B6 indicators & warnings. Events: `satellite_pass` (imaged / clouded / dark sites, contacts), `indicator`. State: `constellations` (next pass, last pass summary). Satellite randomness uses its own per-pass RNG, so combat is identical with or without satellites (verified on Tri-Islands), and the Baltic scenario has none (baseline unchanged). Tri-Islands: Aurelia has an optical constellation (type-level ID, 3 h revisit) plus contracted commercial SAR (6 h); Borvia a military SAR (4 h, open-sea sweep); 30% cloud. Islands are at ~UTC−8, so Aurelia's optical is dark for the first night. Not yet: no weather layer beyond a flat cloud chance, the owner tasks sites by a fixed rotation (no "look where the threat is"), coverage is shared only within the owner's coalition, and nobody acts on indicators yet (B6).
- [x] **AI uses the picture** (step 5) — (1) intercept/strike units with no live target (own sensor, data link, AWACS cue) now fly toward the freshest **classified** intel track of a valid target class (≤15 min old for aircraft, ≤6 h for ships/ground), e.g. a satellite fix of ships in port, ingress altitude for surface targets, orbiting on arrival; they still need their own detection to fire. (2) The commander's "objective under pressure" (extra air slot) now uses its side's tracks seen in the last 60 min, not true enemy positions. Baltic seeded baseline intentionally changed (fighters now chase tracks instead of orbiting blind); 0 flameouts across 5 seeds. Not yet: track quality doesn't gate fire control (combat still uses live detection), no deliberate ISR tasking ("send the drone where we lost the fleet").
- [ ] **ISR as a target and a cost** — shooting down drones/AEW, jamming, dazzling satellites (abstract), emission control; ISR assets cost money in Track B.

---

## Track B — Strategy (Build-up Phase)

The nation-level game: economy, industry, trade, diplomacy and the decision whether to go to war. It runs on a **strategic tick** (days to weeks of sim time) and must work **standalone**: until Integration is done, a war declared in Track B resolves through a simple **placeholder combat model** (force-strength comparison with randomness), so the strategic layer can be built and tested without the clash sim.

### B1 — Nations & Setup ⬜

- [ ] **Nation model (full)** — builds on the Shared Foundation nation entity: GDP, PPP, population, defence spending share, treasury, existing order of battle (as abstract force counts per unit type), production capacity per category (air/naval/ground/munitions). Baltic/Arctic nations first.
- [ ] **Default coalitions** — real-world alliances and conflicts as defaults (NATO, CSTO, bilateral ties, active conflicts). Player can override them at setup.
- [ ] **Setup flow** — the player picks their nation (or a whole coalition), adjusts coalitions, sets the start date and sets their own goals.
- [ ] **Setup advisor** — so a player never has to build a setup from scratch: pick a nation and a high-level aim ("defend and prosper", "take Gotland", "deter"), and the advisor proposes (a) **goals**: the aim decomposed into concrete goals (hold capital/ports/air bases ordered by threat axis, surveil approaches, intercept, reserve, and for offensive aims the capture sequence, e.g. seize a port before heavy follow-on); (b) **force composition** from the real order of battle at the start date (B2 projection) or from a budget (costs, Shared Foundation), matched to those goals (an aim across water flags the sealift/airlift it needs, and an air-defence gap flags SAMs); (c) **posture** (A2). Every part can be accepted, edited or rejected. Must share its reasoning with AI force planning (B6), so AI nations and the human's advisor think alike. First step done in the builder: suggested goals (see A2 "Builder goals").
- [ ] **Hidden per-nation goals** — every nation (AI and human) has its own goals. AI goals are not shown to the human player.
- [ ] **Strategic tick loop** — a separate, strongly accelerated time loop (days to weeks per tick) with its own state broadcast, independent of the 60 s clash loop.

### B2 — Economy ⬜

- [ ] **Economic engine** — GDP grows or shrinks each strategic tick, affected by defence spending share, war damage, sanctions and trade disruption. The defence budget funds procurement, with production lead times and capacity limits.
- [ ] **Domestic multiplier** — the sticker price isn't the net cost to the economy. Money spent at home flows back into GDP through jobs, wages, tax revenue and supplier chains. Money spent abroad leaves the economy, and the *supplier's* economy receives it instead. Each purchase has a **domestic content share**: buy ≈ 0–10%, licence-build ≈ 40–70%, develop at home ≈ 85–100%. That share feeds back into GDP through a fiscal multiplier, partly offset by tax revenue. Placeholder values, to be calibrated against open-source data on real deals.
- [ ] **Future start dates** — project each nation's forces to the start date from announced procurement (deliveries, retirements) plus economic capacity. Uses the existing current/future unit variants (e.g. ASC 890 → GlobalEye, Gotland → A26).

### B3 — Defence Industry & Arms Trade ⬜

- [ ] **Industrial base per nation** — which unit and weapon types each nation can build, with a production efficiency per category (e.g. Sweden: fighters, subs, AShM; Poland: armour via the K2 licence; US: almost everything). Building outside your specialisms costs more and takes longer, and some types (e.g. 5th-gen fighters) can't be built at all without a technology base. Home development brings tech spillover over time (raising efficiency in that category).
- [ ] **Specialization benefits** — economies of scale: the more a type is produced across the coalition, the lower the unit cost and the higher the production rate. Coalition members gain by focusing on their specialisms and buying the rest from partners.
- [ ] **Procurement options** — *buy* from a foreign supplier (cheapest, fastest, most dependent), *licence-build* at home (middle ground: higher cost, partial independence, builds up local industry over time), or *develop at home* (most expensive and slowest, fully independent, money stays in the economy — see B2). Real-world **offset agreements** (supplier commits to buying from or investing in the customer's industry) are a negotiable middle path that raises the domestic share of a foreign purchase.
- [ ] **Exports** — anything a nation builds itself (developed or licence-built) can be offered for export, earning revenue and making the buyer dependent on you.
- [ ] **Component-origin restrictions** — each unit and weapon type has a bill of origin listing which nations supplied its key components (engine, radar, seeker, etc.). Each component supplier gets a **re-export veto**, the way ITAR-controlled parts work in reality (e.g. Gripen's US-made F414 engine gives the US a say in Gripen exports). The more domestic the content, the fewer vetoes and the more freely you can export.
- [ ] **Veto behaviour** — a component supplier decides from *its* own relations with the buyer. It may approve, block, or demand something in return. If it blocks, the exporter can drop the deal or redesign the component at home (cost + time, but it removes that veto for good).
- [ ] **Supplier dependency** — each foreign-sourced unit and munition records its supplier nation. Running it needs the supplier: spare parts, munitions resupply, and upgrades/software support (e.g. F-35 logistics systems). If the supplier leaves the coalition, goes neutral, embargoes or becomes hostile, dependent forces lose readiness over time (falling availability, slower rearm, no resupply of that munition type). In standalone Track B this is an abstract readiness factor; Integration maps it onto clash-phase units and base `stores`.
- [ ] **Self-sufficiency trade-off** — producing everything at home is resilient and keeps the money in your economy (stronger GDP growth, a wider industrial base, export income), but costs more per unit, so the same budget buys a smaller force *now*. Buying abroad gets a bigger force sooner, but money leaves the economy and dependency builds up. All three effects (force size, GDP impact, dependency risk) must be visible so the AI and the player can weigh them over the long run, not only on sticker price.

### B4 — Diplomacy & Relations ⬜

Builds on the relations/reputation data model in the Shared Foundation.

- [ ] **Relations dynamics** — actions move the bilateral relations scores: arms exports, vetoes, territorial violations, attacks, alliance changes.
- [ ] **Export fallout** — exporting to a buyer that a third nation sees as an adversary lowers your relations with that third nation, even if it's a friend or coalition partner. Relations with the buyer improve. The penalty scales with how hostile the third nation is to the buyer and how significant the system is (artillery shells < SAMs < fighters). The AI weighs export revenue and influence against the relations cost before agreeing to a sale.
- [ ] **Veto fallout & supplier reputation** — vetoes have a diplomatic cost for the nation that uses them.
  - *Directly affected parties*: the vetoed exporter, and the would-be buyer, lose relations with the vetoing nation. Each veto also raises their **diversification drive**, i.e. how likely they are to home-source that component, find another supplier, or prefer suppliers without such strings in future deals. Repeated vetoes make the effect stronger.
  - *Third parties*: each nation has a public **supplier reliability reputation**, built from its history of vetoes, embargoes and support cut off during crises. Every nation watches it. When reliability drops, nations with *similar* dependencies on that supplier (same component types, same platforms) also raise their diversification drive and may start home-sourcing or switching, even though they were never vetoed themselves. Relations with the vetoing nation take a smaller hit across the board, larger for nations that sympathise with the vetoed party.
  - *Net effect*: a veto buys short-term control at the cost of long-term market share and influence. Vetoing often speeds up competitors' industrial independence. The AI weighs this before vetoing, and AI buyers factor supplier reliability into every procurement choice (buy / licence / develop).
- [ ] **Alliances form and break** — nations can form, join, leave and break alliances during play, driven by relations. Arms dependency is an input: a supplier gains leverage over its customers, and breaking an alliance carries the cost of losing support for supplier-dependent forces.
- [ ] **Neutrality-to-belligerent escalation** *(moved from A2)* — each neutral country tracks an `outrage` score (0–100), now a special case of the relations score. Score increments: overflying their territory without objective (+5/incident), conducting combat in their airspace (+25), attacking their assets (+50), bombing their cities (+75). When `outrage >= 100` the country joins the coalition opposite the offending side; if both sides have offended, the country joins neither and activates its own SAMs/coast-defence. `coalition_change` event in log. Scenario can mark countries as `forced_neutral: true` to prevent automatic joining. The clash-phase incident detection is part of Integration; the relations side lives here.

- [ ] **Space capabilities** — buying/launching national satellites (high cost, long lead time), buying **commercial imagery** as a cheap partial substitute (delayed, lower revisit, the vendor's nation can cut access, which ties to supplier reliability/dependency in B3), and relying on an ally's constellation (relations-dependent). **Anti-satellite (ASAT)** action (direct-ascent kill, co-orbital, jamming/dazzling) as a major escalation step with heavy relations/reputation cost for the user (B4), and debris that can degrade *everyone's* constellations.

### B5 — Strategic UI ⬜

- [ ] **Strategic dashboard (time series)** — every strategic quantity is tracked per strategic tick and shown as history charts in the UI, the way resources are in a 4X game. This covers GDP / PPP, defence budget and its spend breakdown (domestic vs foreign), treasury, production queues, force size by category, relations scores (the player's nation vs every other nation), public reputations (e.g. supplier reliability), dependency exposure (share of the force tied to each foreign supplier) and diversification drive. Major events (vetoes, exports, alliance changes, war declarations) are marked on the timeline so cause and effect are visible. **Fog of intent applies**: the player sees their own scores, public reputations and observable actions, but not AI nations' hidden goals or their private relations with each other.
- [ ] **Decision prompts for the human player** — any major decision affecting the player's nation that would move relations, reputation or the economy pauses the sim (or auto-pauses, configurable) and asks the player. Examples: a component veto request on another nation's export, an incoming arms-export request, a procurement choice (buy / licence / develop) above a cost threshold, an alliance invitation or exit, an offset negotiation, a response to a veto against you. Each prompt shows the options with **projected effects** (relations change per affected nation, reputation change, GDP/budget impact, dependency change). AI nations make the same decisions on their own. Optional later: per-category **delegation** ("let my advisor handle export approvals under X M$") so low-stakes prompts don't flood the player.

### B6 — Strategic AI ⬜

- [ ] **AI force planning** — each AI nation spends its budget on a force mix that fits its goals and the threats it sees, weighing the specialization/dependency/self-sufficiency trade-offs from B3.
- [ ] **AI trade & diplomacy decisions** — AI nations decide on exports, vetoes, offsets and alliance moves using the same projected effects shown to the human in B5.
- [x] **Indicators & warnings — first cut (clash phase)** — `engine/intent.py` `IntentModel` on `SimulationEngine.intent`. Each side assesses every enemy nation from **its own intel picture only** (tracks + satellite indicator events; tracks now carry `nation` from class-level ID upward). Indicators (weight): troops seen loading via satellite (4, memory, 6 h half-life); amphibious ship at sea heading for us (3), transport aircraft heading for us (2), RO-RO/merchant heading for us (1) — "heading for" = an own objective within a 35° cone and 700 km; amphibious ship in an enemy port (1) and battalion staged within 20 km of an enemy **port** (0.5), both from sightings ≤6 h old (satellite revisit); combat aircraft within 150 km of own objectives (0.3 each, ≤1.5). Score → **LOW < 2 ≤ ELEVATED < 4 ≤ HIGH < 7 ≤ IMMINENT**. Likely target = own objective inbound transports point at, else the own port/airfield nearest the enemy's amphibious concentration. `threat_level` event when the level rises, with hysteresis (re-announced at most every 3 h). **Reaction**: at HIGH+ with a likely target, the commander gets two temporary priority-0 coalition goals (hold + surveil the likely target), rebuilt each evaluation and not stored as player goals. State `assessments.{blue,red}`; UI **INTEL ASSESSMENT** panel (perspective side, both in god view) and log warnings. Also: ground hold/capture slots now go only to units that can move and aren't air-defence batteries (a Patriot/S-400 used to be drafted to "defend" objectives). Verified on Tri-Islands (seed 2): red goes HIGH at T+124 on Aurelia's LPD "heading for Borvograd (311 km)", about 14 sim-hours before the landing (T+971). Blue goes ELEVATED on the Ropucha inbound. Baltic seeded baseline changed only by the SAM-slot fix (HIMARS instead of Patriot defends Ämari); 0 flameouts.
- [ ] **Indicators & warnings — full** (remaining from the original item): nations infer each other's intent from *observed* activity, only where their ISR (A7) actually sees it: transports massing and loading at ports/airfields, battalions moving to embarkation points, sealift/airlift capacity built up in Track B procurement beyond what defence needs, reach of that lift (lift that can cross a large body of water points at specific targets), readiness changes, reserves called up. Each nation keeps an estimate per rival ("probability X intends to attack Y within N days") with confidence, which feeds the war decision (preemption) and decision prompts for the human ("Borvia is loading LSTs at Borvograd — raise readiness?"). Deception is part of it: exercises as cover, feints, maskirovka, emission control to hide intent.
- [ ] **War decision** — the AI decides whether and when to attack: because conquest is in its goals, or as a preemptive strike when it judges an attack is coming and striking first pays off. Peace is a valid outcome.

---

## Integration — Where the Tracks Meet ⬜

Connects the strategic layer (Track B) with the clash sim (Track A). Each item can be done as soon as both sides it touches exist.

- [ ] **Two-speed time handover** — build-up (strategic ticks) → clash (60 s ticks) when a war starts, and back to build-up when fighting stops. Replaces Track B's placeholder combat model.
- [ ] **Forces → units** — abstract force counts from Track B are turned into placed clash-phase units (positions from bases/objectives, loadouts from the munitions stockpile).
- [ ] **Clash results → strategy** — losses, munitions spent, captured territory and war damage feed back into the economy, production needs and relations.
- [ ] **Supplier dependency in combat** — readiness loss from B3 mapped onto clash units: availability, rearm time, and base `stores` resupply per supplier.
- [ ] **ISR picture across phases** — the same intelligence picture (A7) drives both the clash (track quality, fire control) and the build-up (indicators & warnings, B6); what a nation's ISR saw in build-up carries into the clash and vice versa.
- [ ] **Clash incidents → relations** — territorial violations, combat in neutral airspace and attacks on neutrals detected in the clash sim drive B4's relations and outrage.
- [ ] **Victory evaluation** — each nation wins if it achieves its own goals, judged across both phases. Not zero-sum: everyone can win, or nobody.
- [x] **Delegation levels in the clash phase — first step** — `engine/decisions.py` `DecisionManager` on `SimulationEngine.decisions`. AI code calls `gate(engine, side, category, key, make_proposal)` before a gated action. Levels per side and category: `ask` (queued; the sim auto-pauses if enabled), `ask_major` (asks only if the proposal is major), `inform` (AI's recommendation applied, player notified), `auto` (silent). **Only human sides are asked**: every side is AI/auto by default (scenario `"human_sides": ["blue"]`, optional `"delegation": {"blue": {category: level}}`, or toggled live), so behaviour is unchanged unless opted in (Baltic baseline identical). Gated now: **`indicator_response`** (the HIGH+ threat reaction from I&W: reinforce = hold + ISR, the AI recommendation / monitor = ISR only / ignore; major at IMMINENT) and **`invasion`** (first lift toward an objective: launch / hold; always major). Reserved categories shown in the UI: `objective_change`, `posture`. Decisions are cached per key with a TTL (6 h / 24 h) so the question isn't repeated every tick. Unanswered prompts fall back to the recommendation after 30 sim-minutes, counted only while the sim runs, so a paused sim waits for you. Human-side defaults: ask for indicator response, invasion and posture; inform for objective changes. REST: `GET /decisions`, `POST /decisions/{id} {option}`, `POST /delegation/{side} {human, auto_pause, levels}`. Events `decision_required` / `decision_made` (by player / inform / timeout). UI: decision cards (title, evidence, options with effects, recommended highlighted) that resume the sim once the queue it paused for is empty; **⚖ DELEGATION** panel (human toggle, auto-pause, level per category). Verified in the browser: blue human → sim paused at T+2 with two launch decisions; launched the marines and held the armour; the sim resumed and the lifts followed the answers. Also fixed: REST rebroadcasts (goals/decisions/delegation) re-appended the current tick's events, duplicating log lines.
- [ ] **Delegation levels — remaining**: gate objective changes (commander adding/dropping/retasking goals, committing reserves), posture changes (once A2 posture exists), strikes on cities and entering neutral territory; show expected effects per option (B5 projections); let the player reverse an "inform" decision; time-pressure handling (`timeout_min` per category).
- [ ] **Pause & steer** — the human can pause at any point in either phase and adjust macro goals (nation strategy) or micro goals (a specific force's objective).

---

## Scale-out ⬜ *(formerly Phase 8)*

- [ ] Global theater (country, EEZ and terrain data beyond the Baltic/Arctic clip box)
- [ ] Multiplayer — several human nations, each with goals hidden from the others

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
  "map": "earth | tri_islands (optional, default earth)",
  "coalitions": { "blue": ["estonia", "..."], "red": ["russia"] },
  "goals": { "blue": [ { "type": "hold", "objective_id": "...", "priority": 1 } ], "estonia": [ ... ], "red": [ ... ] },
  "relations": { "estonia": { "russia": -90 } },
  "reputations": { "usa": { "supplier_reliability": 70 } },
  "units": [ { "id": "...", "nation": "sweden", "side": "blue|red (optional if nation is in a coalition)", "unit_class": "air|ground|naval", "unit_type": "fighter|armor|artillery|infantry|frigate|cruiser", "sidc": "...", "lat": ..., "lon": ... } ]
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
