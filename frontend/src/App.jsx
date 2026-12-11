import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import TopBar from './components/TopBar';
import MapCanvas from './components/MapCanvas';
import MapPanels from './components/MapPanels';
import AlertsView from './components/views/AlertsView';
import CityHallsView from './components/views/CityHallsView';
import AboutView from './components/views/AboutView';
import ReportView from './components/views/ReportView';
import AccountView from './components/views/AccountView';
import ThemeFab from './components/ThemeFab';
import Toast from './components/Toast';
import { getNo2, getPeriods, getPointRisk, getRisk, getRiskRange } from './api';
import { clearToken, fetchMe, getToken, logoutRequest, setToken } from './utils/auth';
import {
  EMPTY_FC,
  formatPeriodLabel,
  liveNearestHighRisk,
  liveNo2Info,
  liveRiskLevel,
  resolveClosestNeighborhood,
} from './utils/geoUtils';

const NO_PERIODS = [];
const NO_LIVE_LAYERS = { risk: EMPTY_FC, no2: EMPTY_FC };
const POINT_IDLE = { status: 'idle', data: null };
const SHEET_SLIDE_MS = 300;
export default function App() {
  const mapRef = useRef(null);
  const toastTimerRef = useRef(null);

  const [activeView, setActiveView] = useState('map');
  const [renderedView, setRenderedView] = useState(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const renderedViewRef = useRef(null);
  const sheetTimerRef = useRef(null);
  const sheetRafRef = useRef(null);
  const [isLightMode, setIsLightMode] = useState(false);
  const [layers, setLayers] = useState({ s2: true, s5p: false });
  // Perioadele, straturile și riscul în punctul ales, toate din API.
  // Fiecare răspuns e păstrat împreună cu cererea lui (key). „Se încarcă” nu e o stare
  // separată: înseamnă doar că cererea curentă nu are încă răspuns.
  const [periodsResult, setPeriodsResult] = useState(null); // { periods, error }
  const [chosenPeriodId, setChosenPeriodId] = useState(null);
  const [layersResult, setLayersResult] = useState(null); // { key, risk, no2, error }
  const [pointResult, setPointResult] = useState(null); // { key, status: ok | none | error, data }
  const [livePeakId, setLivePeakId] = useState(null); // decada cu cele mai multe celule „high”
  const peakRequestRef = useRef(null);
  const [kpiWaiting, setKpiWaiting] = useState(13);
  const [toastMsg, setToastMsg] = useState('');
  const [user, setUser] = useState(null); // utilizatorul autentificat (GET /me) sau null

  const [selectedPoint, setSelectedPoint] = useState({
    lat: 44.4215,
    lng: 26.1618,
    name: 'Titan',
    sector: 'Sector 3, Bucharest',
  });

  // Rolul „admin” din API = cont de primărie. „city_hall” rămâne acceptat pentru contul demo.
  const isCityHall = user?.role === 'admin' || user?.role === 'city_hall';
  // TopBar-ul din develop arată „For city halls” doar pentru role === 'city_hall'.
  const topBarUser = useMemo(
    () => (user && isCityHall ? { ...user, role: 'city_hall' } : user),
    [user, isCityHall]
  );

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

  const clearSheetTimers = useCallback(() => {
    clearTimeout(sheetTimerRef.current);
    cancelAnimationFrame(sheetRafRef.current);
  }, []);

  const openSheet = useCallback((view) => {
    renderedViewRef.current = view;
    setRenderedView(view);
    setSheetOpen(false);
    sheetRafRef.current = requestAnimationFrame(() => {
      sheetRafRef.current = requestAnimationFrame(() => {
        setSheetOpen(true);
      });
    });
  }, []);

  const handleChangeView = useCallback(
    (nextView) => {
      if (nextView === 'city' && !isCityHall) return;
      if (nextView === 'alerts' && !user) return;
      const targetView = nextView === activeView && nextView !== 'map' ? 'map' : nextView;
      if (targetView === activeView) return;
      clearSheetTimers();
      setActiveView(targetView);

      if (targetView === 'map') {
        if (renderedViewRef.current) {
          setSheetOpen(false);
          sheetTimerRef.current = setTimeout(() => {
            renderedViewRef.current = null;
            setRenderedView(null);
          }, SHEET_SLIDE_MS);
        }
        return;
      }

      if (!renderedViewRef.current) {
        openSheet(targetView);
      } else if (renderedViewRef.current === targetView) {
        setSheetOpen(true);
      } else {
        setSheetOpen(false);
        sheetTimerRef.current = setTimeout(() => {
          openSheet(targetView);
        }, SHEET_SLIDE_MS);
      }
    },
    [activeView, clearSheetTimers, openSheet, isCityHall, user]
  );

  useEffect(() => clearSheetTimers, [clearSheetTimers]);

  // Sesiunea salvată în browser: dacă tokenul mai e valid, utilizatorul rămâne conectat.
  useEffect(() => {
    const token = getToken();
    if (!token) return;
    fetchMe(token)
      .then(setUser)
      .catch(() => clearToken());
  }, []);

  // Autentificare reală: AccountView trimite (user, token) după login/confirmare.
  // După autentificare fereastra „Account” se închide și revine harta.
  const handleSignIn = (nextUser, token) => {
    if (token) setToken(token);
    setUser(nextUser);
    showToast(`Signed in as ${nextUser.email}.`);
    handleChangeView('map');
  };

  const handleSignOut = async () => {
    const token = getToken();
    if (token) {
      try {
        await logoutRequest(token);
      } catch {
        // deconectarea locală de mai jos e suficientă
      }
    }
    clearToken();
    setUser(null);
    showToast('Signed out.');
    handleChangeView('map');
  };

  // „For city halls” e doar pentru conturile de primărie.
  useEffect(() => {
    if (activeView === 'city' && !isCityHall) handleChangeView('map');
  }, [activeView, isCityHall, handleChangeView]);

  // 1. Perioadele disponibile în bază.
  useEffect(() => {
    const controller = new AbortController();
    getPeriods({ signal: controller.signal })
      .then((periods) => {
        if (controller.signal.aborted) return;
        const sorted = [...periods]
          .sort((a, b) => a.start_date.localeCompare(b.start_date))
          .map((p) => ({ ...p, label: formatPeriodLabel(p) }));
        setPeriodsResult({ periods: sorted, error: null });
      })
      .catch((error) => {
        if (!controller.signal.aborted) setPeriodsResult({ periods: NO_PERIODS, error });
      });
    return () => controller.abort();
  }, []);

  const livePeriods = periodsResult?.periods ?? NO_PERIODS;
  // Implicit: ultima perioadă, până când utilizatorul alege alta pe slider.
  const livePeriodId = chosenPeriodId ?? livePeriods[livePeriods.length - 1]?.id ?? null;

  // 2. Straturile (celulele de risc + pixelii NO2) pentru perioada aleasă.
  const layersKey = livePeriodId != null ? String(livePeriodId) : null;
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
          showToast(`Map truncated: showing only the ${risk.count.toLocaleString('en-US')} highest-risk cells.`);
        }
      })
      .catch((error) => {
        if (!signal.aborted) setLayersResult({ key: layersKey, risk: EMPTY_FC, no2: EMPTY_FC, error });
      });
    return () => controller.abort();
  }, [layersKey, livePeriodId, showToast]);

  // 3. Riscul în punctul ales (click pe hartă, căutare, locația curentă).
  const pointKey =
    livePeriodId != null
      ? `${livePeriodId}|${selectedPoint.lat}|${selectedPoint.lng}`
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
  // Cât timp se încarcă un punct nou, rămâne afișat rezultatul anterior (fără „pâlpâit”).
  const livePoint = pointResult ?? POINT_IDLE;
  const pointLoading = pointKey != null && pointResult?.key !== pointKey;

  // Cât timp se încarcă o perioadă nouă, rămâne desenată cea de dinainte (fără „pâlpâit”).
  const liveLayers = useMemo(
    () => (layersResult && !layersResult.error ? { risk: layersResult.risk, no2: layersResult.no2 } : NO_LIVE_LAYERS),
    [layersResult]
  );

  let liveStatus = 'loading'; // loading | ready | empty | error
  if (!periodsResult) liveStatus = 'loading';
  else if (periodsResult.error) liveStatus = 'error';
  else if (!livePeriods.length) liveStatus = 'empty';
  else if (layersResult?.key !== layersKey) liveStatus = 'loading';
  else if (layersResult.error) liveStatus = 'error';
  else liveStatus = layersResult.risk.features.length ? 'ready' : 'empty';

  const riskPending = liveStatus === 'loading' || pointLoading;

  const riskLevel = useMemo(() => liveRiskLevel(livePoint), [livePoint]);
  const no2Info = useMemo(() => liveNo2Info(livePoint), [livePoint]);
  const nearestHR = useMemo(() => liveNearestHighRisk(livePoint), [livePoint]);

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

  // useCallback: îl folosește și redarea automată (▶) din MapPanels, într-un effect.
  const handleChangeLivePeriod = useCallback(
    (idx, notify) => {
      const p = livePeriods[idx];
      if (!p) return;
      setChosenPeriodId(p.id);
      if (notify) showToast(`Period: ${p.label}.`);
    },
    [livePeriods, showToast]
  );

  // Decada cu cele mai multe celule „high”, direct din `high_cells` (null dacă backend-ul
  // nu trimite câmpul sau nu există nicio celulă „high”).
  const countedPeakPeriod = useMemo(() => {
    if (!livePeriods.length || livePeriods.some((p) => typeof p.high_cells !== 'number')) return null;
    const peak = livePeriods.reduce((best, p) => (p.high_cells > best.high_cells ? p : best));
    return peak.high_cells > 0 ? peak : null;
  }, [livePeriods]);
  const peakPeriodId = countedPeakPeriod?.id ?? livePeakId;

  // Din „For city halls”: harta pe decada terenului, centrată pe el.
  const handleShowPlot = (plot, periodId) => {
    setChosenPeriodId(periodId);
    handleChangeView('map');
    handleSelectLocation({ lat: plot.lat, lng: plot.lon }, `Plot ${plot.id}`, plot.sector);
    // Harta e redimensionată la revenirea pe ea (MapCanvas, ~100 ms); zborul vine după.
    setTimeout(() => mapRef.current?.flyTo(plot.lon, plot.lat, 15), 250);
    showToast(`Plot ${plot.id} · ${plot.sector} · ${plot.area_ha.toFixed(1)} ha.`);
  };

  // „Peak”: decada cu cele mai multe celule „high”. O singură cerere pe tot sezonul
  // (celulele vin ordonate după risc, deci toate cele „high” intră în primele 50 000);
  // rezultatul se ține minte pentru apăsările următoare.
  const jumpToLivePeak = async () => {
    // Backend-ul trimite `high_cells` în /risk/periods (#26): decada de vârf se află imediat.
    if (countedPeakPeriod) {
      setChosenPeriodId(countedPeakPeriod.id);
      showToast(
        `Peak period: ${countedPeakPeriod.label} · ${countedPeakPeriod.high_cells.toLocaleString('en-US')} high-risk cells.`
      );
      return;
    }
    if (livePeakId != null) {
      setChosenPeriodId(livePeakId);
      const p = livePeriods.find((x) => x.id === livePeakId);
      if (p) showToast(`Peak period: ${p.label}.`);
      return;
    }
    // Rezervă pentru un backend fără `high_cells`: numărătoarea din celulele întregului sezon.
    if (!livePeriods.length) return;
    peakRequestRef.current?.abort();
    const controller = new AbortController();
    peakRequestRef.current = controller;
    showToast('Finding the period with the most high-risk cells…');
    try {
      const seasonCells = await getRiskRange(livePeriods[0].start_date, livePeriods[livePeriods.length - 1].end_date, {
        signal: controller.signal,
      });
      const counts = new Map();
      seasonCells.features.forEach(({ properties: { risk_level: level, period_id: id } }) => {
        if (level === 'high') counts.set(id, (counts.get(id) ?? 0) + 1);
      });
      if (!counts.size) {
        showToast('No high-risk cells in any period.');
        return;
      }
      const [peakId, highCells] = [...counts].reduce((best, entry) => (entry[1] > best[1] ? entry : best));
      setLivePeakId(peakId);
      setChosenPeriodId(peakId);
      const p = livePeriods.find((x) => x.id === peakId);
      showToast(`Peak period: ${p?.label ?? peakId} · ${highCells.toLocaleString('en-US')} high-risk cells.`);
    } catch (error) {
      if (error.name !== 'AbortError') showToast('Could not find the peak period — check that the backend is running.');
    }
  };

  const handleChangeSeason = (nextSeason) => {
    // „Latest” = ultima decadă încărcată, „Peak” = decada cu cele mai multe celule „high”.
    if (nextSeason === 'peak') {
      setLayers((prev) => (prev.s2 ? prev : { ...prev, s2: true }));
      jumpToLivePeak();
    } else if (livePeriods.length) {
      const last = livePeriods[livePeriods.length - 1];
      setChosenPeriodId(last.id);
      showToast(`Latest period: ${last.label}.`);
    }
  };

  return (
    <div className="app">
      <MapCanvas
        ref={mapRef}
        selectedPoint={selectedPoint}
        riskLevel={riskLevel}
        riskPending={riskPending}
        onMapClick={(lngLat) => {
          if (activeView === 'map') handleSelectLocation(lngLat);
        }}
        layers={layers}
        liveLayers={liveLayers}
        activeView={activeView}
        showToast={showToast}
      />

      <TopBar activeView={activeView} onChangeView={handleChangeView} user={topBarUser} />

      {activeView === 'map' && (
        <MapPanels
          selectedPoint={selectedPoint}
          riskLevel={riskLevel}
          no2Info={no2Info}
          nearestHR={nearestHR}
          layers={layers}
          setLayers={setLayers}
          onChangeSeason={handleChangeSeason}
          livePeriods={livePeriods}
          livePeriodId={livePeriodId}
          livePeakId={peakPeriodId}
          onChangeLivePeriod={handleChangeLivePeriod}
          liveStatus={liveStatus}
          livePoint={livePoint}
          onSelectLocation={handleSelectLocation}
          mapRef={mapRef}
          showToast={showToast}
        />
      )}

      {renderedView && (
        <div
          className={`view-sheet ${renderedView === 'account' ? 'view-sheet--modal' : ''} ${sheetOpen ? 'open' : ''}`}
          onClick={renderedView === 'account' ? () => handleChangeView('map') : undefined}
        >
          {renderedView === 'alerts' && (
            <AlertsView selectedPoint={selectedPoint} riskLevel={riskLevel} showToast={showToast} />
          )}

          {renderedView === 'city' && isCityHall && (
            <CityHallsView
              kpiWaiting={kpiWaiting}
              showToast={showToast}
              onShowPlot={handleShowPlot}
              isAdmin={isCityHall}
            />
          )}

          {renderedView === 'about' && <AboutView />}

          {renderedView === 'report' && (
            <ReportView
              selectedPoint={selectedPoint}
              onReportSubmitted={() => setKpiWaiting((n) => n + 1)}
              showToast={showToast}
            />
          )}

          {renderedView === 'account' && (
            <AccountView
              user={user}
              onSignIn={handleSignIn}
              onSignOut={handleSignOut}
              showToast={showToast}
            />
          )}
        </div>
      )}

      <button
        className={`about-help-btn ${activeView === 'about' ? 'active' : ''}`}
        type="button"
        title="About the data"
        aria-label="About the data"
        aria-pressed={activeView === 'about'}
        onClick={() => handleChangeView('about')}
      >
        ?
      </button>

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