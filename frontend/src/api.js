import { MOCK_METRICS } from './mockMetrics';

// Pentru testare locală fără backend:
// null = apelează API-ul real | 'full' = JSON complet | 'no-validation' = validation: null | 'error' = eroare de rețea
const MOCK_MODE = null;

export async function getModelMetrics(modelVersion) {
  if (MOCK_MODE === 'error') {
    throw new Error('Network error (mock)');
  }
  if (MOCK_MODE === 'no-validation') {
    return { ...MOCK_METRICS, validation: null };
  }
  if (MOCK_MODE === 'full') {
    return MOCK_METRICS;
  }

  const query = modelVersion ? `?model_version=${encodeURIComponent(modelVersion)}` : '';
  const response = await fetch(`/api/v1/model/metrics${query}`);

  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }

  return response.json();
}

// Limitele Bucureștiului (din processing/aoi/bucharest.geojson), cu o mică margine.
export const BUCHAREST_BBOX = { minx: 25.96, miny: 44.33, maxx: 26.23, maxy: 44.55 };

// `signal` (AbortController) oprește o cerere depășită, de exemplu când utilizatorul a ales
// între timp altă perioadă sau alt punct.
async function getJson(url, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) {
    const error = new Error(`HTTP ${response.status}`);
    error.status = response.status; // 404 de la /risk/point = nicio celulă în acel punct
    throw error;
  }
  return response.json();
}

// Lista perioadelor încărcate în bază: [{ id, start_date, end_date, label, kind }].
export async function getPeriods({ signal } = {}) {
  const data = await getJson('/api/v1/risk/periods', signal);
  return data.periods;
}

// Celulele de risc (100 m) pentru o perioadă, ca GeoJSON FeatureCollection.
export function getRisk(periodId, { bbox = BUCHAREST_BBOX, signal } = {}) {
  const query = new URLSearchParams({ ...bbox, period_id: periodId });
  return getJson(`/api/v1/risk?${query}`, signal);
}

// Celulele de risc din toate perioadele care se suprapun cu intervalul dat, cele mai riscante
// primele (max. `limit`). Folosit pentru a găsi decada cu cele mai multe celule „high”.
export function getRiskRange(startDate, endDate, { bbox = BUCHAREST_BBOX, limit = 50000, signal } = {}) {
  const query = new URLSearchParams({ ...bbox, start_date: startDate, end_date: endDate, limit });
  return getJson(`/api/v1/risk?${query}`, signal);
}

// Pixelii NO2 (grila nativă Sentinel-5P, ~1,1 km) pentru o perioadă, ca GeoJSON.
export function getNo2(periodId, { bbox = BUCHAREST_BBOX, signal } = {}) {
  const query = new URLSearchParams({ ...bbox, period_id: periodId });
  return getJson(`/api/v1/risk/no2?${query}`, signal);
}

// Terenurile cu risc mare ale unei perioade, ordonate pe sectoare (issue #26).
// perSector mare = toate terenurile (pentru totaluri); pagina afișează doar primele.
export function getPlots(periodId, { perSector = 200, signal } = {}) {
  const query = new URLSearchParams({ period_id: periodId, per_sector: perSector });
  return getJson(`/api/v1/risk/plots?${query}`, signal);
}

// Riscul într-un punct + distanța până la cea mai apropiată celulă cu risc mare.
export function getPointRisk(lon, lat, periodId, { signal } = {}) {
  const query = new URLSearchParams({ lon, lat, period_id: periodId });
  return getJson(`/api/v1/risk/point?${query}`, signal);
}
