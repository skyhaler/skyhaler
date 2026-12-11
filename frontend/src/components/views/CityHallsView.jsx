import { useEffect, useMemo, useState } from 'react';
import { getPeriods, getPlots } from '../../api';
import { formatPeriodLabel, resolveClosestNeighborhood } from '../../utils/geoUtils';
import CitizenReportsPanel from './CitizenReportsPanel';

const SECTORS = ['all', 'Sector 1', 'Sector 2', 'Sector 3', 'Sector 4', 'Sector 5', 'Sector 6'];
// Rânduri afișate: primele N terenuri din fiecare sector (sau din toate, la „All sectors”).
const ROWS_PER_SECTOR = 10;
const ROWS_ALL = 30;

// Pașii de lucru pe un teren. Se țin doar în sesiunea din browser: nu există încă o bază
// a primăriilor în care să fie salvați.
const WORKFLOW = {
  'Schedule check': { status: 'Inspection scheduled', badge: 'status-info', action: 'Confirm ragweed' },
  'Confirm ragweed': { status: 'Confirmed', badge: 'status-high', action: 'Assign crew' },
  'Assign crew': { status: 'Crew assigned', badge: 'status-info', action: 'Mark mowed' },
  'Mark mowed': { status: 'Mowed', badge: 'status-low', action: null },
};
const INITIAL_STATE = { status: 'Needs field check', badge: 'status-mod', action: 'Schedule check' };

const sectorCode = (sector) => (sector ? `S${sector.replace(/\D/g, '')}` : 'X');
const plotId = (plot) => `${sectorCode(plot.sector)}-${String(plot.rank).padStart(2, '0')}`;

function plotPlace(plot) {
  const near = resolveClosestNeighborhood({ lat: plot.lat, lng: plot.lon });
  return near.name ?? `${plot.lat.toFixed(4)}, ${plot.lon.toFixed(4)}`;
}

export default function CityHallsView({ kpiWaiting, showToast, onShowPlot, isAdmin = false }) {
  const [waitingReports, setWaitingReports] = useState(null); // numărul real, din panou
  const [periods, setPeriods] = useState(null); // null = se încarcă
  const [periodId, setPeriodId] = useState(null);
  const [plotsResult, setPlotsResult] = useState(null); // { periodId, plots, error }
  const [sectorFilter, setSectorFilter] = useState('all');
  const [workflow, setWorkflow] = useState({}); // `${periodId}:${plotId}` → stare
  const [dismissed, setDismissed] = useState({}); // `${periodId}:${plotId}` → true (fără ambrozie)
  const [loadError, setLoadError] = useState(null);

  // Perioadele (o dată). Implicit: decada cu cele mai multe celule „high”.
  useEffect(() => {
    const controller = new AbortController();
    getPeriods({ signal: controller.signal })
      .then((list) => {
        const sorted = [...list]
          .sort((a, b) => a.start_date.localeCompare(b.start_date))
          .map((p) => ({ ...p, label: formatPeriodLabel(p) }));
        setPeriods(sorted);
      })
      .catch((error) => {
        if (!controller.signal.aborted) setLoadError(error);
      });
    return () => controller.abort();
  }, []);

  const peakPeriodId = useMemo(() => {
    if (!periods?.length) return null;
    return periods.reduce((best, p) => ((p.high_cells ?? 0) > (best.high_cells ?? 0) ? p : best)).id;
  }, [periods]);
  const activePeriodId = periodId ?? peakPeriodId;

  // Terenurile perioadei alese (toate, ca să fie corecte și totalurile de sus).
  useEffect(() => {
    if (activePeriodId == null) return undefined;
    const controller = new AbortController();
    getPlots(activePeriodId, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) {
          setPlotsResult({ periodId: activePeriodId, plots: data.plots, error: null });
        }
      })
      .catch((error) => {
        if (!controller.signal.aborted) setPlotsResult({ periodId: activePeriodId, plots: [], error });
      });
    return () => controller.abort();
  }, [activePeriodId]);

  const loading = !loadError && (periods == null || (activePeriodId != null && plotsResult?.periodId !== activePeriodId));
  const error = loadError ?? (plotsResult?.periodId === activePeriodId ? plotsResult?.error : null);
  const plots = useMemo(
    () => (plotsResult?.periodId === activePeriodId ? plotsResult.plots : []),
    [plotsResult, activePeriodId]
  );
  // Terenurile din afara celor 6 sectoare (marginea hărții) și cele infirmate nu intră în listă.
  const inSectors = useMemo(
    () => plots.filter((p) => p.sector && !dismissed[`${activePeriodId}:${plotId(p)}`]),
    [plots, dismissed, activePeriodId]
  );

  const rows = useMemo(() => {
    const list =
      sectorFilter === 'all'
        ? [...inSectors].sort((a, b) => b.priority - a.priority).slice(0, ROWS_ALL)
        : inSectors.filter((p) => p.sector === sectorFilter).slice(0, ROWS_PER_SECTOR);
    return list.map((p) => ({ ...p, id: plotId(p), place: plotPlace(p) }));
  }, [inSectors, sectorFilter]);

  const stateOf = (plot) => workflow[`${activePeriodId}:${plot.id}`] ?? INITIAL_STATE;
  const counts = Object.entries(workflow).filter(([key]) => key.startsWith(`${activePeriodId}:`));
  const confirmed = counts.filter(([, s]) => ['Confirmed', 'Crew assigned', 'Mowed'].includes(s.status)).length;
  const mowed = counts.filter(([, s]) => s.status === 'Mowed').length;
  const totalHa = inSectors.reduce((sum, p) => sum + p.area_ha, 0);

  const handleAction = (plot) => {
    const current = stateOf(plot);
    const next = WORKFLOW[current.action];
    if (!next) return;
    setWorkflow((prev) => ({ ...prev, [`${activePeriodId}:${plot.id}`]: next }));
    showToast(`${plot.id} (${plot.place}, ${plot.sector}): ${next.status.toLowerCase()}.`);
  };

  const handleUnconfirm = (plot) => {
    setDismissed((prev) => ({ ...prev, [`${activePeriodId}:${plot.id}`]: true }));
    showToast(`${plot.id} (${plot.place}, ${plot.sector}): no ragweed — removed from priority plots.`);
  };

  return (
    <section className="view active" aria-label="Reports">
      <div className="rowstats">
        <div className="surface stat">
          High-risk plots<strong>{loading ? '…' : inSectors.length.toLocaleString('en-US')}</strong>
        </div>
        <div className="surface stat">
          High-risk area<strong>{loading ? '…' : `${Math.round(totalHa).toLocaleString('en-US')} ha`}</strong>
        </div>
        <div className="surface stat">
          Citizen reports waiting<strong>{waitingReports ?? kpiWaiting}</strong>
        </div>
        <div className="surface stat">
          Confirmed / mowed<strong>{confirmed} / {mowed}</strong>
        </div>
      </div>

      <div className="surface">
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'baseline', justifyContent: 'space-between' }}>
          <strong>Priority plots</strong>
          <label className="subtitle" style={{ margin: 0, display: 'inline-flex', gap: 8, alignItems: 'center' }}>
            Period
            <select
              value={activePeriodId ?? ''}
              disabled={!periods?.length}
              onChange={(e) => setPeriodId(Number(e.target.value))}
              style={{
                background: 'var(--surface-2)', color: 'var(--text-primary)', borderRadius: 8,
                border: '1px solid var(--border-strong)', padding: '6px 8px', fontWeight: 700,
              }}
            >
              {(periods ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}{p.id === peakPeriodId ? ' (peak)' : ''} · {p.high_cells ?? 0} high cells
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="sector-pills" role="group" aria-label="Filter by sector">
          {SECTORS.map((sec) => (
            <button key={sec} className={`sector-pill ${sectorFilter === sec ? 'active' : ''}`} onClick={() => setSectorFilter(sec)}>
              {sec === 'all' ? 'All sectors' : sec}
            </button>
          ))}
        </div>

        {error && <p className="subtitle">Cannot load the plots — check that the backend is running.</p>}
        {loading && <p className="subtitle">Loading plots…</p>}
        {!loading && !error && !rows.length && (
          <p className="subtitle">No high-risk plots {sectorFilter === 'all' ? 'in this period' : `in ${sectorFilter} for this period`}.</p>
        )}

        {!loading && !error && rows.length > 0 && (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>Plot</th><th>Location</th><th>Sector</th><th>Area</th><th>Max risk</th><th>Status</th><th>Action</th></tr>
              </thead>
              <tbody>
                {rows.map((plot) => {
                  const state = stateOf(plot);
                  return (
                    <tr key={plot.id}>
                      <td><b>{plot.id}</b></td>
                      <td>{plot.place}</td>
                      <td>{plot.sector}</td>
                      <td>{plot.area_ha.toFixed(1)} ha</td>
                      <td>{plot.max_risk.toFixed(2)}</td>
                      <td><span className={`status ${state.badge}`}>{state.status}</span></td>
                      <td style={{ whiteSpace: 'nowrap' }}>
                        <button className="secondary" onClick={() => onShowPlot?.(plot, activePeriodId)}>Show on map</button>{' '}
                        {state.action && (
                          <button className="secondary" onClick={() => handleAction(plot)}>{state.action}</button>
                        )}
                        {state.action === 'Confirm ragweed' && (
                          <>
                            {' '}
                            <button className="secondary" onClick={() => handleUnconfirm(plot)}>Unconfirm ragweed</button>
                          </>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {isAdmin && (
        <CitizenReportsPanel showToast={showToast} onWaitingChange={setWaitingReports} />
      )}
    </section>
  );
}