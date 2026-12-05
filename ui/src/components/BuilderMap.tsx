import { useEffect, useRef, useState } from 'react';
import maplibregl from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import { emptyFC, circlePolygon, conePolygon, type RingFeature } from '../lib/geo';
import { loadSidcImage, sidcForUnit } from '../lib/milsymbol';
import { addFictionalLandLayers, useFictionalLand } from '../lib/fictionalMap';
import type { BuilderUnit, Objective, RingToggles, UnitTypeInfo } from '../types';
import { useSimStore } from '../store/simStore';

// ── Shared objective popup helpers ────────────────────────────────────────────

const SIDE_COLOR_MAP: Record<string, string> = { blue: '#4488ff', red: '#ff4444' };

function ensureObjPopupStyle() {
  if (document.getElementById('obj-popup-style')) return;
  const s = document.createElement('style');
  s.id = 'obj-popup-style';
  s.textContent = `
    .obj-popup.maplibregl-popup { z-index: 999; }
    .obj-popup .maplibregl-popup-content {
      background: #070e1a !important; border: 1px solid #1e3a5a !important;
      border-radius: 0 !important; padding: 8px 12px 10px !important;
      box-shadow: 0 4px 18px rgba(0,0,0,0.75) !important; min-width: 140px;
    }
    .obj-popup .maplibregl-popup-tip { display: none !important; }
    .obj-popup .maplibregl-popup-close-button {
      color: #4a6a8a !important; font-size: 15px !important;
      top: 2px !important; right: 6px !important; line-height: 1 !important;
    }
    .obj-popup .maplibregl-popup-close-button:hover { color: #8aa8c8 !important; }
  `;
  document.head.appendChild(s);
}

function objPopupHTML(obj: Objective): string {
  const icon = OBJ_ICON[obj.type] ?? '◇';
  const sideCol = obj.controlling_side ? (SIDE_COLOR_MAP[obj.controlling_side] ?? '#5a7a9a') : '#5a7a9a';
  const sideLabel = obj.controlling_side ? obj.controlling_side.toUpperCase() : 'NEUTRAL';
  return `<div style="font-family:'Courier New',monospace;font-size:11px;color:#8aa8c8;line-height:1.8;">` +
    `<div style="font-size:12px;color:#aaccee;letter-spacing:1px;margin-bottom:3px;padding-right:14px;">${obj.name}</div>` +
    `<div style="color:#6688aa;">${icon}  ${obj.type.toUpperCase()}</div>` +
    `<div style="color:${sideCol};">${sideLabel}</div>` +
    (obj.country ? `<div style="color:#4a6a8a;font-size:10px;letter-spacing:1px;">${obj.country.toUpperCase()}</div>` : '') +
    `</div>`;
}

const API = 'http://localhost:8000';
const MAP_STYLE = 'https://demotiles.maplibre.org/style.json';
const INITIAL_CENTER: [number, number] = [26.5, 58.8];
const INITIAL_ZOOM = 6;

type MapData = Parameters<maplibregl.GeoJSONSource['setData']>[0];
const md = (o: unknown) => o as MapData;

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type GeoJsonFC = { type: 'FeatureCollection'; features: any[] };

function buildTerritoryFC(raw: GeoJsonFC | null, objectives: Objective[], show: boolean): MapData {
  if (!raw || !show) return md(emptyFC());
  const countryToSide: Record<string, string> = {};
  for (const obj of objectives) {
    if (obj.country && obj.controlling_side && !countryToSide[obj.country.toLowerCase()]) {
      countryToSide[obj.country.toLowerCase()] = obj.controlling_side;
    }
  }
  return md({
    type: 'FeatureCollection',
    features: raw.features.map(f => ({
      ...f,
      properties: { ...f.properties, side: countryToSide[f.properties.name ?? ''] ?? 'neutral' },
    })),
  });
}

// ── Ring helpers (BuilderUnit has no sensor_km — read from unitTypes) ─────────

function builderSensorRings(
  units: BuilderUnit[], unitTypes: Record<string, UnitTypeInfo>,
  show: boolean, sel: string | null,
): MapData {
  const feats: RingFeature[] = [];
  for (const u of units) {
    const info = unitTypes[u.unit_type];
    const sensor_km = info?.sensor_km ?? 0;
    if (sensor_km <= 0) continue;
    const isSel = u.id === sel;
    if (!show && !isSel) continue;
    const arc = info?.sensor_arc_deg;
    const biCone = info?.sensor_bi_cone;
    if (arc != null && arc < 360 && biCone) {
      // Two side-facing arcs pointing East and West (heading unknown in builder)
      const halfAngle = arc / 4;
      for (const side of [90, 270] as const) {
        const f = conePolygon(u.lat, u.lon, sensor_km, side, halfAngle);
        f.properties = { side: u.side, selected: isSel };
        feats.push(f);
      }
      continue;
    }
    const f = arc != null
      ? arc >= 360
        ? circlePolygon(u.lat, u.lon, sensor_km)
        : conePolygon(u.lat, u.lon, sensor_km, 0, arc / 2)
      : circlePolygon(u.lat, u.lon, sensor_km);
    f.properties = { side: u.side, selected: isSel };
    feats.push(f);
  }
  return md({ type: 'FeatureCollection', features: feats });
}

function builderWeaponRings(
  units: BuilderUnit[], unitTypes: Record<string, UnitTypeInfo>,
  tgt: 'air' | 'surface', show: boolean, sel: string | null,
  selWeaponRange?: number | null,
): MapData {
  // weapon_library lives at the top level of the unit-types response (as an extra key)
  const wlib: Record<string, { range_km: number; target_classes: string[] }> =
    (unitTypes as Record<string, unknown>).weapon_library as Record<string, { range_km: number; target_classes: string[] }> ?? {};

  const feats: RingFeature[] = [];
  for (const u of units) {
    const info = unitTypes[u.unit_type];
    if (!info) continue;
    const isSel = u.id === sel;
    if (!show && !isSel) continue;
    const vtargets: string[] = info.valid_targets ?? [];
    const can = tgt === 'air'
      ? vtargets.includes('air')
      : vtargets.includes('ground') || vtargets.includes('naval');
    if (!can) continue;

    // Weapon range: selected unit may have a per-weapon override
    let weapon_km = 0;
    if (isSel && selWeaponRange != null) {
      weapon_km = selWeaponRange;
    } else {
      // Compute from loadout preset using named weapons where available
      const preset = u.loadout ? info.loadout_presets?.[u.loadout] : undefined;
      if (preset?.magazines && Object.keys(wlib).length > 0) {
        for (const [wname, count] of Object.entries(preset.magazines)) {
          if (!wlib[wname] || (count as number) <= 0) continue;
          const tc = wlib[wname].target_classes ?? [];
          const matchesTgt = tgt === 'air'
            ? tc.includes('air')
            : tc.includes('ground') || tc.includes('naval');
          if (matchesTgt) weapon_km = Math.max(weapon_km, wlib[wname].range_km);
        }
      }
      // Fallback to preset.weapon_km or library default
      if (weapon_km <= 0) weapon_km = preset?.weapon_km ?? info.weapon_km ?? 0;
    }

    if (weapon_km <= 0) continue;
    const f = circlePolygon(u.lat, u.lon, weapon_km);
    f.properties = { side: u.side, selected: isSel };
    feats.push(f);
  }
  return md({ type: 'FeatureCollection', features: feats });
}

const OBJ_ICON: Record<string, string> = {
  airfield: '✈', port: '⚓', city: '■', bridge: '═', maritime: '◆', base: '★',
};

interface FlyTo { center: [number, number]; zoom: number; }

interface Props {
  units: BuilderUnit[];
  objectives: Objective[];
  unitTypes: Record<string, UnitTypeInfo>;
  rings: RingToggles;
  selectedUnitId: string | null;
  isPlacing: boolean;
  onMapClick: (lat: number, lon: number) => void;
  onUnitClick: (id: string) => void;
  onUnitMove: (id: string, lat: number, lon: number) => void;
  flyTo?: FlyTo | null;
  mapId?: string;   // "earth" (default) or a fictional map id from the theater/scenario
}

function unitFC(units: BuilderUnit[], overrideId?: string, overrideLat?: number, overrideLon?: number): MapData {
  return md({
    type: 'FeatureCollection',
    features: units.map(u => ({
      type: 'Feature',
      geometry: {
        type: 'Point',
        coordinates: u.id === overrideId
          ? [overrideLon!, overrideLat!]
          : [u.lon, u.lat],
      },
      properties: { id: u.id, icon_id: `ms-${sidcForUnit(u.unit_type, u.side)}` },
    })),
  });
}

export function BuilderMap({
  units, objectives, unitTypes, rings, selectedUnitId, isPlacing,
  onMapClick, onUnitClick, onUnitMove, flyTo, mapId = 'earth',
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const loadedRef = useRef<Set<string>>(new Set());
  const objMarkersRef = useRef<Map<string, maplibregl.Marker>>(new Map());
  const objPopupRef = useRef<maplibregl.Popup | null>(null);
  const objectivesRef = useRef<Objective[]>([]);
  const [mapReady, setMapReady] = useState(false);
  const selectedWeaponRange = useSimStore(s => s.selectedWeaponRange);
  const [territoriesRaw, setTerritoriesRaw] = useState<GeoJsonFC | null>(null);

  // Keep objectives ref current so popup click handler always reads fresh data
  objectivesRef.current = objectives;

  useEffect(() => {
    fetch(`${API}/territories?map=${encodeURIComponent(mapId)}`)
      .then(r => r.json())
      .then(setTerritoriesRaw)
      .catch(() => {/* optional overlay — ignore errors */});
  }, [mapId]);

  // Stale-closure refs — updated on every render
  const onMapClickRef = useRef(onMapClick);
  const onUnitClickRef = useRef(onUnitClick);
  const onUnitMoveRef = useRef(onUnitMove);
  const isPlacingRef = useRef(isPlacing);
  const unitsRef = useRef(units);
  const selectedUnitIdRef = useRef(selectedUnitId);
  onMapClickRef.current = onMapClick;
  onUnitClickRef.current = onUnitClick;
  onUnitMoveRef.current = onUnitMove;
  unitsRef.current = units;
  selectedUnitIdRef.current = selectedUnitId;

  // Drag state
  const draggingRef = useRef<{ id: string; hasMoved: boolean } | null>(null);
  const clickedUnitRef = useRef(false);
  const wasDragRef = useRef(false);

  // ── Map init ───────────────────────────────────────────────────────────────
  useEffect(() => {
    if (!containerRef.current) return;
    const map = new maplibregl.Map({
      container: containerRef.current,
      style: MAP_STYLE,
      center: INITIAL_CENTER,
      zoom: INITIAL_ZOOM,
    });
    mapRef.current = map;
    map.addControl(new maplibregl.NavigationControl(), 'top-right');

    map.on('load', () => {
      const src = (id: string) =>
        map.addSource(id, { type: 'geojson', data: md(emptyFC()) });
      const lay = (spec: maplibregl.LayerSpecification) => map.addLayer(spec);

      // Fictional-map land (empty on "earth") — drawn first, under every overlay
      addFictionalLandLayers(map);

      // Territory boundaries — 12nm territorial sea/airspace (air routing) drawn
      // as a narrow, more opaque inner band; 200nm EEZ (naval routing) as a
      // wider, lighter wash underneath it. Same source, styled by properties.zone.
      src('territory');
      lay({ id: 'territory-fill', type: 'fill', source: 'territory',
        paint: {
          'fill-color': ['match', ['get', 'side'],
            'blue', '#4488ff', 'red', '#ff4444', '#aaaaaa'],
          'fill-opacity': ['match', ['get', 'zone'], 'eez', 0.03, 0.07],
        } });
      lay({ id: 'territory-line', type: 'line', source: 'territory',
        paint: {
          'line-color': ['match', ['get', 'side'],
            'blue', '#4488ff', 'red', '#ff4444', '#888888'],
          'line-width': ['match', ['get', 'zone'], 'eez', 0.8, 1.2],
          'line-opacity': ['match', ['get', 'zone'], 'eez', 0.3, 0.55],
          'line-dasharray': [5, 4],
        } });

      // Sensor rings
      src('sensor-rings');
      lay({ id: 'sensor-fill', type: 'fill', source: 'sensor-rings',
        paint: { 'fill-color': ['case', ['==', ['get', 'side'], 'blue'], '#4488ff', '#ff4444'], 'fill-opacity': 0.04 } });
      lay({ id: 'sensor-line', type: 'line', source: 'sensor-rings',
        paint: { 'line-color': ['case', ['==', ['get', 'side'], 'blue'], '#4488ff', '#ff4444'],
          'line-width': ['case', ['get', 'selected'], 1.5, 0.8], 'line-opacity': 0.55,
          'line-dasharray': [4, 3] } });

      // Air weapon rings
      src('air-rings');
      lay({ id: 'air-fill', type: 'fill', source: 'air-rings',
        paint: { 'fill-color': '#ff8800', 'fill-opacity': 0.04 } });
      lay({ id: 'air-line', type: 'line', source: 'air-rings',
        paint: { 'line-color': '#ff8800',
          'line-width': ['case', ['get', 'selected'], 1.5, 0.8], 'line-opacity': 0.65 } });

      // Surface weapon rings
      src('srf-rings');
      lay({ id: 'srf-fill', type: 'fill', source: 'srf-rings',
        paint: { 'fill-color': '#ff3300', 'fill-opacity': 0.04 } });
      lay({ id: 'srf-line', type: 'line', source: 'srf-rings',
        paint: { 'line-color': '#ff3300',
          'line-width': ['case', ['get', 'selected'], 1.5, 0.8], 'line-opacity': 0.65,
          'line-dasharray': [6, 3] } });

      src('sel');
      lay({ id: 'sel-ring', type: 'circle', source: 'sel',
        paint: { 'circle-radius': 28, 'circle-color': 'transparent',
          'circle-stroke-color': '#00ffff', 'circle-stroke-width': 2,
          'circle-stroke-opacity': 0.85 } });

      src('units');
      lay({ id: 'unit-symbols', type: 'symbol', source: 'units',
        layout: {
          'icon-image': ['get', 'icon_id'],
          'icon-size': 1.0,
          'icon-allow-overlap': true,
          'icon-ignore-placement': true,
          'icon-anchor': 'center',
        },
      } as maplibregl.LayerSpecification);

      // ── Drag handlers ────────────────────────────────────────────────────
      map.on('mousedown', 'unit-symbols', (e) => {
        if (isPlacingRef.current) return;
        e.preventDefault();
        const id = e.features?.[0]?.properties?.id as string | undefined;
        if (!id) return;
        draggingRef.current = { id, hasMoved: false };
        map.dragPan.disable();
        map.getCanvas().style.cursor = 'grabbing';
        clickedUnitRef.current = true;
      });

      map.on('mousemove', (e) => {
        const drag = draggingRef.current;
        if (!drag) return;
        drag.hasMoved = true;
        const { lat, lng } = e.lngLat;

        // Move the icon immediately (bypass React state for smooth feel)
        (map.getSource('units') as maplibregl.GeoJSONSource)?.setData(
          unitFC(unitsRef.current, drag.id, lat, lng)
        );

        // Keep selection ring tracking during drag
        if (selectedUnitIdRef.current === drag.id) {
          (map.getSource('sel') as maplibregl.GeoJSONSource)?.setData(md({
            type: 'FeatureCollection',
            features: [{ type: 'Feature',
              geometry: { type: 'Point', coordinates: [lng, lat] },
              properties: {} }],
          }));
        }
      });

      const endDrag = (lat: number, lng: number) => {
        const drag = draggingRef.current;
        if (!drag) return;
        draggingRef.current = null;
        map.dragPan.enable();
        map.getCanvas().style.cursor = '';
        if (drag.hasMoved) {
          wasDragRef.current = true;
          onUnitMoveRef.current(drag.id, lat, lng);
        }
      };

      map.on('mouseup', (e) => endDrag(e.lngLat.lat, e.lngLat.lng));

      // ── Click handlers ───────────────────────────────────────────────────
      map.on('click', 'unit-symbols', (e) => {
        clickedUnitRef.current = true;
        if (wasDragRef.current) { wasDragRef.current = false; return; }
        const id = e.features?.[0]?.properties?.id as string | undefined;
        if (id) onUnitClickRef.current(id);
      });
      map.on('click', (e) => {
        if (clickedUnitRef.current) { clickedUnitRef.current = false; return; }
        // Close objective popup on bare map click
        objPopupRef.current?.remove();
        objPopupRef.current = null;
        onMapClickRef.current(e.lngLat.lat, e.lngLat.lng);
      });

      // ── Cursor ──────────────────────────────────────────────────────────
      map.on('mouseenter', 'unit-symbols', () => {
        if (!isPlacingRef.current) map.getCanvas().style.cursor = 'grab';
      });
      map.on('mouseleave', 'unit-symbols', () => {
        if (!draggingRef.current)
          map.getCanvas().style.cursor = isPlacingRef.current ? 'crosshair' : '';
      });

      setMapReady(true);
    });

    // Release drag if mouse leaves the window
    const cancelDrag = () => {
      if (!draggingRef.current) return;
      draggingRef.current = null;
      const map = mapRef.current;
      if (map) { map.dragPan.enable(); map.getCanvas().style.cursor = ''; }
    };
    window.addEventListener('mouseup', cancelDrag);

    return () => {
      window.removeEventListener('mouseup', cancelDrag);
      objMarkersRef.current.forEach(m => m.remove());
      objMarkersRef.current.clear();
      map.remove();
      mapRef.current = null;
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Fictional land for the selected theater (the builder flies via `flyTo` itself)
  useFictionalLand(mapRef.current, mapReady, mapId, API, false);

  // ── flyTo ─────────────────────────────────────────────────────────────────
  useEffect(() => {
    if (!mapReady || !flyTo) return;
    mapRef.current?.flyTo({ center: flyTo.center, zoom: flyTo.zoom, duration: 1500 });
  }, [mapReady, flyTo]);

  // ── isPlacing cursor ──────────────────────────────────────────────────────
  useEffect(() => {
    isPlacingRef.current = isPlacing;
    const map = mapRef.current;
    if (map && !draggingRef.current)
      map.getCanvas().style.cursor = isPlacing ? 'crosshair' : '';
  }, [isPlacing]);

  // ── Unit icons ────────────────────────────────────────────────────────────
  useEffect(() => {
    const map = mapRef.current;
    if (!mapReady || !map || draggingRef.current) return;  // let drag own the source during drag

    const dpr = Math.ceil(window.devicePixelRatio || 1);
    const needLoad = [...new Set(units.map(u => sidcForUnit(u.unit_type, u.side)))].filter(s => !loadedRef.current.has(s));

    const push = () => {
      if (!mapRef.current) return;
      (mapRef.current.getSource('units') as maplibregl.GeoJSONSource)?.setData(unitFC(units));
    };

    if (needLoad.length === 0) { push(); return; }

    Promise.all(
      needLoad.map(sidc =>
        loadSidcImage(sidc).then(data => {
          if (!map.hasImage(`ms-${sidc}`)) map.addImage(`ms-${sidc}`, data, { pixelRatio: dpr });
          loadedRef.current.add(sidc);
        })
      )
    ).then(push);
  }, [mapReady, units]);

  // ── Selection ring ────────────────────────────────────────────────────────
  useEffect(() => {
    const map = mapRef.current;
    if (!mapReady || !map) return;
    const sel = selectedUnitId ? units.find(u => u.id === selectedUnitId) : null;
    (map.getSource('sel') as maplibregl.GeoJSONSource)?.setData(md({
      type: 'FeatureCollection',
      features: sel ? [{
        type: 'Feature',
        geometry: { type: 'Point', coordinates: [sel.lon, sel.lat] },
        properties: {},
      }] : [],
    }));
  }, [mapReady, units, selectedUnitId]);

  // ── Range rings + territory ───────────────────────────────────────────────
  useEffect(() => {
    const map = mapRef.current;
    if (!mapReady || !map) return;
    const sd = (id: string, data: MapData) =>
      (map.getSource(id) as maplibregl.GeoJSONSource)?.setData(data);
    sd('sensor-rings', builderSensorRings(units, unitTypes, rings.sensor, selectedUnitId));
    sd('air-rings',    builderWeaponRings(units, unitTypes, 'air',     rings.airWeapon,     selectedUnitId, selectedWeaponRange));
    sd('srf-rings',    builderWeaponRings(units, unitTypes, 'surface', rings.surfaceWeapon, selectedUnitId, selectedWeaponRange));
    sd('territory',    buildTerritoryFC(territoriesRaw, objectives, rings.territory));
  }, [mapReady, units, unitTypes, rings, selectedUnitId, selectedWeaponRange, territoriesRaw, objectives]);

  // ── Objective markers ─────────────────────────────────────────────────────
  useEffect(() => {
    const map = mapRef.current;
    if (!mapReady || !map) return;
    const seen = new Set(objectives.map(o => o.id));
    objMarkersRef.current.forEach((m, id) => {
      if (!seen.has(id)) { m.remove(); objMarkersRef.current.delete(id); }
    });
    objectives.forEach(obj => {
      const existing = objMarkersRef.current.get(obj.id);
      if (existing) {
        // Update color when controlling_side changes
        existing.getElement().style.color =
          obj.controlling_side ? (SIDE_COLOR_MAP[obj.controlling_side] ?? '#999') : '#999';
        return;
      }
      const el = document.createElement('div');
      el.style.cssText =
        'width:26px;height:26px;display:flex;align-items:center;justify-content:center;' +
        `font-size:15px;color:${obj.controlling_side ? (SIDE_COLOR_MAP[obj.controlling_side] ?? '#999') : '#999'};` +
        'text-shadow:0 0 6px #000;cursor:pointer;user-select:none;';
      el.textContent = OBJ_ICON[obj.type] ?? '◇';
      el.title = obj.name;
      el.addEventListener('mouseenter', () => { el.style.filter = 'brightness(1.4)'; });
      el.addEventListener('mouseleave', () => { el.style.filter = ''; });
      el.addEventListener('click', (e) => {
        e.stopPropagation();
        if (isPlacingRef.current) return;
        objPopupRef.current?.remove();
        const current = objectivesRef.current.find(o => o.id === obj.id) ?? obj;
        ensureObjPopupStyle();
        objPopupRef.current = new maplibregl.Popup({
          closeButton: true, className: 'obj-popup', offset: 14, maxWidth: '240px',
        })
          .setLngLat([obj.lon, obj.lat])
          .setHTML(objPopupHTML(current))
          .addTo(map);
      });
      const m = new maplibregl.Marker({ element: el, anchor: 'center' })
        .setLngLat([obj.lon, obj.lat])
        .addTo(map);
      objMarkersRef.current.set(obj.id, m);
    });
  }, [mapReady, objectives]);

  return <div ref={containerRef} style={{ position: 'absolute', inset: 0 }} />;
}
