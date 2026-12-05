// Fictional maps (e.g. "tri_islands"): the backend serves land polygons as
// GeoJSON; we draw them over the real basemap, which shows open ocean at the
// fictional map's location. "earth" draws nothing — the basemap is the map.
import maplibregl from 'maplibre-gl';
import { useEffect } from 'react';

export const EARTH = 'earth';

export interface FictionalMapDoc {
  type: 'FeatureCollection';
  id: string;
  name: string;
  bounds: [number, number, number, number];
  center: [number, number];
  zoom: number;
  features: GeoJSON.Feature[];
}

type MapData = Parameters<maplibregl.GeoJSONSource['setData']>[0];
const EMPTY = { type: 'FeatureCollection', features: [] } as unknown as MapData;

/** Add the land source + layers. Call inside map.on('load') BEFORE other
 *  overlays so territory zones, rings and units draw on top of the land. */
export function addFictionalLandLayers(map: maplibregl.Map): void {
  map.addSource('fictional-land', { type: 'geojson', data: EMPTY });
  map.addLayer({
    id: 'fictional-land-fill', type: 'fill', source: 'fictional-land',
    paint: { 'fill-color': '#c9c3a6', 'fill-opacity': 1 },
  });
  map.addLayer({
    id: 'fictional-land-line', type: 'line', source: 'fictional-land',
    paint: { 'line-color': '#7a7458', 'line-width': 1.2 },
  });
}

/** Keep the land layer in sync with `mapId`; optionally fly to the map when it changes. */
export function useFictionalLand(
  map: maplibregl.Map | null,
  mapReady: boolean,
  mapId: string | null | undefined,
  apiBase: string,
  flyOnChange: boolean,
): void {
  useEffect(() => {
    if (!map || !mapReady) return;
    const src = map.getSource('fictional-land') as maplibregl.GeoJSONSource | undefined;
    if (!src) return;
    if (!mapId || mapId === EARTH) {
      src.setData(EMPTY);
      return;
    }
    let cancelled = false;
    fetch(`${apiBase}/maps/${encodeURIComponent(mapId)}`)
      .then(r => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((doc: FictionalMapDoc) => {
        if (cancelled) return;
        src.setData(doc as unknown as MapData);
        if (flyOnChange) map.flyTo({ center: doc.center, zoom: doc.zoom, duration: 1500 });
      })
      .catch(() => { if (!cancelled) src.setData(EMPTY); });
    return () => { cancelled = true; };
  }, [map, mapReady, mapId, apiBase, flyOnChange]);
}
