import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import TopBar from './components/TopBar';
import MapCanvas from './components/MapCanvas';
import MapPanels from './components/MapPanels';
import AlertsView from './components/views/AlertsView';
import CityHallsView from './components/views/CityHallsView';
import AboutView from './components/views/AboutView';
import ReportView from './components/views/ReportView';
import ThemeFab from './components/ThemeFab';
import Toast from './components/Toast';
import {
  computeAmbrosiaRisk,
  computeNearestHighRisk,
  computeNo2Level,
  getPeriod,
  resolveClosestNeighborhood,
} from './utils/geoUtils';

export default function App() {
  const mapRef = useRef(null);
  const toastTimerRef = useRef(null);

  const [activeView, setActiveView] = useState('map');
  const [isLightMode, setIsLightMode] = useState(false);
  const [dataMode, setDataMode] = useState('illustrative');
  const [periodIndex, setPeriodIndex] = useState(2);
  const [season, setSeason] = useState('today');
  const [layers, setLayers] = useState({ s2: true, s5p: false });
  const [realData, setRealData] = useState({ ambrosiaHotspots: [], no2Zones: [] });
  const [kpiWaiting, setKpiWaiting] = useState(13);
  const [toastMsg, setToastMsg] = useState('');

  const [selectedPoint, setSelectedPoint] = useState({
    lat: 44.4215,
    lng: 26.1618,
    name: 'Titan',
    sector: 'Sector 3, Bucharest',
  });

  const showToast = useCallback((msg) => {
    setToastMsg(msg);
    clearTimeout(toastTimerRef.current);
    toastTimerRef.current = setTimeout(() => setToastMsg(''), 3400);
  }, []);

  useEffect(() => {
    document.body.classList.toggle('light-mode', isLightMode);
  }, [isLightMode]);

  useEffect(() => {
    document.body.classList.toggle('view-secondary', activeView !== 'map');
  }, [activeView]);

  useEffect(() => {
    window.SkyhalerAPI = {
      setRealData({ ambrosiaHotspots, no2Zones } = {}) {
        setRealData((prev) => ({
          ambrosiaHotspots: Array.isArray(ambrosiaHotspots) ? ambrosiaHotspots : prev.ambrosiaHotspots,
          no2Zones: Array.isArray(no2Zones) ? no2Zones : prev.no2Zones,
        }));
      },
      setDataMode(mode) {
        setDataMode(mode === 'real' ? 'real' : 'illustrative');
      },
    };
  }, []);

  const riskLevel = useMemo(
    () => computeAmbrosiaRisk(selectedPoint, dataMode, periodIndex, season, realData),
    [selectedPoint, dataMode, periodIndex, season, realData]
  );

  const no2Info = useMemo(
    () => computeNo2Level(selectedPoint, dataMode, periodIndex, realData),
    [selectedPoint, dataMode, periodIndex, realData]
  );

  const nearestHR = useMemo(
    () => computeNearestHighRisk(selectedPoint, dataMode, periodIndex, season, realData),
    [selectedPoint, dataMode, periodIndex, season, realData]
  );

  const handleSelectLocation = useCallback((latlng, name = null, sector = null, fly = false) => {
    let resolvedName = name;
    let resolvedSector = sector;

    if (!resolvedName || resolvedName === 'Current location') {
      const closest = resolveClosestNeighborhood(latlng);
      if (closest.name) {
        resolvedName = closest.name;
        resolvedSector = closest.sector;
      }
    }

    setSelectedPoint({
      lat: latlng.lat,
      lng: latlng.lng,
      name: resolvedName || 'Selected point',
      sector: resolvedSector || `${latlng.lat.toFixed(4)}, ${latlng.lng.toFixed(4)}`,
    });

    if (fly) {
      mapRef.current?.flyTo(latlng.lng, latlng.lat, 12.6);
    }
  }, []);

  const handleToggleDataMode = () => {
    const next = dataMode === 'illustrative' ? 'real' : 'illustrative';
    setDataMode(next);
    if (next === 'real') {
      const isEmpty = !realData.ambrosiaHotspots.length && !realData.no2Zones.length;
      showToast(
        isEmpty
          ? 'Live data mode active — Ambrosia & NO₂ layers are empty until connected.'
          : 'Switched to Live data feed.'
      );
    } else {
      showToast('Switched back to Real data.');
    }
  };

  const handleChangePeriod = (idx, notify) => {
    setPeriodIndex(idx);
    setSeason(idx === 3 ? 'peak' : 'today');
    if (notify) {
      const p = getPeriod(idx);
      showToast(`Period: ${p.label} (${p.desc}).`);
    }
  };

  const handleChangeSeason = (nextSeason) => {
    setSeason(nextSeason);
    if (dataMode === 'illustrative') {
      setPeriodIndex(nextSeason === 'peak' ? 3 : 2);
    }
    showToast(
      nextSeason === 'peak'
        ? 'Showing August–September peak ambrosia zones.'
        : 'Showing Today view.'
    );
  };

  return (
    <div className="app">
      <MapCanvas
        ref={mapRef}
        selectedPoint={selectedPoint}
        riskLevel={riskLevel}
        onMapClick={(lngLat) => handleSelectLocation(lngLat)}
        layers={layers}
        dataMode={dataMode}
        periodIndex={periodIndex}
        season={season}
        realData={realData}
        activeView={activeView}
        showToast={showToast}
      />

      <TopBar activeView={activeView} onChangeView={setActiveView} />

      {activeView === 'map' && (
        <MapPanels
          selectedPoint={selectedPoint}
          riskLevel={riskLevel}
          no2Info={no2Info}
          nearestHR={nearestHR}
          layers={layers}
          setLayers={setLayers}
          dataMode={dataMode}
          onToggleDataMode={handleToggleDataMode}
          periodIndex={periodIndex}
          onChangePeriod={handleChangePeriod}
          season={season}
          onChangeSeason={handleChangeSeason}
          realData={realData}
          onSelectLocation={handleSelectLocation}
          mapRef={mapRef}
          showToast={showToast}
        />
      )}

      {activeView === 'alerts' && (
        <AlertsView selectedPoint={selectedPoint} riskLevel={riskLevel} showToast={showToast} />
      )}

      {activeView === 'city' && (
        <CityHallsView kpiWaiting={kpiWaiting} showToast={showToast} />
      )}

      {activeView === 'about' && <AboutView />}

      {activeView === 'report' && (
        <ReportView
          selectedPoint={selectedPoint}
          onReportSubmitted={() => setKpiWaiting((n) => n + 1)}
          showToast={showToast}
        />
      )}

      <ThemeFab
        isLightMode={isLightMode}
        onToggle={() => {
          setIsLightMode((prev) => {
            showToast(!prev ? 'Light mode enabled.' : 'Dark mode enabled.');
            return !prev;
          });
        }}
      />

      <Toast message={toastMsg} />
    </div>
  );
}