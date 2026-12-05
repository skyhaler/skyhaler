import {
  BUCHAREST_CENTER,
  BUCHAREST_COVERAGE_RADIUS_M,
  S2_PERIODS,
  ambrosiaSpots,
  no2Hubs,
  places,
} from '../data/bucharestData';

const MPP_Z10 = 54.58;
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

export function getPeriod(periodIndex) {
  return S2_PERIODS[periodIndex] || S2_PERIODS[2];
}

export function getActiveAmbrosiaSpots(dataMode, periodIndex, realData) {
  if (dataMode === 'real') return realData.ambrosiaHotspots || [];
  const period = getPeriod(periodIndex);
  return ambrosiaSpots
    .filter((_, idx) => period.activeIndices.includes(idx))
    .map((s) => ({
      ...s,
      sev: Math.max(1, Math.min(4, s.sev + period.sevDelta)),
      size: Math.round((s.size || 175) * period.radiusScale),
    }));
}

export function getActiveNo2Hubs(dataMode, periodIndex, realData) {
  if (dataMode === 'real') return realData.no2Zones || [];
  const period = getPeriod(periodIndex);
  return no2Hubs.map((h) => ({
    ...h,
    intensity: Math.max(1, Math.min(4, h.intensity + period.no2Delta)),
    size: Math.round((h.size || 170) * (1 + period.no2Delta * 0.1)),
  }));
}

export function getSpotMetrics(s, dataMode, season) {
  const baseRadiusM = (s.size || 175) * 10;
  if (dataMode === 'real') {
    const radiusM = season === 'peak' ? Math.round(baseRadiusM * 1.25) : baseRadiusM;
    const effSev = season === 'peak' ? Math.min(4, s.sev + 1) : s.sev;
    return { radiusM, effSev };
  }
  return { radiusM: baseRadiusM, effSev: s.sev };
}

function buildPointsGeoJSON(items, getRadiusM, getColor) {
  return {
    type: 'FeatureCollection',
    features: items.map((item) => {
      const radiusM = getRadiusM(item);
      return {
        type: 'Feature',
        geometry: { type: 'Point', coordinates: [item.lng, item.lat] },
        properties: {
          name: item.name || '',
          color: getColor(item),
          rZ10: radiusM / MPP_Z10,
          rZ16: (radiusM / MPP_Z10) * 64,
        },
      };
    }),
  };
}

export function buildSatelliteGeoJSON(satId, dataMode, periodIndex, season, realData) {
  if (satId === 's2') {
    const colors = ['', '#58c987', '#f0cf48', '#f08b36', '#d64545'];
    const visibleSpots = getActiveAmbrosiaSpots(dataMode, periodIndex, realData).filter(
      (s) => getSpotMetrics(s, dataMode, season).effSev > 1
    );
    return buildPointsGeoJSON(
      visibleSpots,
      (s) => getSpotMetrics(s, dataMode, season).radiusM,
      (s) => colors[getSpotMetrics(s, dataMode, season).effSev] || colors[2]
    );
  }

  if (satId === 's5p') {
    return buildPointsGeoJSON(
      getActiveNo2Hubs(dataMode, periodIndex, realData),
      (h) => (h.size || 170) * 10,
      (h) => (h.intensity >= 4 ? '#f5a623' : '#9658f0')
    );
  }

  return EMPTY_FC;
}

export function computeAmbrosiaRisk(latlng, dataMode, periodIndex, season, realData) {
  if (!isInsideBucharest(latlng)) return 0;
  const activeSpots = getActiveAmbrosiaSpots(dataMode, periodIndex, realData);
  if (!activeSpots.length) return 0;

  let maxLevel = 1;
  activeSpots.forEach((s) => {
    const d = getDistanceMeters(latlng.lat, latlng.lng, s.lat, s.lng);
    const { radiusM, effSev } = getSpotMetrics(s, dataMode, season);
    if (d <= radiusM && effSev > maxLevel) maxLevel = effSev;
  });
  return maxLevel;
}

export function formatDistanceMeters(meters) {
  if (!Number.isFinite(meters)) return '—';
  if (meters < 1000) return `${Math.round(meters)} m`;
  return `${(meters / 1000).toFixed(1)} km`;
}

export function computeNearestHighRisk(latlng, dataMode, periodIndex, season, realData) {
  const activeSpots = getActiveAmbrosiaSpots(dataMode, periodIndex, realData);
  if (!activeSpots.length) return { status: 'no-data' };

  const highRiskSpots = activeSpots
    .map((s) => {
      const { radiusM, effSev } = getSpotMetrics(s, dataMode, season);
      const centerDistM = getDistanceMeters(latlng.lat, latlng.lng, s.lat, s.lng);
      const edgeDistM = Math.max(0, centerDistM - radiusM);
      return { name: s.name, effSev, radiusM, centerDistM, edgeDistM, inside: centerDistM <= radiusM };
    })
    .filter((s) => s.effSev >= 3);

  if (!highRiskSpots.length) return { status: 'none-in-period' };

  highRiskSpots.sort((a, b) => a.edgeDistM - b.edgeDistM || a.centerDistM - b.centerDistM);
  return { status: 'ok', ...highRiskSpots[0] };
}

export function computeNo2Level(latlng, dataMode, periodIndex, realData) {
  if (!isInsideBucharest(latlng)) return { label: 'No data', pct: 0, color: 'transparent' };
  const activeHubs = getActiveNo2Hubs(dataMode, periodIndex, realData);
  if (!activeHubs.length) return { label: 'No data', pct: 0, color: 'transparent' };

  const suffix = dataMode === 'illustrative' ? '*' : '';
  const nearest = activeHubs.reduce(
    (acc, h) => {
      const d = getDistanceMeters(latlng.lat, latlng.lng, h.lat, h.lng);
      return d < acc.d ? { d, h } : acc;
    },
    { d: Infinity, h: null }
  );

  if (nearest.d < 1300 && nearest.h.intensity >= 4) return { label: 'High' + suffix, pct: 88, color: '#ef5350' };
  if (nearest.d < 2100) return { label: 'Elevated' + suffix, pct: 68, color: '#f59e0b' };
  if (nearest.d < 3400) return { label: 'Moderate' + suffix, pct: 48, color: '#eab308' };
  return { label: 'Low' + suffix, pct: 24, color: '#34d399' };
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
    return { name: places[closestKey].label, sector: places[closestKey].sector };
  }
  return { name: null, sector: null };
}