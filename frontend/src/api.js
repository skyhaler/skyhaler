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

async function getJson(url) {
  const response = await fetch(url);
  if (!response.ok) {
    const error = new Error(`HTTP ${response.status}`);
    error.status = response.status; // 404 de la /risk/point = nicio celulă în acel punct
    throw error;
  }
  return response.json();
}

// Lista perioadelor încărcate în bază: [{ id, start_date, end_date, label, kind }].
export async function getPeriods() {
  const data = await getJson('/api/v1/risk/periods');
  return data.periods;
}

// Celulele de risc (100 m) pentru o perioadă, ca GeoJSON FeatureCollection.
export function getRisk(periodId, bbox = BUCHAREST_BBOX) {
  const query = new URLSearchParams({ ...bbox, period_id: periodId });
  return getJson(`/api/v1/risk?${query}`);
}

// Pixelii NO2 (grila nativă Sentinel-5P, ~1,1 km) pentru o perioadă, ca GeoJSON.
export function getNo2(periodId, bbox = BUCHAREST_BBOX) {
  const query = new URLSearchParams({ ...bbox, period_id: periodId });
  return getJson(`/api/v1/risk/no2?${query}`);
}

// Riscul într-un punct + distanța până la cea mai apropiată celulă cu risc mare.
export function getPointRisk(lon, lat, periodId) {
  const query = new URLSearchParams({ lon, lat, period_id: periodId });
  return getJson(`/api/v1/risk/point?${query}`);
}
