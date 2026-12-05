"""Tests for skyhaler_processing.score_validation (AUC and Boyce, issue #58)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from skyhaler_processing.score_validation import (
    Points,
    auc,
    boyce_index,
    pick_window,
    rank_average,
    read_points,
    spearman,
    validate,
)

ORIGIN = (420000.0, 4925000.0)  # top-left of the synthetic 100 m score raster (EPSG:32635)
METRIC = "EPSG:32635"

# ------------------------------------------------------------------------------- metrics


def test_rank_average_shares_ranks_between_ties() -> None:
    assert rank_average([3.0, 1.0, 2.0, 2.0]).tolist() == [4.0, 1.0, 2.5, 2.5]


def test_auc_extremes_and_ties() -> None:
    assert auc([0.9, 0.8], [0.1, 0.2, 0.3]) == pytest.approx(1.0)
    assert auc([0.1], [0.5, 0.6]) == pytest.approx(0.0)
    assert auc([0.5], [0.5, 0.5]) == pytest.approx(0.5)
    assert math.isnan(auc([], [0.1]))


def test_spearman_of_a_constant_series_is_nan() -> None:
    assert math.isnan(spearman([1, 2, 3], [1, 1, 1]))
    assert spearman([1, 2, 3], [10, 20, 30]) == pytest.approx(1.0)


def test_boyce_follows_where_the_presences_are() -> None:
    background = np.repeat(np.arange(10) / 9, 10)
    high = np.array([8 / 9] * 3 + [1.0] * 3)
    low = np.array([0.0] * 3 + [1 / 9] * 3)

    assert boyce_index(high, background)["index"] > 0.9
    assert boyce_index(low, background)["index"] < -0.9


def test_boyce_on_random_presences_is_far_from_one() -> None:
    """Random presences: AUC near 0.5; Boyce is noisy around 0 but nowhere near 1."""
    rng = np.random.default_rng(0)
    background = rng.uniform(0, 1, 5000)
    presence = rng.choice(background, 300)
    assert boyce_index(presence, background)["index"] < 0.5
    assert auc(presence, background) == pytest.approx(0.5, abs=0.05)


def test_boyce_of_a_constant_score_is_nan() -> None:
    assert math.isnan(boyce_index([0.5], [0.5, 0.5])["index"])


# -------------------------------------------------------------------------------- points


def _feature(lon: float, lat: float, **props) -> dict:
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": props,
    }


def _geojson(path: Path, features: list[dict]) -> Path:
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    return path


def test_read_points_applies_the_filters(tmp_path: Path) -> None:
    path = _geojson(
        tmp_path / "pts.geojson",
        [
            _feature(26.0, 44.4, confidence="high", year=2026),
            _feature(26.1, 44.4, confidence="LOW", year=2026),  # case-insensitive
            _feature(26.2, 44.4, confidence="medium", year=2022),
            _feature(26.3, 44.4, confidence="medium"),  # no year
            {"type": "Feature", "geometry": {"type": "LineString", "coordinates": []}},
        ],
    )

    points = read_points(path, exclude={"confidence": {"low"}}, min_year=2025)

    assert points.read == 5
    assert points.filtered_out == 4
    assert points.lon == [26.0]


# ----------------------------------------------------------------------------- rasters


def _cell_centre_lonlat(row: int, col: int) -> tuple[float, float]:
    from pyproj import Transformer

    to_lonlat = Transformer.from_crs(METRIC, "EPSG:4326", always_xy=True)
    x = ORIGIN[0] + (col + 0.5) * 100.0
    y = ORIGIN[1] - (row + 0.5) * 100.0
    return to_lonlat.transform(x, y)


def _score_raster(path: Path, data: np.ndarray, weight: str | None = None) -> Path:
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin

    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=data.shape[0],
        width=data.shape[1],
        count=1,
        dtype="float32",
        crs=METRIC,
        transform=from_origin(*ORIGIN, 100.0, 100.0),
        nodata=-9999.0,
    ) as dst:
        dst.write(data.astype(np.float32), 1)
        if weight is not None:
            dst.update_tags(SEASON_WEIGHT=weight)
    return path


def _gradient() -> np.ndarray:
    """10 x 10 cells, score rising from 0 (left column) to 1 (right column)."""
    return np.tile(np.arange(10) / 9, (10, 1))


def _points(cells: list[tuple[int, int]], extra: list[tuple[float, float]] = ()) -> Points:
    coords = [_cell_centre_lonlat(r, c) for r, c in cells] + list(extra)
    return Points([c[0] for c in coords], [c[1] for c in coords], len(coords), 0)


def test_validate_counts_each_cell_once_and_scores_high_presences_well(tmp_path: Path) -> None:
    score = _score_raster(tmp_path / "w" / "score.tif", _gradient())
    cells = [(0, 8), (1, 8), (2, 8), (3, 9), (4, 9), (5, 9)]
    points = _points(cells + [(0, 8)], extra=[(30.0, 50.0)])  # duplicate + far away

    result = validate(score, points, None, METRIC, 100.0)

    assert result["presence_cells"] == 6
    assert result["points_outside_or_no_data"] == 1
    assert result["background_cells"] == 100
    assert result["auc"] == pytest.approx(0.9)
    assert result["boyce"] > 0.9


def test_validate_ignores_no_data_cells(tmp_path: Path) -> None:
    data = _gradient()
    data[:, 9] = -9999.0  # the best column has no score
    score = _score_raster(tmp_path / "w" / "score.tif", data)

    result = validate(score, _points([(0, 9), (1, 8)]), None, METRIC, 100.0)

    assert result["background_cells"] == 90
    assert result["presence_cells"] == 1
    assert result["points_outside_or_no_data"] == 1


def test_validate_limits_background_and_presences_to_the_aoi(tmp_path: Path) -> None:
    from pyproj import Transformer

    score = _score_raster(tmp_path / "w" / "score.tif", _gradient())
    to_lonlat = Transformer.from_crs(METRIC, "EPSG:4326", always_xy=True)
    x0, x1 = ORIGIN[0] - 50.0, ORIGIN[0] + 500.0  # covers the 5 left columns
    y0, y1 = ORIGIN[1] - 1050.0, ORIGIN[1] + 50.0
    ring = [to_lonlat.transform(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    aoi = {"type": "Polygon", "coordinates": [[list(p) for p in ring + ring[:1]]]}

    result = validate(score, _points([(0, 1), (0, 8)]), aoi, METRIC, 100.0)

    assert result["background_cells"] == 50
    assert result["presence_cells"] == 1
    assert result["points_outside_or_no_data"] == 1


def test_pick_window_prefers_the_highest_season_weight(tmp_path: Path) -> None:
    _score_raster(tmp_path / "2025-07-01_2025-07-10" / "score.tif", _gradient(), weight="0.250")
    _score_raster(tmp_path / "2025-08-21_2025-08-31" / "score.tif", _gradient(), weight="1.000")
    _score_raster(tmp_path / "2025-09-01_2025-09-10" / "score.tif", _gradient(), weight="1.000")

    assert pick_window(tmp_path).parent.name == "2025-08-21_2025-08-31"


def test_pick_window_without_scores_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        pick_window(tmp_path)


def test_every_window_of_a_scaled_score_gives_the_same_metrics(tmp_path: Path) -> None:
    """rules-v1 windows are one score times a season weight; rank metrics ignore the weight."""
    points = _points([(0, 8), (1, 9), (2, 7), (5, 2)])
    full_path = _score_raster(tmp_path / "a" / "score.tif", _gradient())
    scaled_path = _score_raster(tmp_path / "b" / "score.tif", _gradient() * 0.3)

    full = validate(full_path, points, None, METRIC, 100.0)
    scaled = validate(scaled_path, points, None, METRIC, 100.0)

    assert scaled["auc"] == pytest.approx(full["auc"])
    assert scaled["boyce"] == pytest.approx(full["boyce"])
