import { useEffect, useRef, useState } from 'react';
import * as maplibregl from 'maplibre-gl';
import { ESRI_SATELLITE_STYLE } from '../../data/bucharestData';

export default function ReportView({ selectedPoint, onReportSubmitted, showToast }) {
  const mapContainerRef = useRef(null);
  const mapRef = useRef(null);
  const markerRef = useRef(null);

  const [coords, setCoords] = useState({ lat: selectedPoint.lat, lng: selectedPoint.lng });
  const [address, setAddress] = useState(`${selectedPoint.lat.toFixed(5)},${selectedPoint.lng.toFixed(5)}`);
  const [plotType, setPlotType] = useState('Abandoned plot');
  const [notes, setNotes] = useState('');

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
      setCoords({ lat: p.lat, lng: p.lng });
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
      setCoords({ lat: +m[1], lng: +m[2] });
    }
  };

  const handleSubmit = () => {
    onReportSubmitted();
    setNotes('');
    showToast(`Demo report submitted (${plotType}). Thank you for helping map Bucharest!`);
  };

  return (
    <section className="view active" aria-label="Report a plot">
      <h1>Report a plot</h1>
      <p className="subtitle">Spotted tall, untended weeds in Bucharest? Drop a pin so the sector hall can check and mow before it seeds.</p>

      <div className="viewgrid">
        <div className="surface">
          <strong>Where is it?</strong>
          <input
            className="field"
            style={{ marginTop: 10 }}
            placeholder="Click or drag the map pin to specify the location"
            value={address}
            onChange={(e) => setAddress(e.target.value)}
            onBlur={handleAddressBlur}
          />
          <div className="reportmap" ref={mapContainerRef} />
          <div className="fine" style={{ marginTop: 8 }}>
            Pin: {coords.lat.toFixed(5)}, {coords.lng.toFixed(5)} · drag pin or click map to adjust
          </div>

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
          <p className="fine">Demo only: submission is captured locally and is not transmitted to Bucharest City Hall or Sector Halls.</p>
        </div>

        <div className="surface steps">
          <strong>What happens next</strong>
          <p><b>1. We match it to satellite data.</b><br />Your pin is compared against unmanaged vegetation signatures detected by Sentinel-2.</p>
          <p><b>2. A field check confirms the species.</b><br />Local inspectors verify whether the plot contains <em>Ambrosia artemisiifolia</em> before escalating.</p>
          <p><b>3. The sector hall is notified.</b><br />Confirmed plots are routed to the corresponding Bucharest Sector (1–6) dashboard.</p>
          <p><b>4. You see the status.</b><br />Track progress from Reported → Checked → Mowed before peak pollination.</p>
        </div>
      </div>
    </section>
  );
}