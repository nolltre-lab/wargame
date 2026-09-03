from __future__ import annotations

import json
import math
import random
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from .unit import Unit
from .missile import Missile
from .geo import haversine, bearing as geo_bearing

_LIB_PATH = Path(__file__).parent.parent / "data" / "unit_types.json"

# Strip _comment and weapon_library — those are not unit-type entries
_raw = json.loads(_LIB_PATH.read_text())
UNIT_TYPE_LIB: Dict[str, dict] = {k: v for k, v in _raw.items() if not k.startswith("_") and k != "weapon_library"}
WEAPON_LIB: Dict[str, dict] = _raw.get("weapon_library", {})

# Detection model constants
ESM_FACTOR = 2.5      # emitting unit visible to ESM at this multiple of its own radar range

# Reference RCS (m²) per target unit-class.
# sensor_km values are calibrated against these targets — a unit with lower RCS is
# harder to detect (scale < 1) and one with higher RCS is easier (scale > 1, capped at
# sensor_km).  Naval reference = typical medium frigate (3 000 m²) so the Visby at
# 150 m² correctly blends into sea clutter; air reference = typical fighter (5 m²);
# ground reference = a vehicle-sized target (50 m²).
REFERENCE_RCS: dict[str, float] = {
    "air":    5.0,
    "naval":  3000.0,
    "ground": 50.0,
}

# Pulse-Doppler notch parameters per attacker class.
# When a target flies perpendicular to the radar LOS, its Doppler shift ≈ 0 and
# the receiver filters it as ground clutter.  "depth" = fraction of normal range
# retained at perfect notch; "half_band_deg" = half-width of the notch band.
_NOTCH_PARAMS: Dict[str, dict] = {
    "air":    {"depth": 0.15, "half_band_deg": 12},  # modern look-down/shoot-down radar
    "naval":  {"depth": 0.22, "half_band_deg": 10},  # phased-array ship SAM radar
    "ground": {"depth": 0.25, "half_band_deg": 10},  # SAM battery (S-300/400, Patriot)
}

# Fallback capabilities when unit_type is unknown or absent
_CLASS_DEFAULTS: Dict[str, dict] = {
    "air":    {"sensor_km": 100.0, "weapon_km": 60.0,  "attack_per_tick": 25.0, "default_hp": 80.0},
    "ground": {"sensor_km": 8.0,   "weapon_km": 3.0,   "attack_per_tick": 15.0, "default_hp": 100.0},
    "naval":  {"sensor_km": 50.0,  "weapon_km": 30.0,  "attack_per_tick": 25.0, "default_hp": 150.0},
}

# Missile flight parameters by ammo type.
# unit_types.json "missile_params" entries override per type (e.g. JSM, P-1000 Vulkan).
_MISSILE_DEFAULTS: Dict[str, dict] = {
    "aa": {"speed_kmh": 3600, "altitude_m": 9000, "rcs": 0.02},   # BVR AAM (AMRAAM/R-77 class)
    "ag": {"speed_kmh": 800,  "altitude_m": 100,  "rcs": 0.08},   # Land-attack cruise / glide bomb
    "as": {"speed_kmh": 860,  "altitude_m": 10,   "rcs": 0.05},   # Anti-ship cruise missile
}

# Which unit classes can engage which
_VALID_TARGETS: Dict[str, List[str]] = {
    "air":    ["air", "ground", "naval"],
    "ground": ["ground", "naval"],
    "naval":  ["naval", "ground", "air"],
}


def caps(unit: Unit) -> dict:
    """Return capability dict for a unit, preferring library lookup over class defaults."""
    lib = UNIT_TYPE_LIB.get(unit.unit_type)
    if lib:
        return lib
    return _CLASS_DEFAULTS.get(unit.unit_class.value, _CLASS_DEFAULTS["ground"])


def default_hp(unit: Unit) -> float:
    return caps(unit)["default_hp"]


def sensor_range(unit: Unit) -> float:
    base = caps(unit)["sensor_km"]
    # Sensor arrays degrade with damage but never below 50% until destroyed.
    # Air formations lose proportional sensor coverage as aircraft are downed.
    sensor_factor = max(0.5, unit.damage_state)
    return base * sensor_factor


# ── Damage state ──────────────────────────────────────────────────────────────

def _apply_damage_state(unit: Unit) -> Optional[dict]:
    """
    Recompute unit.damage_state after an HP change and apply observable effects.

    damage_state [0.0, 1.0] drives:
      • movement speed (via ai._transit_speed)
      • sensor range (via sensor_range above)
      • random radar loss events when heavily damaged

    Returns a 'sensor_loss' event dict if the radar just went offline, else None.

    Design intent — observable signals the enemy side can actually track:
      Air formations:   damage_state = hp_frac  (fewer aircraft = directly radar-observable)
      Naval/Ground:     damage_state stays 1.0 until a class-specific threshold, then
                        degrades to a floor; manifests as slower observed movement speed.
      All units:        sensor loss is random at low damage_state — enemy ESM observes
                        silence; friendly side sees 'sensor_loss' event in log.
    """
    hp_frac = unit.hp / unit.max_hp if unit.max_hp > 0 else 0.0
    uc = unit.unit_class.value

    if uc == "air":
        # Surviving aircraft fly at full performance; formation size IS the degradation.
        new_ds = max(0.05, hp_frac)
    elif uc == "naval":
        # Propulsion damage sets in below 50% HP; floor at 0.25 (limping).
        if hp_frac >= 0.5:
            new_ds = 1.0
        else:
            new_ds = 0.25 + (hp_frac / 0.5) * 0.75
    else:  # ground
        # Mobility loss below 40% HP; floor at 0.3.
        if hp_frac >= 0.4:
            new_ds = 1.0
        else:
            new_ds = 0.3 + (hp_frac / 0.4) * 0.7

    unit.damage_state = new_ds

    # Random radar loss: rises from 0% chance at ds=0.35 to 60% at ds=0.
    # Only triggers when still emitting — a silent unit can't "lose" its silent state.
    if unit.emcon and new_ds < 0.35:
        loss_prob = (0.35 - new_ds) / 0.35 * 0.60
        if random.random() < loss_prob:
            unit.emcon = False
            return {
                "type": "sensor_loss",
                "unit_id": unit.id,
                "unit_name": unit.name,
                "side": unit.side.value,
            }
    return None


_MAG_TO_CLASS: Dict[str, str] = {"aa": "air", "ag": "ground", "as": "naval"}

# Fallback weapon_class for units that use generic ammo keys instead of named magazines
_GENERIC_WEAPON_CLASS: Dict[str, str] = {"aa": "bvr_missile", "ag": "bomb_gp", "as": "cruise_ship"}

# Maps unit domain → ammo key consumed when engaging it
DOMAIN_TO_AMMO: Dict[str, str] = {
    "air": "aa", "ground": "ag", "sea_surface": "as", "subsurface": "as",
}
# Maps unit domain → weapon target_class string for weapon_range() display lookups
DOMAIN_TO_TARGET_CLASS: Dict[str, str] = {
    "air": "air", "ground": "ground", "sea_surface": "naval", "subsurface": "submarine",
}

# Minimum expected PK for the AI to commit a weapon round to an engagement.
FIRE_PK_THRESHOLD: float = 0.15

# Reference RCS used when computing PK against missile-class targets (cruise_missile etc.)
# Separate from the unit-vs-unit reference which uses REFERENCE_RCS (calibrated to fighters/ships).
_MISSILE_RCS_REF: float = 0.05   # m²; typical sea-skimming cruise missile


def _range_factor(range_model: dict, weapon_range_km: float, distance_km: float) -> float:
    """
    Returns a [0.0, 1.0] multiplier representing how PK degrades with distance.
    Always 0.0 if distance_km > weapon_range_km.
    """
    if distance_km > weapon_range_km:
        return 0.0
    rm_type = range_model.get("type", "fixed")
    if rm_type in ("fixed", "effective_range"):
        return 1.0
    if rm_type == "linear_decay":
        pk_at_max = float(range_model.get("pk_at_max_range", 0.3))
        nez_km = float(range_model.get("no_escape_zone_km", 0.0))
        if distance_km <= nez_km:
            return 1.0
        denom = weapon_range_km - nez_km
        if denom <= 0:
            return 1.0
        t = (distance_km - nez_km) / denom   # 0 at NEZ, 1 at max range
        return 1.0 - t * (1.0 - pk_at_max)
    return 1.0


def compute_pk(
    weapon_data: dict,
    target_category: str,
    target_rcs: float,
    target_speed_kmh: float,
    distance_km: float,
) -> float:
    """
    Compute expected probability of kill for one weapon-vs-target matchup.

    target_category is either:
      - a domain string: "air" | "ground" | "sea_surface" | "subsurface"
      - a missile class:  "cruise_missile" | "air_missile" | "ballistic_missile" | "torpedo"

    Returns a value in [0.0, 1.0].  0.0 means the weapon cannot engage this target.
    """
    pk_fn = weapon_data.get("pk_function")
    if not pk_fn:
        return 0.0

    base = float(pk_fn.get("pk_base", 0.75))

    # Target-domain factor: 0.0 = weapon cannot engage this category
    target_factors: dict = pk_fn.get("target_factors", {})
    tf = float(target_factors.get(target_category, 0.0))
    if tf == 0.0:
        return 0.0

    # Range degradation
    rm = pk_fn.get("range_model", {"type": "fixed"})
    weapon_range_km = float(weapon_data.get("range_km", 0.0))
    rf = _range_factor(rm, weapon_range_km, distance_km)
    if rf == 0.0:
        return 0.0

    # Speed factor: faster targets are harder to kill (fewer miss-rate adjustments)
    sf_data = pk_fn.get("speed_factor", {})
    penalty_per_mach = float(sf_data.get("pk_per_mach_penalty", 0.0))
    target_mach = target_speed_kmh / 1225.0   # Mach at sea level approx
    speed_factor = max(0.05, 1.0 - penalty_per_mach * target_mach)

    # RCS factor: lower RCS → harder to hit
    rcs_data = pk_fn.get("rcs_factor", {})
    if rcs_data:
        # Missile-class targets use a missile-appropriate RCS reference,
        # not the fighter-calibrated reference used for unit-vs-unit detection.
        _missile_cats = {"cruise_missile", "air_missile", "ballistic_missile", "torpedo"}
        if target_category in _missile_cats:
            ref_rcs = _MISSILE_RCS_REF
        else:
            ref_rcs = float(rcs_data.get("reference_rcs_m2", 5.0))
        exponent = float(rcs_data.get("exponent", 0.25))
        rcs_scale = (max(1e-4, target_rcs) / ref_rcs) ** exponent
    else:
        rcs_scale = 1.0

    return min(1.0, base * tf * rf * speed_factor * rcs_scale)

def weapon_range(unit: Unit, target_class: str = "") -> float:
    """
    Max effective weapon range for the given target class.

    Named weapons (from WEAPON_LIB) take full priority: the range is derived
    from the weapon with the greatest range_km that can engage target_class.
    Exhausted weapons (count == 0) are excluded so a unit out of SM-6 correctly
    falls back to ESSM range.

    Falls back to weapon_km_override (loadout preset) or library weapon_km when
    the unit has only generic aa/ag/as keys.
    """
    mags = unit.magazines or {}
    if WEAPON_LIB and any(k in WEAPON_LIB for k in mags):
        max_range = 0.0
        for wname, count in mags.items():
            if wname not in WEAPON_LIB or count == 0:
                continue
            w = WEAPON_LIB[wname]
            tc = w.get("target_classes", [])
            if target_class and target_class not in tc:
                continue
            max_range = max(max_range, w["range_km"])
        return max_range  # 0.0 when all named weapons for this class exhausted

    # Legacy generic key path (units with aa/ag/as keys only)
    if target_class:
        # Map ground sub-classes back to canonical "ground" ammo key.
        # Submarines are NOT mapped to "naval" — generic "as" ammo cannot engage
        # submerged submarines; only named torpedo weapons with "submarine" in their
        # target_classes can. Missile classes (cruise_missile etc.) also never match
        # generic keys (interceptors must use named SAM weapons).
        if target_class.startswith("ground_"):
            canonical = "ground"
        else:
            canonical = target_class   # "air", "naval", "submarine", "cruise_missile", …
        # Require at least one non-exhausted ammo key that matches this class
        has_match = any(
            _MAG_TO_CLASS.get(k) == canonical and v != 0
            for k, v in mags.items()
        )
        if not has_match:
            return 0.0

    if unit.weapon_km_override is not None:
        return unit.weapon_km_override
    return caps(unit)["weapon_km"]


def radar_horizon_km(h_sensor_m: float, h_target_m: float) -> float:
    """Radar line-of-sight limit (km) via 4/3-earth model."""
    return 4.12 * (max(0.0, h_sensor_m) ** 0.5 + max(0.0, h_target_m) ** 0.5)


def notch_factor(attacker: Unit, target: Unit) -> float:
    """
    Pulse-Doppler notch degradation: returns a detection-range multiplier in [depth..1.0].

    Physics: when a target flies perpendicular to the radar line-of-sight its radial
    velocity ≈ 0.  Pulse-Doppler receivers reject near-zero Doppler returns as ground
    clutter, so the target effectively disappears from the radar picture.

    Only affects moving airborne targets (ground/naval targets have no meaningful Doppler
    notch benefit).  ESM detection is *not* affected — notching defeats reflected radar
    energy but the target's own emissions are still visible.
    """
    if target.unit_class.value != "air" or not target.airborne or target.speed < 50.0:
        return 1.0
    params = _NOTCH_PARAMS.get(attacker.unit_class.value)
    if params is None:
        return 1.0

    # Angle between target heading and the radar LOS (attacker → target)
    los_brng = geo_bearing(attacker.lat, attacker.lon, target.lat, target.lon)
    doppler_angle = abs((target.heading - los_brng + 180) % 360 - 180)
    # 0° = closing head-on, 90° = perpendicular (notch), 180° = fleeing directly away
    notch_dev = abs(doppler_angle - 90.0)   # 0 = perfect notch

    if notch_dev <= params["half_band_deg"]:
        t = notch_dev / params["half_band_deg"]     # 0 at centre, 1 at band edge
        return params["depth"] + (1.0 - params["depth"]) * t
    return 1.0


def _effective_altitude(unit: Unit) -> float:
    """Altitude for horizon calc. Air units on the ground use ~5m (airfield)."""
    if unit.unit_class.value == "air" and not unit.airborne:
        return 5.0
    return unit.altitude_m


def _radar_range(scanner: Unit, target: Unit) -> float:
    """
    Pure radar detection range — affected by horizon, RCS, and the Doppler notch.
    This is also the weapon-guidance range: radar-guided missiles need this lock.

    RCS scaling uses a class-specific reference so a Visby (150 m²) is correctly
    harder to detect than a typical frigate (3 000 m²) even though 150 m² is large
    in absolute terms.  Scale > 1 for easy targets (large RCS) is allowed but the
    final result is capped at sensor_km so no sensor detects beyond its rated range.

    Ground clutter penalty: fast-jet intercept radars (MiG-31, F-35, etc.) are nearly
    blind against individual ground targets — the surface return masks vehicles.
    Only dedicated SAR/GMTI platforms (is_surveillance=true, e.g. GlobalEye) can
    detect ground targets at their full rated range.
    """
    base = sensor_range(scanner)
    horizon = radar_horizon_km(_effective_altitude(scanner), _effective_altitude(target))
    ref_rcs = REFERENCE_RCS.get(target.unit_class.value, 5.0)
    rcs_scale = (max(1e-4, target.rcs) / ref_rcs) ** 0.25
    raw = min(base * rcs_scale, horizon) * notch_factor(scanner, target)

    # Air-to-ground clutter: non-GMTI airborne radars lose ~80% range vs ground targets.
    if scanner.unit_class.value == "air" and target.unit_class.value == "ground":
        scanner_lib = UNIT_TYPE_LIB.get(scanner.unit_type, {})
        if not scanner_lib.get("is_surveillance", False):
            raw *= 0.2

    return min(base, raw)


def unit_detection_range(scanner: Unit, target: Unit) -> float:
    """
    Situational-awareness range: the farther of radar or passive ESM detection.
    Used for FOW picture and knowing a target exists/where it is.
    ESM is NOT affected by the target's notch maneuver — it detects the target's
    own radar emissions, not reflected energy.
    """
    scanner_info = UNIT_TYPE_LIB.get(scanner.unit_type, {})
    target_info  = UNIT_TYPE_LIB.get(target.unit_type, {})

    # Submarines are underwater — surface radar cannot detect them.
    # Only ASW-capable units (other subs, MPA with sonar/MAD) can, using sonar range.
    if target_info.get("is_submarine", False):
        if not scanner_info.get("asw_capable", False):
            return 0.0
        asw_km = scanner_info.get("asw_sensor_km", 15.0)
        return asw_km   # pure sonar-based detection, no radar horizon

    radar_rng = _radar_range(scanner, target)
    esm_rng = 0.0
    if target.emcon:
        esm_raw = min(sensor_range(scanner), sensor_range(target) * ESM_FACTOR)
        # ESM (passive intercept of target's own emissions) is also line-of-sight
        # limited — radar waves travel in straight lines. High-altitude platforms
        # have a large horizon so this rarely constrains them; surface-to-surface
        # ESM is capped to the same ~32 km as radar for ships at 15 m mast height.
        esm_horizon = radar_horizon_km(_effective_altitude(scanner), _effective_altitude(target))
        esm_rng = min(esm_raw, esm_horizon)
    return max(radar_rng, esm_rng)


def unit_engagement_range(scanner: Unit, target: Unit) -> float:
    """
    Weapon-guidance range: the radar must hold lock for the missile to guide.
    A target in the Doppler notch is detectable via ESM (unit_detection_range)
    but cannot be engaged — the seeker filters it as ground clutter.
    """
    return _radar_range(scanner, target)


def effective_missile_pk(weapon_variant: str, target: Unit, units: Dict[str, Unit]) -> float:
    """
    Expected kill probability of one missile accounting for point-defense.

    raw_pk × (1 − max_intercept_pk) where max_intercept_pk is the best
    intercept probability available to defend the target (self-defence or
    the nearest escort with air-defence capability in weapon range).

    Used by inbound_survival to decide how many missiles are needed to
    saturate a defended target — without this, units always stop after the
    first shot because even one 0.6-PK missile drives survival to 0.4.
    """
    raw_pk = float(WEAPON_LIB.get(weapon_variant, {}).get("pk", 0.6))

    # Target self-defence
    target_lib = UNIT_TYPE_LIB.get(target.unit_type, {})
    max_ipk = float(target_lib.get("intercept_pk", 0.0)) if target_lib.get("intercept_capable", False) else 0.0

    # Nearby escort air-defence (same side, within their rated weapon range).
    # Use weapon_km from the type library (not loaded magazines) because a unit
    # might be mid-rearm with empty magazines but still has its fire-control radar.
    for u in units.values():
        if u.id == target.id or u.destroyed or u.side != target.side:
            continue
        u_lib = UNIT_TYPE_LIB.get(u.unit_type, {})
        if not u_lib.get("intercept_capable", False):
            continue
        aa_km = float(u_lib.get("weapon_km", 0))
        if aa_km > 0 and haversine(u.lat, u.lon, target.lat, target.lon) <= aa_km:
            max_ipk = max(max_ipk, float(u_lib.get("intercept_pk", 0.0)))

    return raw_pk * (1.0 - max_ipk)


def valid_targets(unit: Unit) -> List[str]:
    """Unit classes this unit can engage. Library entry overrides class default."""
    c = caps(unit)
    if "valid_targets" in c:
        return c["valid_targets"]
    return _VALID_TARGETS.get(unit.unit_class.value, [])


# Maps target class to the magazine key consumed when engaging it
_MAG_KEY: Dict[str, str] = {"air": "aa", "ground": "ag", "naval": "as"}


def count_for_ammo_class(magazines: dict, ammo_class: str) -> int:
    """
    Sum of all rounds that serve the given category (aa/ag/as/gun).
    Handles both named weapon keys (via WEAPON_LIB) and legacy generic keys.
    """
    total = 0
    for wname, count in magazines.items():
        if wname == ammo_class:
            total += count
        elif wname in WEAPON_LIB and WEAPON_LIB[wname].get("category") == ammo_class:
            total += count
    return total


def _select_weapon(
    attacker: Unit, target: Unit, dist_km: float
) -> Optional[Tuple[str, dict]]:
    """
    PK-based weapon selection from named magazines.
    Picks the weapon with the highest expected compute_pk() for this target.
    Returns None when no named weapon has PK above FIRE_PK_THRESHOLD, or when
    the attacker has only generic aa/ag/as ammo keys (caller falls back).
    """
    mags = attacker.magazines or {}
    best_wname: str = ""
    best_wdata: dict = {}
    best_pk: float = FIRE_PK_THRESHOLD   # must beat threshold to fire

    for wname, count in mags.items():
        if wname not in WEAPON_LIB or count == 0:
            continue
        w = WEAPON_LIB[wname]
        pk = compute_pk(w, target.domain, target.rcs, target.speed, dist_km)
        if pk > best_pk:
            best_pk = pk
            best_wname = wname
            best_wdata = w

    if not best_wname:
        return None
    return (best_wname, best_wdata)


def missile_detection_range(scanner: Unit, missile_alt_m: float, missile_rcs: float) -> float:
    """
    Radar detection range for a missile-like object.
    Missiles don't emit (no ESM boost), but they may be very low-altitude and low-RCS.
    Notch effect is not modelled — missile seekers aren't pulse-Doppler notch-able.
    """
    base = sensor_range(scanner)
    horizon = radar_horizon_km(_effective_altitude(scanner), missile_alt_m)
    ref_rcs = REFERENCE_RCS["air"]   # missiles are air-domain targets, calibrate vs fighter RCS
    rcs_scale = (max(1e-4, missile_rcs) / ref_rcs) ** 0.25
    raw = min(base * rcs_scale, horizon)
    return min(base, raw)


def _make_missile(
    attacker: Unit,
    target: Unit,
    damage: float,
    tick_duration_s: float = 60.0,
    weapon_name: str = "",
    weapon_data: Optional[dict] = None,
) -> Missile:
    """
    Create a Missile entity for an air/naval/SAM firing event.

    When weapon_name + weapon_data are provided (named weapon from WEAPON_LIB),
    flight parameters come from the library entry.  Otherwise the legacy
    _MISSILE_DEFAULTS path is used.

    ammo_type is always derived from the TARGET class (not the weapon category)
    so cruise-missile terrain routing (as → route around land) stays consistent.
    """
    ammo_type = _MAG_KEY.get(target.unit_class.value, "ag")

    # Derive missile_class for intercept resolution — mirrors the target_classes vocabulary.
    # Only offensive missiles (cruise, ballistic, torpedoes, BVR/WVR) are themselves
    # interceptable.  Defensive rounds (sam, gun, bombs) get "" so the intercept pass
    # ignores them.
    _wclass = (weapon_data or {}).get("weapon_class", "") if weapon_data else _GENERIC_WEAPON_CLASS.get(ammo_type, "")
    if _wclass in ("bvr_missile", "wvr_missile"):
        _missile_class = "air_missile"
    elif _wclass in ("cruise_ship", "cruise_land"):
        _missile_class = "cruise_missile"
    elif _wclass == "ballistic":
        _missile_class = "ballistic_missile"
    elif _wclass == "torpedo":
        _missile_class = "torpedo"
    elif _wclass in ("sam", "gun", "bomb_gp", "bomb_prec", "sead"):
        _missile_class = ""   # defensive or direct-fire: not a valid intercept target
    elif ammo_type == "aa":
        _missile_class = "air_missile"   # generic BVR missile
    elif ammo_type == "as":
        _missile_class = "cruise_missile"   # generic anti-ship cruise
    else:
        _missile_class = ""   # unclassified: not interceptable

    if weapon_data:
        speed = float(weapon_data["speed_kmh"])
        altitude = float(weapon_data.get("altitude_m", 100))
        rcs = float(weapon_data.get("rcs_m2", 0.05))
        weapon_label = weapon_data.get("label", weapon_name)
    else:
        lib = UNIT_TYPE_LIB.get(attacker.unit_type, {})
        params = {**_MISSILE_DEFAULTS.get(ammo_type, _MISSILE_DEFAULTS["ag"])}
        params.update(lib.get("missile_params", {}).get(ammo_type, {}))
        _AMMO_GENERIC = {"aa": "Air-to-Air Missile", "ag": "Air-to-Ground Weapon", "as": "Anti-Ship Missile"}
        preset = lib.get("loadout_presets", {}).get(attacker.loadout, {})
        mags = preset.get("magazines", {})
        primary = max(mags, key=lambda k: mags.get(k, 0)) if mags else ""
        weapon_label = preset.get("label", "") if primary == ammo_type else _AMMO_GENERIC.get(ammo_type, ammo_type.upper())
        speed = float(params["speed_kmh"])
        altitude = float(params["altitude_m"])
        rcs = float(params["rcs"])

    dist = haversine(attacker.lat, attacker.lon, target.lat, target.lon)
    km_per_tick = speed * (tick_duration_s / 3600.0)
    total_ticks = max(2, math.ceil(dist / km_per_tick))  # min 2 so UI sees it for ≥1 frame
    return Missile(
        id=f"m_{uuid.uuid4().hex[:8]}",
        firer_id=attacker.id,
        firer_name=attacker.name,
        target_id=target.id,
        target_name=target.name,
        side=attacker.side.value,
        weapon_label=weapon_label,
        weapon_variant=weapon_name,
        ammo_type=ammo_type,
        missile_class=_missile_class,
        lat=attacker.lat,
        lon=attacker.lon,
        origin_lat=attacker.lat,
        origin_lon=attacker.lon,
        target_lat=target.lat,
        target_lon=target.lon,
        heading=geo_bearing(attacker.lat, attacker.lon, target.lat, target.lon),
        speed_kmh=speed,
        altitude_m=altitude,
        rcs=rcs,
        damage=damage,
        ticks_remaining=total_ticks,
        total_ticks=total_ticks,
    )


def build_detection_picture(units: Dict[str, Unit]) -> Dict[str, Set[str]]:
    """
    Fog-of-war picture: for each side, the set of enemy unit IDs detected by
    ANY friendly unit (regardless of data-link status). Used for UI perspective
    filtering; separate from the combat detection gate.
    """
    active = [u for u in units.values() if not u.destroyed]
    enemy_side: Dict[str, str] = {"blue": "red", "red": "blue"}
    detected: Dict[str, Set[str]] = {"blue": set(), "red": set()}
    for scanner in active:
        e_side = enemy_side[scanner.side.value]
        for target in active:
            if target.side.value != e_side:
                continue
            if haversine(scanner.lat, scanner.lon, target.lat, target.lon) <= unit_detection_range(scanner, target):
                detected[scanner.side.value].add(target.id)
    return detected


def resolve_combat(
    units: Dict[str, Unit],
    tick_duration_s: float = 60.0,
    fire_ctx: Optional["fire_control.FireContext"] = None,
    inbound_survival: Optional[Dict[str, Dict[str, float]]] = None,
) -> Tuple[List[dict], Dict[str, List[str]], List[Missile]]:
    """
    Two-phase combat resolution for one tick.

    Air and naval units launch Missile entities (entities fly to target over
    subsequent ticks, damage applied on arrival).  Ground units apply damage
    immediately as before.

    inbound_survival: side → {target_id → survival_prob} for missiles already in
    flight this tick.  Passed into FireContext so expected_benefit() can apply
    diminishing returns — units won't pile missiles onto a target that's already
    saturated by friendly fire.

    Returns (events, under_fire, new_missiles).
    under_fire is built from ground engagements only — simulation.py augments
    it with in-flight missiles before passing to resolve_missions.
    """
    from .geo import haversine
    from . import fire_control as _fc
    if fire_ctx is None:
        fire_ctx = _fc.FireContext(friendly_units=units)
    if inbound_survival is None:
        inbound_survival = {}
    # Frozen pre-tick snapshot: visible to ALL units (radio/visual launch observation).
    # Data-linked units additionally see within-tick updates from network peers.
    preexisting_survival: Dict[str, Dict[str, float]] = {
        side: dict(d) for side, d in inbound_survival.items()
    }
    active = [u for u in units.values() if not u.destroyed and not u.rearming and not u.awaiting_loadout]
    enemy_side: Dict[str, str] = {"blue": "red", "red": "blue"}

    # Build per-side network picture: set of enemy unit IDs detectable by
    # any data-linked friendly unit.
    network_detected: Dict[str, set] = {"blue": set(), "red": set()}
    for scanner in active:
        if not UNIT_TYPE_LIB.get(scanner.unit_type, {}).get("data_link", False):
            continue
        e_side = enemy_side[scanner.side.value]
        for target in active:
            if target.side.value != e_side:
                continue
            if haversine(scanner.lat, scanner.lon, target.lat, target.lon) <= unit_detection_range(scanner, target):
                network_detected[scanner.side.value].add(target.id)

    # Phase 1 — find engagements; split into missiles (air/naval) or direct fire (ground)
    events: List[dict] = []
    attacks: List[Tuple[Unit, Unit, float, str]] = []   # ground direct-fire + ammo_key
    new_missiles: List[Missile] = []               # air/naval — fly to target

    for attacker in active:
        target_classes = valid_targets(attacker)
        e_side = enemy_side[attacker.side.value]
        has_data_link = UNIT_TYPE_LIB.get(attacker.unit_type, {}).get("data_link", False)
        # Data-linked units see the live picture (updated as network peers fire this tick).
        # Non-data-linked units see only the pre-tick snapshot — they can observe that
        # missiles are already in flight (radio call, visual flash) but don't know what
        # peers are shooting right now.
        fire_ctx.inbound_survival = (
            inbound_survival.get(attacker.side.value, {}) if has_data_link
            else preexisting_survival.get(attacker.side.value, {})
        )

        candidates: List[Tuple[float, Unit]] = []
        for other in active:
            if other.side.value != e_side:
                continue
            if other.unit_class.value not in target_classes:
                continue
            dist = haversine(attacker.lat, attacker.lon, other.lat, other.lon)

            # Gate 1 — situational awareness (ESM-augmented, data-link extended)
            in_own_sensor = dist <= unit_detection_range(attacker, other)
            in_network = has_data_link and other.id in network_detected[attacker.side.value]
            if not (in_own_sensor or in_network):
                continue

            # Gate 2 — weapon guidance (Doppler notch defeats radar lock on airborne targets)
            needs_radar_lock = other.unit_class.value == "air" and other.airborne
            if needs_radar_lock and dist > unit_engagement_range(attacker, other):
                continue

            # Range pre-filter using domain→target_class mapping for weapon_range()
            wrange_cls = DOMAIN_TO_TARGET_CLASS.get(other.domain, other.unit_class.value)
            if dist <= weapon_range(attacker, wrange_cls):
                candidates.append((dist, other))

        if not candidates:
            continue
        candidates.sort(key=lambda x: x[0])
        nearest = candidates[0][1]
        dist_to_nearest = candidates[0][0]

        # ── Weapon selection & PK ─────────────────────────────────────────────
        uses_named = bool(attacker.magazines) and any(
            k in WEAPON_LIB for k in attacker.magazines
        )
        selected_weapon: Optional[Tuple[str, dict]] = None
        ammo_key: str = ""
        engagement_pk: float = 1.0   # scale applied to attack_per_tick for damage

        if uses_named:
            selected_weapon = _fc.select_weapon(attacker, nearest, dist_to_nearest, fire_ctx)
            if selected_weapon is None:
                continue  # no weapon passes the fire threshold for this target
            ammo_key = selected_weapon[0]
            engagement_pk = compute_pk(
                selected_weapon[1], nearest.domain, nearest.rcs, nearest.speed, dist_to_nearest
            )
        else:
            ammo_key = DOMAIN_TO_AMMO.get(nearest.domain, "ag")
            if attacker.magazines and attacker.magazines.get(ammo_key, -1) == 0:
                continue

        damage = float(caps(attacker)["attack_per_tick"]) * (tick_duration_s / 60.0)
        damage *= engagement_pk

        # Air and naval always use missile entities.
        # Ground units with intercept_capable=true also launch visible SAM missiles
        # (so SAM shots appear on the map), but only when engaging air targets.
        uses_missile = attacker.unit_class.value in ("air", "naval") or (
            attacker.unit_class.value == "ground"
            and UNIT_TYPE_LIB.get(attacker.unit_type, {}).get("intercept_capable", False)
            and nearest.domain == "air"
        )

        wname = selected_weapon[0] if selected_weapon else ""
        wdata = selected_weapon[1] if selected_weapon else None

        if uses_missile:
            new_missiles.append(
                _make_missile(attacker, nearest, damage, tick_duration_s, wname, wdata)
            )
            # Data-linked units broadcast their shot to the network instantly.
            # Non-data-linked units fire independently — peers only learn about it
            # next tick (when it appears in the pre-tick missile snapshot).
            if has_data_link:
                this_side = attacker.side.value
                eff_pk = effective_missile_pk(wname, nearest, units) if wname else 0.6
                side_dict = inbound_survival.setdefault(this_side, {})
                side_dict[nearest.id] = side_dict.get(nearest.id, 1.0) * (1.0 - eff_pk)
            if attacker.magazines and ammo_key in attacker.magazines:
                before = attacker.magazines[ammo_key]
                attacker.magazines[ammo_key] = max(0, before - 1)
                if before > 0 and attacker.magazines[ammo_key] == 0:
                    events.append({
                        "type": "out_of_ammo",
                        "unit_id": attacker.id,
                        "unit_name": attacker.name,
                        "side": attacker.side.value,
                        "ammo_type": ammo_key,
                        "tick": None,
                    })
        else:
            attacks.append((attacker, nearest, damage, ammo_key))

    # under_fire from ground direct fire (simulation.py adds missile under-fire separately)
    under_fire: Dict[str, List[str]] = {}
    for attacker, target, _, _ak in attacks:
        under_fire.setdefault(target.id, []).append(attacker.id)

    # Phase 2 — apply ground direct damage
    for attacker, target, damage, a_key in attacks:
        if target.destroyed:
            continue
        target.hp = max(0.0, target.hp - damage)
        ds_event = _apply_damage_state(target)
        if ds_event:
            events.append(ds_event)
        events.append({
            "type": "engagement",
            "attacker_id": attacker.id,
            "attacker_name": attacker.name,
            "target_id": target.id,
            "target_name": target.name,
            "damage": damage,
            "target_hp": target.hp,
            "target_max_hp": target.max_hp,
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
        if attacker.magazines and a_key in attacker.magazines:
            before = attacker.magazines[a_key]
            attacker.magazines[a_key] = max(0, before - 1)
            if before > 0 and attacker.magazines[a_key] == 0:
                events.append({
                    "type": "out_of_ammo",
                    "unit_id": attacker.id,
                    "unit_name": attacker.name,
                    "side": attacker.side.value,
                    "ammo_type": a_key,
                    "tick": None,
                })

    return events, under_fire, new_missiles
