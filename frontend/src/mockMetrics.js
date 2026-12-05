export const MOCK_METRICS = {
  model_version: 'rules-v1',
  created_at: '2026-12-05T16:00:00Z',
  formula: {
    name: 'multiplicative_amplifier',
    expression: 'risk = score × (1 + k · NO2_norm)',
    k: 0.5,
    thresholds: [0.33, 0.66],
    levels: ['low', 'medium', 'high'],
  },
  sources: [
    { id: 's2', name: 'Sentinel-2', resolution_m: 10, role: 'vegetation indices' },
    { id: 's1', name: 'Sentinel-1', resolution_m: 10, role: 'radar backscatter' },
    { id: 's5p', name: 'Sentinel-5P', resolution_m: 1100, role: 'NO2' },
    { id: 'grid', name: 'Risk grid', resolution_m: 100, role: 'output cells' },
  ],
  coverage: {
    periods: 9,
    start_date: '2023-07-01',
    end_date: '2023-09-30',
    risk_cells: 23000,
  },
  validation: {
    auc: 0.71,
    boyce: 0.84,
    n_presence: 42,
    n_background: 22000,
    points_source: 'ragweed_pts',
    evaluated_at: '2026-12-06',
  },
  limitations: [
    'Validation points are from 2025–2026; the map is for 2023.',
    'Not medical advice.',
  ],
};
