export type Side = 'blue' | 'red';
export type UnitClass = 'air' | 'ground' | 'naval';
export type MissionType = 'secure' | 'defend' | 'patrol' | 'area_patrol' | 'intercept' | 'rtb' | 'escort' | 'lift';
export type MissionStatus = 'en_route' | 'on_station';
export type ObjectiveType = 'airfield' | 'port' | 'city' | 'bridge' | 'maritime' | 'base';

export interface Mission {
  type: MissionType;
  objective_id: string | null;
  patrol_lat: number | null;
  patrol_lon: number | null;
  target_unit_id: string | null;
  status: MissionStatus;
  // lift missions (transports)
  lift_phase?: 'to_pickup' | 'loading' | 'to_drop' | 'unloading' | null;
  lift_method?: 'beach' | 'airland' | 'paradrop' | null;
  lift_ticks_left?: number;
}

export interface Nation {
  id: string;
  name: string;
  coalition: Side | null;
}

export interface Unit {
  id: string;
  name: string;
  side: Side;
  nation: string | null;
  lat: number;
  lon: number;
  heading: number;
  speed: number;
  altitude: number;
  unit_class: UnitClass;
  unit_type: string;
  max_speed: number;
  hp: number;
  max_hp: number;
  destroyed: boolean;
  airborne: boolean;
  sensor_km: number;
  weapon_km: number;
  valid_targets: UnitClass[];
  mission: Mission | null;
  waypoints: [number, number][];
  // Logistics
  loadout: string;
  magazines: Record<string, number>;  // {"aa": 8, "ag": 4, "as": 0}
  fuel_pct: number;
  home_base_lat: number | null;
  home_base_lon: number | null;
  rearming: boolean;
  rearm_ticks_left: number;
  awaiting_loadout: boolean;
  loadout_selection_ticks_left: number;
  pending_loadout: string | null;
  rearm_base_id: string | null;   // objective currently supplying this unit's rearm (null = unlimited)
  loadout_presets: string[];
  weapons: WeaponInfo[];   // per-weapon breakdown for ring selector (sorted by range desc)
  data_link: boolean;
  is_surveillance: boolean;
  sensor_arc_deg: number | null;
  sensor_bi_cone: boolean;
  altitude_m: number;
  rcs: number;
  emcon: boolean;
  domain: string;   // "air" | "ground" | "sea_surface" | "subsurface"
  damage_state: number;  // [0.0, 1.0]: 1.0 = undamaged; drives speed, sensor range, radar loss
  // Troop transport
  cargo: string[];             // transports: ids of embarked battalions
  lift_id: string | null;      // ground: transport assigned to carry it
  embarked_on: string | null;  // ground: transport currently carrying it (hidden from the map)
}

export interface Objective {
  id: string;
  name: string;
  lat: number;
  lon: number;
  type: ObjectiveType;
  controlling_side: Side | null;
  country: string | null;
  // Base inventory (Phase 2 supply chain). null/undefined = unlimited stores.
  stores?: Record<string, number> | null;
  resupply_rate?: Record<string, number> | null;
  stores_max?: Record<string, number> | null;  // replenishment ceiling, server-computed
  // Turnaround facility quality (1.0 = standard airfield baseline). base_quality is the
  // scenario-author override (null = use the type default); base_quality_effective is
  // the resolved value actually applied to rearm time (server-computed either way).
  base_quality?: number | null;
  base_quality_effective?: number;
  runway?: 'rough' | 'paved' | 'paved_long' | null;   // aircraft acceptance (null = type default)
}

export type Coalitions = { blue: string[]; red: string[] };

export interface WeaponInfo {
  key: string;
  label: string;
  range_km: number;
  count: number;  // rounds remaining; -1 if not tracked (builder mode)
  category: string;  // "aa" | "ag" | "as" | "gun"
  target_classes: string[];
}

export interface SimMissile {
  id: string;
  firer_id: string;
  firer_name: string;
  target_id: string;
  target_name: string;
  weapon_label: string;   // human-readable name, e.g. "Meteor BVRAAM"
  weapon_variant: string; // weapon library key, e.g. "meteor", "sm6", "kalibr"
  missile_class: string;  // "cruise_missile" | "ballistic_missile" | "air_missile" | "torpedo" | ""
  side: Side;
  ammo_type: string;  // "aa" | "ag" | "as" (derived from target class, drives routing)
  lat: number;
  lon: number;
  origin_lat: number;
  origin_lon: number;
  target_lat: number;
  target_lon: number;
  heading: number;
  speed_kmh: number;
  altitude_m: number;
  rcs: number;
  ticks_remaining: number;
  total_ticks: number;
  waypoints?: [number, number][];
}

export interface CombatEvent {
  // troop-lift fields
  method?: string;
  // satellite_pass / indicator fields
  constellation?: string;
  imaged?: string[];
  clouded?: string[];
  dark?: string[];
  contacts?: number;
  indicator?: string;
  level?: string;
  title?: string;
  option?: string;
  by?: string;
  score?: number;
  detail?: string;
  // coalition_change fields
  nation?: string;
  from_coalition?: Side | null;
  to_coalition?: Side | null;
  units_switched?: number;
  type: 'engagement' | 'destroyed' | 'captured' | 'out_of_ammo' | 'low_fuel' | 'rtb_complete' | 'partial_rearm' | 'bingo_fuel' | 'winchester' | 'commander_assign' | 'missile_intercept' | 'sensor_loss' | 'coalition_change'
    | 'lift_assigned' | 'embarked' | 'troops_landed' | 'lost_in_transit' | 'fuel_exhausted'
    | 'satellite_pass' | 'indicator' | 'threat_level' | 'decision_required' | 'decision_made';
  attacker_id?: string;
  attacker_name?: string;
  target_id?: string;
  target_name?: string;
  damage?: number;
  target_hp?: number;
  target_max_hp?: number;
  unit_id?: string;
  unit_name?: string;
  objective_id?: string;
  objective_name?: string;
  objective?: string;
  ammo_type?: string;
  mission?: string;
  goal_type?: string;
  side?: Side;
  tick?: number;
  // missile_intercept fields
  interceptor_id?: string;
  interceptor_name?: string;
  firer_name?: string;
  missile_type?: string;
}

export interface SideGoal {
  type: 'hold' | 'capture' | 'intercept' | 'patrol' | 'strike' | 'surveil';
  priority: number;
  objective_id: string | null;
  area_lat: number | null;
  area_lon: number | null;
  ground_count: number;
  air_count: number;
  naval_count: number;
  nation?: string | null;   // owning nation; null/absent = coalition-wide goal
}

/** One side's read of an enemy nation's intent (engine/intent.py) */
export interface ThreatAssessment {
  about: string;
  score: number;
  level: 'LOW' | 'ELEVATED' | 'HIGH' | 'IMMINENT';
  likely_target: string | null;
  indicators: { kind: string; detail: string; weight: number; tick: number }[];
}

/** Delegation / pending decisions (engine/decisions.py) */
export interface PendingDecision {
  id: string;
  side: Side;
  category: string;
  key: string;
  title: string;
  detail: string;
  options: { id: string; label: string; effect: string }[];
  recommended: string;
  major: boolean;
  created_tick: number;
  timeout_min: number;
}
export interface DecisionState {
  pending: PendingDecision[];
  policy: Record<Side, { human: boolean; auto_pause: boolean; levels: Record<string, string> }>;
  categories: Record<string, string>;
  levels: string[];
  history: { tick: number; side: Side; category: string; option: string; title: string; by: string }[];
  paused_for_decision: boolean;
}

/** Satellite constellation (engine/space.py) */
export interface Constellation {
  id: string;
  name: string;
  owner: string;
  sensor: 'optical' | 'sar' | string;
  side: Side | null;
  revisit_h: number;
  next_pass: string | null;
  last_pass: { tick: number; imaged: string[]; clouded: string[]; dark: string[]; contacts: number } | null;
}

/** One side's knowledge of an enemy unit (engine/intel.py) */
export interface IntelTrack {
  target_id: string;
  domain: 'air' | 'ground' | 'sea_surface' | 'subsurface';
  lat: number;
  lon: number;
  heading: number;
  speed_kmh: number;
  last_seen_tick: number;
  first_seen_tick: number;
  source: 'radar' | 'esm' | 'sonar' | string;
  id_level: 'contact' | 'class' | 'type';
  unit_class: UnitClass | null;
  unit_type: string | null;
  class_label: string | null;
  destroyed: boolean;
  age_min: number;
  live: boolean;
  uncertainty_km: number;
}

export interface SimState {
  sim_time: string;
  tick: number;
  running: boolean;
  units: Unit[];
  objectives: Objective[];
  events: CombatEvent[];
  blue_detected: string[];
  red_detected: string[];
  goals: { blue: SideGoal[]; red: SideGoal[] };
  nations: Record<string, Nation>;
  intel: { blue: IntelTrack[]; red: IntelTrack[] };
  missiles: SimMissile[];
  blue_detected_missiles: string[];
  red_detected_missiles: string[];
  tick_duration_s: number;
  map: string;   // "earth" or a fictional map id (e.g. "tri_islands")
  constellations: Constellation[];
  assessments: { blue: ThreatAssessment[]; red: ThreatAssessment[] };
  decisions: DecisionState;
  speed_multiplier: number;
}

export type WsOutMessage =
  | { type: 'assign_mission'; unit_id: string; mission_type: MissionType; objective_id?: string; patrol_lat?: number; patrol_lon?: number; target_unit_id?: string }
  | { type: 'clear_mission'; unit_id: string };

export interface LoadoutPreset {
  label: string;
  magazines: { aa?: number; ag?: number; as?: number };
  weapon_km?: number;
}

export interface RingToggles {
  sensor: boolean;
  airWeapon: boolean;
  surfaceWeapon: boolean;
  territory: boolean;
}

export interface UnitTypeInfo {
  display_name: string;
  unit_class: UnitClass;
  // Procurement cost estimates (million USD) — a unit is a formation of unit_size.count platforms
  unit_size?: { count: number; label: string };
  platform_cost_musd?: number;
  unit_cost_musd?: number;
  cost_note?: string;
  sensor_km: number;
  weapon_km: number;
  attack_per_tick: number;
  default_hp: number;
  max_speed_kmh: number;
  valid_targets: UnitClass[];
  notes?: string;
  rearm_ticks?: number;
  data_link?: boolean;
  altitude_m?: number;
  rcs?: number;
  is_surveillance?: boolean;
  sensor_arc_deg?: number;
  sensor_bi_cone?: boolean;
  loadout_presets?: Record<string, LoadoutPreset>;
}

export interface TheaterInfo {
  id: string;
  name: string;
  description: string;
  default_coalitions?: Coalitions;
  map?: string;   // "earth" (default) or a fictional map id
}

export interface BuilderMission {
  type: MissionType;
  objective_id: string | null;
  patrol_lat: number | null;
  patrol_lon: number | null;
  target_unit_id: string | null;
}

export interface BuilderUnit {
  id: string;
  side: Side;
  nation?: string | null;
  unit_type: string;
  unit_class: UnitClass;
  lat: number;
  lon: number;
  name: string;
  airborne: boolean;
  loadout: string;
  home_base_lat: number | null;
  home_base_lon: number | null;
  initial_mission: BuilderMission | null;
}
