import {
  BUCHAREST_CENTER,
  BUCHAREST_COVERAGE_RADIUS_M,
  places,
} from '../data/bucharestData';

const NEAR_PLACE_MAX_M = 3500;
export const EMPTY_FC = { type: 'FeatureCollection', features: [] };

export function getDistanceMeters(lat1, lng1, lat2, lng2) {
  const R = 6371000;
  const toRad = (d) => (d * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

export function isInsideBucharest(latlng) {
  const d = getDistanceMeters(latlng.lat, latlng.lng, BUCHAREST_CENTER[1], BUCHAREST_CENTER[0]);
  return d <= BUCHAREST_COVERAGE_RADIUS_M;
}

export function formatDistanceMeters(meters) {
  if (!Number.isFinite(meters)) return '—';
  if (meters < 1000) return `${Math.round(meters)} m`;
  return `${(meters / 1000).toFixed(1)} km`;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function parseIsoDate(value) {
  const parts = typeof value === 'string' ? value.split('-').map(Number) : [];
  return parts.length === 3 && parts.every(Number.isFinite) ? parts : null;
}

// „2023-09-21” … „2023-09-30” → „21–30 Sep 2023”. Dacă datele lipsesc, rămâne eticheta din API.
export function formatPeriodLabel({ start_date: start, end_date: end, label }) {
  const s = parseIsoDate(start);
  const e = parseIsoDate(end);
  if (!s || !e) return label;
  const [sy, sm, sd] = s;
  const [ey, em, ed] = e;
  if (sy === ey && sm === em) return `${sd}–${ed} ${MONTHS[em - 1]} ${ey}`;
  if (sy === ey) return `${sd} ${MONTHS[sm - 1]} – ${ed} ${MONTHS[em - 1]} ${ey}`;
  return `${sd} ${MONTHS[sm - 1]} ${sy} – ${ed} ${MONTHS[em - 1]} ${ey}`;
}

// Lunile acoperite de perioade, în ordine (pentru gradațiile slider-ului): ['Jul', 'Aug', 'Sep'].
export function periodMonths(periods) {
  const months = [];
  periods.forEach((p) => {
    const s = parseIsoDate(p.start_date);
    const name = s ? MONTHS[s[1] - 1] : null;
    if (name && !months.includes(name)) months.push(name);
  });
  return months;
}

// Nivelurile din API (low / medium / high) pe scara panoului (RISK_META 1–3).
const LIVE_RISK_LEVEL = { low: 1, medium: 2, high: 3 };

export function liveRiskLevel(livePoint) {
  if (livePoint.status !== 'ok') return 0;
  return LIVE_RISK_LEVEL[livePoint.data.risk_level] ?? 0;
}

// no2_normalized e în [0, 1], cu p5/p95 din București pe tot sezonul.
export function liveNo2Info(livePoint) {
  const v = livePoint.status === 'ok' ? livePoint.data.no2_normalized : null;
  if (v == null) return { label: 'No data', pct: 0, color: 'transparent' };
  const pct = Math.round(Math.min(1, Math.max(0.04, v)) * 100);
  if (v >= 0.75) return { label: 'High', pct, color: '#ef5350' };
  if (v >= 0.5) return { label: 'Elevated', pct, color: '#f59e0b' };
  if (v >= 0.25) return { label: 'Moderate', pct, color: '#eab308' };
  return { label: 'Low', pct, color: '#34d399' };
}

export function liveNearestHighRisk(livePoint) {
  if (livePoint.status !== 'ok') return { status: 'no-data' };
  const meters = livePoint.data.nearest_high_risk_m;
  if (meters == null) return { status: 'none-in-period' };
  return {
    status: 'ok',
    inside: meters === 0,
    edgeDistM: meters,
  };
}

export function resolveClosestNeighborhood(latlng) {
  let closestKey = null;
  let minD = Infinity;
  Object.keys(places).forEach((k) => {
    const p = places[k];
    const d = getDistanceMeters(latlng.lat, latlng.lng, p.lat, p.lng);
    if (d < minD) {
      minD = d;
      closestKey = k;
    }
  });
  if (minD < 1100 && closestKey) {
    return { name: places[closestKey].label, sector: places[closestKey].sector, approx: false };
  }
  // Mai departe de cartierele cunoscute: cel mai apropiat, marcat „Near …”. Sectorul nu se
  // pune, pentru că la câțiva km distanță punctul poate fi deja în alt sector.
  if (minD < NEAR_PLACE_MAX_M && closestKey) {
    return { name: `Near ${places[closestKey].label}`, sector: 'Bucharest', approx: true };
  }
  return { name: null, sector: null, approx: false };
}
