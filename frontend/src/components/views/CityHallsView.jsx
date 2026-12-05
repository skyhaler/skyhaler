import { useState } from 'react';
import { INITIAL_CITY_PLOTS } from '../../data/bucharestData';

const SECTORS = ['all', 'Sector 1', 'Sector 2', 'Sector 3', 'Sector 4', 'Sector 5', 'Sector 6'];

export default function CityHallsView({ kpiWaiting, showToast }) {
  const [plots, setPlots] = useState(INITIAL_CITY_PLOTS);
  const [sectorFilter, setSectorFilter] = useState('all');
  const [kpiConfirmed, setKpiConfirmed] = useState(21);
  const [kpiMowed, setKpiMowed] = useState(14);

  const handleAction = (plotId) => {
    setPlots((prev) =>
      prev.map((plot) => {
        if (plot.id !== plotId) return plot;
        if (plot.action === 'Assign crew') {
          showToast(`Mowing crew assigned to ${plot.id} (${plot.sector}).`);
          return { ...plot, status: 'Crew assigned', badge: 'status-info', action: 'Mark mowed' };
        }
        if (plot.action === 'Mark mowed') {
          setKpiMowed((n) => n + 1);
          showToast(`${plot.id} marked as mowed for this season.`);
          return { ...plot, status: 'Mowed', badge: 'status-low', action: 'View log' };
        }
        if (plot.action === 'Schedule check') {
          showToast(`Field inspection scheduled for ${plot.id} (${plot.sector}).`);
          return { ...plot, status: 'Inspection scheduled', badge: 'status-info', action: 'Confirm ragweed' };
        }
        if (plot.action === 'Confirm ragweed') {
          setKpiConfirmed((n) => n + 1);
          showToast(`${plot.id} confirmed as ragweed and escalated for mowing.`);
          return { ...plot, status: 'Confirmed', badge: 'status-high', action: 'Assign crew' };
        }
        showToast(`${plot.id} (${plot.loc}) — Cleared in demo log.`);
        return plot;
      })
    );
  };

  const filtered = sectorFilter === 'all' ? plots : plots.filter((p) => p.sector === sectorFilter);

  return (
    <section className="view active" aria-label="For city halls">
      <h1>For city halls</h1>
      <p className="subtitle">Bucharest municipal dashboard (PMB &amp; Sectors 1–6) to track detected plots and clean-up.</p>

      <div className="rowstats">
        <div className="surface stat">Plots detected<strong>48</strong><small>Illustrative demo count</small></div>
        <div className="surface stat">Citizen reports waiting<strong>{kpiWaiting}</strong><small>Illustrative demo count</small></div>
        <div className="surface stat">Confirmed ragweed<strong>{kpiConfirmed}</strong><small>Illustrative demo count</small></div>
        <div className="surface stat">Mowed this season<strong>{kpiMowed}</strong><small>Illustrative demo count</small></div>
      </div>

      <div className="surface">
        <strong>Priority plots</strong>
        <p className="subtitle" style={{ margin: '3px 0 0' }}>Demonstration records for Bucharest sectors; no live municipal database is connected.</p>

        <div className="sector-pills" role="group" aria-label="Filter by Bucharest sector">
          {SECTORS.map((sec) => (
            <button key={sec} className={`sector-pill ${sectorFilter === sec ? 'active' : ''}`} onClick={() => setSectorFilter(sec)}>
              {sec === 'all' ? 'All sectors' : sec}
            </button>
          ))}
        </div>

        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr><th>Plot</th><th>Location</th><th>Sector</th><th>Area</th><th>Status</th><th>Action</th></tr>
            </thead>
            <tbody>
              {filtered.map((plot) => (
                <tr key={plot.id}>
                  <td><b>{plot.id}</b></td>
                  <td>{plot.loc}</td>
                  <td>{plot.sector}</td>
                  <td>{plot.area}</td>
                  <td><span className={`status ${plot.badge}`}>{plot.status}</span></td>
                  <td><button className="secondary" onClick={() => handleAction(plot.id)}>{plot.action}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}