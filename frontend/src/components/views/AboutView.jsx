import { useEffect, useState } from 'react';
import { getModelMetrics } from '../../api';

function formatResolution(meters) {
  if (meters >= 1000) {
    const km = (meters / 1000).toFixed(1);
    return `~${km} km`;
  }
  return `${meters} m`;
}

function formatThresholdRanges(thresholds = [], levels = []) {
  if (thresholds.length < 2 || levels.length < 3) return [];
  const [t1, t2] = thresholds;
  return [
    { level: levels[0], range: `< ${t1}` },
    { level: levels[1], range: `${t1} – ${t2}` },
    { level: levels[2], range: `≥ ${t2}` },
  ];
}

export default function AboutView() {
  const [metrics, setMetrics] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;

    async function load() {
      setLoading(true);
      setError(false);
      try {
        const data = await getModelMetrics();
        if (active) setMetrics(data);
      } catch {
        if (active) setError(true);
      } finally {
        if (active) setLoading(false);
      }
    }

    load();
    return () => {
      active = false;
    };
  }, []);

  const ranges = metrics
    ? formatThresholdRanges(metrics.formula?.thresholds, metrics.formula?.levels)
    : [];

  return (
    <section className="view active" aria-label="About Skyhaler">
      <h1>About Skyhaler</h1>
      <p className="subtitle">
        Satellite-based ragweed (Ambrosia) and NO₂ risk mapping for Bucharest.
      </p>

      {/* Cele 3 carduri introductive */}
      <div className="aboutgrid">
        <div className="surface">
          <b>Multi-sensor Earth Observation</b>
          <p>
            Combines optical vegetation indices (Sentinel-2) with radar
            backscatter (Sentinel-1) on a 100 m risk grid.
          </p>
        </div>
        <div className="surface">
          <b>Air-quality amplification</b>
          <p>
            Tropospheric NO₂ from Sentinel-5P scales the baseline ragweed score
            where air pollution compounds respiratory risk.
          </p>
        </div>
        <div className="surface">
          <b>Transparent validation</b>
          <p>
            Model parameters, coverage, and accuracy metrics are loaded directly
            from the Skyhaler API.
          </p>
        </div>
      </div>

      {/* Stările de încărcare / eroare */}
      {loading && (
        <div className="surface metrics-status">
          Loading model metrics…
        </div>
      )}

      {!loading && error && (
        <div className="surface metrics-status metrics-error">
          API is not responding
        </div>
      )}

      {/* Conținutul dinamic din API */}
      {!loading && !error && metrics && (
        <>
          {/* 1. Surse și rezoluții */}
          <div className="surface metrics-section">
            <div className="metrics-header">
              <b>Sources &amp; resolutions</b>
              <span className="metrics-badge">
                {metrics.model_version}
              </span>
            </div>

            {metrics.coverage && (
              <p className="metrics-meta">
                Coverage: {metrics.coverage.start_date} – {metrics.coverage.end_date}{' '}
                ({metrics.coverage.periods} periods ·{' '}
                {metrics.coverage.risk_cells != null
                  ? metrics.coverage.risk_cells.toLocaleString()
                  : '-'}{' '}
                risk cells)
              </p>
            )}

            <div className="table-wrap">
              <table className="metrics-table">
                <thead>
                  <tr>
                    <th>Source</th>
                    <th>Resolution</th>
                    <th>Role</th>
                  </tr>
                </thead>
                <tbody>
                  {metrics.sources?.map((src) => (
                    <tr key={src.id}>
                      <td>{src.name}</td>
                      <td>{formatResolution(src.resolution_m)}</td>
                      <td>{src.role}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* 2. Formula riscului */}
          {metrics.formula && (
            <div className="surface metrics-section">
              <b>Risk formula</b>
              <div className="formula-box">
                <code>{metrics.formula.expression}</code>
              </div>
              <p className="metrics-meta">
                Amplification factor <code>k = {metrics.formula.k}</code>
              </p>
              {ranges.length > 0 && (
                <div className="threshold-pills">
                  {ranges.map((item) => (
                    <span key={item.level} className={`threshold-pill level-${item.level}`}>
                      <strong>{item.level}</strong>: {item.range}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 3. Acuratețea modelului (AUC & Boyce) */}
          <div className="metrics-section">
            <div className="metrics-cards">
              <div className="surface metric-card">
                <span className="metric-label">ROC AUC</span>
                {metrics.validation ? (
                  <>
                    <div className="metric-value">
                      {metrics.validation.auc != null
                        ? metrics.validation.auc.toFixed(2)
                        : '-'}
                    </div>
                    <div className="metric-sub">
                      {metrics.validation.n_presence ?? '-'} presence cells ·{' '}
                      {metrics.validation.n_background != null
                        ? metrics.validation.n_background.toLocaleString()
                        : '-'}{' '}
                      background
                    </div>
                  </>
                ) : (
                  <div className="metric-pending">Validation has not run yet</div>
                )}
              </div>

              <div className="surface metric-card">
                <span className="metric-label">Boyce Index</span>
                {metrics.validation ? (
                  <>
                    <div className="metric-value">
                      {metrics.validation.boyce != null
                        ? metrics.validation.boyce.toFixed(2)
                        : '-'}
                    </div>
                    <div className="metric-sub">
                      {metrics.validation.n_presence ?? '-'} presence cells · evaluated{' '}
                      {metrics.validation.evaluated_at ?? '-'}
                    </div>
                  </>
                ) : (
                  <div className="metric-pending">Validation has not run yet</div>
                )}
              </div>
            </div>
          </div>

          {/* 4. Limitări */}
          {metrics.limitations?.length > 0 && (
            <div className="surface metrics-section">
              <b>Limitations</b>
              <ul className="limitations-list">
                {metrics.limitations.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}
