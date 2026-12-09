# skyhaler

## Run locally

Requirements: [Docker Desktop](https://www.docker.com/products/docker-desktop/).

1. Get the two database dumps from the team's private Drive folder and put them in `data/db/`
   (see [`data/db/README.md`](data/db/README.md)); never commit them.
2. From the repo root:

   ```bash
   docker compose up --build
   ```

   The first start restores both dumps (a minute or two); the `db` logs print the number of
   `risk_cells` per `model_version` for each database.
3. Open <http://localhost:8080> and check that the model shown at the bottom of the page is
   `rf-v2`.

- Switch to the `rules-v1` model: `SKYHALER_DB=skyhaler docker compose up`
- Reset everything (deletes the database volume, the dumps are restored again on next start):
  `docker compose down -v`
- Already had a `db` volume from before this setup? Run `docker compose down -v` once, otherwise
  the restore is skipped and the `skyhaler_rf` database does not exist.
- Ports can be changed in `.env`: `FRONTEND_PORT` (8080), `BACKEND_PORT` (8000),
  `POSTGRES_PORT` (5432).

### Development without Docker for the app

Keep only the database in Docker (`docker compose up db`) and run the app locally.

Backend (from `backend/`, Python 3.11) needs **both** installs, FastAPI and uvicorn come from
`pyproject.toml`:

```bash
pip install -r requirements.txt
pip install -e ".[dev]"
export DATABASE_URL=postgresql+psycopg2://skyhaler:skyhaler@localhost:5432/skyhaler_rf
python -m uvicorn app.main:app --reload --reload-dir app
```

Frontend (from `frontend/`): `npm ci && npm run dev`; Vite proxies `/api` to
`http://localhost:8000`.

## Spatial API (issues #19, #20)

Run the backend with `uvicorn app.main:app --reload` from `backend/`. All endpoints are under
`/api/v1`:

| Endpoint                                                             | Description                                                                               |
| -------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| `GET /risk/periods`                                                  | Available periods: `id`, `start_date`, `end_date`, `label`, `kind` (`decade` or `season`) |
| `GET /risk/layers`                                                   | Available layers (`risk`, `no2`)                                                          |
| `GET /risk?minx=&miny=&maxx=&maxy=&period_id=&model_version=&limit=` | Risk cells as GeoJSON `FeatureCollection`, highest `risk_value` first                     |
| `GET /risk/no2?minx=&miny=&maxx=&maxy=&period_id=&limit=`            | NO₂ cells as GeoJSON `FeatureCollection`, highest `no2_mol_m2` first                      |
| `GET /risk/point?lon=&lat=&period_id=&model_version=`                | Risk at a point: level, value, scores and distance to the nearest high-risk cell          |
| `GET /model/metrics?model_version=`                                  | Model card for the "About the data" panel (#25): formula, sources, validation             |

`minx`/`miny`/`maxx`/`maxy` are required and define the bounding box. Spatial filtering uses
PostGIS `ST_MakeEnvelope`/`ST_Intersects`; geometry is serialized with `ST_AsGeoJSON`.

**Model metrics.** `/model/metrics` describes one model version (default: the most recently
created `model_runs` row): `formula` (name, expression, `k`, thresholds, levels), `sources`
(Sentinel-2/1/5P and the risk grid, with resolutions in meters), `coverage` (periods, date range
and number of risk cells loaded for the version), `validation` (AUC, Boyce, presence/background
counts; `null` until `processing/scripts/validate_score.py --store-db` has run) and
`limitations` (strings, always ending with "Not medical advice."). An unknown version, or an
empty `model_runs` table, returns `404`. The response shape is the contract used by the
frontend's About panel: change both together.

**Point lookup.** `/risk/point` returns the cell covering `lon`/`lat` plus
`nearest_high_risk_m`, the distance in meters to the nearest `risk_level = "high"` cell in the
same period. In date-range mode the cell with the highest `risk_value` among the matching
periods is returned, and `nearest_high_risk_m` is measured within that cell's period (see the
returned `period_id`). Map views should pass `period_id` so the period is explicit. It uses the
same period rules as `/risk` (`period_id` or a date range, one of them required). Two cases are
normal and return no error: a point that no cell covers returns `404` (`no risk cell at this
point`), and `nearest_high_risk_m` is `null` when the selected period has no high-risk cell.
`nearest_high_risk_m = 0` means the point is inside a high-risk cell, so the frontend should show
"you are in a high-risk zone" rather than "0 m to a risk zone". `ST_Intersects` is used rather
than `ST_Contains`, so a point exactly on an edge between two cells resolves to the higher-risk
neighbour instead of 404. The distance query takes KNN candidates from the geometry GiST index,
then uses the tightest exact candidate distance as an upper bound and a `ST_DWithin` query to
collect every cell that could be closer, so it does not scan and sort every high-risk cell.
`model_version` filters the covering cell; the distance is always measured within the returned
cell's model version, so `risk_level`, `model_version` and `nearest_high_risk_m` describe the
same model run.

**Choosing the time.** `period_id` selects exactly one period and is what the map should use.
Alternatively, `start_date`/`end_date` select every period overlapping the range, so one range can
return several periods (a decade and the season containing it) — useful for time-series charts but
not for a single map frame. The two modes are mutually exclusive and one of them is required:
passing both, or neither, returns `422`. An inverted range (`start_date` after `end_date`) also
returns `422`. `kind` is `"season"` when a period spans more than 11 days, otherwise `"decade"`.

**Ordering and truncation.** Results are ordered by descending value (`risk_value` for `/risk`,
`no2_mol_m2` for `/no2`) with `id` as a stable tie-breaker. The repository fetches `limit + 1` rows,
so `truncated: true` means more cells matched than were returned and the response holds only the
highest-ranked `limit` of them.

**Truncation policy.** A whole-city view is ~26k cells on the 100 m grid if the loader
clips to the city limit, or ~48k cells if it fills the whole rectangle framing it (the
loader writes the raster's full extent — GEE clipping produces a rectangular raster, not
an AOI polygon clip). The default `limit` is `50000`: the complete Bucharest map arrives
in a single request either way. Measured against a 220×220 stand-in (48,400 cells):

| Cells                 | GeoJSON | gzipped | server time | peak memory |
| --------------------- | ------- | ------- | ----------- | ----------- |
| ~26k (city bbox)      | 7.4 MB  | 650 KB  | 2.1 s       | 95 MB       |
| ~48k (full rectangle) | 14 MB   | 1.2 MB  | 2.4 s       | 176 MB      |

Anything larger (a regional bbox) is cut to the highest-ranked `limit` cells and flagged
with `truncated: true`; `limit` is capped at `50000`. When `truncated` is true the
frontend must tell the user it is showing the top N cells and ask them to zoom in, rather
than rendering an incomplete map as if it were complete. Raising the limit further only
inflates the payload (tens of thousands of polygons), and rejecting large bboxes with
`422` would block the primary city-wide view — vector tiles are the follow-up that removes
the trade-off.

**Production cost (#49).** The endpoints are synchronous, so a city-wide request holds a
threadpool worker while it is built. The table above was measured when every feature went through
`json.loads` + a Pydantic model (~176 MB at ~48k cells). Two mitigations are in place:

- **GeoJSON built in PostgreSQL.** Each feature is assembled by `json_build_object` +
  `ST_AsGeoJSON` and returned as JSON text; the API only joins the strings into the
  `FeatureCollection` and returns them as one `Response`, skipping `json.loads` and Pydantic
  re-serialization. The response shape is unchanged and still documented by the response models.
- **Response cache.** `/risk` and `/risk/no2` responses are cached in memory per
  `(bbox, period_id or date range, model_version, limit)`. Before each lookup the API reads a
  cheap fingerprint of the cell tables (`max(id)` and the relfilenode of `risk_cells`, `no2_cells`
  and `periods`); a loader run changes it (DELETE + INSERT gives new ids, TRUNCATE a new
  relfilenode), so the whole cache is dropped and the next request sees the new cells. The TTL is
  a backstop. The `X-Cache` header is `HIT`, `MISS` or `BYPASS` (cache disabled, or the fingerprint
  could not be read, in which case the response is built fresh). The cache is per worker process
  and is configured in `backend/.env`:
  - `RESPONSE_CACHE_TTL_SECONDS` (default `600`; `0` disables the cache)
  - `RESPONSE_CACHE_MAX_MB` (default `256`; least recently used entries are evicted first)

Vector tiles (`ST_AsMVT`) remain the long-term answer for larger areas.

**NO₂ resolution.** NO₂ cells are stored on the grid of the exported Sentinel-5P product: the
0.01° Level-3 grid (~1.1 km), one polygon per grid cell. This grid is not the instrument's
resolution: the TROPOMI ground pixel is about 3.5 × 5.5 km and the L3 product is already regridded,
so neighbouring cells are not independent measurements. "Native" in the code means this L3 grid,
as opposed to the 100 m risk grid. Cells are kept whole, never cut to the study area: a cell is
stored only if it overlaps the risk grid extent with a positive area (exact test in the metric
CRS; cells that only touch its edge are dropped), so the 10 km export buffer never reaches the
database. Risk cells stay on the 100 m grid and take
`no2_normalized` from the pixel that covers them; both layers use the same normalisation bounds,
so the NO₂ legend matches the value used in the risk formula. An NO₂ raster at least as fine
as the risk grid is still aggregated onto it. Responses are ordered by `no2_mol_m2` descending.
After deploying this change, re-run the loader for every period: cells loaded earlier stay on the
100 m grid until their period is reloaded.

Pydantic models document the responses (`/docs`); the GeoJSON endpoints return pre-built JSON
instead of validating each feature. Tests: mock-based unit tests plus
`test_risk_postgis.py` (enabled with `SKYHALER_TEST_DATABASE_URL`) assert the endpoints return
real PostGIS rows.

The integration tests truncate the tables they use, so they refuse to run against a database whose
name does not end in `_test` (this keeps a test run from wiping the development database):

```bash
docker exec skyhaler-db createdb -U skyhaler skyhaler_test   # once
cd backend
DATABASE_URL=postgresql+psycopg2://skyhaler:skyhaler@localhost:5432/skyhaler_test alembic upgrade head
SKYHALER_TEST_DATABASE_URL=postgresql+psycopg2://skyhaler:skyhaler@localhost:5432/skyhaler_test \
  python -m pytest tests/test_risk_postgis.py
```

## Loading results into PostGIS

Install the processing loader dependencies:

```bash
pip install -e "./processing[loader]"
```

Start PostGIS (`docker compose up -d db`) and apply the schema once (`cd backend && alembic upgrade head`).
Then reload every period in a single command:

```bash
python processing/scripts/load_results.py --data-dir data/results --truncate
```

Or using a YAML/JSON manifest:

```bash
python processing/scripts/load_results.py --manifest data/results/manifest.yaml --truncate
```

The whole run (truncate + all periods) is one transaction: if any raster fails, the database is
left untouched. Re-running without `--truncate` replaces the matching period's cells instead of
duplicating them.

### Expected `--data-dir` layout

```text
data/results/
  2025-07-01_2025-07-10/
    score.tif            # Ambrosia score raster (0..1): model output or the rule-based fallback
    no2.tif              # TROPOMI NO2 (mol/m2)
    no2_normalized.tif   # Optional: pre-normalized NO2 (0..1)
    risk.tif             # Optional, ignored: pre-computed with the old formula
```

### Key flags

- `--resolution`: target cell size in metres in `EPSG:32635` (default: `risk.resolution_m` from
  `processing/config.yaml`; pass `0` for native resolution). Cells are snapped to a shared grid, so
  periods line up cell for cell.
- `--truncate` / `--reset`: truncate `risk_cells`, `no2_cells`, and `periods` before loading.
- `--model-version`: model version stored in `model_runs` and `risk_cells` (default: `v2`;
  `rules-v1` for the rule-based fallback score of `processing/scripts/compute_ambrosia_score.py`).
  Reusing a version that was computed with a different `risk_formula` raises instead of
  overwriting it.
- `--database-url`: override `DATABASE_URL` (defaults to `.env` / `POSTGRES_*`). Both
  `postgresql://` and SQLAlchemy's `postgresql+psycopg2://` are accepted.

NO2 is scaled to 0..1 with `sentinel5p.normalise_percentiles` from `config.yaml`
(`[5, 95]`), falling back to the computed scaling where an optional `no2_normalized.tif` has gaps.
The Drive export fill value `-9999` is masked for every input raster.

Risk is `score * (1 + k * no2_norm)` with `k = risk.k`, so it lies in `[0, 1 + k]`; NO2 only
amplifies an existing pollen score and a cell with no ambrosia has no risk. Cells without valid
NO2 keep `risk = score` and store `no2_normalized = NULL`. A pre-computed `risk.tif` is ignored
(it used the old formula) and only triggers a warning. The class breaks in `config.yaml` were
calibrated for the old additive formula; `scripts/suggest_thresholds.py` proposes new ones from
the p50/p75/p90/p95 of `risk_value` for cells with `ambrosia_score > 0`.

### Verification

The loader is covered by unit tests and by an end-to-end test that migrates an empty PostGIS
database and reloads results:

```bash
cd processing
pytest -v
# with a PostGIS database available:
SKYHALER_TEST_DATABASE_URL=postgresql://skyhaler:skyhaler@localhost:5432/skyhaler \
  pytest tests/test_loader_postgres.py -v
```
