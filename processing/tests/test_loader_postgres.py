"""End-to-end loader test against a real PostGIS database.

Set ``SKYHALER_TEST_DATABASE_URL`` to enable it. The schema must already exist (run
``alembic upgrade head`` from ``backend/``); CI does this in the ``loader`` job.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pytest

from skyhaler_processing.config import load_config
from skyhaler_processing.loader import PeriodInput, get_database_url, run_loader

DATABASE_URL = os.getenv("SKYHALER_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="SKYHALER_TEST_DATABASE_URL is not set")


def _write_raster(path: Path, data: object, transform: object) -> None:
    rasterio = pytest.importorskip("rasterio")
    np = pytest.importorskip("numpy")

    array = np.asarray(data, dtype=np.float32)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=array.shape[0],
        width=array.shape[1],
        count=1,
        dtype="float32",
        crs="EPSG:32635",
        transform=transform,
    ) as dst:
        dst.write(array, 1)


def _period(tmp_path: Path) -> PeriodInput:
    np = pytest.importorskip("numpy")
    from rasterio.transform import from_origin

    transform = from_origin(420000.0, 4925000.0, 100.0, 100.0)
    score = tmp_path / "score.tif"
    no2 = tmp_path / "no2.tif"
    _write_raster(score, np.array([[0.2, 0.8], [0.4, 0.6]]), transform)
    _write_raster(no2, np.array([[0.001, 0.002], [0.003, 0.004]]), transform)
    return PeriodInput(
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 10),
        label="2025-07-01_2025-07-10",
        score_raster=score,
        no2_raster=no2,
    )


def _rows(sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    psycopg2 = pytest.importorskip("psycopg2")

    with psycopg2.connect(get_database_url(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


@pytest.mark.filterwarnings("ignore:risk thresholds")
def test_one_command_reloads_all_results_into_an_empty_db(tmp_path: Path):
    assert DATABASE_URL is not None
    cfg = load_config()
    cfg = cfg.model_copy(
        update={"risk": cfg.risk.model_copy(update={"thresholds": (0.33, 0.66)})}
    )
    period = _period(tmp_path)

    results = run_loader(
        [period],
        config=cfg,
        target_resolution_m=100.0,
        truncate=True,
        database_url=DATABASE_URL,
    )
    assert results == [(1, 4, 4)]

    assert _rows("SELECT count(*) FROM periods") == [(1,)]
    # The SQLAlchemy-style URL from .env/.env.example must reach psycopg2 intact.
    assert _rows("SELECT count(*) FROM risk_cells") == [(4,)]
    assert _rows("SELECT count(*) FROM no2_cells") == [(4,)]
    assert _rows("SELECT count(*) FROM model_runs WHERE version = 'v2'") == [(1,)]
    assert _rows("SELECT params->>'risk_formula' FROM model_runs WHERE version = 'v2'") == [
        ("multiplicative_amplifier",)
    ]

    # Geometry is stored as EPSG:4326 polygons that PostGIS considers valid.
    assert _rows(
        """
        SELECT count(*) FROM risk_cells
        WHERE ST_SRID(geom) = 4326
          AND GeometryType(geom) = 'POLYGON'
          AND ST_IsValid(geom)
        """
    ) == [(4,)]
    levels = _rows("SELECT DISTINCT risk_level FROM risk_cells ORDER BY risk_level")
    assert levels == [("high",), ("low",), ("medium",)]

    # Re-running without truncate replaces the period's cells instead of duplicating them.
    run_loader(
        [period],
        config=cfg,
        target_resolution_m=100.0,
        truncate=False,
        database_url=DATABASE_URL,
    )
    assert _rows("SELECT count(*) FROM risk_cells") == [(4,)]
    assert _rows("SELECT count(*) FROM no2_cells") == [(4,)]
    assert _rows("SELECT count(*) FROM periods") == [(1,)]

    # model_runs metadata follows the effective config instead of going stale.
    assert _rows("SELECT k FROM model_runs WHERE version = 'v2'") == [(cfg.risk.k,)]


@pytest.mark.filterwarnings("ignore:risk thresholds")
def test_cells_without_no2_store_null(tmp_path: Path):
    np = pytest.importorskip("numpy")
    from rasterio.transform import from_origin

    transform = from_origin(420000.0, 4925000.0, 100.0, 100.0)
    score = tmp_path / "score.tif"
    no2 = tmp_path / "no2.tif"
    _write_raster(score, np.array([[0.5, 0.6]]), transform)
    _write_raster(no2, np.array([[0.001, np.nan]]), transform)

    period = PeriodInput(
        start_date=date(2025, 7, 11),
        end_date=date(2025, 7, 20),
        label="2025-07-11_2025-07-20",
        score_raster=score,
        no2_raster=no2,
    )
    results = run_loader(
        [period],
        target_resolution_m=100.0,
        truncate=True,
        database_url=DATABASE_URL,
    )
    assert results == [(1, 2, 1)]

    rows = _rows(
        "SELECT ambrosia_score, no2_normalized, risk_value FROM risk_cells ORDER BY ambrosia_score"
    )
    # The cell without NO2 keeps risk = score and stores NULL, not 0.0.
    # Only one valid NO2 value -> percentile normalization maps it to 0.0.
    # rows[0] = score 0.5 (has NO2): no2_normalized = 0.0, risk = 0.5 * (1 + 0.5*0) = 0.5
    # rows[1] = score 0.6 (missing NO2): no2_normalized = NULL, risk = 0.6
    with_no2, without_no2 = rows
    assert with_no2[1] == pytest.approx(0.0)  # single valid value -> 0
    assert with_no2[2] == pytest.approx(0.5)  # 0.5 * (1 + 0.5 * 0)
    assert without_no2[1] is None  # missing NO2 stays NULL
    assert without_no2[2] == pytest.approx(0.6)  # risk = score, no amplification
