"""Procurement costs (Shared Foundation). Rough open-source estimates in
million USD from unit_types.json:

  unit type:  unit_size {count, label}, platform_cost_musd, unit_cost_musd
              (= count × platform cost: a squadron, battalion, battery or hull),
              cost_note, cost_basis ("estimate")
  weapon:     cost_musd per round, cost_note

A unit's loaded cost = unit_cost_musd + its loadout's magazines × per-round
weapon cost (magazines are for the whole unit). Legacy generic magazine keys
(aa/ag/as) have no weapon entry and cost nothing extra.
"""
from __future__ import annotations

from typing import Dict, Iterable, Optional

from .combat import UNIT_TYPE_LIB, WEAPON_LIB


def loadout_cost(unit_type: str, loadout: Optional[str] = None,
                 magazines: Optional[Dict[str, float]] = None) -> float:
    lib = UNIT_TYPE_LIB.get(unit_type, {})
    if magazines is None:
        presets = lib.get("loadout_presets", {})
        key = loadout if loadout in presets else next(iter(presets), None)
        magazines = presets.get(key, {}).get("magazines", {}) if key else {}
    return sum(float(n) * float(WEAPON_LIB.get(w, {}).get("cost_musd", 0.0)) for w, n in magazines.items())


def unit_cost(unit_type: str, loadout: Optional[str] = None) -> Dict[str, float]:
    platform = float(UNIT_TYPE_LIB.get(unit_type, {}).get("unit_cost_musd", 0.0))
    ammo = loadout_cost(unit_type, loadout)
    return {"platform": round(platform, 1), "loadout": round(ammo, 1), "total": round(platform + ammo, 1)}


def force_cost(units: Iterable[dict]) -> Dict[str, Dict[str, float]]:
    """{side: {platform, loadout, total, units}} for scenario-style unit dicts."""
    out: Dict[str, Dict[str, float]] = {}
    for u in units:
        c = unit_cost(u.get("unit_type", ""), u.get("loadout"))
        s = out.setdefault(u.get("side", "?"), {"platform": 0.0, "loadout": 0.0, "total": 0.0, "units": 0})
        for k in ("platform", "loadout", "total"):
            s[k] = round(s[k] + c[k], 1)
        s["units"] += 1
    return out
