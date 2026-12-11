import { useEffect, useRef, useState } from 'react';
import * as maplibregl from 'maplibre-gl';
import { ESRI_SATELLITE_STYLE } from '../../data/bucharestData';
import { createReport, getToken } from '../../utils/auth';

export default function ReportView({ selectedPoint, onReportSubmitted, showToast }) {
  const mapContainerRef = useRef(null);
  const mapRef = useRef(null);
  const markerRef = useRef(null);

  const [address, setAddress] = useState(`${selectedPoint.lat.toFixed(5)},${selectedPoint.lng.toFixed(5)}`);
  const [plotType, setPlotType] = useState('Abandoned plot');
  const [notes, setNotes] = useState('');
  const [infoOpen, setInfoOpen] = useState(false);
  const infoWrapRef = useRef(null);

  useEffect(() => {
    if (!infoOpen) return undefined;
    const handleOutside = (e) => {
      if (infoWrapRef.current && !infoWrapRef.current.contains(e.target)) {
        setInfoOpen(false);
      }
    };
    const handleKey = (e) => {
      if (e.key === 'Escape') setInfoOpen(false);
    };
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('keydown', handleKey);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('keydown', handleKey);
    };
  }, [infoOpen]);

  useEffect(() => {
    const pt = [selectedPoint.lng, selectedPoint.lat];
    const map = new maplibregl.Map({
      container: mapContainerRef.current,
      style: ESRI_SATELLITE_STYLE,
      center: pt,
      zoom: 13,
      maxZoom: 17.5,
      dragRotate: false,
      pitchWithRotate: false,
      touchPitch: false,
      maxPitch: 0,
    });
    map.touchZoomRotate.disableRotation();
    map.keyboard.disableRotation();
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-left');

    const marker = new maplibregl.Marker({ draggable: true }).setLngLat(pt).addTo(map);

    const syncFromMarker = () => {
      const p = marker.getLngLat();
      setAddress(`${p.lat.toFixed(5)},${p.lng.toFixed(5)}`);
    };

    marker.on('dragend', syncFromMarker);
    map.on('click', (e) => {
      marker.setLngLat(e.lngLat);
      syncFromMarker();
    });

    mapRef.current = map;
    markerRef.current = marker;

    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, []);

  const handleAddressBlur = () => {
    const m = address.match(/(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)/);
    if (m && mapRef.current && markerRef.current) {
      const lngLat = [+m[2], +m[1]];
      markerRef.current.setLngLat(lngLat);
      mapRef.current.flyTo({ center: lngLat, zoom: 14 });
    }
  };

  const handleSubmit = async () => {
    // The pin is the source of truth: clicks, drags and typed coordinates (on blur) all move it.
    const pin = markerRef.current?.getLngLat();
    if (!pin) {
      showToast('Place the pin on the map first.');
      return;
    }
    try {
      await createReport(
        { lat: pin.lat, lng: pin.lng, plot_type: plotType, notes: notes.trim() || null },
        getToken()
      );
      onReportSubmitted();
      setNotes('');
      showToast(`Report submitted (${plotType}). Thank you for helping map Bucharest!`);
    } catch (err) {
      showToast(`Could not submit the report: ${err.message}`);
    }
  };

  return (
    <section className="view active" aria-label="Report a plot">
      <div className="report-wrap">
        <h1>Report a plot</h1>

        <div className="surface report-card">
          <div className="report-card-head">
            <strong>Where is it?</strong>
            <div className="report-info-wrap" ref={infoWrapRef}>
              <button
                type="button"
                className={`report-info-btn ${infoOpen ? 'active' : ''}`}
                aria-label="What happens next"
                aria-expanded={infoOpen}
                title="What happens next"
                onClick={() => setInfoOpen((o) => !o)}
              >
                i
              </button>
              {infoOpen && (
                <div className="report-info-popover" role="dialog" aria-label="What happens next">
                  <strong>What happens next</strong>
                  <p><b>1. We match it to satellite data.</b></p>
                  <p><b>2. A field check confirms the species.</b></p>
                  <p><b>3. The sector hall is notified.</b></p>
                  <p><b>4. You see the status.</b></p>
                </div>
              )}
            </div>
          </div>
          <input
            className="field"
            style={{ marginTop: 10 }}
            placeholder="Click or drag the map pin to specify the location"
            value={address}
            onChange={(e) => setAddress(e.target.value)}
            onBlur={handleAddressBlur}
          />
          <div className="reportmap" ref={mapContainerRef} />

          <label htmlFor="plotType">What kind of place?</label>
          <select id="plotType" className="field" value={plotType} onChange={(e) => setPlotType(e.target.value)}>
            <option>Abandoned plot</option>
            <option>Unmanaged field</option>
            <option>Roadside or rail edge</option>
            <option>Construction site</option>
          </select>

          <label htmlFor="plotPhoto">Photo (optional)</label>
          <input id="plotPhoto" type="file" accept="image/*" style={{ fontSize: 12, color: 'var(--text-secondary)' }} />

          <label htmlFor="plotNotes">Notes (optional)</label>
          <textarea
            id="plotNotes"
            className="field"
            rows={3}
            placeholder="Landmark, street corner, or approximate size for a field inspection..."
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
          />

          <button className="primary" style={{ marginTop: 14 }} onClick={handleSubmit}>Submit report</button>
        </div>
      </div>
    </section>
  );
}