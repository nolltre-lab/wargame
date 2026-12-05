import { create } from 'zustand';
import type { SimState, Unit, Objective, CombatEvent, SideGoal, SimMissile } from '../types';

const MAX_LOG_EVENTS = 50;

export type Perspective = 'god' | 'blue' | 'red';

interface SimStore extends Omit<SimState, 'events'> {
  latestEvents: CombatEvent[];
  eventLog: CombatEvent[];
  selectedUnitId: string | null;
  selectedMissileId: string | null;
  selectedWeaponKey: string | null;   // which weapon chip is active
  selectedWeaponRange: number | null; // that weapon's range_km (drives ring override)
  perspective: Perspective;
  selectUnit: (id: string | null) => void;
  selectMissile: (id: string | null) => void;
  setSelectedWeapon: (key: string | null, range: number | null) => void;
  setPerspective: (p: Perspective) => void;
  setSimState: (state: SimState) => void;
  getSelectedUnit: () => Unit | null;
  getObjective: (id: string) => Objective | undefined;
  setGoals: (side: 'blue' | 'red', goals: SideGoal[]) => void;
}


export const useSimStore = create<SimStore>((set, get) => ({
  sim_time: '',
  tick: 0,
  running: false,
  units: [],
  objectives: [],
  blue_detected: [],
  red_detected: [],
  goals: { blue: [], red: [] },
  nations: {},
  intel: { blue: [], red: [] },
  missiles: [],
  blue_detected_missiles: [],
  red_detected_missiles: [],
  latestEvents: [],
  eventLog: [],
  selectedUnitId: null,
  selectedMissileId: null,
  selectedWeaponKey: null,
  selectedWeaponRange: null,
  tick_duration_s: 60,
  map: 'earth',
  constellations: [],
  assessments: { blue: [], red: [] },
  decisions: { pending: [], policy: { blue: { human: false, auto_pause: true, levels: {} }, red: { human: false, auto_pause: true, levels: {} } }, categories: {}, levels: [], history: [], paused_for_decision: false },
  speed_multiplier: 1,
  perspective: 'god',

  selectUnit: (id) => set({ selectedUnitId: id, selectedMissileId: null, selectedWeaponKey: null, selectedWeaponRange: null }),
  selectMissile: (id) => set({ selectedMissileId: id, selectedUnitId: null, selectedWeaponKey: null, selectedWeaponRange: null }),
  setSelectedWeapon: (key, range) => set({ selectedWeaponKey: key, selectedWeaponRange: range }),
  setPerspective: (p) => set({ perspective: p }),

  setSimState: (state) =>
    set((prev) => {
      // A tick's events arrive with its broadcast; REST calls (goals, decisions,
      // delegation) rebroadcast the same state — don't log those events twice.
      const incoming = state.tick !== prev.tick ? (state.events ?? []) : [];
      const newLog = incoming.length > 0
        ? [...incoming, ...prev.eventLog].slice(0, MAX_LOG_EVENTS)
        : prev.eventLog;
      return {
        sim_time: state.sim_time,
        tick: state.tick,
        running: state.running,
        units: state.units,
        objectives: state.objectives,
        blue_detected: state.blue_detected ?? [],
        red_detected: state.red_detected ?? [],
        goals: state.goals ?? prev.goals,
        nations: state.nations ?? prev.nations,
        intel: state.intel ?? { blue: [], red: [] },
        missiles: state.missiles ?? [],
        blue_detected_missiles: state.blue_detected_missiles ?? [],
        red_detected_missiles: state.red_detected_missiles ?? [],
        tick_duration_s: state.tick_duration_s ?? 60,
        map: state.map ?? 'earth',
        constellations: state.constellations ?? [],
        assessments: state.assessments ?? { blue: [], red: [] },
        decisions: state.decisions ?? prev.decisions,
        speed_multiplier: state.speed_multiplier ?? 1,
        latestEvents: incoming,
        eventLog: newLog,
      };
    }),

  getSelectedUnit: () => {
    const { units, selectedUnitId } = get();
    return units.find((u) => u.id === selectedUnitId) ?? null;
  },

  getObjective: (id) => get().objectives.find((o) => o.id === id),

  setGoals: (side, goals) =>
    set((prev) => ({ goals: { ...prev.goals, [side]: goals } })),
}));
