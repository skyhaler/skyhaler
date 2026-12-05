import { MOCK_METRICS } from './mockMetrics';

// Pentru testare locală fără backend:
// null = apelează API-ul real | 'full' = JSON complet | 'no-validation' = validation: null | 'error' = eroare de rețea
const MOCK_MODE = 'full';

export async function getModelMetrics(version) {
  if (MOCK_MODE === 'error') {
    throw new Error('Network error (mock)');
  }
  if (MOCK_MODE === 'no-validation') {
    return { ...MOCK_METRICS, validation: null };
  }
  if (MOCK_MODE === 'full') {
    return MOCK_METRICS;
  }

  const query = version ? `?version=${encodeURIComponent(version)}` : '';
  const response = await fetch(`/api/v1/model/metrics${query}`);

  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }

  return response.json();
}
