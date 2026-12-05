"""Tests for skyhaler_processing.loader and scripts.load_results."""

from __future__ import annotations

import json
import math
import sys
import types
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
import yaml

from skyhaler_processing.config import load_config
from skyhaler_processing.loader import (
    RISK_FORMULA,
    CellGridResult,
    PeriodInput,
    classify_risk,
    compute_risk,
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


@pytest.mark.parametrize(
    ("score", "no2_norm", "expected"),
    [
        (0.0, 1.0, 0.0),
        (0.7, 0.0, 0.70),
        (0.7, 1.0, 1.05),
        (0.4, 0.6, 0.52),
        (0.2, 0.5, 0.25),
        (1.0, 1.0, 1.5),
        (0.7, None, 0.70),
    ],
)
def test_compute_risk_is_multiplicative_amplifier(
    score: float, no2_norm: float | None, expected: float
) -> None:
    assert compute_risk(score, no2_norm, 0.5) == pytest.approx(expected)


def test_compute_risk_k_edge_values() -> None:
    assert compute_risk(0.5, 0.8, 0.0) == pytest.approx(0.5)  # k=0 -> risk = score
    assert compute_risk(0.5, 0.8, 1.0) == pytest.approx(0.9)  # k=1 -> risk = score*(1+no2)


def test_compute_risk_rejects_negative_k() -> None:
    with pytest.raises(ValueError, match="k must be >= 0"):
        compute_risk(0.5, 0.8, -0.1)


def test_compute_risk_treats_missing_or_non_finite_no2_as_zero() -> None:
    assert compute_risk(0.6, None, 0.5) == pytest.approx(0.6)
    assert compute_risk(0.6, float("nan"), 0.5) == pytest.approx(0.6)
    assert compute_risk(0.6, float("inf"), 0.5) == pytest.approx(0.6)


def test_propose_thresholds_uses_median_and_p90() -> None:
    from scripts.suggest_thresholds import propose_thresholds

    percentiles = {"p50": 0.42, "p75": 0.78, "p90": 1.05, "p95": 1.32}
    assert propose_thresholds(percentiles) == (0.42, 1.05)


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


def test_discover_periods_from_dir_warns_about_old_risk_raster(tmp_path: Path):
    p_dir = tmp_path / "2025-07-01_2025-07-10"
    p_dir.mkdir()
    (p_dir / "score.tif").write_bytes(b"")
    (p_dir / "no2.tif").write_bytes(b"")
    (p_dir / "risk.tif").write_bytes(b"")

    with pytest.warns(RuntimeWarning, match="old additive formula"):
        periods = discover_periods_from_dir(tmp_path, load_config())

    assert len(periods) == 1


def test_read_and_align_rasters_missing_no2_stores_null(tmp_path: Path):
    np = pytest.importorskip("numpy")
    from rasterio.transform import from_origin

    transform = from_origin(420000.0, 4925000.0, 100.0, 100.0)
    score_path = tmp_path / "score.tif"
    no2_path = tmp_path / "no2.tif"

    _write_raster(score_path, np.array([[0.5, 0.6]]), transform, nodata=None)
    _write_raster(no2_path, np.array([[0.0001, np.nan]]), transform, nodata=None)

    period = PeriodInput(
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 10),
        label="2025-07-01_2025-07-10",
        score_raster=score_path,
        no2_raster=no2_path,
    )
    res = _read(period, None)

    by_score = {round(row[1], 1): row for row in res.risk_rows}
    assert by_score[0.6][2] is None  # no valid NO2 -> NULL, not 0.0
    assert by_score[0.6][3] == pytest.approx(0.6)  # risk stays equal to the score
    assert len(res.no2_rows) == 1


def _write_tif_drive_style(
    path: Path, arr: np.ndarray, res: float, crs: str = "EPSG:3844", origin=(500000.0, 500000.0)
) -> None:
    """Write a TIFF without nodata in metadata (Drive export style)."""
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin

    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=arr.shape[0],
        width=arr.shape[1],
        count=1,
        dtype="float64",
        crs=crs,
        transform=from_origin(origin[0], origin[1], res, res),
    ) as dst:
        dst.write(arr, 1)


def _run_drive_style(tmp_path: Path, score: np.ndarray, no2: np.ndarray) -> CellGridResult:
    """Run read_and_align_rasters with 10m input aggregated to 100m."""
    _write_tif_drive_style(tmp_path / "score.tif", score, res=10.0)
    _write_tif_drive_style(tmp_path / "no2.tif", no2, res=10.0)
    period = PeriodInput(
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 31),
        label="t",
        score_raster=tmp_path / "score.tif",
        no2_raster=tmp_path / "no2.tif",
    )
    return read_and_align_rasters(
        period,
        metric_crs="EPSG:3844",
        storage_crs="EPSG:4326",
        k=0.5,
        thresholds=(0.33, 0.66),
        normalise_percentiles=(5.0, 95.0),
        target_resolution_m=100.0,
    )


@pytest.mark.parametrize("target", ["score", "no2"])
def test_single_fill_pixel_is_excluded_from_average(tmp_path: Path, target: str) -> None:
    """A single -9999 pixel inside a 100-pixel cell is excluded from the average."""
    np = pytest.importorskip("numpy")
    score = np.full((20, 20), 0.5)  # 20x20 px of 10 m = 2x2 cells of 100 m
    no2 = np.full((20, 20), 1e-4)
    (score if target == "score" else no2)[3, 3] = -9999.0

    cells = _run_drive_style(tmp_path, score, no2)

    if target == "score":
        assert all(abs(r[1] - 0.5) < 1e-6 for r in cells.risk_rows)
    else:
        assert all(abs(r[1] - 1e-4) < 1e-9 for r in cells.no2_rows)


@pytest.mark.parametrize("target", ["score", "no2"])
def test_fully_masked_cell_is_dropped(tmp_path: Path, target: str) -> None:
    """A cell fully covered by -9999 (all 100 pixels) is dropped."""
    np = pytest.importorskip("numpy")
    score = np.full((20, 20), 0.5)
    no2 = np.full((20, 20), 1e-4)
    (score if target == "score" else no2)[0:10, 0:10] = -9999.0

    cells = _run_drive_style(tmp_path, score, no2)

    rows = cells.risk_rows if target == "score" else cells.no2_rows
    assert len(rows) == 3  # the masked cell is missing, the other 3 remain
    assert all(r[1] >= 0 for r in rows)


def _coarse_no2_period(tmp_path: Path, no2: "np.ndarray", no2_transform: object, crs: str):
    """100 m score grid (2 km x 2 km) plus an NO2 raster on a coarser grid."""
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin

    _write_raster(
        tmp_path / "score.tif",
        np.full((20, 20), 0.5),
        from_origin(420000.0, 4925000.0, 100.0, 100.0),
        nodata=None,
    )
    with rasterio.open(
        tmp_path / "no2.tif",
        "w",
        driver="GTiff",
        height=no2.shape[0],
        width=no2.shape[1],
        count=1,
        dtype="float64",
        crs=crs,
        transform=no2_transform,
    ) as dst:
        dst.write(no2, 1)
    return PeriodInput(
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 10),
        label="2025-07-01_2025-07-10",
        score_raster=tmp_path / "score.tif",
        no2_raster=tmp_path / "no2.tif",
    )


def test_coarse_no2_is_stored_on_its_native_pixels(tmp_path: Path) -> None:
    """A 1 km NO2 raster yields one row per 1 km pixel, not ~100 rows on the 100 m grid."""
    from rasterio.transform import from_origin

    # 1 km pixels; the raster is wider than the score grid (like the buffered S5P export).
    no2 = np.array(
        [
            [1e-4, 2e-4, 3e-4, 9e-4],
            [4e-4, 5e-4, 6e-4, 9e-4],
            [9e-4, 9e-4, 9e-4, 9e-4],
        ]
    )
    period = _coarse_no2_period(
        tmp_path, no2, from_origin(420000.0, 4925000.0, 1000.0, 1000.0), "EPSG:32635"
    )

    res = _read(period, 100.0)

    assert len(res.risk_rows) == 400  # the risk grid is unchanged
    assert sorted(r[1] for r in res.no2_rows) == pytest.approx([1e-4, 2e-4, 4e-4, 5e-4])
    assert all(r[0].startswith("SRID=4326;POLYGON((") for r in res.no2_rows)


def test_coarse_no2_shares_the_normalisation_of_the_risk_cells(tmp_path: Path) -> None:
    from rasterio.transform import from_origin

    no2 = np.array([[1e-4, 2e-4], [4e-4, 5e-4]])
    period = _coarse_no2_period(
        tmp_path, no2, from_origin(420000.0, 4925000.0, 1000.0, 1000.0), "EPSG:32635"
    )

    res = _read(period, 100.0)

    risk_norms = {round(r[2], 9) for r in res.risk_rows}
    no2_norms = {round(r[2], 9) for r in res.no2_rows}
    assert no2_norms == risk_norms
    assert len(res.no2_rows) == 4


def test_coarse_no2_in_degrees_keeps_its_graticule(tmp_path: Path) -> None:
    """S5P exports are 0.01 degree pixels in EPSG:4326; each becomes one lon/lat polygon."""
    from pyproj import Transformer
    from rasterio.transform import from_origin

    to_lonlat = Transformer.from_crs("EPSG:32635", "EPSG:4326", always_xy=True)
    lon, lat = to_lonlat.transform(420000.0, 4925000.0)
    origin_lon = math.floor(lon * 100) / 100 - 0.01
    origin_lat = math.ceil(lat * 100) / 100 + 0.01
    no2 = np.full((6, 6), 2e-4)
    no2[0, 0] = np.nan  # outside the score grid anyway
    no2[2, 2] = np.nan  # a gap inside it must not become a row
    period = _coarse_no2_period(
        tmp_path, no2, from_origin(origin_lon, origin_lat, 0.01, 0.01), "EPSG:4326"
    )

    res = _read(period, 100.0)

    assert 0 < len(res.no2_rows) < 36
    for ewkt, value, _ in res.no2_rows:
        coords = [
            tuple(map(float, pair.split()))
            for pair in ewkt.removeprefix("SRID=4326;POLYGON((").removesuffix("))").split(", ")
        ]
        lons = [c[0] for c in coords]
        assert max(lons) - min(lons) == pytest.approx(0.01, abs=1e-6)
        assert value == pytest.approx(2e-4)


def test_no2_finer_than_the_grid_is_still_aggregated(tmp_path: Path) -> None:
    """Only coarser NO2 is kept native; a 10 m raster still lands on the 100 m grid."""
    cells = _run_drive_style(tmp_path, np.full((20, 20), 0.5), np.full((20, 20), 1e-4))
    assert len(cells.no2_rows) == 4


def test_run_loader_uses_configured_default_resolution(monkeypatch):
    cfg = load_config()
    captured: dict[str, object] = {}
    cursor_cm = MagicMock()
    cur = cursor_cm.__enter__.return_value
    cur.fetchone.return_value = None  # no existing model_runs row

    class FakeConn:
        def cursor(self):
            return cursor_cm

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
    with pytest.warns(RuntimeWarning, match="calibrated"):
        results = run_loader([period], config=cfg, database_url="postgresql+psycopg2://u:p@h/db")

    assert results == [(1, 0, 0)]
    assert captured["target_resolution_m"] == cfg.risk.resolution_m
    assert captured["url"] == "postgresql://u:p@h/db"
    assert captured["committed"] is True
    assert "rolled_back" not in captured

    inserts = [
        call for call in cur.execute.call_args_list if "INSERT INTO model_runs" in str(call.args[0])
    ]
    assert len(inserts) == 1
    payload = json.loads(inserts[0].args[1][1])
    assert payload["risk_formula"] == RISK_FORMULA == "multiplicative_amplifier"
    assert payload["k"] == cfg.risk.k


def test_run_loader_rejects_reused_version_with_another_formula(monkeypatch):
    cursor_cm = MagicMock()
    cursor_cm.__enter__.return_value.fetchone.return_value = (
        {"risk_formula": "additive"},
        "v1",
    )

    class FakeConn:
        def cursor(self):
            return cursor_cm

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    fake_psycopg2 = types.ModuleType("psycopg2")
    fake_psycopg2.connect = lambda *args, **kwargs: FakeConn()
    monkeypatch.setitem(sys.modules, "psycopg2", fake_psycopg2)

    period = PeriodInput(
        start_date=date(2025, 7, 1),
        end_date=date(2025, 7, 10),
        label="2025-07-01_2025-07-10",
        score_raster=Path("score.tif"),
        no2_raster=Path("no2.tif"),
    )
    with pytest.warns(RuntimeWarning, match="calibrated"):
        with pytest.raises(ValueError, match="risk_formula"):
            run_loader([period], model_version="v1", database_url="postgresql://u:p@h/db")


def test_run_loader_rolls_back_on_failure(monkeypatch):
    captured: dict[str, object] = {}
    cursor_cm = MagicMock()
    cursor_cm.__enter__.return_value.fetchone.return_value = None

    class FakeConn:
        def cursor(self):
            return cursor_cm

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
    with pytest.warns(RuntimeWarning, match="calibrated"):
        with pytest.raises(RuntimeError, match="bad raster"):
            run_loader([period], truncate=True, database_url="postgresql://u:p@h/db")

    assert captured["rolled_back"] is True
    assert "committed" not in captured
