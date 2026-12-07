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
import { getNo2, getPeriods, getPointRisk, getRisk } from './api';
import {
  EMPTY_FC,
  computeAmbrosiaRisk,
  computeNearestHighRisk,
  computeNo2Level,
  formatPeriodLabel,
  getPeriod,
  liveNearestHighRisk,
  liveNo2Info,
  liveRiskLevel,
  resolveClosestNeighborhood,
} from './utils/geoUtils';

const NO_PERIODS = [];
const NO_LIVE_LAYERS = { risk: EMPTY_FC, no2: EMPTY_FC };
const POINT_IDLE = { status: 'idle', data: null };
const POINT_LOADING = { status: 'loading', data: null };

export default function App() {
  const mapRef = useRef(null);
  const toastTimerRef = useRef(null);

  const [activeView, setActiveView] = useState('map');
  const [isLightMode, setIsLightMode] = useState(false);
  const [dataMode, setDataMode] = useState('illustrative');
  const [periodIndex, setPeriodIndex] = useState(2);
  const [season, setSeason] = useState('today');
  const [layers, setLayers] = useState({ s2: true, s5p: false });
  // Modul Live: perioadele, straturile și riscul în punctul ales, toate din API.
  // Fiecare răspuns e păstrat împreună cu cererea lui (key). „Se încarcă” nu e o stare
  // separată: înseamnă doar că cererea curentă nu are încă răspuns.
  const [liveRequest, setLiveRequest] = useState(0); // crește la fiecare trecere pe Live
  const [periodsResult, setPeriodsResult] = useState(null); // { request, periods, error }
  const [chosenPeriodId, setChosenPeriodId] = useState(null);
  const [layersResult, setLayersResult] = useState(null); // { key, risk, no2, error }
  const [pointResult, setPointResult] = useState(null); // { key, status: ok | none | error, data }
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

  const isLive = dataMode === 'real';

  // 1. Perioadele: cerute la trecerea pe Live, până la primul răspuns reușit.
  const periodsLoaded = periodsResult != null && !periodsResult.error;
  useEffect(() => {
    if (liveRequest === 0 || periodsLoaded) return undefined;
    const controller = new AbortController();
    getPeriods({ signal: controller.signal })
      .then((periods) => {
        if (controller.signal.aborted) return;
        const sorted = [...periods]
          .sort((a, b) => a.start_date.localeCompare(b.start_date))
          .map((p) => ({ ...p, label: formatPeriodLabel(p) }));
        setPeriodsResult({ request: liveRequest, periods: sorted, error: null });
      })
      .catch((error) => {
        if (!controller.signal.aborted) setPeriodsResult({ request: liveRequest, periods: NO_PERIODS, error });
      });
    return () => controller.abort();
  }, [liveRequest, periodsLoaded]);

  const livePeriods = periodsResult?.periods ?? NO_PERIODS;
  // Implicit: ultima perioadă, până când utilizatorul alege alta pe slider.
  const livePeriodId = chosenPeriodId ?? livePeriods[livePeriods.length - 1]?.id ?? null;

  // 2. Straturile (celulele de risc + pixelii NO2) pentru perioada aleasă.
  const layersKey = isLive && livePeriodId != null ? `${livePeriodId}|${liveRequest}` : null;
  useEffect(() => {
    if (layersKey == null) return undefined;
    // Cererea pentru o perioadă depășită se oprește (abort), nu doar se ignoră.
    const controller = new AbortController();
    const { signal } = controller;
    Promise.all([getRisk(livePeriodId, { signal }), getNo2(livePeriodId, { signal })])
      .then(([risk, no2]) => {
        if (signal.aborted) return;
        setLayersResult({ key: layersKey, risk, no2, error: null });
        if (risk.truncated) {
          showToast(`Map truncated: showing only the ${risk.count.toLocaleString()} highest-risk cells.`);
        }
      })
      .catch((error) => {
        if (!signal.aborted) setLayersResult({ key: layersKey, risk: EMPTY_FC, no2: EMPTY_FC, error });
      });
    return () => controller.abort();
  }, [layersKey, livePeriodId, showToast]);

  // 3. Riscul în punctul ales (click pe hartă, căutare, locația curentă).
  const pointKey =
    isLive && livePeriodId != null
      ? `${livePeriodId}|${liveRequest}|${selectedPoint.lat}|${selectedPoint.lng}`
      : null;
  useEffect(() => {
    if (pointKey == null) return undefined;
    const controller = new AbortController();
    const { signal } = controller;
    getPointRisk(selectedPoint.lng, selectedPoint.lat, livePeriodId, { signal })
      .then((data) => {
        if (!signal.aborted) setPointResult({ key: pointKey, status: 'ok', data });
      })
      .catch((err) => {
        if (!signal.aborted) {
          setPointResult({ key: pointKey, status: err.status === 404 ? 'none' : 'error', data: null });
        }
      });
    return () => controller.abort();
  }, [pointKey, selectedPoint.lat, selectedPoint.lng, livePeriodId]);

  // Stările derivate din răspunsuri.
  const livePoint = useMemo(() => {
    if (pointKey == null) return POINT_IDLE;
    return pointResult?.key === pointKey ? pointResult : POINT_LOADING;
  }, [pointKey, pointResult]);

  // Cât timp se încarcă o perioadă nouă, rămâne desenată cea de dinainte (fără „pâlpâit”).
  const liveLayers = useMemo(
    () => (layersResult && !layersResult.error ? { risk: layersResult.risk, no2: layersResult.no2 } : NO_LIVE_LAYERS),
    [layersResult]
  );

  let liveStatus = 'idle'; // idle | loading | ready | empty | error
  if (isLive) {
    if (!periodsResult || (periodsResult.error && periodsResult.request !== liveRequest)) liveStatus = 'loading';
    else if (periodsResult.error) liveStatus = 'error';
    else if (!livePeriods.length) liveStatus = 'empty';
    else if (layersResult?.key !== layersKey) liveStatus = 'loading';
    else if (layersResult.error) liveStatus = 'error';
    else liveStatus = layersResult.risk.features.length ? 'ready' : 'empty';
  }

  const riskPending = isLive && livePoint.status === 'loading';

  const riskLevel = useMemo(
    () =>
      isLive
        ? liveRiskLevel(livePoint)
        : computeAmbrosiaRisk(selectedPoint, dataMode, periodIndex, season),
    [isLive, livePoint, selectedPoint, dataMode, periodIndex, season]
  );

  const no2Info = useMemo(
    () => (isLive ? liveNo2Info(livePoint) : computeNo2Level(selectedPoint, dataMode, periodIndex)),
    [isLive, livePoint, selectedPoint, dataMode, periodIndex]
  );

  const nearestHR = useMemo(
    () =>
      isLive
        ? liveNearestHighRisk(livePoint)
        : computeNearestHighRisk(selectedPoint, dataMode, periodIndex, season),
    [isLive, livePoint, selectedPoint, dataMode, periodIndex, season]
  );

  const handleSelectLocation = useCallback((latlng, name = null, sector = null, fly = false) => {
    let resolvedName = name;
    let resolvedSector = sector;
    let approx = false;

    if (!resolvedName || resolvedName === 'Current location') {
      const closest = resolveClosestNeighborhood(latlng);
      if (closest.name) {
        resolvedName = closest.name;
        resolvedSector = closest.sector;
        approx = closest.approx;
      }
    }

    setSelectedPoint({
      lat: latlng.lat,
      lng: latlng.lng,
      name: resolvedName || 'Selected point',
      sector: resolvedSector || `${latlng.lat.toFixed(4)}, ${latlng.lng.toFixed(4)}`,
      approx,
    });

    if (fly) {
      mapRef.current?.flyTo(latlng.lng, latlng.lat, 12.6);
    }
  }, []);

  const handleToggleDataMode = () => {
    const next = dataMode === 'illustrative' ? 'real' : 'illustrative';
    setDataMode(next);
    if (next === 'real') setLiveRequest((n) => n + 1);
    showToast(
      next === 'real'
        ? 'Live data: risk map from the satellite data (rules-v1).'
        : 'Switched to demo data (illustrative).'
    );
  };

  const handleChangeLivePeriod = (idx, notify) => {
    const p = livePeriods[idx];
    if (!p) return;
    setChosenPeriodId(p.id);
    if (notify) showToast(`Period: ${p.label}.`);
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
        riskPending={riskPending}
        onMapClick={(lngLat) => handleSelectLocation(lngLat)}
        layers={layers}
        dataMode={dataMode}
        periodIndex={periodIndex}
        season={season}
        liveLayers={liveLayers}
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
          livePeriods={livePeriods}
          livePeriodId={livePeriodId}
          onChangeLivePeriod={handleChangeLivePeriod}
          liveStatus={liveStatus}
          livePoint={livePoint}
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