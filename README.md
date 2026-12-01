# skyhaler

## Spatial API (issue #19)

Run the backend with `uvicorn app.main:app --reload` from `backend/`. All endpoints are under
`/api/v1`:

| Endpoint | Description |
|----------|-------------|
| `GET /risk/periods` | Available periods (start/end dates, label) |
| `GET /risk/layers` | Available layers (`risk`, `no2`) |
| `GET /risk/?minx=&miny=&maxx=&maxy=&start_date=&end_date=&model_version=&limit=` | Risk cells as GeoJSON `FeatureCollection`, filtered by bbox + overlapping periods |
| `GET /risk/no2?minx=&miny=&maxx=&maxy=&start_date=&end_date=&limit=` | NO₂ cells as GeoJSON `FeatureCollection` |

Spatial filtering uses PostGIS `ST_MakeEnvelope`/`ST_Intersects`; geometry is serialized with
`ST_AsGeoJSON`. Responses are validated with Pydantic models. Tests: mock-based unit tests plus
`test_risk_postgis.py` (enabled with `SKYHALER_TEST_DATABASE_URL`) assert the endpoints return
real PostGIS rows.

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
    score.tif            # Ambrosia score raster (0..1)
    no2.tif              # TROPOMI NO2 (mol/m2)
    no2_normalized.tif   # Optional: pre-normalized NO2 (0..1)
    risk.tif             # Optional, ignored: pre-computed with the old formula
```

### Key flags

- `--resolution`: target cell size in metres in `EPSG:32635` (default: `risk.resolution_m` from
  `processing/config.yaml`; pass `0` for native resolution). Cells are snapped to a shared grid, so
  periods line up cell for cell.
- `--truncate` / `--reset`: truncate `risk_cells`, `no2_cells`, and `periods` before loading.
- `--model-version`: model version stored in `model_runs` and `risk_cells` (default: `v2`). Reusing a
  version that was computed with a different `risk_formula` raises instead of overwriting it.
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
