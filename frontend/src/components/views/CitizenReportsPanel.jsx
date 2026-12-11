import { useCallback, useEffect, useState } from 'react';
import { fetchReports, getToken, updateReportStatus } from '../../utils/auth';

const STATUSES = ['reported', 'checked', 'mowed'];
const STATUS_LABEL = { reported: 'Reported', checked: 'Checked', mowed: 'Mowed' };
const STATUS_BADGE = { reported: 'status-high', checked: 'status-info', mowed: 'status-low' };

export default function CitizenReportsPanel({ showToast, onWaitingChange }) {
  const [reports, setReports] = useState([]);
  const [filter, setFilter] = useState('all');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setReports(await fetchReports(getToken()));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const counts = Object.fromEntries(
    STATUSES.map((s) => [s, reports.filter((r) => r.status === s).length])
  );

  // The "Citizen reports waiting" tile of the dashboard shows the real number.
  useEffect(() => {
    if (!loading && !error) onWaitingChange?.(counts.reported);
  }, [loading, error, counts.reported, onWaitingChange]);

  const changeStatus = async (id, status) => {
    try {
      await updateReportStatus(getToken(), id, status);
      setReports((prev) => prev.map((r) => (r.id === id ? { ...r, status } : r)));
      showToast(`Report #${id} marked as ${STATUS_LABEL[status].toLowerCase()}.`);
    } catch (err) {
      showToast(`Could not update the report: ${err.message}`);
    }
  };

  const shown = filter === 'all' ? reports : reports.filter((r) => r.status === filter);

  return (
    <div className="surface" style={{ marginTop: 18 }}>
      <strong>Citizen reports</strong>
      <p className="subtitle" style={{ margin: '3px 0 0' }}>
        Plots reported by residents: {reports.length} total · {counts.reported} reported ·{' '}
        {counts.checked} checked · {counts.mowed} mowed.
      </p>

      <div className="sector-pills" role="group" aria-label="Filter reports by status">
        {['all', ...STATUSES].map((s) => (
          <button
            key={s}
            className={`sector-pill ${filter === s ? 'active' : ''}`}
            onClick={() => setFilter(s)}
          >
            {s === 'all' ? 'All' : STATUS_LABEL[s]}
          </button>
        ))}
        <button className="sector-pill" onClick={load} disabled={loading}>Refresh</button>
      </div>

      {error && <p role="alert" style={{ color: '#ef4444' }}>{error}</p>}
      {loading && <p className="fine">Loading reports…</p>}
      {!loading && !error && shown.length === 0 && <p className="fine">No reports yet.</p>}

      {shown.length > 0 && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>#</th><th>Date</th><th>Type</th><th>Location</th><th>Notes</th>
                <th>Reported by</th><th>Status</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.id}>
                  <td><b>{r.id}</b></td>
                  <td>{new Date(r.created_at).toLocaleString('en-GB')}</td>
                  <td>{r.plot_type}</td>
                  <td>
                    <a
                      href={`https://www.openstreetmap.org/?mlat=${r.lat}&mlon=${r.lng}#map=17/${r.lat}/${r.lng}`}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {r.lat.toFixed(5)}, {r.lng.toFixed(5)}
                    </a>
                  </td>
                  <td>{r.notes ?? '—'}</td>
                  <td>{r.reporter_email ?? 'Anonymous'}</td>
                  <td>
                    <span className={`status ${STATUS_BADGE[r.status]}`}>{STATUS_LABEL[r.status]}</span>{' '}
                    <select
                      className="field"
                      aria-label={`Status of report ${r.id}`}
                      value={r.status}
                      onChange={(e) => changeStatus(r.id, e.target.value)}
                    >
                      {STATUSES.map((s) => (
                        <option key={s} value={s}>{STATUS_LABEL[s]}</option>
                      ))}
                    </select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}