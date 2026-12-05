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
  beaches?: [number, number][][];   // coast where beach/well-deck craft can land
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
  // Landing beaches — the rest of the coast only takes "anywhere" craft (CB90) or ports
  map.addSource('fictional-beaches', { type: 'geojson', data: EMPTY });
  map.addLayer({
    id: 'fictional-beaches-line', type: 'line', source: 'fictional-beaches',
    paint: { 'line-color': '#e8c25a', 'line-width': 3.5, 'line-opacity': 0.9 },
  });
}

function beachesFC(doc: FictionalMapDoc): MapData {
  return {
    type: 'FeatureCollection',
    features: (doc.beaches ?? []).map(coords => ({
      type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: coords },
    })),
  } as unknown as MapData;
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
    const beachSrc = map.getSource('fictional-beaches') as maplibregl.GeoJSONSource | undefined;
    if (!src) return;
    if (!mapId || mapId === EARTH) {
      src.setData(EMPTY);
      beachSrc?.setData(EMPTY);
      return;
    }
    let cancelled = false;
    fetch(`${apiBase}/maps/${encodeURIComponent(mapId)}`)
      .then(r => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((doc: FictionalMapDoc) => {
        if (cancelled) return;
        src.setData(doc as unknown as MapData);
        beachSrc?.setData(beachesFC(doc));
        if (flyOnChange) map.flyTo({ center: doc.center, zoom: doc.zoom, duration: 1500 });
      })
      .catch(() => { if (!cancelled) { src.setData(EMPTY); beachSrc?.setData(EMPTY); } });
    return () => { cancelled = true; };
  }, [map, mapReady, mapId, apiBase, flyOnChange]);
}
