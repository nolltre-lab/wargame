"""Generate the fictional "Tri-Islands" map, its theater template and a test scenario.

Three island nations in an empty patch of the South Pacific (no real land in
the box, so the real-world basemap underneath shows only open ocean):

  aurelia  — large western island      (default: blue)
  borvia   — large eastern island      (default: red)
  calder   — small northern island     (default: neutral) — tests neutral
             airspace/EEZ routing between the two belligerents

Deterministic (fixed seed). Re-run after tweaking:

    cd sim && python3 tools/gen_tri_islands.py

Writes:
  sim/data/maps/tri_islands.geojson        land polygons, one feature per nation
  scenarios/theaters/tri_islands.json      theater template (objectives, coalitions)
  scenarios/tri_islands_test.json          small playable test scenario
"""
import json
import math
import random
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon

ROOT = Path(__file__).resolve().parents[2]
MAP_ID = "tri_islands"
KM_PER_DEG_LAT = 111.32


def km_to_deg(lat: float, dx_km: float, dy_km: float):
    return dx_km / (KM_PER_DEG_LAT * math.cos(math.radians(lat))), dy_km / KM_PER_DEG_LAT


# ── Island definitions ───────────────────────────────────────────────────────
# a/b: semi-axes (km); rot: ellipse rotation (deg, CCW from east);
# bays: (angle_deg, depth_fraction, width_deg) notches carved into the coast.
# beaches: (from_deg, to_deg) arcs of coast (bearing from island centre, CCW
# from east) where beach/well-deck landing craft can land; the rest of the
# coast is rocky/cliff (only "anywhere" craft like CB90, or a port).
ISLANDS = {
    "aurelia": dict(center=(-125.2, -33.2), a=130, b=85, rot=20, seed=11,
                    bays=[(-5, 0.16, 14), (95, 0.10, 18)],
                    beaches=[(25, 55), (-65, -35)]),
    "borvia":  dict(center=(-119.8, -34.6), a=140, b=80, rot=-15, seed=23,
                    bays=[(185, 0.16, 14), (-70, 0.10, 20)],
                    beaches=[(135, 160), (205, 235)]),
    "calder":  dict(center=(-122.6, -31.3), a=55, b=40, rot=60, seed=37,
                    bays=[(225, 0.15, 20)],
                    beaches=[(250, 290)]),
}


def island_polygon(spec) -> Polygon:
    rng = random.Random(spec["seed"])
    harmonics = [(k, rng.uniform(0.02, 0.07) / (k ** 0.5), rng.uniform(0, 2 * math.pi)) for k in range(2, 9)]
    lon0, lat0 = spec["center"]
    rot = math.radians(spec["rot"])
    pts = []
    n = 180
    for i in range(n):
        th = 2 * math.pi * i / n
        # ellipse radius in the island's local (rotated) frame
        local = th - rot
        r = 1.0 / math.sqrt((math.cos(local) / spec["a"]) ** 2 + (math.sin(local) / spec["b"]) ** 2)
        wobble = 1.0 + sum(amp * math.sin(k * th + ph) for k, amp, ph in harmonics)
        for ang, depth, width in spec["bays"]:
            d = math.degrees(math.atan2(math.sin(th - math.radians(ang)), math.cos(th - math.radians(ang))))
            wobble -= depth * math.exp(-(d / (width / 2)) ** 2)
        rr = r * wobble
        dlon, dlat = km_to_deg(lat0, rr * math.cos(th), rr * math.sin(th))
        pts.append((round(lon0 + dlon, 4), round(lat0 + dlat, 4)))
    poly = Polygon(pts)
    assert poly.is_valid, "generated island polygon is self-intersecting — tweak harmonics"
    return poly


def beach_lines(poly: Polygon, center, arcs):
    """Coastline vertices whose bearing from the centre falls inside each arc."""
    lon0, lat0 = center
    coords = list(poly.exterior.coords)[:-1]
    lines = []
    for a0, a1 in arcs:
        run = []
        for lon, lat in coords + coords[:1]:
            ang = math.degrees(math.atan2((lat - lat0), (lon - lon0) * math.cos(math.radians(lat0))))
            rel = (ang - a0) % 360
            if rel <= (a1 - a0) % 360:
                run.append([lon, lat])
            elif len(run) >= 2:
                lines.append(run); run = []
            else:
                run = []
        if len(run) >= 2:
            lines.append(run)
    return lines


def coastal_point(poly: Polygon, center, angle_deg: float, offset_km: float):
    """Point on the outer coast along a bearing from center, moved offset_km
    inland (positive) or offshore (negative)."""
    lon0, lat0 = center
    dlon, dlat = km_to_deg(lat0, 1000 * math.cos(math.radians(angle_deg)), 1000 * math.sin(math.radians(angle_deg)))
    ray = LineString([(lon0, lat0), (lon0 + dlon, lat0 + dlat)])
    hit = ray.intersection(poly.exterior)
    pts = [hit] if hit.geom_type == "Point" else list(hit.geoms)
    far = max(pts, key=lambda p: p.distance(Point(lon0, lat0)))
    ux, uy = math.cos(math.radians(angle_deg)), math.sin(math.radians(angle_deg))
    ddlon, ddlat = km_to_deg(lat0, -ux * offset_km, -uy * offset_km)
    return round(far.y + ddlat, 4), round(far.x + ddlon, 4)


def interior_point(poly: Polygon, center, angle_deg: float, frac: float):
    coast_lat, coast_lon = coastal_point(poly, center, angle_deg, 0)
    lon0, lat0 = center
    lat, lon = lat0 + (coast_lat - lat0) * frac, lon0 + (coast_lon - lon0) * frac
    assert poly.contains(Point(lon, lat)), f"interior point at {angle_deg}° not on land"
    return round(lat, 4), round(lon, 4)


def main() -> None:
    polys = {n: island_polygon(s) for n, s in ISLANDS.items()}
    C = C_ = {n: s["center"] for n, s in ISLANDS.items()}

    # ── Map file: GeoJSON land, one feature per nation (+ foreign members) ──
    minx = min(p.bounds[0] for p in polys.values()) - 4.0
    miny = min(p.bounds[1] for p in polys.values()) - 4.0
    maxx = max(p.bounds[2] for p in polys.values()) + 4.0
    maxy = max(p.bounds[3] for p in polys.values()) + 4.0
    map_doc = {
        "type": "FeatureCollection",
        "id": MAP_ID,
        "name": "Tri-Islands (fictional)",
        "bounds": [round(minx, 2), round(miny, 2), round(maxx, 2), round(maxy, 2)],
        "center": [-122.5, -33.0],
        "zoom": 6,
        "beaches": [ln for n, p in polys.items() for ln in beach_lines(p, C_[n], ISLANDS[n]["beaches"])],
        "features": [
            {"type": "Feature", "properties": {"name": n},
             "geometry": {"type": "Polygon", "coordinates": [list(p.exterior.coords)]}}
            for n, p in polys.items()
        ],
    }
    map_path = ROOT / "sim" / "data" / "maps" / f"{MAP_ID}.geojson"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(map_doc))

    # ── Objectives ──────────────────────────────────────────────────────────
    def obj(oid, name, otype, country, latlon, runway=None):
        o = {"id": oid, "name": name, "lat": latlon[0], "lon": latlon[1],
             "type": otype, "controlling_side": None, "country": country}
        if runway:
            o["runway"] = runway   # rough < paved < paved_long
        return o

    A, B, K = polys["aurelia"], polys["borvia"], polys["calder"]
    objectives = [
        obj("aur_capital", "Aurelis", "city", "aurelia", coastal_point(A, C["aurelia"], 8, 5)),
        obj("aur_port", "Aurelis Naval Base", "port", "aurelia", coastal_point(A, C["aurelia"], -6, 1.5)),
        obj("aur_ab_main", "Westmark AB", "airfield", "aurelia", interior_point(A, C["aurelia"], 170, 0.45), "paved_long"),
        obj("aur_ab_north", "Northcape AB", "airfield", "aurelia", interior_point(A, C["aurelia"], 75, 0.55), "paved"),
        obj("aur_army", "Fort Cassel", "base", "aurelia", interior_point(A, C["aurelia"], -100, 0.35)),
        obj("bor_capital", "Borvograd", "city", "borvia", coastal_point(B, C["borvia"], 178, 5)),
        obj("bor_port", "Borvograd Naval Base", "port", "borvia", coastal_point(B, C["borvia"], 188, 1.5)),
        obj("bor_ab_main", "Kazar AB", "airfield", "borvia", interior_point(B, C["borvia"], 10, 0.5), "paved_long"),
        obj("bor_ab_south", "Sudovo AB", "airfield", "borvia", interior_point(B, C["borvia"], -95, 0.5), "rough"),
        obj("bor_army", "Krasny Base", "base", "borvia", interior_point(B, C["borvia"], 100, 0.35)),
        obj("cal_city", "Calder Town", "city", "calder", coastal_point(K, C["calder"], 200, 3)),
        obj("cal_port", "Calder Harbour", "port", "calder", coastal_point(K, C["calder"], 225, 1.5)),
        obj("cal_ab", "Calder Field", "airfield", "calder", interior_point(K, C["calder"], 30, 0.35), "paved"),
    ]
    # Maritime chokepoints: midpoint of the A–B gap, and the A/B/Calder triangle
    a_e = coastal_point(A, C["aurelia"], -15, 0)
    b_w = coastal_point(B, C["borvia"], 165, 0)
    objectives.append(obj("strait_south", "Southern Passage", "maritime", None,
                          (round((a_e[0] + b_w[0]) / 2, 4), round((a_e[1] + b_w[1]) / 2, 4))))
    objectives.append(obj("strait_north", "Calder Strait", "maritime", None,
                          (round((C["aurelia"][1] + C["borvia"][1] + C["calder"][1]) / 3 + 0.4, 4),
                           round((C["aurelia"][0] + C["borvia"][0] + C["calder"][0]) / 3, 4))))
    for o in objectives:
        on_land = any(p.contains(Point(o["lon"], o["lat"])) for p in polys.values())
        assert on_land == (o["type"] != "maritime"), f"{o['id']} land/water placement wrong"

    coalitions = {"blue": ["aurelia"], "red": ["borvia"]}   # calder neutral
    theater = {
        "id": MAP_ID,
        "name": "Tri-Islands (fictional)",
        "description": "Three fictional island nations: Aurelia (W) vs Borvia (E), "
                       "neutral Calder (N) in between. Contained test theater.",
        "map": MAP_ID,
        "center": map_doc["center"],
        "zoom": map_doc["zoom"],
        "default_coalitions": coalitions,
        "objectives": objectives,
    }
    (ROOT / "scenarios" / "theaters" / f"{MAP_ID}.json").write_text(json.dumps(theater, indent=2) + "\n")

    # ── Test scenario ───────────────────────────────────────────────────────
    O = {o["id"]: o for o in objectives}

    def at(oid, dlat=0.0, dlon=0.0):
        return round(O[oid]["lat"] + dlat, 4), round(O[oid]["lon"] + dlon, 4)

    def unit(uid, name, nation, side, uclass, utype, latlon, airborne=True, base=None):
        u = {"id": uid, "name": name, "nation": nation, "side": side, "unit_class": uclass,
             "unit_type": utype, "lat": latlon[0], "lon": latlon[1], "airborne": airborne}
        if base:
            u["home_base_lat"], u["home_base_lon"] = O[base]["lat"], O[base]["lon"]
        return u

    units = [
        unit("aur_jas39e_1", "1 Sqn JAS-39E", "aurelia", "blue", "air", "jas39e", at("aur_ab_main"), base="aur_ab_main"),
        unit("aur_f16_1", "2 Sqn F-16C", "aurelia", "blue", "air", "f16c", at("aur_ab_north"), base="aur_ab_north"),
        unit("aur_mq9_1", "ISR Drone (MQ-9B)", "aurelia", "blue", "air", "mq9b_seaguardian", at("aur_ab_main"), base="aur_ab_main"),
        unit("aur_sigint_1", "Coastal SIGINT Station", "aurelia", "blue", "ground", "sigint_station", at("aur_capital", 0.06, -0.05)),
        unit("aur_patriot_1", "1 Patriot Bn", "aurelia", "blue", "ground", "patriot_pac3", at("aur_capital", -0.08, -0.1)),
        unit("aur_visby_1", "HSwMS-class Corvette", "aurelia", "blue", "naval", "visby_corvette",
             coastal_point(A, C["aurelia"], -6, -12), base="aur_port"),
        unit("aur_armor_1", "1 Armd Bn (Leopard 2A7)", "aurelia", "blue", "ground", "leopard2a7", at("aur_army")),
        unit("aur_inf_1", "3 Inf Bn", "aurelia", "blue", "ground", "infantry_light", at("aur_capital", 0, -0.12)),
        unit("aur_marines_1", "1 Marine Bn", "aurelia", "blue", "ground", "infantry_light", at("aur_port", 0.05, -0.15)),
        unit("aur_armor_2", "2 Armd Bn (Leopard 2A7)", "aurelia", "blue", "ground", "leopard2a7", at("aur_army", 0.05, 0.08)),
        unit("aur_cb90_1", "1 Amphibious Boat Sqn (CB90)", "aurelia", "blue", "naval", "cb90_squadron",
             coastal_point(A, C["aurelia"], -6, -5), base="aur_port"),
        unit("aur_roro_1", "Sealift Ferry (RO-RO)", "aurelia", "blue", "naval", "roro_ferry",
             coastal_point(A, C["aurelia"], -2, -10), base="aur_port"),
        unit("aur_lpd_1", "Amphibious Group (LPD)", "aurelia", "blue", "naval", "lpd_rotterdam",
             coastal_point(A, C["aurelia"], -6, -8), base="aur_port"),
        unit("aur_c130_1", "Airlift Flight (C-130J)", "aurelia", "blue", "air", "c130j_transport",
             at("aur_ab_main"), airborne=False, base="aur_ab_main"),
        unit("bor_su35_1", "1 GIAP (Su-35S)", "borvia", "red", "air", "su35s", at("bor_ab_main"), base="bor_ab_main"),
        unit("bor_mig29_1", "2 IAP (MiG-29S)", "borvia", "red", "air", "mig29s", at("bor_ab_south"), base="bor_ab_south"),
        unit("bor_orion_1", "ISR Drone (Orion)", "borvia", "red", "air", "orion_uav", at("bor_ab_main"), base="bor_ab_main"),
        unit("bor_il20_1", "SIGINT Flight (Il-20M)", "borvia", "red", "air", "il20m_coot", at("bor_ab_main"), base="bor_ab_main"),
        unit("bor_s400_1", "S-400 Bty", "borvia", "red", "ground", "s400_battery", at("bor_capital", 0.08, 0.1)),
        unit("bor_karakurt_1", "Karakurt Corvette", "borvia", "red", "naval", "karakurt_corvette",
             coastal_point(B, C["borvia"], 188, -12), base="bor_port"),
        unit("bor_armor_1", "1 Tank Bn (T-72B3)", "borvia", "red", "ground", "t72b3", at("bor_army")),
        unit("bor_inf_1", "4 Mot Rifle Bn", "borvia", "red", "ground", "infantry_mech", at("bor_capital", 0, 0.12)),
        unit("bor_vdv_1", "1 VDV BTG", "borvia", "red", "ground", "vdv_btg", at("bor_ab_main", 0.04, 0.06)),
        unit("bor_lst_1", "Landing Group (Ropucha LST)", "borvia", "red", "naval", "ropucha_lst",
             coastal_point(B, C["borvia"], 188, -8), base="bor_port"),
        unit("bor_il76_1", "Airlift Flight (Il-76MD)", "borvia", "red", "air", "il76md_transport",
             at("bor_ab_main"), airborne=False, base="bor_ab_main"),
    ]
    scenario = {
        "name": "Tri-Islands — Contained Test",
        "map": MAP_ID,
        "start_time": "2030-06-01T04:00:00Z",
        "tick_duration_seconds": 60,
        "coalitions": coalitions,
        "objectives": objectives,
        "units": units,
        # Space ISR (engine/space.py). Local solar time here is ~UTC-8h, so the
        # 04:00Z start is evening: early optical passes are dark.
        "constellations": [
            {"id": "aur_eo", "name": "AURSAT-EO", "owner": "aurelia", "sensor": "optical",
             "id_level": "type", "revisit_h": 3, "phase_h": 0.5, "sites_per_pass": 4, "site_radius_km": 25},
            {"id": "aur_comsar", "name": "Commercial SAR (contracted)", "owner": "aurelia", "sensor": "sar",
             "id_level": "class", "revisit_h": 6, "phase_h": 2.5, "sites_per_pass": 3, "site_radius_km": 20},
            {"id": "bor_sar", "name": "BORSAT-SAR", "owner": "borvia", "sensor": "sar",
             "id_level": "class", "revisit_h": 4, "phase_h": 1.5, "sites_per_pass": 4, "site_radius_km": 25,
             "maritime_detect_prob": 0.35},
        ],
        "weather": {"cloud_cover": 0.3},
        "goals": {
            "aurelia": [
                {"type": "hold", "objective_id": "aur_capital", "priority": 1, "ground_count": 1, "air_count": 1},
                {"type": "surveil", "objective_id": "strait_south", "priority": 1, "air_count": 1},
                {"type": "patrol", "objective_id": "strait_south", "priority": 2, "air_count": 1, "naval_count": 1},
                {"type": "hold", "objective_id": "aur_ab_main", "priority": 3, "ground_count": 1, "air_count": 0},
                # staged invasion: light marines seize the port (CB90 lands anywhere) ...
                {"type": "capture", "objective_id": "bor_port", "priority": 4, "ground_count": 1, "air_count": 0},
                # ... heavy armour follows (LPD over a beach, or RO-RO once the port is held)
                {"type": "capture", "objective_id": "bor_ab_south", "priority": 5, "ground_count": 1, "air_count": 0},
            ],
            "borvia": [
                {"type": "strike", "objective_id": "aur_port", "priority": 1, "air_count": 1, "naval_count": 1},
                {"type": "intercept", "priority": 2, "air_count": 1},
                {"type": "surveil", "objective_id": "strait_south", "priority": 1, "air_count": 2},
                {"type": "hold", "objective_id": "bor_capital", "priority": 3, "ground_count": 1, "air_count": 0},
                # cross-water: VDV air assault (paradrop) or LST landing
                {"type": "capture", "objective_id": "aur_ab_north", "priority": 4, "ground_count": 1, "air_count": 0},
            ],
        },
    }
    (ROOT / "scenarios" / f"{MAP_ID}_test.json").write_text(json.dumps(scenario, indent=2) + "\n")
    for n, p in polys.items():
        print(f"{n:8} area≈{p.area * KM_PER_DEG_LAT ** 2 * math.cos(math.radians(p.centroid.y)):,.0f} km²  bounds={tuple(round(v, 2) for v in p.bounds)}")
    print(f"wrote {map_path.relative_to(ROOT)}, theater + scenario ({len(objectives)} objectives, {len(units)} units)")


if __name__ == "__main__":
    main()
