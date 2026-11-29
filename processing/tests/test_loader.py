"""Tests for skyhaler_processing.loader and scripts.load_results."""

from __future__ import annotations

import sys
import types
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

from skyhaler_processing.config import load_config
from skyhaler_processing.loader import (
    CellGridResult,
    PeriodInput,
    classify_risk,
    compute_target_grid,
    discover_periods_from_dir,
    discover_periods_from_manifest,
    get_database_url,
    load_period_to_db,
    normalize_array,
    read_and_align_rasters,
    run_loader,
    truncate_tables,
)


def test_classify_risk():
    assert classify_risk(0.1, (0.33, 0.66)) == "low"
    assert classify_risk(0.33, (0.33, 0.66)) == "medium"
    assert classify_risk(0.5, (0.33, 0.66)) == "medium"
    assert classify_risk(0.66, (0.33, 0.66)) == "high"
    assert classify_risk(0.95, (0.33, 0.66)) == "high"


def test_get_database_url_override():
    url = "postgresql://u:p@db:5432/custom"
    assert get_database_url(url) == url


def test_get_database_url_strips_sqlalchemy_driver():
    url = "postgresql+psycopg2://u:p@db:5432/custom?sslmode=disable"
    assert get_database_url(url) == "postgresql://u:p@db:5432/custom?sslmode=disable"


def test_get_database_url_from_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://envuser:envpass@localhost:5432/envdb")
    assert get_database_url() == "postgresql://envuser:envpass@localhost:5432/envdb"


def test_get_database_url_from_env_with_sqlalchemy_driver(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://envuser:envpass@localhost:5432/envdb")
    assert get_database_url() == "postgresql://envuser:envpass@localhost:5432/envdb"


def test_normalize_array_uses_percentiles_not_minmax():
    np = pytest.importorskip("numpy")
    values = np.array([*range(100), 10_000], dtype=np.float64)
    mask = np.isfinite(values)

    out = normalize_array(values, mask, (5.0, 95.0))

    assert out.min() == pytest.approx(0.0)
    assert out.max() == pytest.approx(1.0)
    assert out[50] == pytest.approx(0.506, abs=0.02)  # min-max would give ~0.005
    assert out[100] == pytest.approx(1.0)


def test_normalize_array_constant_is_zero():
    np = pytest.importorskip("numpy")
    values = np.full(4, 3.0)
    out = normalize_array(values, np.ones(4, dtype=bool), (5.0, 95.0))
    assert not out.any()


def test_compute_target_grid_is_snapped_and_stable():
    transform, width, height = compute_target_grid(
        "EPSG:4326", (26.0, 44.4, 26.05, 44.45), 100, 100, "EPSG:32635", 100.0
    )
    assert transform.a == pytest.approx(100.0)
    assert transform.e == pytest.approx(-100.0)
    assert transform.c % 100.0 == pytest.approx(0.0, abs=1e-6)
    assert transform.f % 100.0 == pytest.approx(0.0, abs=1e-6)
    assert width > 0 and height > 0

    # A slightly different source extent must keep the same cell lattice.
    other, _, _ = compute_target_grid(
        "EPSG:4326", (26.0001, 44.4001, 26.0499, 44.4499), 100, 100, "EPSG:32635", 100.0
    )
    assert other.c == pytest.approx(transform.c)
    assert other.f == pytest.approx(transform.f)


def test_discover_periods_from_manifest(tmp_path: Path):
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(
        yaml.safe_dump(
            {
                "periods": [
                    {
                        "start_date": "2025-07-01",
                        "end_date": "2025-07-10",
                        "label": "2025-07-01_2025-07-10",
                        "score_raster": "p1/score.tif",
                        "no2_raster": "p1/no2.tif",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    periods = discover_periods_from_manifest(manifest)
    assert len(periods) == 1
    assert periods[0].start_date == date(2025, 7, 1)
    assert periods[0].end_date == date(2025, 7, 10)
    assert periods[0].score_raster == tmp_path / "p1" / "score.tif"
    assert periods[0].no2_raster == tmp_path / "p1" / "no2.tif"


def test_discover_periods_from_dir(tmp_path: Path):
    p_dir = tmp_path / "2025-07-01_2025-07-10"
    p_dir.mkdir()
    (p_dir / "score.tif").write_bytes(b"")
    (p_dir / "no2.tif").write_bytes(b"")

    cfg = load_config()
    periods = discover_periods_from_dir(tmp_path, cfg)
    assert len(periods) == 1
    assert periods[0].label == "2025-07-01_2025-07-10"
    assert periods[0].start_date == date(2025, 7, 1)
    assert periods[0].end_date == date(2025, 7, 10)


def test_discover_periods_from_dir_rejects_incomplete_period(tmp_path: Path):
    p_dir = tmp_path / "2025-07-01_2025-07-10"
    p_dir.mkdir()
    (p_dir / "score.tif").write_bytes(b"")

    cfg = load_config()
    with pytest.raises(ValueError, match="missing no2.tif"):
        discover_periods_from_dir(tmp_path, cfg)


def test_discover_periods_from_dir_skips_non_period_dirs(tmp_path: Path):
    (tmp_path / "quicklook").mkdir()
    assert discover_periods_from_dir(tmp_path, load_config()) == []


def test_load_period_to_db_and_truncate():
    cur = MagicMock()
    cur.fetchone.side_effect = [None, (42,)]
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur

    truncate_tables(conn)
    assert any("TRUNCATE TABLE" in str(c.args[0]) for c in cur.execute.call_args_list)
    conn.commit.assert_not_called()

    period = PeriodInput(
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 10),
        label="2025-07-01_2025-07-10",
        score_raster=Path("score.tif"),
        no2_raster=Path("no2.tif"),
    )
    cells = CellGridResult(
        risk_rows=[
            (
                "SRID=4326;POLYGON((26.0 44.4, 26.1 44.4, 26.1 44.5, 26.0 44.5, 26.0 44.4))",
                0.4,
                0.2,
                0.5,
                "medium",
            )
        ],
        no2_rows=[
            (
                "SRID=4326;POLYGON((26.0 44.4, 26.1 44.4, 26.1 44.5, 26.0 44.5, 26.0 44.4))",
                0.0001,
                0.2,
            )
        ],
    )
    pid, n_risk, n_no2 = load_period_to_db(conn, period, cells, model_version="v1", k=0.5)
    assert pid == 42
    assert n_risk == 1
    assert n_no2 == 1
    assert cur.copy_expert.call_count == 2
    conn.commit.assert_not_called()

    # load_period_to_db no longer touches model_runs (handled by run_loader)
    assert not any("model_runs" in str(call.args[0]) for call in cur.execute.call_args_list)

    # Verify periods INSERT (not the TRUNCATE)
    period_inserts = [
        str(c.args[0])
        for c in cur.execute.call_args_list
        if "INSERT INTO periods" in str(c.args[0])
    ]
    assert len(period_inserts) == 1


def _write_raster(path: Path, data: "object", transform: object, nodata: float | None) -> None:
    rasterio = pytest.importorskip("rasterio")
    np = pytest.importorskip("numpy")

    profile = {
        "driver": "GTiff",
        "height": np.asarray(data).shape[0],
        "width": np.asarray(data).shape[1],
        "count": 1,
        "dtype": "float32",
        "crs": "EPSG:32635",
        "transform": transform,
    }
    if nodata is not None:
        profile["nodata"] = nodata
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(np.asarray(data, dtype=np.float32), 1)


def _read(period: PeriodInput, resolution: float | None) -> CellGridResult:
    return read_and_align_rasters(
        period,
        metric_crs="EPSG:32635",
        storage_crs="EPSG:4326",
        k=0.5,
        thresholds=(0.33, 0.66),
        normalise_percentiles=(5.0, 95.0),
        target_resolution_m=resolution,
    )


def test_read_and_align_rasters_synthetic(tmp_path: Path):
    np = pytest.importorskip("numpy")
    from rasterio.transform import from_origin

    score_path = tmp_path / "score.tif"
    no2_path = tmp_path / "no2.tif"
    transform = from_origin(420000.0, 4925000.0, 50.0, 50.0)

    score_data = np.array([[0.2, np.nan], [0.8, 0.4]], dtype=np.float32)
    no2_data = np.array([[0.0001, 0.0002], [0.0003, np.nan]], dtype=np.float32)

    _write_raster(score_path, score_data, transform, nodata=np.nan)
    _write_raster(no2_path, no2_data, transform, nodata=np.nan)

    period = PeriodInput(
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 10),
        label="2025-07-01_2025-07-10",
        score_raster=score_path,
        no2_raster=no2_path,
    )
    res = _read(period, 100.0)
    assert len(res.risk_rows) > 0
    assert len(res.no2_rows) > 0
    assert res.risk_rows[0][0].startswith("SRID=4326;POLYGON((")
    assert all(0.0 <= row[2] <= 1.0 for row in res.no2_rows)


def test_read_and_align_rasters_masks_drive_nodata(tmp_path: Path):
    np = pytest.importorskip("numpy")
    from rasterio.transform import from_origin

    score_path = tmp_path / "score.tif"
    no2_path = tmp_path / "no2.tif"
    transform = from_origin(420000.0, 4925000.0, 100.0, 100.0)

    # No nodata tag on purpose: GEE Drive exports unmask to -9999 (grid.NODATA).
    score_data = np.array([[0.2, -9999.0], [0.8, 0.4]], dtype=np.float32)
    no2_data = np.array([[0.0001, -9999.0], [0.0003, 0.0002]], dtype=np.float32)

    _write_raster(score_path, score_data, transform, nodata=None)
    _write_raster(no2_path, no2_data, transform, nodata=None)

    period = PeriodInput(
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 10),
        label="2025-07-01_2025-07-10",
        score_raster=score_path,
        no2_raster=no2_path,
    )
    res = _read(period, None)

    assert len(res.risk_rows) == 3
    assert len(res.no2_rows) == 3
    assert all(row[1] != -9999.0 for row in res.risk_rows)
    assert all(row[1] != -9999.0 for row in res.no2_rows)
    assert all(0.0 <= row[2] <= 1.0 for row in res.no2_rows)


def test_read_and_align_rasters_falls_back_when_norm_raster_has_gap(tmp_path: Path):
    np = pytest.importorskip("numpy")
    from rasterio.transform import from_origin

    transform = from_origin(420000.0, 4925000.0, 100.0, 100.0)
    score_path = tmp_path / "score.tif"
    no2_path = tmp_path / "no2.tif"
    norm_path = tmp_path / "no2_normalized.tif"

    _write_raster(score_path, np.full((1, 2), 0.5), transform, nodata=None)
    _write_raster(no2_path, np.array([[0.0001, 0.0002]]), transform, nodata=None)
    _write_raster(norm_path, np.array([[0.25, np.nan]]), transform, nodata=None)

    period = PeriodInput(
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 10),
        label="2025-07-01_2025-07-10",
        score_raster=score_path,
        no2_raster=no2_path,
        no2_norm_raster=norm_path,
    )
    res = _read(period, None)

    assert len(res.risk_rows) == 2
    assert all(np.isfinite(row[2]) and 0.0 <= row[2] <= 1.0 for row in res.risk_rows)
    assert res.risk_rows[0][2] == pytest.approx(0.25)


def test_run_loader_uses_configured_default_resolution(monkeypatch):
    cfg = load_config()
    captured: dict[str, object] = {}

    class FakeConn:
        def cursor(self):
            return MagicMock()

        def commit(self):
            captured["committed"] = True

        def rollback(self):
            captured["rolled_back"] = True

        def close(self):
            captured["closed"] = True

    def fake_connect(url, *args, **kwargs):
        captured["url"] = url
        return FakeConn()

    fake_psycopg2 = types.ModuleType("psycopg2")
    fake_psycopg2.connect = fake_connect
    monkeypatch.setitem(sys.modules, "psycopg2", fake_psycopg2)
    monkeypatch.setattr(
        "skyhaler_processing.loader.read_and_align_rasters",
        lambda period, **kwargs: captured.update(kwargs) or CellGridResult([], []),
    )
    monkeypatch.setattr(
        "skyhaler_processing.loader.load_period_to_db",
        lambda **kwargs: (1, 0, 0),
    )

    period = PeriodInput(
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 10),
        label="2025-07-01_2025-07-10",
        score_raster=Path("score.tif"),
        no2_raster=Path("no2.tif"),
    )
    results = run_loader([period], config=cfg, database_url="postgresql+psycopg2://u:p@h/db")

    assert results == [(1, 0, 0)]
    assert captured["target_resolution_m"] == cfg.risk.resolution_m
    assert captured["url"] == "postgresql://u:p@h/db"
    assert captured["committed"] is True
    assert "rolled_back" not in captured


def test_run_loader_rolls_back_on_failure(monkeypatch):
    captured: dict[str, object] = {}

    class FakeConn:
        def cursor(self):
            return MagicMock()

        def commit(self):
            captured["committed"] = True

        def rollback(self):
            captured["rolled_back"] = True

        def close(self):
            pass

    def fail(*args, **kwargs):
        raise RuntimeError("bad raster")

    def fake_connect(*args, **kwargs):
        return FakeConn()

    fake_psycopg2 = types.ModuleType("psycopg2")
    fake_psycopg2.connect = fake_connect
    monkeypatch.setitem(sys.modules, "psycopg2", fake_psycopg2)
    monkeypatch.setattr("skyhaler_processing.loader.read_and_align_rasters", fail)

    period = PeriodInput(
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 10),
        label="2025-07-01_2025-07-10",
        score_raster=Path("score.tif"),
        no2_raster=Path("no2.tif"),
    )
    with pytest.raises(RuntimeError, match="bad raster"):
        run_loader([period], truncate=True, database_url="postgresql://u:p@h/db")

    assert captured["rolled_back"] is True
    assert "committed" not in captured
