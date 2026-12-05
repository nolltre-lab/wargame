// Procurement cost estimates (million USD) from unit_types.json — mirrors sim/engine/costs.py.
import type { UnitTypeInfo } from '../types';

export type WeaponCostLib = Record<string, { cost_musd?: number }>;

export function unitCost(info: UnitTypeInfo | undefined, loadout: string | undefined, weapons: WeaponCostLib) {
  const platform = info?.unit_cost_musd ?? 0;
  const presets = (info?.loadout_presets ?? {}) as Record<string, { magazines?: Record<string, number> }>;
  const key = loadout && presets[loadout] ? loadout : Object.keys(presets)[0];
  const mags = (key ? presets[key]?.magazines : undefined) ?? {};
  const ammo = Object.entries(mags).reduce((s, [w, n]) => s + (Number(n) || 0) * (weapons[w]?.cost_musd ?? 0), 0);
  return { platform, loadout: ammo, total: platform + ammo };
}

export function fmtMusd(m: number): string {
  if (!m) return '—';
  return m >= 1000 ? `$${(m / 1000).toFixed(1)}bn` : `$${Math.round(m)}M`;
}
