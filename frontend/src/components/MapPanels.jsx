import { useEffect, useState } from 'react';

// Redarea automată a sezonului: cât stă fiecare decadă pe ecran după ce s-a încărcat.
const PLAY_STEP_MS = 1800;
import { PLACE_OPTIONS, RISK_META, S2_PERIODS, places } from '../data/bucharestData';
import { formatDistanceMeters, getPeriod, isInsideBucharest, periodMonths } from '../utils/geoUtils';

export default function MapPanels({
  selectedPoint, riskLevel, no2Info, nearestHR, layers, setLayers, dataMode,
  onToggleDataMode, periodIndex, onChangePeriod, season, onChangeSeason,
  livePeriods, livePeriodId, livePeakId, onChangeLivePeriod, liveStatus, livePoint,
  onSelectLocation, mapRef, showToast, modelVersion,
}) {
  const [searchValue, setSearchValue] = useState(`${selectedPoint.name}, Bucharest`);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [locating, setLocating] = useState(false);
  // Poziția slider-ului Live cât timp e tras: se mută doar eticheta, iar perioada (și cererile
  // la API) se aplică la eliberare, nu la fiecare decadă traversată.
  const [draftPeriodIndex, setDraftPeriodIndex] = useState(null);
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    // Pentru „Near …” căutarea arată coordonatele: textul cu numele cartierului ar muta
    // punctul în centrul cartierului la următoarea căutare.
    setSearchValue(
      selectedPoint.name !== 'Selected point' && !selectedPoint.approx && !selectedPoint.name.startsWith('Plot ')
        ? `${selectedPoint.name}, Bucharest`
        : `${selectedPoint.lat.toFixed(4)}, ${selectedPoint.lng.toFixed(4)}`
    );
  }, [selectedPoint]);

  const handleSearch = () => {
    const raw = searchValue.trim().toLowerCase();
    const key = Object.keys(places).find((k) => raw.includes(k));
    if (key) {
      const p = places[key];
      onSelectLocation({ lat: p.lat, lng: p.lng }, p.label, p.sector, true);
      return;
    }
    const coordMatch = raw.match(/^(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)$/);
    if (coordMatch) {
      onSelectLocation({ lat: +coordMatch[1], lng: +coordMatch[2] }, null, null, true);
      return;
    }
    showToast('Try Titan, Drumul Taberei, Militari, Pipera, Cotroceni, Piața Unirii, or click the map.');
  };

  const requestUserLocation = () => {
    if (!('geolocation' in navigator)) {
      showToast('Location not supported by this browser — click anywhere on the map.');
      return;
    }
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setLocating(false);
        const latlng = { lat: pos.coords.latitude, lng: pos.coords.longitude };
        onSelectLocation(latlng, 'Current location', null, true);
        showToast(`Centered on your current location (${latlng.lat.toFixed(4)}, ${latlng.lng.toFixed(4)}).`);
      },
      (err) => {
        setLocating(false);
        if (err?.code === 1) showToast('Location permission denied — click anywhere on the map.');
        else if (err?.code === 3) showToast('Location request timed out — click anywhere on the map.');
        else showToast('Could not detect your location — click anywhere on the map.');
      },
      { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 }
    );
  };

  const isReal = dataMode === 'real';
  const liveIndexNow = livePeriods.findIndex((p) => p.id === livePeriodId);
  const lastLiveIndex = livePeriods.length - 1;

  // ▶: după ce decada curentă s-a încărcat, trece la următoarea; se oprește la ultima.
  useEffect(() => {
    if (!playing || !isReal || liveStatus !== 'ready') return undefined;
    const timer = setTimeout(() => {
      if (liveIndexNow >= lastLiveIndex) setPlaying(false);
      else onChangeLivePeriod(liveIndexNow + 1, false);
    }, PLAY_STEP_MS);
    return () => clearTimeout(timer);
  }, [playing, isReal, liveStatus, liveIndexNow, lastLiveIndex, onChangeLivePeriod]);

  const togglePlay = () => {
    if (playing) {
      setPlaying(false);
      return;
    }
    if (liveIndexNow >= lastLiveIndex) onChangeLivePeriod(0, false); // de la capăt
    setPlaying(true);
  };

  // Butoanele „Season view”: în Live sunt active după perioada afișată, nu după o stare separată.
  const liveSeasonActive =
    livePeriodId == null ? null
      : livePeriodId === livePeakId ? 'peak'
        : livePeriodId === livePeriods[lastLiveIndex]?.id ? 'today'
          : null;
  const seasonActive = isReal ? liveSeasonActive : season;

  // Aplică poziția slider-ului: la eliberarea mouse-ului / degetului, la tastatură (săgeți)
  // și, ca plasă de siguranță, la pierderea focusului. Fără cerere dacă perioada nu s-a schimbat.
  const commitLivePeriod = (e) => {
    const idx = Number(e.currentTarget.value);
    setDraftPeriodIndex(null);
    if (livePeriods[idx] && livePeriods[idx].id !== livePeriodId) onChangeLivePeriod(idx, true);
  };
  const period = getPeriod(periodIndex);
  const inBucharest = isInsideBucharest(selectedPoint);
  const riskInfo = RISK_META[riskLevel];

  const liveIndex = livePeriods.findIndex((p) => p.id === livePeriodId);
  const livePeriod = livePeriods[liveIndex];
  const periodLabel = isReal ? livePeriod?.label ?? '—' : period.label;

  const LIVE_TAGS = {
    idle: 'live data',
    loading: 'live data · loading…',
    error: 'live data · API unreachable',
    empty: 'live data · no cells for this period',
  };
  const modeTag = isReal
    ? LIVE_TAGS[liveStatus] ?? `${periodLabel} · live data`
    : `${period.label} · demo data`;

  // În Live, sectorul vine de la API (limitele OSM ale sectoarelor), deci e corect pentru
  // orice punct, nu doar lângă cartierele cunoscute.
  const liveSector = isReal && livePoint.status === 'ok' ? livePoint.data.sector : null;

  const subtitle = !inBucharest
    ? `Outside Bucharest · ${selectedPoint.lat.toFixed(4)}, ${selectedPoint.lng.toFixed(4)}`
    : liveSector
      ? `${liveSector} · ${modeTag}`
      : selectedPoint.name !== 'Selected point'
      ? `${selectedPoint.approx ? `${selectedPoint.lat.toFixed(4)}, ${selectedPoint.lng.toFixed(4)}` : selectedPoint.sector} · ${modeTag}`
      : `Bucharest · ${selectedPoint.lat.toFixed(4)}, ${selectedPoint.lng.toFixed(4)} · ${modeTag}`;

  let guidance = riskInfo.guidance;
  if (!inBucharest) {
    guidance = 'Outside Bucharest coverage area — no ambrosia or air quality data available.';
  } else if (isReal && liveStatus === 'error') {
    guidance = 'Cannot reach the risk API — check that the backend is running.';
  } else if (isReal && (liveStatus === 'loading' || livePoint.status === 'loading')) {
    guidance = 'Loading the risk at this point…';
  } else if (isReal && livePoint.status === 'none') {
    guidance = 'No risk cell at this point — it is outside the mapped area.';
  } else if (isReal && livePoint.status === 'error') {
    guidance = 'Could not load the risk at this point.';
  }

  return (
    <div id="mapUI">
      <button className="mobile-controls-toggle" aria-expanded={mobileOpen} onClick={() => setMobileOpen((o) => !o)}>
        {mobileOpen ? '✕ Close Layers' : '☰ Layers & Search'}
      </button>

      <aside className={`panel left ${mobileOpen ? 'mobile-open' : ''}`}>
        <label className="label" htmlFor="location">Location</label>
        <div className="searchwrap">
          <span className="searchicon" aria-hidden="true">⌕</span>
          <input
            id="location"
            list="places"
            placeholder="Search Bucharest neighbourhood"
            value={searchValue}
            onChange={(e) => setSearchValue(e.target.value)}
            onBlur={handleSearch}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.currentTarget.blur(); handleSearch(); } }}
          />
          <datalist id="places">
            {PLACE_OPTIONS.map((opt) => <option key={opt} value={opt} />)}
          </datalist>
        </div>

        <button className="loc-btn" type="button" disabled={locating} onClick={requestUserLocation}>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="12" cy="12" r="3" />
            <path d="M12 2v3M12 19v3M2 12h3M19 12h3" />
            <circle cx="12" cy="12" r="7" strokeOpacity="0.45" />
          </svg>
          <span>{locating ? 'Locating…' : 'Use my current location'}</span>
        </button>
        <p className="hint">Click any point on the map or use your current location to inspect risk.</p>

        <div className="label">Layers</div>
        <label className="checkline">
          <input type="checkbox" checked={layers.s2} onChange={(e) => setLayers((prev) => ({ ...prev, s2: e.target.checked }))} />
          <span>Ambrosia hotspots</span>
          <span className="layer-dot" style={{ background: '#f0843c' }} />
        </label>
        <label className="checkline">
          <input type="checkbox" checked={layers.s5p} onChange={(e) => setLayers((prev) => ({ ...prev, s5p: e.target.checked }))} />
          <span>NO₂ air quality</span>
          <span className="layer-dot" style={{ background: '#9b6cf2' }} />
        </label>

        <div className="label" style={{ marginTop: 16 }}>Season view</div>
        <div className="segment" role="group" aria-label="Season view">
          <button className={seasonActive === 'today' ? 'active' : ''} onClick={() => { setPlaying(false); onChangeSeason('today'); }}>
            {isReal ? 'Latest' : 'Today'}
          </button>
          <button className={seasonActive === 'peak' ? 'active' : ''} onClick={() => { setPlaying(false); onChangeSeason('peak'); }}>
            {isReal ? 'Peak' : 'Peak zones'}
          </button>
        </div>
        <p className="hint" style={{ margin: '8px 0 14px' }}>
          {isReal
            ? 'Latest shows the last dekad loaded; Peak jumps to the dekad with the most high-risk cells. Press ▶ on the period slider to play the season.'
            : 'Peak zones show where risk is usually highest in August–September.'}
        </p>

        <div className="label">Pollen risk</div>
        <div className="legend" aria-hidden="true" />
        <div className="legendlabels"><span>Low</span><span>Moderate</span><span>High</span><span>Very high</span></div>

        <div className={`no2-legend-wrap ${layers.s5p ? 'visible' : ''}`}>
          <div className="label" style={{ marginBottom: 4 }}>NO₂ air quality</div>
          <div className="legend no2-legend" aria-hidden="true" />
          <div className="legendlabels"><span>Low</span><span>Moderate</span><span>Elevated</span><span>High</span></div>
        </div>
      </aside>

      <aside className="panel right" aria-live="polite">
        <div>
          <div className="micro">Selected location</div>
          <h2>{selectedPoint.name}</h2>
          <p className="sub">{subtitle}</p>
        </div>

        <div className={`risk level-${riskLevel}`}>
          <small>Ambrosia pollen risk</small>
          <div className="riskstrong">
            {isReal && inBucharest && (liveStatus === 'loading' || livePoint.status === 'loading') ? 'Loading…' : riskInfo.label}
          </div>
          <div className="riskbars">
            {[1, 2, 3, 4].map((i) => <span key={i} className={riskLevel > 0 && i <= riskLevel ? 'on' : ''} />)}
          </div>
          <p className="risk-guidance">
            {guidance}
          </p>
        </div>

        <div className="nearest-card">
          <div className="nearest-head">
            <span>Nearest high-risk area</span>
            <span className={`nearest-dist ${nearestHR.inside ? 'inside' : ''}`}>
              {nearestHR.status === 'no-data' && '—'}
              {nearestHR.status === 'none-in-period' && 'None'}
              {nearestHR.status === 'ok' && (nearestHR.inside ? 'Inside zone' : formatDistanceMeters(nearestHR.edgeDistM))}
            </span>
          </div>
          <div className="nearest-sub">
            <span>
              {nearestHR.status === 'no-data' && 'No high-risk areas loaded'}
              {nearestHR.status === 'none-in-period' && `No high-risk areas in ${periodLabel}`}
              {nearestHR.status === 'ok' && nearestHR.name == null && (nearestHR.inside
                ? 'This 100 m cell is high risk'
                : 'to the nearest high-risk 100 m cell')}
              {nearestHR.status === 'ok' && nearestHR.name != null && (nearestHR.inside
                ? <><b>{nearestHR.name}</b> · {formatDistanceMeters(nearestHR.centerDistM)} to center</>
                : <>to <b>{nearestHR.name}</b> ({nearestHR.effSev === 4 ? 'Very high' : 'High'})</>)}
            </span>
          </div>
        </div>

        <div id="aqsection">
          <div className="cardtitle">Air quality</div>
          <div className="aq-header"><span>NO₂ (Sentinel-5P)</span><b>{no2Info.label}</b></div>
          <div className="aqbar">
            <div className="aqbar-fill" style={{ width: `${no2Info.pct}%`, backgroundColor: no2Info.color }} />
          </div>
        </div>

        <div className="fine">
          {isReal
            ? `Live data: ${modelVersion ? `${modelVersion} ` : ''}risk map from Sentinel-2, Sentinel-1 and Sentinel-5P (2023 season). Not medical advice.`
            : '*Demo data: illustrative hotspots, not satellite measurements or medical advice.'}
        </div>
      </aside>

      <div className="map-actions">
        <button aria-label="Zoom in" title="Zoom in" onClick={() => mapRef.current?.zoomIn()}>+</button>
        <button aria-label="Zoom out" title="Zoom out" onClick={() => mapRef.current?.zoomOut()}>−</button>
        <button aria-label="Use my current location" title="Use my current location" onClick={requestUserLocation}>◎</button>
        <button aria-label="Recenter on Bucharest" title="Recenter on Bucharest" onClick={() => mapRef.current?.reset()}>⌖</button>
      </div>

      {isReal ? (
        <div className={`period-slider-card ${livePeriods.length ? '' : 'is-hidden'}`} aria-label="Period selector">
          <div className="period-slider-head">
            <span className="period-slider-title" style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <button
                type="button"
                onClick={togglePlay}
                aria-label={playing ? 'Pause the season' : 'Play the season'}
                title={playing ? 'Pause' : 'Play the season dekad by dekad'}
                style={{
                  cursor: 'pointer', lineHeight: 1, padding: '2px 7px', fontSize: 10,
                  color: 'var(--text-primary)', background: 'transparent',
                  border: '1px solid var(--border-panel)', borderRadius: 8,
                }}
              >
                {playing ? '⏸' : '▶'}
              </button>
              Period
            </span>
            <span className="period-slider-value">
              {draftPeriodIndex != null ? livePeriods[draftPeriodIndex]?.label ?? periodLabel : periodLabel}
            </span>
          </div>
          <input
            className="period-slider-input"
            type="range" min="0" max={Math.max(0, livePeriods.length - 1)} step="1"
            value={draftPeriodIndex ?? Math.max(0, liveIndex)}
            onChange={(e) => {
              setPlaying(false);
              setDraftPeriodIndex(Number(e.target.value));
            }}
            onPointerUp={commitLivePeriod}
            onPointerCancel={commitLivePeriod}
            onKeyUp={commitLivePeriod}
            onBlur={commitLivePeriod}
          />
          <div className="period-slider-ticks" style={{ justifyContent: 'space-around' }} aria-hidden="true">
            {periodMonths(livePeriods).map((m) => <span key={m}>{m}</span>)}
          </div>
        </div>
      ) : (
        <div className="period-slider-card" aria-label="Sentinel-2 period selector">
          <div className="period-slider-head">
            <span className="period-slider-title">Period</span>
            <span className="period-slider-value">{period.label}</span>
          </div>
          <input
            className="period-slider-input"
            type="range" min="0" max={S2_PERIODS.length - 1} step="1" value={periodIndex}
            onChange={(e) => onChangePeriod(Number(e.target.value), false)}
            onMouseUp={(e) => onChangePeriod(Number(e.target.value), true)}
            onTouchEnd={(e) => onChangePeriod(Number(e.target.value), true)}
          />
          <div className="period-slider-ticks" aria-hidden="true">
            {S2_PERIODS.map((p) => <span key={p.key}>{p.tick}</span>)}
          </div>
        </div>
      )}

      <div className="bottomleft">
        <button className={`chip-btn ${isReal ? 'real' : 'illustrative'}`} type="button" aria-pressed={isReal} onClick={() => { setPlaying(false); onToggleDataMode(); }}>
          <span className="mode-dot" aria-hidden="true" />
          <span>{isReal ? 'Live data' : 'Demo data'}</span>
          <span className="mode-swap" aria-hidden="true">⇄</span>
        </button>
        <span className="chip">Sentinel-2 · Sentinel-5P</span>
      </div>

      <div className="hintpill">Click map to set your location · drag to explore</div>
    </div>
  );
}