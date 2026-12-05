export default function AboutView() {
  return (
    <section className="view active" aria-label="About the data">
      <h1>About the data</h1>
      <p className="subtitle">Where each layer comes from, and how real feeds plug into Skyhaler.</p>

      <div className="aboutgrid">
        <div className="surface">
          <b>Sentinel-2</b>
          <p>Multispectral satellite imagery provides vegetation clues and highlights potential unmanaged vacant plots across Bucharest&apos;s peri-urban ring, not definitive proof of ragweed.</p>
        </div>
        <div className="surface">
          <b>Sentinel-5P</b>
          <p>Atmospheric TROPOMI observations support broader-scale nitrogen dioxide (NO₂) air quality estimates over major urban traffic corridors and intersections.</p>
        </div>
        <div className="surface">
          <b>Citizen reports</b>
          <p>Community pins submitted by Bucharest residents highlight untended lots to inspect, with on-site field verification required before municipal mowing.</p>
        </div>
      </div>

      <div className="surface" style={{ marginTop: 18 }}>
        <b>How a risk level is made</b>
        <p style={{ fontSize: 13, lineHeight: 1.7, color: 'var(--text-secondary)', margin: '10px 0 0' }}>
          1. <b style={{ color: 'var(--text-primary)' }}>Detect likely source areas</b> from Sentinel-2 vegetation indices and vacant-lot boundaries.<br />
          2. <b style={{ color: 'var(--text-primary)' }}>Confirm species</b> with citizen reports and sector hall field checks.<br />
          3. <b style={{ color: 'var(--text-primary)' }}>Combine proximity and season</b> into an intuitive Low, Moderate, High, or Very high local risk level.
        </p>
      </div>

      <div className="surface" style={{ marginTop: 18 }}>
        <b>Real vs. Live data mode</b>
        <p style={{ fontSize: 13, lineHeight: 1.65, color: 'var(--text-secondary)', margin: '10px 0 0' }}>
          Use the bottom-left toggle button to switch between <b style={{ color: 'var(--text-primary)' }}>Real data</b> (Bucharest historical/period snapshots) and <b style={{ color: 'var(--text-primary)' }}>Live data</b> (empty by default until connected via <code>window.SkyhalerAPI.setRealData(...)</code>). Displayed risk levels and air quality indicators do not constitute medical advice.
        </p>
      </div>
    </section>
  );
}