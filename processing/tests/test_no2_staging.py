"""Tests for skyhaler_processing.no2_staging and scripts/stage_no2.py (issue #58)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from skyhaler_processing.config import load_config
from skyhaler_processing.no2_staging import (
    NO2_FILE,
    NO2_NORM_FILE,
    period_label,
    s5p_path,
    stage_all,
)

rasterio = pytest.importorskip("rasterio")
from rasterio.transform import from_origin  # noqa: E402

TRANSFORM = from_origin(25.9, 44.6, 0.01, 0.01)


def _write_s5p(path: Path, no2: np.ndarray, norm: np.ndarray, transform=TRANSFORM) -> None:
    """Three-band S5P export (NO2, NO2_norm, n_obs) like the Drive GeoTIFFs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=no2.shape[0],
        width=no2.shape[1],
        count=3,
        dtype="float64",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(no2, 1)
        dst.write(norm, 2)
        dst.write(np.ones_like(no2), 3)


def _score(data_dir: Path, label: str) -> None:
    (data_dir / label).mkdir(parents=True, exist_ok=True)
    (data_dir / label / "score.tif").write_bytes(b"")  # only its presence matters here


def _read(path: Path) -> np.ndarray:
    with rasterio.open(path) as src:
        return src.read(1).astype(np.float64)


@pytest.fixture
def setup(tmp_path: Path):
    config = load_config()
    s5p_dir, data_dir = tmp_path / "s5p", tmp_path / "ambrosia_score"
    season = s5p_path(s5p_dir, config.season.start_date, config.season.end_date, "season")
    _write_s5p(season, np.full((2, 2), 5e-5), np.full((2, 2), 0.5))
    return config, s5p_dir, data_dir


def test_dekad_values_are_used_and_gaps_are_filled_from_the_season(setup) -> None:
    config, s5p_dir, data_dir = setup
    start, end = config.periods()[0]
    label = period_label(start, end)
    _score(data_dir, label)
    no2 = np.array([[1e-4, np.nan], [-9999.0, 2e-4]])  # NaN and the Drive fill value are gaps
    norm = np.array([[0.2, np.nan], [-9999.0, 0.9]])
    _write_s5p(s5p_path(s5p_dir, start, end, "dekad"), no2, norm)

    results = stage_all(config, s5p_dir, data_dir)

    staged = {r.label: r for r in results}[label]
    assert staged.source == "dekad+season"
    assert staged.filled_pixels == 2
    assert staged.valid_pixels == 4
    assert _read(data_dir / label / NO2_FILE) == pytest.approx(
        np.array([[1e-4, 5e-5], [5e-5, 2e-4]]), rel=1e-6
    )
    assert _read(data_dir / label / NO2_NORM_FILE) == pytest.approx(
        np.array([[0.2, 0.5], [0.5, 0.9]]), rel=1e-6
    )


def test_missing_dekad_export_uses_the_season_layer(setup) -> None:
    config, s5p_dir, data_dir = setup
    label = period_label(*config.periods()[1])
    _score(data_dir, label)

    staged = {r.label: r for r in stage_all(config, s5p_dir, data_dir)}[label]

    assert staged.source == "season"
    assert _read(data_dir / label / NO2_NORM_FILE) == pytest.approx(np.full((2, 2), 0.5))


def test_periods_without_score_are_skipped(setup) -> None:
    config, s5p_dir, data_dir = setup
    results = stage_all(config, s5p_dir, data_dir)
    assert len(results) == len(config.periods())
    assert all(r.source == "" and "score.tif" in r.note for r in results)
    assert not data_dir.exists() or not any(data_dir.rglob(NO2_FILE))


def test_normalised_values_are_clipped_to_0_1(setup) -> None:
    config, s5p_dir, data_dir = setup
    start, end = config.periods()[0]
    label = period_label(start, end)
    _score(data_dir, label)
    _write_s5p(
        s5p_path(s5p_dir, start, end, "dekad"),
        np.full((2, 2), 1e-4),
        np.array([[-0.2, 0.3], [1.4, 1.0]]),
    )

    stage_all(config, s5p_dir, data_dir)

    assert _read(data_dir / label / NO2_NORM_FILE) == pytest.approx(
        np.array([[0.0, 0.3], [1.0, 1.0]]), rel=1e-6
    )


def test_dekad_on_another_grid_is_rejected(setup) -> None:
    config, s5p_dir, data_dir = setup
    start, end = config.periods()[0]
    _score(data_dir, period_label(start, end))
    _write_s5p(
        s5p_path(s5p_dir, start, end, "dekad"),
        np.full((2, 2), 1e-4),
        np.full((2, 2), 0.4),
        transform=from_origin(26.0, 44.6, 0.01, 0.01),
    )

    with pytest.raises(ValueError, match="aceeași grilă"):
        stage_all(config, s5p_dir, data_dir)


def test_missing_season_export_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="sezonul"):
        stage_all(load_config(), tmp_path / "s5p", tmp_path / "data")


def test_dry_run_writes_nothing(setup) -> None:
    config, s5p_dir, data_dir = setup
    label = period_label(*config.periods()[0])
    _score(data_dir, label)

    results = stage_all(config, s5p_dir, data_dir, dry_run=True)

    assert {r.label: r for r in results}[label].source == "season"
    assert not (data_dir / label / NO2_FILE).exists()


def test_staged_files_are_read_by_the_loader(setup) -> None:
    """The loader's directory discovery picks up both staged files."""
    from skyhaler_processing.loader import discover_periods_from_dir

    config, s5p_dir, data_dir = setup
    label = period_label(*config.periods()[0])
    _score(data_dir, label)
    stage_all(config, s5p_dir, data_dir)

    periods = discover_periods_from_dir(data_dir, config)

    assert len(periods) == 1
    assert periods[0].no2_raster.name == NO2_FILE
    assert periods[0].no2_norm_raster is not None
    assert periods[0].no2_norm_raster.name == NO2_NORM_FILE
