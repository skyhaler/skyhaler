import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef } from 'react';
import * as maplibregl from 'maplibre-gl';
import {
  BUCHAREST_CENTER,
  BUCHAREST_ZOOM,
  ESRI_SATELLITE_STYLE,
  RISK_META,
  SATELLITES,
} from '../data/bucharestData';
import { EMPTY_FC, buildSatelliteGeoJSON } from '../utils/geoUtils';

// Modul Live: celulele de 100 m colorate după risk_level, pixelii NO2 (~1,1 km) dedesubt.
const LIVE_RISK_COLOR = ['match', ['get', 'risk_level'], 'high', '#d64545', 'medium', '#f0cf48', '#58c987'];
const LIVE_RISK_OPACITY = ['match', ['get', 'risk_level'], 'high', 0.7, 'medium', 0.5, 0.18];
const LIVE_NO2_COLOR = ['interpolate', ['linear'], ['get', 'no2_normalized'], 0, '#9658f0', 1, '#f5a623'];

// Textul de la marker (toast + tooltip). În modul Live riscul vine din API cu o mică
// întârziere: cât timp răspunsul e pe drum, nu se afișează nivelul punctului anterior.
function riskLabel(riskLevel, pending) {
  if (pending) return 'loading…';
  return riskLevel ? RISK_META[riskLevel].label : 'no data';
}

function riskToast(point, riskLevel, pending) {
  if (pending) return `${point.name}: loading ambrosia risk…`;
  if (!riskLevel) return `${point.name}: no ambrosia risk data here.`;
  return `${point.name}: ${RISK_META[riskLevel].label} ambrosia risk.`;
}

function upsertSource(map, id, data) {
  if (map.getSource(id)) map.getSource(id).setData(data);
  else map.addSource(id, { type: 'geojson', data });
}

const MapCanvas = forwardRef(function MapCanvas(
  {
    selectedPoint,
    riskLevel,
    riskPending = false,
    onMapClick,
    layers,
    dataMode,
    periodIndex,
    season,
    liveLayers,
    activeView,
    showToast,
  },
  ref
) {
  const containerRef = useRef(null);
  const mapRef = useRef(null);
  const markerRef = useRef(null);
  const tooltipRef = useRef(null);
  // Click pe marker cât timp riscul se încarcă: mesajul final se arată când sosește răspunsul.
  const awaitingRiskRef = useRef(false);

  const latestRef = useRef({
    selectedPoint,
    riskLevel,
    riskPending,
    layers,
    dataMode,
    periodIndex,
    season,
    liveLayers,
  });

  // useLayoutEffect (nu useEffect): valorile sunt la zi înainte ca utilizatorul să poată da click,
  // altfel un click imediat după o selecție citea riscul punctului anterior.
  useLayoutEffect(() => {
    latestRef.current = {
      selectedPoint,
      riskLevel,
      riskPending,
      layers,
      dataMode,
      periodIndex,
      season,
      liveLayers,
    };
  }, [selectedPoint, riskLevel, riskPending, layers, dataMode, periodIndex, season, liveLayers]);

  useEffect(() => {
    if (riskPending || !awaitingRiskRef.current) return;
    awaitingRiskRef.current = false;
    showToast(riskToast(selectedPoint, riskLevel, false));
  }, [riskPending, riskLevel, selectedPoint, showToast]);

  // Tooltip-ul deschis (mouse-ul pe marker) se actualizează când sosește riscul,
  // fără să mai fie nevoie să muți mouse-ul de pe punct și înapoi.
  useEffect(() => {
    const tooltip = tooltipRef.current;
    if (!tooltip?.isOpen()) return;
    tooltip.setText(`${selectedPoint.name} · Ambrosia risk: ${riskLabel(riskLevel, riskPending)}`);
  }, [selectedPoint.name, riskLevel, riskPending]);

  // Punct nou ales: un mesaj așteptat pentru punctul vechi nu mai e valabil.
  useEffect(() => {
    awaitingRiskRef.current = false;
  }, [selectedPoint.lat, selectedPoint.lng]);

  useImperativeHandle(ref, () => ({
    zoomIn: () => mapRef.current?.zoomIn(),
    zoomOut: () => mapRef.current?.zoomOut(),
    flyTo: (lng, lat, zoom = 12.6) =>
      mapRef.current?.flyTo({ center: [lng, lat], zoom, duration: 750 }),
    reset: () =>
      mapRef.current?.flyTo({ center: BUCHAREST_CENTER, zoom: BUCHAREST_ZOOM, duration: 700 }),
  }));

  const syncSatelliteLayers = (map) => {
    if (!map || !map.isStyleLoaded()) return;
    const {
      dataMode: dm,
      periodIndex: pi,
      season: sn,
      layers: ly,
    } = latestRef.current;
    const isLive = dm === 'real';

    // Cercurile ilustrative (demo) apar doar în modul demo.
    SATELLITES.forEach((sat) => {
      const sourceId = `sat-${sat.id}-source`;
      const layerId = `sat-${sat.id}-layer`;
      const data = isLive ? EMPTY_FC : buildSatelliteGeoJSON(sat.id, dm, pi, sn);
      const visibility = !isLive && ly[sat.id] ? 'visible' : 'none';

      if (map.getSource(sourceId)) {
        map.getSource(sourceId).setData(data);
      } else {
        map.addSource(sourceId, { type: 'geojson', data });
      }

      if (map.getLayer(layerId)) {
        map.setLayoutProperty(layerId, 'visibility', visibility);
      } else {
        map.addLayer({
          id: layerId,
          type: 'circle',
          source: sourceId,
          layout: { visibility },
          paint: {
            'circle-radius': [
              'interpolate',
              ['exponential', 2],
              ['zoom'],
              10, ['get', 'rZ10'],
              16, ['get', 'rZ16'],
            ],
            'circle-color': ['get', 'color'],
            'circle-opacity': sat.opacity,
            'circle-blur': sat.blur,
            'circle-stroke-color': ['get', 'color'],
            'circle-stroke-width': 1.5,
            'circle-stroke-opacity': sat.strokeOpacity,
          },
        });
      }
    });

    syncLiveLayers(map);
  };

  const syncLiveLayers = (map) => {
    const { dataMode: dm, layers: ly, liveLayers: ll } = latestRef.current;
    const isLive = dm === 'real';

    upsertSource(map, 'live-no2-source', ll.no2);
    upsertSource(map, 'live-risk-source', ll.risk);

    // Ordinea contează: NO2 se adaugă primul, ca să rămână sub celulele de risc.
    if (!map.getLayer('live-no2-layer')) {
      map.addLayer({
        id: 'live-no2-layer',
        type: 'fill',
        source: 'live-no2-source',
        paint: {
          'fill-color': LIVE_NO2_COLOR,
          'fill-opacity': 0.35,
          'fill-outline-color': 'rgba(0, 0, 0, 0)',
        },
      });
    }
    if (!map.getLayer('live-risk-layer')) {
      map.addLayer({
        id: 'live-risk-layer',
        type: 'fill',
        source: 'live-risk-source',
        paint: {
          'fill-color': LIVE_RISK_COLOR,
          'fill-opacity': LIVE_RISK_OPACITY,
          'fill-outline-color': 'rgba(0, 0, 0, 0)',
        },
      });
    }

    map.setLayoutProperty('live-no2-layer', 'visibility', isLive && ly.s5p ? 'visible' : 'none');
    map.setLayoutProperty('live-risk-layer', 'visibility', isLive && ly.s2 ? 'visible' : 'none');
  };

  useEffect(() => {
    const map = new maplibregl.Map({
      container: containerRef.current,
      style: ESRI_SATELLITE_STYLE,
      center: BUCHAREST_CENTER,
      zoom: BUCHAREST_ZOOM,
      maxZoom: 17.5,
      dragRotate: false,
      pitchWithRotate: false,
      touchPitch: false,
      maxPitch: 0,
      attributionControl: true,
    });
    map.touchZoomRotate.disableRotation();
    map.keyboard.disableRotation();

    const el = document.createElement('div');
    el.className = 'user-marker-wrap';
    el.innerHTML =
      '<div class="pointpin-wrap"><div class="pointpin-pulse"></div><div class="pointpin"></div></div>';

    const marker = new maplibregl.Marker({ element: el })
      .setLngLat([selectedPoint.lng, selectedPoint.lat])
      .addTo(map);

    const tooltip = new maplibregl.Popup({
      closeButton: false,
      closeOnClick: false,
      offset: 18,
    });

    el.addEventListener('mouseenter', () => {
      const { selectedPoint: pt, riskLevel: rl, riskPending: pending } = latestRef.current;
      tooltip
        .setLngLat([pt.lng, pt.lat])
        .setText(`${pt.name} · Ambrosia risk: ${riskLabel(rl, pending)}`)
        .addTo(map);
    });
    el.addEventListener('mouseleave', () => tooltip.remove());
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      const { selectedPoint: pt, riskLevel: rl, riskPending: pending } = latestRef.current;
      awaitingRiskRef.current = pending;
      showToast(riskToast(pt, rl, pending));
    });

    map.on('click', (e) => onMapClick(e.lngLat));

    const handleReady = () => syncSatelliteLayers(map);
    map.on('style.load', handleReady);
    map.on('load', handleReady);
    if (map.isStyleLoaded()) {
      handleReady();
    }

    mapRef.current = map;
    markerRef.current = marker;
    tooltipRef.current = tooltip;

    return () => {
      tooltip.remove();
      map.remove();
      mapRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (markerRef.current) {
      markerRef.current.setLngLat([selectedPoint.lng, selectedPoint.lat]);
      tooltipRef.current?.remove();
    }
  }, [selectedPoint.lat, selectedPoint.lng]);

  useEffect(() => {
    syncSatelliteLayers(mapRef.current);
  }, [dataMode, periodIndex, season, liveLayers, layers]);

  useEffect(() => {
    if (activeView === 'map' && mapRef.current) {
      setTimeout(() => mapRef.current?.resize(), 100);
    }
  }, [activeView]);

  return (
    <div
      id="map"
      ref={containerRef}
      aria-label="Interactive Bucharest Ambrosia and NO2 satellite map"
    />
  );
});

export default MapCanvas;