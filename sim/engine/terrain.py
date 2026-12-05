"""
General-purpose land/water terrain queries, backed by a real global coastline
dataset (Natural Earth 10m land polygons) rather than hand-authored regional
heuristics. Works for any theater on the map, not just the Baltic.

Ground units must route over land; naval units must route over water. When a
straight-line route between two valid points crosses the wrong domain, we
fall back to grid-based A* pathfinding over a local patch of coastline to
find a route that stays in-domain.

Air units fly direct by default. When neutral country airspace must be
respected, find_route_air() uses a coarser A* grid that treats neutral
country cells as obstacles (backed by Natural Earth 110m country polygons).
"""
from __future__ import annotations

import heapq
import json
import os
from functools import lru_cache
from typing import FrozenSet, List, Optional, Set, Tuple

from shapely import voronoi_polygons
from shapely.geometry import Point, shape, LineString, MultiPoint
from shapely.prepared import prep
from shapely.strtree import STRtree

_EARTH_LAND_PATH = os.path.join(
    os.path.dirname(__file__), "..", "data", "coastline", "ne_10m_land.geojson"
)
_DATA_PATH = _EARTH_LAND_PATH

_polygons: list = []
_prepared: list = []
_tree: STRtree | None = None

# ── Country polygon data (Natural Earth 110m) ─────────────────────────────────

_EARTH_COUNTRIES_PATH = os.path.join(
    os.path.dirname(__file__), "..", "data", "countries", "ne_10m_countries_baltic.geojson"
)
_COUNTRIES_PATH = _EARTH_COUNTRIES_PATH
# Theater box (min_lon, min_lat, max_lon, max_lat) that country/EEZ
# computation is clipped to. Baltic for the real-world map; a fictional map
# supplies its own `bounds`.
_EARTH_THEATER_BOX = (7.0, 50.0, 37.0, 71.0)
_THEATER_BOX = _EARTH_THEATER_BOX

# ── Map selection ─────────────────────────────────────────────────────────────
# "earth" = real Natural Earth coastline + Baltic country data (default).
# Any other id = a fictional map file sim/data/maps/<id>.geojson: a GeoJSON
# FeatureCollection of land polygons with properties.name = owning nation,
# plus top-level `bounds` [min_lon, min_lat, max_lon, max_lat]. The same file
# is both the land/water model and the country/EEZ model — no real land exists
# on a fictional map.
_MAPS_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "maps")
EARTH = "earth"
current_map = EARTH


def map_path(map_id: str) -> Optional[str]:
    """Path of a fictional map file, or None if it doesn't exist."""
    safe = "".join(ch for ch in map_id if ch.isalnum() or ch in "_-")
    path = os.path.join(_MAPS_DIR, f"{safe}.geojson")
    return path if os.path.exists(path) else None


def available_maps() -> List[str]:
    if not os.path.isdir(_MAPS_DIR):
        return [EARTH]
    return [EARTH] + sorted(f[:-8] for f in os.listdir(_MAPS_DIR) if f.endswith(".geojson"))


# ── Beaches (landing-site suitability) ───────────────────────────────────────
# A fictional map may list beach stretches (top-level "beaches": a list of
# coordinate lines [[lon, lat], ...]) — the only coast where `beach`/`well_deck`
# landing craft can put a battalion ashore. A map without beach data (incl.
# Earth for now) treats every coast as a beach.
BEACH_TOL_KM = 4.0
_beaches = None          # Shapely MultiLineString or None (= no beach data)
_beach_loaded = False


def _load_beaches() -> None:
    global _beaches, _beach_loaded
    if _beach_loaded:
        return
    _beach_loaded = True
    _beaches = None
    if current_map == EARTH:
        return
    from shapely.geometry import MultiLineString
    with open(_DATA_PATH) as f:
        lines = json.load(f).get("beaches") or []
    lines = [ln for ln in lines if len(ln) >= 2]
    if lines:
        _beaches = MultiLineString(lines)


def has_beach_data() -> bool:
    _load_beaches()
    return _beaches is not None


def is_beach(lat: float, lon: float) -> bool:
    """True if a battalion can be landed over the shore here by beach/well-deck craft."""
    _load_beaches()
    if _beaches is None:
        return True
    import math as _math
    tol_deg = BEACH_TOL_KM / 111.32 / max(0.2, _math.cos(_math.radians(lat))) ** 0.5
    return _beaches.distance(Point(lon, lat)) <= tol_deg


# Per-map cache of every lazily-built structure, so switching back to a map
# already visited is instant (the Earth country/EEZ build costs ~3s).
_STATE_KEYS = (
    "_DATA_PATH", "_COUNTRIES_PATH", "_THEATER_BOX", "_beaches", "_beach_loaded",
    "_polygons", "_prepared", "_tree",
    "_c_polys", "_c_preps", "_c_names", "_c_sea_polys", "_c_tree", "_c_loaded",
    "_c_eez_polys", "_c_eez_preps", "_c_eez_names", "_c_eez_tree",
)
_map_cache: dict = {}


def set_map(map_id: Optional[str]) -> None:
    """Switch the land/water + country model. The outgoing map's structures
    are cached; an unvisited map starts empty and builds lazily on first
    query. No-op if unchanged."""
    global current_map, _DATA_PATH, _COUNTRIES_PATH, _THEATER_BOX
    global _polygons, _prepared, _tree
    global _c_polys, _c_preps, _c_names, _c_sea_polys, _c_tree, _c_loaded
    global _c_eez_polys, _c_eez_preps, _c_eez_names, _c_eez_tree
    map_id = (map_id or EARTH).strip().lower()
    if map_id == current_map:
        return
    if map_id != EARTH and map_path(map_id) is None:
        raise ValueError(f"unknown map {map_id!r} (available: {', '.join(available_maps())})")
    g = globals()
    _map_cache[current_map] = {k: g[k] for k in _STATE_KEYS}
    if map_id in _map_cache:
        g.update(_map_cache[map_id])
        current_map = map_id
        return
    if map_id == EARTH:
        _DATA_PATH, _COUNTRIES_PATH, _THEATER_BOX = _EARTH_LAND_PATH, _EARTH_COUNTRIES_PATH, _EARTH_THEATER_BOX
    else:
        path = map_path(map_id)
        with open(path) as f:
            bounds = json.load(f).get("bounds")
        if not bounds or len(bounds) != 4:
            raise ValueError(f"map {map_id!r} has no valid `bounds`")
        _DATA_PATH = _COUNTRIES_PATH = path
        _THEATER_BOX = tuple(float(v) for v in bounds)
    current_map = map_id
    _polygons, _prepared, _tree = [], [], None
    _c_polys, _c_preps, _c_names, _c_sea_polys, _c_tree = [], [], [], [], None
    _c_eez_polys, _c_eez_preps, _c_eez_names, _c_eez_tree = [], [], [], None
    _c_loaded = False
    g["_beaches"], g["_beach_loaded"] = None, False

_c_polys: list = []       # flat list of Shapely Polygons (land + sea, used for routing)
_c_preps: list = []       # parallel: prepared versions
_c_names: list = []       # parallel: lowercase country name for each polygon
_c_sea_polys: list = []   # sea-zone-only polygons (for /territories display API)
_c_tree: STRtree | None = None
_c_loaded = False

# ── EEZ (200nm) polygons — naval routing respects this, wider than the 12nm
# territorial-sea/airspace zone above that air routing uses. Built alongside
# the 12nm data in _load_countries() (same Natural Earth source, same theater
# clip) since both need the same per-country land polygons as input.
_c_eez_polys: list = []
_c_eez_preps: list = []
_c_eez_names: list = []   # not assumed to be index-aligned with _c_names — a
                           # country can fail to produce an EEZ claim (e.g. landlocked)
_c_eez_tree: STRtree | None = None


def _load_countries() -> None:
    """
    Build per-country territory polygons from Natural Earth 10m country data.

    Algorithm (simple):
      1. Clip each country's 10m land polygon to the theater box.
      2. Buffer by 12nm (0.22°) and subtract all land → raw sea zone.
      3. Sequential claiming (smallest country first) resolves overlaps in
         narrow straits (Öresund, Gulf of Riga, Gulf of Finland eastern end).
      4. Discard sub-pixel fragments (< _MIN_AREA_DEG2).

    The 10m data has correct island attribution (Åland is part of Finland,
    etc.) so no island-hunting heuristics are needed.  Russia and Norway's
    global polygons are clipped to the theater before buffering.
    """
    global _c_polys, _c_preps, _c_names, _c_sea_polys, _c_tree, _c_loaded
    global _c_eez_polys, _c_eez_preps, _c_eez_names, _c_eez_tree
    if _c_loaded:
        return
    _c_loaded = True
    if not os.path.exists(_COUNTRIES_PATH):
        return

    from shapely.ops import unary_union
    from shapely.geometry import box as shapely_box, MultiPolygon as MP

    with open(_COUNTRIES_PATH) as f:
        data = json.load(f)

    by_name: dict = {}
    for feat in data["features"]:
        name = feat.get("properties", {}).get("name", "").lower().strip()
        if not name:
            continue
        geom = shape(feat["geometry"])
        parts = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
        by_name.setdefault(name, []).extend(parts)

    raw: dict = {name: unary_union(polys) for name, polys in by_name.items()}

    # Theater box — clips all computation to the Baltic region.
    # Russia and Norway have global polygons (-180→180° / Antarctic); clip first.
    theater = shapely_box(*_THEATER_BOX)
    _TERRITORY_BUFFER_DEG = 0.22
    _MIN_AREA_DEG2 = 0.005  # discard sub-pixel sea zone fragments

    raw_theater: dict = {}
    for n, land in raw.items():
        clipped = land.intersection(theater)
        if not clipped.is_empty:
            raw_theater[n] = clipped

    # Global 10m land (theater-clipped) used to exclude land from sea zones and
    # to prevent buffers for Belarus/Poland bleeding into Ukraine etc.
    _load()
    theater_land_list = []
    for p in _polygons:
        if p.envelope.intersects(theater):
            clipped = p.intersection(theater)
            if not clipped.is_empty:
                theater_land_list.append(clipped)
    global_land = unary_union(theater_land_list) if theater_land_list else unary_union(list(raw_theater.values()))

    # Smallest countries first: they claim narrow straits (Öresund, Gulf of
    # Riga) before larger neighbours.
    sorted_names = sorted(raw_theater.keys(), key=lambda n: raw_theater[n].area)

    def _polys_only(geom):
        if geom is None or geom.is_empty:
            return geom
        if geom.geom_type in ("Polygon", "MultiPolygon"):
            return geom
        parts = [g for g in geom.geoms
                 if g.geom_type in ("Polygon", "MultiPolygon") and not g.is_empty]
        if not parts:
            return geom.__class__()
        return unary_union(parts)

    def _filter_tiny(geom):
        """Remove sub-pixel fragments (area < _MIN_AREA_DEG2)."""
        if geom is None or geom.is_empty:
            return geom
        if geom.geom_type == "Polygon":
            return geom if geom.area >= _MIN_AREA_DEG2 else geom.__class__()
        if geom.geom_type == "MultiPolygon":
            kept = [p for p in geom.geoms if p.area >= _MIN_AREA_DEG2]
            if not kept:
                return MP()
            return kept[0] if len(kept) == 1 else MP(kept)
        return geom

    claimed_sea = None

    for name in sorted_names:
        land_theater = raw_theater[name]

        # Simple algorithm: 12nm buffer directly from this country's theater-
        # clipped land polygon (now 10m data with correct island attribution,
        # e.g. Åland is already part of Finland's polygon).  No island-hunting
        # needed — the data is authoritative.
        sea_zone = land_theater.buffer(_TERRITORY_BUFFER_DEG).difference(global_land).intersection(theater)

        # Sequential claiming: overlapping zones in straits (Gulf of Finland,
        # Öresund) go to the earlier/smaller country.
        if claimed_sea is not None and not sea_zone.is_empty:
            sea_zone = sea_zone.difference(claimed_sea)

        if not sea_zone.is_empty:
            sea_zone = _filter_tiny(
                _polys_only(sea_zone.simplify(0.01, preserve_topology=True))
            )
            if sea_zone is not None and not sea_zone.is_empty:
                claimed_sea = sea_zone if claimed_sea is None else claimed_sea.union(sea_zone)
            else:
                sea_zone = MP()
        sea_zone_simple = sea_zone if (sea_zone is not None and not sea_zone.is_empty) else MP()

        territory = land_theater.union(sea_zone_simple) if not sea_zone_simple.is_empty else land_theater
        territory = _polys_only(territory.simplify(0.01, preserve_topology=True))

        _c_polys.append(territory)
        _c_preps.append(prep(territory))
        _c_names.append(name)
        _c_sea_polys.append(sea_zone_simple)

    if _c_polys:
        _c_tree = STRtree(_c_polys)

    # ── EEZ (200nm) — Voronoi median-line approximation ───────────────────────
    # A raw 200nm buffer union (same recipe as the 12nm zone above) would badly
    # over-claim for small coastal countries: in a sea this narrow, every
    # country's 200nm buffer overlaps almost the whole Baltic, and "smallest
    # country first" sequential claiming would hand small countries a wildly
    # disproportionate share. Instead: seed a Voronoi diagram from sampled
    # coastline points (tagged by owning country) — this approximates the
    # real-world median-line convention used to divide overlapping EEZ claims —
    # then cap each country's cells at 200nm from its own coast and exclude land.
    _EEZ_BUFFER_DEG = 3.7        # ~200nm, same nm→deg factor as _TERRITORY_BUFFER_DEG (0.22 for 12nm)
    _EEZ_SAMPLE_STEP_DEG = 0.1   # coastline seed-point spacing (~11km) — keeps point count tractable

    seed_pts: list = []
    seed_owner: list = []
    for name in sorted_names:
        land = raw_theater[name]
        parts = list(land.geoms) if land.geom_type == "MultiPolygon" else \
            ([land] if land.geom_type == "Polygon" else [])
        for part in parts:
            ring = LineString(part.exterior.coords)
            if ring.length <= 0:
                continue
            n = max(2, int(ring.length / _EEZ_SAMPLE_STEP_DEG))
            for i in range(n):
                p = ring.interpolate(i / n, normalized=True)
                seed_pts.append((p.x, p.y))
                seed_owner.append(name)

    if len(seed_pts) >= 2:
        cells = voronoi_polygons(MultiPoint(seed_pts), extend_to=theater, ordered=True)
        cell_list = list(cells.geoms)
        if len(cell_list) == len(seed_owner):
            by_country: dict = {}
            for owner, cell in zip(seed_owner, cell_list):
                by_country.setdefault(owner, []).append(cell)

            for name in sorted_names:
                cells_for_name = by_country.get(name)
                if not cells_for_name:
                    continue
                claim = unary_union(cells_for_name)
                # Simplify before buffering at 200nm — buffering a full-resolution
                # 10m coastline at this radius is by far the most expensive step
                # here (offset-curve generation scales with input vertex count),
                # and sub-km coastline detail is meaningless at a 200nm scale anyway.
                cap = raw_theater[name].simplify(0.05, preserve_topology=True).buffer(
                    _EEZ_BUFFER_DEG, quad_segs=4  # fewer arc segments per corner — cheap at this radius, invisible at map scale
                )
                eez = claim.intersection(cap).intersection(theater).difference(global_land)
                eez = _filter_tiny(_polys_only(eez.simplify(0.02, preserve_topology=True)))
                if eez is not None and not eez.is_empty:
                    _c_eez_names.append(name)
                    _c_eez_polys.append(eez)
                    _c_eez_preps.append(prep(eez))
            # else: GEOS returned a mismatched cell count for this input (should not
            # happen with ordered=True and distinct points) — leave EEZ data empty;
            # is_in_neutral_eez() falls back to the 12nm territorial check.

    if _c_eez_polys:
        _c_eez_tree = STRtree(_c_eez_polys)


def which_country(lat: float, lon: float) -> Optional[str]:
    """Return the lowercase country name for the point, or None."""
    _load_countries()
    if _c_tree is None:
        return None
    pt = Point(lon, lat)
    for idx in _c_tree.query(pt):
        if _c_preps[idx].contains(pt):
            return _c_names[idx]
    return None


def is_in_neutral_territory(lat: float, lon: float, neutral: FrozenSet[str]) -> bool:
    """True if the point lies inside any country's territory (land + 12nm sea/airspace)."""
    if not neutral:
        return False
    _load_countries()
    if _c_tree is None:
        return False
    pt = Point(lon, lat)
    for idx in _c_tree.query(pt):
        if _c_names[idx] in neutral and _c_preps[idx].contains(pt):
            return True
    return False


# Backward-compat alias used in a few places
is_in_neutral_airspace = is_in_neutral_territory


def which_country_eez(lat: float, lon: float) -> Optional[str]:
    """
    Return the lowercase country name whose 200nm EEZ contains the point, or
    None (open/high seas beyond every country's claim, or landlocked).
    """
    _load_countries()
    if _c_eez_tree is None:
        return None
    pt = Point(lon, lat)
    for idx in _c_eez_tree.query(pt):
        if _c_eez_preps[idx].contains(pt):
            return _c_eez_names[idx]
    return None


def is_in_neutral_eez(lat: float, lon: float, neutral: FrozenSet[str]) -> bool:
    """
    True if the point lies inside a neutral country's 200nm EEZ — the zone
    naval routing respects (wider than the 12nm territorial-sea/airspace zone
    air routing uses). Falls back to the 12nm check if EEZ data failed to
    build for this theater (defensive — should not normally happen).
    """
    if not neutral:
        return False
    _load_countries()
    if _c_eez_tree is None:
        return is_in_neutral_territory(lat, lon, neutral)
    pt = Point(lon, lat)
    for idx in _c_eez_tree.query(pt):
        if _c_eez_names[idx] in neutral and _c_eez_preps[idx].contains(pt):
            return True
    return False


def _load() -> None:
    global _tree, _polygons, _prepared
    if _tree is not None:
        return
    with open(_DATA_PATH) as f:
        data = json.load(f)
    polys = []
    for feat in data["features"]:
        geom = shape(feat["geometry"])
        if geom.geom_type == "Polygon":
            polys.append(geom)
        elif geom.geom_type == "MultiPolygon":
            polys.extend(list(geom.geoms))
    _polygons = polys
    _prepared = [prep(p) for p in polys]
    _tree = STRtree(polys)


def is_land(lat: float, lon: float) -> bool:
    _load()
    pt = Point(lon, lat)
    for idx in _tree.query(pt):
        if _prepared[idx].contains(pt):
            return True
    return False


def is_water(lat: float, lon: float) -> bool:
    return not is_land(lat, lon)


def snap_to_domain(lat: float, lon: float, need_land: bool, max_search_deg: float = 1.5) -> Tuple[float, float]:
    """
    Snap a coordinate to the nearest land or water point.

    Called at scenario load time to fix units placed on the wrong domain
    (e.g. a ground unit scenario-placed in the sea, or a ship placed on land).
    Returns the original point when it is already on the correct domain.
    Searches outward in concentric rings of _GRID_DEG step; returns the first
    match found, or the original point if nothing found within max_search_deg.
    """
    import math as _math
    if is_land(lat, lon) == need_land:
        return (lat, lon)
    step = _GRID_DEG
    r = step
    while r <= max_search_deg:
        n_pts = max(8, int(2 * _math.pi * r / step))
        for i in range(n_pts):
            angle = 2 * _math.pi * i / n_pts
            cos_lat = max(0.01, _math.cos(_math.radians(lat)))
            tlat = lat + r * _math.cos(angle)
            tlon = lon + r * _math.sin(angle) / cos_lat
            if is_land(tlat, tlon) == need_land:
                return (round(tlat, 6), round(tlon, 6))
        r += step
    return (lat, lon)


# ── Landmasses (for amphibious / airborne transport) ─────────────────────────

_landmass_cache: dict = {}


def landmass_id(lat: float, lon: float) -> Optional[int]:
    """Index of the land polygon containing the point (snapped to the nearest
    land if it sits just offshore, e.g. a coastal port). None if no land nearby.
    Two points on the same id are reachable by ground units without transport."""
    key = (current_map, round(lat, 3), round(lon, 3))
    if key in _landmass_cache:
        return _landmass_cache[key]
    _load()
    slat, slon = snap_to_domain(lat, lon, need_land=True, max_search_deg=0.3)
    pt = Point(slon, slat)
    result = None
    for idx in _tree.query(pt):
        if _prepared[idx].contains(pt):
            result = int(idx)
            break
    _landmass_cache[key] = result
    return result


def same_landmass(lat1: float, lon1: float, lat2: float, lon2: float) -> bool:
    a = landmass_id(lat1, lon1)
    return a is not None and a == landmass_id(lat2, lon2)


def landing_site(lat: float, lon: float, toward_lat: Optional[float] = None,
                 toward_lon: Optional[float] = None, beach_only: bool = False,
                 standoff_km: float = 0.0) -> Optional[Tuple[Tuple[float, float], Tuple[float, float]]]:
    """Beach for an amphibious landing near (lat, lon): returns
    ((water_lat, water_lon), (land_lat, land_lon)) — where the ship stands off
    and where the battalion comes ashore — on the same landmass as the point.

    Candidate beaches are sampled around the point; the closest one is chosen,
    with a mild preference for the side facing (toward_lat, toward_lon) — the
    direction the landing force approaches from. None if no coast is found.

    beach_only: only coast within BEACH_TOL_KM of a mapped beach qualifies
    (beach/well-deck landing craft); False = any coast (small assault craft).
    standoff_km: move the ship's position this far further out to sea along
    the approach ray (well-deck ships launch landing craft from offshore).
    """
    import math as _math
    target_mass = landmass_id(lat, lon)
    if target_mass is None:
        return None
    cos_lat = max(0.01, _math.cos(_math.radians(lat)))
    best, best_score = None, float("inf")
    for i in range(24):
        ang = 2 * _math.pi * i / 24
        # walk outward until the first water cell
        r = _GRID_DEG
        while r <= 2.0:
            wlat, wlon = lat + r * _math.cos(ang), lon + r * _math.sin(ang) / cos_lat
            if not is_land(wlat, wlon):
                break
            r += _GRID_DEG
        else:
            continue
        llat, llon = snap_to_domain(wlat, wlon, need_land=True, max_search_deg=0.3)
        if landmass_id(llat, llon) != target_mass:
            continue  # nearest land to that water cell is another island
        if beach_only and not is_beach(llat, llon):
            continue
        if standoff_km > 0:
            off = standoff_km / 111.32
            slat, slon = wlat + off * _math.cos(ang), wlon + off * _math.sin(ang) / cos_lat
            if not is_land(slat, slon):
                wlat, wlon = slat, slon
        score = r
        if toward_lat is not None and toward_lon is not None:
            # prefer beaches on the approach side (up to ~30% shorter effective distance)
            dx, dy = (toward_lon - lon) * cos_lat, toward_lat - lat
            norm = _math.hypot(dx, dy) or 1.0
            facing = (_math.sin(ang) * dx + _math.cos(ang) * dy) / norm
            score *= 1.0 - 0.3 * facing
        if score < best_score:
            best_score, best = score, ((round(wlat, 5), round(wlon, 5)), (llat, llon))
    return best


def _route_crosses(lat1, lon1, lat2, lon2, want_land: bool, samples: int) -> bool:
    for i in range(1, samples):
        t = i / samples
        lat = lat1 + t * (lat2 - lat1)
        lon = lon1 + t * (lon2 - lon1)
        if is_land(lat, lon) != want_land:
            return True
    return False


def route_crosses_water(lat1, lon1, lat2, lon2, samples: int = 20) -> bool:
    """True if a straight line between two LAND points dips into water."""
    return _route_crosses(lat1, lon1, lat2, lon2, want_land=True, samples=samples)


def route_crosses_land(lat1, lon1, lat2, lon2, samples: int = 20) -> bool:
    """True if a straight line between two WATER points clips land."""
    return _route_crosses(lat1, lon1, lat2, lon2, want_land=False, samples=samples)


# ── Grid A* fallback router ────────────────────────────────────────────────────
#
# Only invoked when the direct line fails the domain check above (i.e. rarely —
# once per mission assignment, not per tick). Builds a coarse grid over the
# local area between start and destination and searches for an in-domain path.

_GRID_DEG = 0.04   # ~4.4 km north-south per cell
_PAD_DEG = 0.6      # padding around the start/dest bounding box


def find_route(
    lat1: float, lon1: float, lat2: float, lon2: float, domain: str
) -> List[Tuple[float, float]]:
    """
    Return waypoints (excluding the start, including the destination) routing
    from (lat1, lon1) to (lat2, lon2) while staying within `domain`
    ('land' for ground units, 'water' for naval units).
    Falls back to the direct route if no in-domain path is found.
    """
    want_land = domain == "land"
    crosses = route_crosses_water if want_land else route_crosses_land
    if not crosses(lat1, lon1, lat2, lon2):
        return [(lat2, lon2)]

    lat_min = min(lat1, lat2) - _PAD_DEG
    lat_max = max(lat1, lat2) + _PAD_DEG
    lon_min = min(lon1, lon2) - _PAD_DEG
    lon_max = max(lon1, lon2) + _PAD_DEG

    nx = max(2, int((lon_max - lon_min) / _GRID_DEG))
    ny = max(2, int((lat_max - lat_min) / _GRID_DEG))

    def cell_of(lat: float, lon: float) -> Tuple[int, int]:
        cx = int((lon - lon_min) / _GRID_DEG)
        cy = int((lat - lat_min) / _GRID_DEG)
        return max(0, min(nx - 1, cx)), max(0, min(ny - 1, cy))

    def cell_center(c: Tuple[int, int]) -> Tuple[float, float]:
        cx, cy = c
        return lat_min + (cy + 0.5) * _GRID_DEG, lon_min + (cx + 0.5) * _GRID_DEG

    @lru_cache(maxsize=None)
    def passable(c: Tuple[int, int]) -> bool:
        clat, clon = cell_center(c)
        return is_land(clat, clon) == want_land

    start = cell_of(lat1, lon1)
    goal = cell_of(lat2, lon2)

    def heuristic(c: Tuple[int, int]) -> float:
        clat, clon = cell_center(c)
        glat, glon = cell_center(goal)
        return ((clat - glat) ** 2 + (clon - glon) ** 2) ** 0.5

    neighbors = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]

    open_heap: list = [(heuristic(start), 0.0, start)]
    came_from: dict = {}
    g_score = {start: 0.0}
    closed: set = set()

    found = False
    while open_heap:
        _, g, current = heapq.heappop(open_heap)
        if current in closed:
            continue
        closed.add(current)
        if current == goal:
            found = True
            break
        for dx, dy in neighbors:
            nb = (current[0] + dx, current[1] + dy)
            if not (0 <= nb[0] < nx and 0 <= nb[1] < ny):
                continue
            if nb not in (start, goal) and not passable(nb):
                continue
            step = 1.41421356 if dx and dy else 1.0
            tentative = g + step
            if tentative < g_score.get(nb, float("inf")):
                g_score[nb] = tentative
                came_from[nb] = current
                heapq.heappush(open_heap, (tentative + heuristic(nb), tentative, nb))

    if not found:
        # No valid in-domain path exists (e.g. ground unit on island, no land bridge).
        # Return empty rather than a direct cross-domain route — the unit stays put.
        return []

    path_cells = [goal]
    node = goal
    while node in came_from:
        node = came_from[node]
        path_cells.append(node)
    path_cells.reverse()

    # Start/goal cells are exempt from the passable check, so their centres can
    # lie in the wrong domain (e.g. a ship in a narrow bay whose cell centre is
    # on land) — an unreachable waypoint the terrain guard would pin the unit
    # against forever. The unit is already at the start and the true destination
    # is appended, so only intermediate cell centres become waypoints.
    pts = [cell_center(c) for c in path_cells[1:-1]]
    waypoints = _simplify(pts)
    waypoints.append((lat2, lon2))
    return waypoints


def _simplify(pts: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """Collapse straight runs, keeping only turning points."""
    if len(pts) <= 2:
        return list(pts)
    out = [pts[0]]
    prev_dir = None
    for i in range(1, len(pts) - 1):
        d = (pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
        if prev_dir is None or abs(d[0] - prev_dir[0]) > 1e-9 or abs(d[1] - prev_dir[1]) > 1e-9:
            out.append(pts[i])
        prev_dir = d
    out.append(pts[-1])
    return out


# Naval EEZ-avoidance uses a coarser grid than the fine coastal water router
# above (_GRID_DEG=0.04) — a 200nm EEZ (~3.7°) dwarfs the fine router's usual
# _PAD_DEG=0.6 padding, so detouring around one needs both a wider search box
# and a coarser cell size to stay tractable (same reasoning as the air router
# below). Coastal precision is a lesser concern here — this branch only
# triggers for the long strategic transits that actually need to skirt a
# neutral EEZ.
_NAVAL_EEZ_GRID_DEG = 0.15
_NAVAL_EEZ_PAD_DEG = 4.5


def find_route_naval(
    lat1: float, lon1: float,
    lat2: float, lon2: float,
    neutral_countries: Set[str],
) -> List[Tuple[float, float]]:
    """
    Route a naval unit avoiding land AND neutral EEZs (200nm) — naval respects
    the wider EEZ zone, unlike air's narrower 12nm airspace (find_route_air).
    Falls back to plain water route if neutral_countries is empty.
    """
    if not neutral_countries:
        return find_route(lat1, lon1, lat2, lon2, domain="water")

    # Destination country's EEZ is always permitted — the unit has a reason to
    # be there (mirrors find_route_air's destination-country exemption).
    dest_country = which_country_eez(lat2, lon2)
    nc: FrozenSet[str] = frozenset(c for c in neutral_countries if c != dest_country)

    if not nc:
        return find_route(lat1, lon1, lat2, lon2, domain="water")

    # If direct water route avoids both land and neutral EEZ, go direct
    if not route_crosses_land(lat1, lon1, lat2, lon2) and not _path_crosses_neutral_eez(
        lat1, lon1, lat2, lon2, nc
    ):
        return [(lat2, lon2)]

    lat_min = min(lat1, lat2) - _NAVAL_EEZ_PAD_DEG
    lat_max = max(lat1, lat2) + _NAVAL_EEZ_PAD_DEG
    lon_min = min(lon1, lon2) - _NAVAL_EEZ_PAD_DEG
    lon_max = max(lon1, lon2) + _NAVAL_EEZ_PAD_DEG

    nx = max(2, int((lon_max - lon_min) / _NAVAL_EEZ_GRID_DEG))
    ny = max(2, int((lat_max - lat_min) / _NAVAL_EEZ_GRID_DEG))

    def cell_of(lat: float, lon: float) -> Tuple[int, int]:
        cx = int((lon - lon_min) / _NAVAL_EEZ_GRID_DEG)
        cy = int((lat - lat_min) / _NAVAL_EEZ_GRID_DEG)
        return max(0, min(nx - 1, cx)), max(0, min(ny - 1, cy))

    def cell_center(c: Tuple[int, int]) -> Tuple[float, float]:
        cx, cy = c
        return lat_min + (cy + 0.5) * _NAVAL_EEZ_GRID_DEG, lon_min + (cx + 0.5) * _NAVAL_EEZ_GRID_DEG

    @lru_cache(maxsize=None)
    def passable(c: Tuple[int, int]) -> bool:
        clat, clon = cell_center(c)
        return is_water(clat, clon) and not is_in_neutral_eez(clat, clon, nc)

    start = cell_of(lat1, lon1)
    goal = cell_of(lat2, lon2)

    def heuristic(c: Tuple[int, int]) -> float:
        clat, clon = cell_center(c)
        glat, glon = cell_center(goal)
        return ((clat - glat) ** 2 + (clon - glon) ** 2) ** 0.5

    neighbors = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
    open_heap: list = [(heuristic(start), 0.0, start)]
    came_from: dict = {}
    g_score = {start: 0.0}
    closed: set = set()
    found = False

    while open_heap:
        _, g, current = heapq.heappop(open_heap)
        if current in closed:
            continue
        closed.add(current)
        if current == goal:
            found = True
            break
        for dx, dy in neighbors:
            nb = (current[0] + dx, current[1] + dy)
            if not (0 <= nb[0] < nx and 0 <= nb[1] < ny):
                continue
            if nb not in (start, goal) and not passable(nb):
                continue
            step = 1.41421356 if dx and dy else 1.0
            tentative = g + step
            if tentative < g_score.get(nb, float("inf")):
                g_score[nb] = tentative
                came_from[nb] = current
                heapq.heappush(open_heap, (tentative + heuristic(nb), tentative, nb))

    if not found:
        return find_route(lat1, lon1, lat2, lon2, domain="water")  # fallback

    path_cells = [goal]
    node = goal
    while node in came_from:
        node = came_from[node]
        path_cells.append(node)
    path_cells.reverse()

    # Start/goal cells are exempt from the passable check, so their centres can
    # lie in the wrong domain (e.g. a ship in a narrow bay whose cell centre is
    # on land) — an unreachable waypoint the terrain guard would pin the unit
    # against forever. The unit is already at the start and the true destination
    # is appended, so only intermediate cell centres become waypoints.
    pts = [cell_center(c) for c in path_cells[1:-1]]
    waypoints = _simplify(pts)
    waypoints.append((lat2, lon2))
    return waypoints


# ── Air routing (neutral airspace avoidance) ──────────────────────────────────
#
# Uses a coarser grid than the land/water router — air routes span hundreds of km
# so 0.15° per cell (~16 km) is precise enough to route around country-level obstacles.

_AIR_GRID_DEG = 0.15
_AIR_PAD_DEG  = 2.0


def _path_crosses_neutral(lat1: float, lon1: float, lat2: float, lon2: float,
                           neutral: FrozenSet[str], samples: int = 20) -> bool:
    for i in range(1, samples):
        t = i / samples
        lat = lat1 + t * (lat2 - lat1)
        lon = lon1 + t * (lon2 - lon1)
        if is_in_neutral_airspace(lat, lon, neutral):
            return True
    return False


def _path_crosses_neutral_eez(lat1: float, lon1: float, lat2: float, lon2: float,
                               neutral: FrozenSet[str], samples: int = 20) -> bool:
    """Same sampling check as _path_crosses_neutral, but against the wider
    200nm EEZ zone naval routing respects instead of the 12nm airspace zone."""
    for i in range(1, samples):
        t = i / samples
        lat = lat1 + t * (lat2 - lat1)
        lon = lon1 + t * (lon2 - lon1)
        if is_in_neutral_eez(lat, lon, neutral):
            return True
    return False


def find_route_air(
    lat1: float, lon1: float,
    lat2: float, lon2: float,
    neutral_countries: Set[str],
) -> List[Tuple[float, float]]:
    """
    Route an air unit from (lat1, lon1) to (lat2, lon2) while respecting
    neutral country airspace.  The destination country is always allowed
    (unit has a reason to be there).  Falls back to direct if no neutral
    country is on the path.
    """
    if not neutral_countries:
        return [(lat2, lon2)]

    # Destination country is permitted — unit is flying there intentionally
    dest_country = which_country(lat2, lon2)
    to_avoid: FrozenSet[str] = frozenset(
        c for c in neutral_countries if c != dest_country
    )

    if not to_avoid or not _path_crosses_neutral(lat1, lon1, lat2, lon2, to_avoid):
        return [(lat2, lon2)]

    # Build A* grid over the bounding box of the route
    lat_min = min(lat1, lat2) - _AIR_PAD_DEG
    lat_max = max(lat1, lat2) + _AIR_PAD_DEG
    lon_min = min(lon1, lon2) - _AIR_PAD_DEG
    lon_max = max(lon1, lon2) + _AIR_PAD_DEG

    nx = max(2, int((lon_max - lon_min) / _AIR_GRID_DEG))
    ny = max(2, int((lat_max - lat_min) / _AIR_GRID_DEG))

    def cell_of(lat: float, lon: float) -> Tuple[int, int]:
        cx = int((lon - lon_min) / _AIR_GRID_DEG)
        cy = int((lat - lat_min) / _AIR_GRID_DEG)
        return max(0, min(nx - 1, cx)), max(0, min(ny - 1, cy))

    def cell_center(c: Tuple[int, int]) -> Tuple[float, float]:
        cx, cy = c
        return lat_min + (cy + 0.5) * _AIR_GRID_DEG, lon_min + (cx + 0.5) * _AIR_GRID_DEG

    @lru_cache(maxsize=None)
    def passable(c: Tuple[int, int]) -> bool:
        clat, clon = cell_center(c)
        return not is_in_neutral_airspace(clat, clon, to_avoid)

    start = cell_of(lat1, lon1)
    goal  = cell_of(lat2, lon2)

    def heuristic(c: Tuple[int, int]) -> float:
        clat, clon = cell_center(c)
        glat, glon = cell_center(goal)
        return ((clat - glat) ** 2 + (clon - glon) ** 2) ** 0.5

    neighbors = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
    open_heap: list = [(heuristic(start), 0.0, start)]
    came_from: dict = {}
    g_score = {start: 0.0}
    closed: set = set()
    found = False

    while open_heap:
        _, g, current = heapq.heappop(open_heap)
        if current in closed:
            continue
        closed.add(current)
        if current == goal:
            found = True
            break
        for dx, dy in neighbors:
            nb = (current[0] + dx, current[1] + dy)
            if not (0 <= nb[0] < nx and 0 <= nb[1] < ny):
                continue
            if nb not in (start, goal) and not passable(nb):
                continue
            step = 1.41421356 if dx and dy else 1.0
            tentative = g + step
            if tentative < g_score.get(nb, float("inf")):
                g_score[nb] = tentative
                came_from[nb] = current
                heapq.heappush(open_heap, (tentative + heuristic(nb), tentative, nb))

    if not found:
        return [(lat2, lon2)]  # no path found — fly direct as fallback

    path_cells = [goal]
    node = goal
    while node in came_from:
        node = came_from[node]
        path_cells.append(node)
    path_cells.reverse()

    pts = [cell_center(c) for c in path_cells]
    waypoints = _simplify(pts)
    waypoints.append((lat2, lon2))
    return waypoints
