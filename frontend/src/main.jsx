import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { setWorkerUrl } from 'maplibre-gl';
import maplibreWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url';
import 'maplibre-gl/dist/maplibre-gl.css';
import './index.css';
import App from './App.jsx';

// MapLibre v6 finds its web worker next to its own module file. After `vite build` that file is
// not copied into dist/, so GeoJSON layers never render. Point MapLibre at the bundled copy.
setWorkerUrl(maplibreWorkerUrl);

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>
);