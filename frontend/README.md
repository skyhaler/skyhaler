# Skyhaler frontend

React + Vite single-page app with a MapLibre GL JS map of pollen risk and NO₂ for Bucharest.
It reads everything from the backend under `/api/v1`.

- Development: `npm ci && npm run dev` (Vite on <http://localhost:5173>, `/api` proxied to the
  backend on `http://localhost:8000`).
- Production build: `npm run build` writes `dist/`.
- Docker: the `frontend` service builds `dist/` and serves it with nginx, which proxies `/api/`
  to the `backend` container (see `Dockerfile` and `nginx.conf`). Run the whole app from the repo
  root with `docker compose up --build`.
- Lint: `npm run lint`.
