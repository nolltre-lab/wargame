"""
fire_control.py — Investment-decision framework for weapon firing.

Three independently improvable components:
  1. expected_benefit(target, pk, context)  — value of killing the target
  2. weapon_cost(name, data, unit, context) — cost of spending the round
  3. should_fire(benefit, cost, context)    — threshold comparison

select_weapon() ties them together and replaces the pure-PK weapon selector
in resolve_combat().  Each stub function documents what should be wired in when
the relevant system (logistics, supply chain, commander budget) is implemented.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, Optional, Tuple

if TYPE_CHECKING:
    from .unit import Unit
    from .objective import Objective


# ── FireContext ───────────────────────────────────────────────────────────────

@dataclass
class FireContext:
    """
    Theater-level state passed to every fire-control decision.

    Populated in resolve_combat() from what the sim already knows.
    Richer fields (objectives, commander aggression) will be threaded in as
    the Commander AI and logistics systems mature.
    """
    friendly_units: Dict[str, "Unit"] = field(default_factory=dict)
    objectives: Dict[str, "Objective"] = field(default_factory=dict)
    tick: int = 0
    # aggression ∈ [0.0, 1.0]: set by Commander AI per side.
    # 0 = conservative (fire only when cost-effective); 1 = aggressive (fire freely).
    # Stub: currently defaults to 0.5 for all sides.
    aggression: float = 0.5
    # Per-target survival probability given already-inbound friendly missiles.
    # Key = target unit_id.  Value = ∏(1 − pk_i) for each inbound missile from
    # the same side.  1.0 means no inbound missiles; 0.09 means two 0.7-PK
    # missiles are already en route and the target is probably already dead.
    # Populated from self.missiles in simulation.tick() before resolve_combat().
    inbound_survival: Dict[str, float] = field(default_factory=dict)


# ── Threat assessment ─────────────────────────────────────────────────────────

# Base threat weight by domain.  Represents "how much damage could this unit
# cause if left alive," calibrated roughly against single-unit kill potential.
_DOMAIN_THREAT: Dict[str, float] = {
    "air":        1.0,   # airborne threats can strike anywhere quickly
    "ground":     0.65,
    "sea_surface": 0.80,
    "subsurface": 0.90,  # submarines are stealthy and hard to re-engage
}


def threat_value(target: "Unit") -> float:
    """
    Intrinsic threat posed by `target` based on observable signals.

    Uses damage_state (speed degradation, observable via radar tracking) and
    emcon (radar silence, observable via ESM) rather than raw HP, which the
    opposing side cannot directly know.

    Air formations: damage_state == hp_frac (fewer aircraft visible on radar).
    Naval/Ground:   damage_state drives observed speed; emcon silence suggests
                    the fire-control radar may be down.

    Future improvements:
    - weapon reach: count friendly units inside target's weapon range
    - target ammo state: near-winchester target less dangerous (after mag tracking)
    - strategic weight: multiply by objective proximity / value
    """
    domain_base = _DOMAIN_THREAT.get(getattr(target, "domain", "ground"), 0.65)
    ds = getattr(target, "damage_state", 1.0)
    uc = getattr(target, "unit_class", None)
    uc_val = uc.value if uc is not None else "ground"

    if uc_val == "air":
        # Formation size is radar-countable; damaged = fewer aircraft still airborne.
        observable = max(0.2, ds)
    else:
        # Speed reduction is observable; floor at 0.35 (still moving = still a threat).
        observable = max(0.35, ds)

    # Silent unit: fire-control radar may be out — reduce assessed threat by 25%.
    emcon = getattr(target, "emcon", True)
    emissions_factor = 1.0 if emcon else 0.75

    return domain_base * observable * emissions_factor


# ── Benefit function ──────────────────────────────────────────────────────────

def expected_benefit(target: "Unit", pk: float, context: FireContext) -> float:
    """
    Expected utility of one engagement on `target` with hit probability `pk`.

    benefit = threat_value(target) × pk × survival_probability

    survival_probability is the chance the target is still alive when this
    missile arrives, given the friendly missiles already in flight to it.
    With N inbound missiles at average PK p, survival ≈ (1−p)^N.  This
    naturally produces:
      - First shot against an air threat: full benefit (survival=1.0)
      - Second shot at same target (0.7 PK first): benefit × 0.30
      - Third shot: benefit × 0.09 — below threshold, so the unit stops firing
      - Cross-unit: if two ships each have a missile inbound, a third ship sees
        survival=0.09 and withholds fire — exactly what coordinated fires look like
    """
    survival = context.inbound_survival.get(target.id, 1.0)
    return threat_value(target) * pk * survival


# ── Weapon cost functions ─────────────────────────────────────────────────────

# Base opportunity cost [0.0, 1.0] per round when magazines are full.
# Lower = fire more freely; higher = reserve as last resort.
# Calibrated as a rough proxy for scarcity + strategic value of the weapon.
WEAPON_BASE_COST: Dict[str, float] = {
    # ── Long-range BVR missiles ───────────────────────────────────────────────
    "r37m":        0.78,  "meteor":      0.82,  "aim120d":     0.78,
    "aim120c7":    0.62,  "r77_1":       0.60,  "r77":         0.55,
    # ── WVR missiles ──────────────────────────────────────────────────────────
    "aim9x":       0.40,  "iris_t_air":  0.38,  "r74m2":       0.38,
    # ── Premium SAMs (limited, hard to restock) ───────────────────────────────
    "pac3_mse":    0.90,  "40n6":        0.85,  "sm6":         0.88,
    "9m96e2":      0.80,  "aster30":     0.75,  "48n6e3":      0.72,
    "camm_er":     0.62,  "essm":        0.58,  "sm2":         0.62,
    "9m96e":       0.68,  "aster15":     0.60,  "camm":        0.52,
    "amraam_er":   0.65,  "iris_t_sl":   0.55,  "9m317me":     0.55,
    "s300f_rif":   0.68,  "57e6":        0.32,  "9m100":       0.30,
    # ── Anti-ship / land-attack cruise missiles ───────────────────────────────
    "jsm":         0.88,  "rbs15mk4":    0.80,  "rbs15mk3":    0.75,
    "p800_oniks":  0.78,  "nsm":         0.72,  "harpoon_blk2": 0.68,
    "kalibr":      0.85,  "p1000_vulkan": 0.82, "kh35u":       0.60,
    "tomahawk":    0.90,  "taurus":      0.88,
    "iskander_bm": 0.85,  "iskander_kr": 0.82,
    "atacms":      0.80,  "gmlrs":       0.55,
    # ── Air-to-ground ──────────────────────────────────────────────────────────
    "sdb_gbu39":   0.45,  "jdam_gbu38":  0.35,
    "kh29t":       0.30,  "kh31p":       0.50,
    # ── Guns (high rate-of-fire, low per-round cost) ──────────────────────────
    "phalanx":     0.05,  "ak630":       0.05,
    "bofors57":    0.12,  "bofors40":    0.08,  "ak130":       0.10,
    # ── Torpedoes (very hard to replace at sea) ───────────────────────────────
    "mk48":        0.85,  "tp45":        0.80,  "t53":         0.75,
}

_DEFAULT_WEAPON_COST = 0.50   # fallback for any weapon not in the table


def weapon_cost(
    weapon_name: str,
    weapon_data: dict,
    unit: "Unit",
    context: FireContext,
) -> float:
    """
    Opportunity cost of expending one round of `weapon_name`.

    cost = base_cost × scarcity_factor × logistics_factor

    base_cost:        fixed strategic value per weapon type (WEAPON_BASE_COST)
    scarcity_factor:  rises as remaining rounds drop (stub → 1.0)
    logistics_factor: rises when nearest rearm is far / contested (stub → 1.0)

    Future improvements:
    - scarcity_factor: (remaining / initial) ↘ 1→2× as magazine empties
    - logistics_factor: km to nearest friendly base with this weapon in stock
      × base_quality multiplier (road strip vs full depot)
    - theater_scarcity: if < N rounds remain across ALL friendly units, multiply
    """
    base = float(WEAPON_BASE_COST.get(weapon_name, _DEFAULT_WEAPON_COST))
    sf = _scarcity_factor(weapon_name, unit)
    lf = _logistics_factor(unit, context)
    return base * sf * lf


def _scarcity_factor(weapon_name: str, unit: "Unit") -> float:
    """
    Multiplier on weapon cost as magazine empties.

    Stub: always 1.0.
    Wire in when base inventory tracking is implemented (Phase 5):
      remaining = unit.magazines.get(weapon_name, 0)
      initial   = initial_magazines_at_rearm[weapon_name]
      if remaining <= 2:
          return 2.0     # last shots — conserve aggressively
      return 1.0 + (1.0 - remaining / initial) * 0.5
    """
    return 1.0


def _logistics_factor(unit: "Unit", context: FireContext) -> float:
    """
    Multiplier on weapon cost based on rearm accessibility.

    Stub: always 1.0.
    Wire in when base inventory / supply chain is implemented (Phase 5):
      nearest_base_km = _distance_to_nearest_rearm(unit, context)
      return 1.0 + min(1.0, nearest_base_km / 500.0)
        # doubles cost when rearm base is 500+ km away
    """
    return 1.0


# ── Fire threshold ────────────────────────────────────────────────────────────

def should_fire(benefit: float, cost: float, context: FireContext) -> bool:
    """
    Fire if expected benefit justifies the cost.

    Fires when:  benefit / cost  ≥  threshold(aggression)

    aggression=0.0 → threshold=1.0 (break-even: only fire when benefit ≥ cost)
    aggression=0.5 → threshold=0.75
    aggression=1.0 → threshold=0.5  (fires even when cost is 2× benefit)

    Future improvements:
    - per-weapon-class override thresholds (SAMs more conservative than CIWS)
    - suppress if total magazine below a reserve floor
    - escalation ladder: raise threshold when own losses exceed a ratio
    - commander may lock certain weapons behind explicit unlock (nuclear release etc.)
    """
    if cost <= 0.0:
        return benefit > 0.0
    ratio = benefit / cost
    threshold = 1.0 - context.aggression * 0.5   # [1.0, 0.5] range
    return ratio >= threshold


# ── Master weapon selector ────────────────────────────────────────────────────

def select_weapon(
    attacker: "Unit",
    target: "Unit",
    dist_km: float,
    context: FireContext,
) -> Optional[Tuple[str, dict]]:
    """
    Choose the best weapon from attacker's named magazines for this target.

    Selection criterion: maximise (expected_benefit − weapon_cost) subject to
    the should_fire() threshold.

    Returns (weapon_name, weapon_data) or None when no weapon passes muster.
    Replaces combat._select_weapon in resolve_combat() — callers without a
    FireContext should construct a default one rather than calling this directly.
    """
    from .combat import compute_pk, WEAPON_LIB   # lazy import to avoid circular

    best_wname: str = ""
    best_wdata: dict = {}
    best_score: float = -float("inf")
    found = False

    for wname, count in (attacker.magazines or {}).items():
        if wname not in WEAPON_LIB or count == 0:
            continue
        w = WEAPON_LIB[wname]
        pk = compute_pk(w, target.domain, target.rcs, target.speed, dist_km)
        if pk <= 0.0:
            continue
        benefit = expected_benefit(target, pk, context)
        cost    = weapon_cost(wname, w, attacker, context)
        if not should_fire(benefit, cost, context):
            continue
        score = benefit - cost
        if not found or score > best_score:
            best_score = score
            best_wname = wname
            best_wdata = w
            found = True

    return (best_wname, best_wdata) if found else None
