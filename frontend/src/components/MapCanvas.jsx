import { forwardRef, useEffect, useImperativeHandle, useRef } from 'react';
import * as maplibregl from 'maplibre-gl';
import {
  BUCHAREST_CENTER,
  BUCHAREST_ZOOM,
  ESRI_SATELLITE_STYLE,
  RISK_META,
  SATELLITES,
} from '../data/bucharestData';
import { buildSatelliteGeoJSON } from '../utils/geoUtils';

const MapCanvas = forwardRef(function MapCanvas(
  {
    selectedPoint,
    riskLevel,
    onMapClick,
    layers,
    dataMode,
    periodIndex,
    season,
    realData,
    activeView,
    showToast,
  },
  ref
) {
  const containerRef = useRef(null);
  const mapRef = useRef(null);
  const markerRef = useRef(null);
  const tooltipRef = useRef(null);

  const latestRef = useRef({
    selectedPoint,
    riskLevel,
    layers,
    dataMode,
    periodIndex,
    season,
    realData,
  });

  useEffect(() => {
    latestRef.current = {
      selectedPoint,
      riskLevel,
      layers,
      dataMode,
      periodIndex,
      season,
      realData,
    };
  }, [selectedPoint, riskLevel, layers, dataMode, periodIndex, season, realData]);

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
      realData: rd,
      layers: ly,
    } = latestRef.current;

    SATELLITES.forEach((sat) => {
      const sourceId = `sat-${sat.id}-source`;
      const layerId = `sat-${sat.id}-layer`;
      const data = buildSatelliteGeoJSON(sat.id, dm, pi, sn, rd);
      const visibility = ly[sat.id] ? 'visible' : 'none';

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
      const { selectedPoint: pt, riskLevel: rl } = latestRef.current;
      tooltip
        .setLngLat([pt.lng, pt.lat])
        .setText(`${pt.name} · Ambrosia risk: ${RISK_META[rl].label}`)
        .addTo(map);
    });
    el.addEventListener('mouseleave', () => tooltip.remove());
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      const { selectedPoint: pt, riskLevel: rl } = latestRef.current;
      showToast(`${pt.name}: ${RISK_META[rl].label} ambrosia risk.`);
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
  }, [dataMode, periodIndex, season, realData, layers]);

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