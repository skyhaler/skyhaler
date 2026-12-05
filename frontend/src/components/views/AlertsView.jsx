import { useState } from 'react';
import { INITIAL_SAVED_ALERTS, RISK_META } from '../../data/bucharestData';

export default function AlertsView({ selectedPoint, riskLevel, showToast }) {
  const [savedAlerts, setSavedAlerts] = useState(INITIAL_SAVED_ALERTS);
  const [activeId, setActiveId] = useState(INITIAL_SAVED_ALERTS[0].id);

  const activeAlert = savedAlerts.find((a) => a.id === activeId) || savedAlerts[0];

  const updateActiveField = (field, value) => {
    setSavedAlerts((prev) => prev.map((a) => (a.id === activeAlert.id ? { ...a, [field]: value } : a)));
  };

  const handleAddLocation = () => {
    const newId = 'custom-' + Date.now();
    const riskLabel = RISK_META[riskLevel].label;
    const statusClass = riskLevel >= 3 ? 'status-high' : riskLevel === 2 ? 'status-mod' : 'status-low';
    const newItem = {
      id: newId,
      title: 'Pinned',
      place: selectedPoint.name === 'Selected point' ? selectedPoint.sector : selectedPoint.name,
      threshold: 'Moderate or higher',
      time: '07:00, before I leave',
      status: `${riskLabel} now*`,
      statusClass,
      push: true, email: true, sms: false, seasonOnly: true, includeNo2: true,
    };
    setSavedAlerts((prev) => [...prev, newItem]);
    setActiveId(newId);
    showToast(`Added "${newItem.place}" from the map to your saved alerts.`);
  };

  const handleDelete = () => {
    if (savedAlerts.length <= 1) {
      showToast('Keep at least one saved location in this demo.');
      return;
    }
    const remaining = savedAlerts.filter((a) => a.id !== activeAlert.id);
    setSavedAlerts(remaining);
    setActiveId(remaining[0].id);
    showToast(`Removed "${activeAlert.title} · ${activeAlert.place}" from demo alerts.`);
  };

  return (
    <section className="view active" aria-label="My alerts">
      <h1>My alerts</h1>
      <p className="subtitle">Get a message before ambrosia pollen or NO₂ reaches the places you care about in Bucharest.</p>

      <div className="viewgrid">
        <div className="surface">
          <strong>Saved locations</strong>
          <div>
            {savedAlerts.map((item) => (
              <div key={item.id} className={`saved ${item.id === activeAlert.id ? 'selected' : ''}`} onClick={() => setActiveId(item.id)}>
                <div>
                  <b>{item.title} · {item.place}</b>
                  <span className="saved-sub">Alert at {item.threshold}</span>
                </div>
                <span className={`status ${item.statusClass}`}>{item.status}</span>
              </div>
            ))}
          </div>
          <button className="secondary" style={{ width: '100%', marginTop: 12 }} onClick={handleAddLocation}>
            + Add current map location
          </button>
        </div>

        <div className="surface">
          <strong>Alert settings · {activeAlert.title}</strong>
          <label htmlFor="threshold">Alert me when risk is</label>
          <select id="threshold" className="field" value={activeAlert.threshold} onChange={(e) => updateActiveField('threshold', e.target.value)}>
            <option value="Moderate or higher">Moderate or higher</option>
            <option value="High or higher">High or higher</option>
            <option value="Very high">Very high</option>
          </select>

          <label htmlFor="alertTime">Time of day</label>
          <select id="alertTime" className="field" value={activeAlert.time} onChange={(e) => updateActiveField('time', e.target.value)}>
            <option value="07:00, before I leave">07:00, before I leave</option>
            <option value="08:00">08:00</option>
            <option value="18:00">18:00</option>
          </select>

          <label>How to reach me</label>
          <label className="inline-check"><input type="checkbox" checked={activeAlert.push} onChange={(e) => updateActiveField('push', e.target.checked)} /> Push notification</label>
          <label className="inline-check"><input type="checkbox" checked={activeAlert.email} onChange={(e) => updateActiveField('email', e.target.checked)} /> Email</label>
          <label className="inline-check"><input type="checkbox" checked={activeAlert.sms} onChange={(e) => updateActiveField('sms', e.target.checked)} /> SMS</label>
          <label className="inline-check"><input type="checkbox" checked={activeAlert.seasonOnly} onChange={(e) => updateActiveField('seasonOnly', e.target.checked)} /> Only during ragweed season (July–October)</label>
          <label className="inline-check"><input type="checkbox" checked={activeAlert.includeNo2} onChange={(e) => updateActiveField('includeNo2', e.target.checked)} /> Include NO₂ warnings</label>

          <div style={{ marginTop: 16, display: 'flex', gap: 8 }}>
            <button className="primary" onClick={() => showToast(`Alert settings saved for ${activeAlert.title} · ${activeAlert.place} (demo).`)}>Save alert</button>
            <button className="secondary" onClick={handleDelete}>Delete</button>
          </div>
          <p className="fine">This prototype saves settings locally in this session only; no real notifications are sent.</p>
        </div>
      </div>

      <div className="surface" style={{ marginTop: 18 }}>
        <strong>Recent alerts</strong>
        <div className="alert-feed-item" style={{ marginTop: 8 }}>
          <span>Risk rose to <b>High</b> near Militari–Chiajna &amp; Drumul Taberei. <em>(Example)</em></span>
          <span className="alert-time">Today, 07:15</span>
        </div>
        <div className="alert-feed-item">
          <span><b>NO₂ elevated</b> along Piața Unirii – Pasajul Basarab corridor during morning rush. <em>(Example)</em></span>
          <span className="alert-time">Today, 08:20</span>
        </div>
        <div className="alert-feed-item">
          <span>Risk returned to <b>Moderate</b> in Titan (Sector 3) after evening cool-down. <em>(Example)</em></span>
          <span className="alert-time">Yesterday, 19:40</span>
        </div>
      </div>
    </section>
  );
}