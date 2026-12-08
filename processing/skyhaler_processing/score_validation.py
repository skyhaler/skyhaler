"""Presence-background validation of the ambrosia score (issue #58, metrics of #28).

The score is aggregated onto the 100 m analysis grid the loader uses. Every valid cell inside
the AOI is background; cells holding at least one presence point are presences (several points
in one cell count once, which also absorbs the 20-100 m geocoding error of ``ragweed_pts``).

- **AUC** (presence vs. background, Mann-Whitney): 0.5 is random, 1 is perfect. With
  presence-background data the ceiling is below 1, since presences are also background.
- **Continuous Boyce index** (Hirzel et al. 2006): moving windows over the score range;
  in each one the ratio of the presence share to the background share (P/E). The index is
  the Spearman correlation between window position and P/E: near 1 means more presences
  wherever the score is higher, 0 is random, negative is worse than random.

Both metrics only depend on the ranking of the scores. Every window of ``rules-v1`` is the
same source score times a season weight, so all windows give the same figures; the window
with the highest weight is used by default.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from skyhaler_processing.grid import NODATA

SCORE_FILE = "score.tif"


# --------------------------------------------------------------------------------- metrics


def rank_average(values: Any) -> Any:
    """1-based ranks; tied values share the average of their ranks."""
    values = np.asarray(values, dtype=np.float64)
    _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
    upper = np.cumsum(counts)
    lower = upper - counts + 1
    return ((lower + upper) / 2.0)[inverse.reshape(-1)]


def auc(presence: Any, background: Any) -> float:
    """Probability that a presence scores higher than a background cell (ties count half)."""
    presence = np.asarray(presence, dtype=np.float64)
    background = np.asarray(background, dtype=np.float64)
    n_p, n_b = presence.size, background.size
    if n_p == 0 or n_b == 0:
        return float("nan")
    ranks = rank_average(np.concatenate([presence, background]))
    u = ranks[:n_p].sum() - n_p * (n_p + 1) / 2.0
    return float(u / (n_p * n_b))


def spearman(x: Any, y: Any) -> float:
    rx, ry = rank_average(x), rank_average(y)
    if rx.size < 2 or np.std(rx) == 0 or np.std(ry) == 0:
        return float("nan")
    return float(np.corrcoef(rx, ry)[0, 1])


def boyce_index(
    presence: Any, background: Any, n_windows: int = 100, window_width: float = 0.1
) -> dict[str, Any]:
    """Continuous Boyce index (moving windows, as in ecospat::ecospat.boyce).

    Windows of ``window_width`` x the background score range slide over that range in
    ``n_windows`` steps. Windows without background cells are dropped, and so are repeated
    consecutive P/E values (flat stretches would inflate the correlation).
    """
    presence = np.asarray(presence, dtype=np.float64)
    background = np.asarray(background, dtype=np.float64)
    if presence.size == 0 or background.size == 0:
        return {"index": float("nan"), "centres": [], "pe": []}
    low, high = float(background.min()), float(background.max())
    if high <= low:
        return {"index": float("nan"), "centres": [], "pe": []}

    width = (high - low) * window_width
    starts = np.linspace(low, high - width, n_windows)
    centres, ratios = [], []
    for start in starts:
        end = start + width
        expected = np.mean((background >= start) & (background <= end))
        if expected == 0:
            continue
        predicted = np.mean((presence >= start) & (presence <= end))
        ratio = predicted / expected
        if ratios and math.isclose(ratio, ratios[-1]):
            continue
        centres.append(float(start + width / 2.0))
        ratios.append(float(ratio))
    return {"index": spearman(centres, ratios), "centres": centres, "pe": ratios}


# ------------------------------------------------------------------------------ inputs


@dataclass(frozen=True)
class Points:
    lon: list[float]
    lat: list[float]
    read: int  # features in the file
    filtered_out: int  # dropped by the property filters
    # ``year`` property of the kept points that have one (for the "points vs map year" note).
    years: tuple[int, ...] = ()


def read_points(
    path: Path,
    exclude: dict[str, set[str]] | None = None,
    min_year: int | None = None,
) -> Points:
    """Point features of a GeoJSON file (EPSG:4326), after the property filters.

    ``exclude`` maps a property to the values to drop (e.g. ``{"confidence": {"low"}}``);
    ``min_year`` drops features whose ``year`` property is lower (or missing).
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    features = data.get("features", [])
    lon, lat, years, dropped = [], [], [], 0
    for feature in features:
        geometry = feature.get("geometry") or {}
        if geometry.get("type") != "Point":
            dropped += 1
            continue
        props = feature.get("properties") or {}
        if exclude and any(
            str(props.get(key, "")).lower() in values for key, values in exclude.items()
        ):
            dropped += 1
            continue
        if min_year is not None:
            try:
                if int(props.get("year")) < min_year:
                    dropped += 1
                    continue
            except (TypeError, ValueError):
                dropped += 1
                continue
        x, y = geometry["coordinates"][:2]
        lon.append(float(x))
        lat.append(float(y))
        try:
            years.append(int(props.get("year")))
        except (TypeError, ValueError):
            pass
    return Points(lon, lat, len(features), dropped, tuple(years))


def pick_window(data_dir: Path) -> Path:
    """The ``score.tif`` with the highest ``SEASON_WEIGHT`` tag (earliest on ties)."""
    import rasterio

    best: tuple[float, str, Path] | None = None
    for path in sorted(data_dir.glob(f"*/{SCORE_FILE}")):
        with rasterio.open(path) as dataset:
            try:
                weight = float(dataset.tags().get("SEASON_WEIGHT", "nan"))
            except ValueError:
                weight = float("nan")
        weight = -1.0 if math.isnan(weight) else weight
        candidate = (weight, path.parent.name, path)
        if best is None or candidate[0] > best[0]:
            best = candidate
    if best is None:
        raise FileNotFoundError(f"Niciun {SCORE_FILE} în {data_dir}/<perioadă>/.")
    return best[2]


def score_on_grid(score_path: Path, metric_crs: str, resolution_m: float) -> tuple[Any, Any]:
    """Score averaged onto the snapped analysis grid (same grid as the loader)."""
    import rasterio
    from rasterio.warp import Resampling, reproject

    from skyhaler_processing.loader import compute_target_grid

    with rasterio.open(score_path) as src:
        transform, width, height = compute_target_grid(
            src.crs, src.bounds, src.width, src.height, metric_crs, resolution_m
        )
        out = np.full((height, width), np.nan, dtype=np.float64)
        reproject(
            source=rasterio.band(src, 1),
            destination=out,
            src_transform=src.transform,
            src_crs=src.crs,
            src_nodata=src.nodata if src.nodata is not None else NODATA,
            dst_transform=transform,
            dst_crs=metric_crs,
            dst_nodata=np.nan,
            resampling=Resampling.average,
        )
    out[np.isclose(out, NODATA)] = np.nan
    return out, transform


def aoi_mask(aoi_geometry: dict[str, Any], metric_crs: str, shape: Any, transform: Any) -> Any:
    """True for cells whose centre lies inside the AOI polygon (EPSG:4326 GeoJSON geometry)."""
    from rasterio.features import geometry_mask
    from rasterio.warp import transform_geom

    geometry = transform_geom("EPSG:4326", metric_crs, aoi_geometry)
    return geometry_mask([geometry], out_shape=shape, transform=transform, invert=True)


# ---------------------------------------------------------------------------- validation


def validate(
    score_path: Path,
    points: Points,
    aoi_geometry: dict[str, Any] | None,
    metric_crs: str,
    resolution_m: float,
) -> dict[str, Any]:
    from pyproj import Transformer

    grid, transform = score_on_grid(score_path, metric_crs, resolution_m)
    background_mask = np.isfinite(grid)
    if aoi_geometry is not None:
        background_mask &= aoi_mask(aoi_geometry, metric_crs, grid.shape, transform)

    to_metric = Transformer.from_crs("EPSG:4326", metric_crs, always_xy=True)
    xs, ys = to_metric.transform(points.lon, points.lat)
    inverse = ~transform
    cells: set[tuple[int, int]] = set()
    outside = 0
    for x, y in zip(np.atleast_1d(xs), np.atleast_1d(ys)):
        col, row = inverse @ (float(x), float(y))
        r, c = math.floor(row), math.floor(col)
        if 0 <= r < grid.shape[0] and 0 <= c < grid.shape[1] and background_mask[r, c]:
            cells.add((r, c))
        else:
            outside += 1

    background = grid[background_mask]
    presence = np.array([grid[r, c] for r, c in sorted(cells)], dtype=np.float64)
    boyce = boyce_index(presence, background)
    return {
        "score_file": str(score_path),
        "window": score_path.parent.name,
        "resolution_m": resolution_m,
        "points_read": points.read,
        "points_filtered_out": points.filtered_out,
        "points_outside_or_no_data": outside,
        "presence_cells": int(presence.size),
        "background_cells": int(background.size),
        "auc": auc(presence, background),
        "boyce": boyce["index"],
        "presence_mean_score": float(presence.mean()) if presence.size else float("nan"),
        "background_mean_score": float(background.mean()) if background.size else float("nan"),
    }


# ------------------------------------------------------------------- model_runs.metrics

# Same threshold as the API's limitation and the CLI warning.
MIN_STABLE_PRESENCE = 30


def _finite_or_none(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def window_year(window: str) -> int | None:
    """Year of a ``YYYY-MM-DD_YYYY-MM-DD`` window name, None if it does not start with one."""
    try:
        return date.fromisoformat(window[:10]).year
    except ValueError:
        return None


def metrics_payload(
    result: dict[str, Any],
    points_source: str,
    evaluated_at: date,
    point_years: tuple[int, ...] = (),
) -> dict[str, Any]:
    """What ``--store-db`` merges into ``model_runs.metrics`` (read by ``GET /model/metrics``).

    ``validation`` holds the fields of the API contract (``auc``, ``boyce``, ``n_presence``,
    ``n_background``, ``points_source``, ``evaluated_at``) plus provenance the API ignores.
    Undefined metrics (NaN) become ``null``: JSONB has no NaN. ``limitations`` carries notes
    that only the validation run knows, e.g. points from other years than the map.
    """
    validation = {
        "auc": _finite_or_none(result.get("auc")),
        "boyce": _finite_or_none(result.get("boyce")),
        "n_presence": int(result["presence_cells"]),
        "n_background": int(result["background_cells"]),
        "points_source": points_source,
        "evaluated_at": evaluated_at.isoformat(),
        # Provenance (not part of the API response).
        "window": result.get("window"),
        "resolution_m": result.get("resolution_m"),
        "points_read": result.get("points_read"),
        "points_filtered_out": result.get("points_filtered_out"),
        "points_outside_or_no_data": result.get("points_outside_or_no_data"),
        "exclude": result.get("exclude", {}),
        "min_year": result.get("min_year"),
    }

    limitations: list[str] = []
    map_year = window_year(str(result.get("window") or ""))
    if point_years and map_year is not None:
        first, last = min(point_years), max(point_years)
        if (first, last) != (map_year, map_year):
            span = str(first) if first == last else f"{first}–{last}"
            limitations.append(f"Validation points are from {span}; the map is for {map_year}.")
    return {"validation": validation, "limitations": limitations}


# Keys of model_runs.metrics written by other steps; an extra check must not overwrite them.
RESERVED_METRICS_KEYS = frozenset({"training", "limitations"})


def payload_under_key(payload: dict[str, Any], key: str = "validation") -> dict[str, Any]:
    """``payload`` as is for the main validation; an extra check goes under its own ``key``.

    The main validation replaces ``validation`` and ``limitations`` in ``model_runs.metrics``
    (what ``GET /model/metrics`` shows). An additional check, e.g. against iNaturalist points,
    is stored as ``{key: ...}`` only, so it replaces neither of them.
    """
    if key in RESERVED_METRICS_KEYS:
        raise ValueError(f"--metrics-key «{key}» este rezervată (o scrie alt pas)")
    if key == "validation":
        return payload
    return {key: payload["validation"]}


def store_metrics(database_url: str, model_version: str, payload: dict[str, Any]) -> None:
    """Merge ``payload`` into ``model_runs.metrics`` of ``model_version``.

    Only the top-level keys of ``payload`` (``validation``, ``limitations``) are replaced;
    other keys in ``metrics`` stay. The row must exist: the loader creates it, so run
    ``load_results.py`` for the version first.
    """
    import psycopg2

    from skyhaler_processing.loader import get_database_url

    body = json.dumps(payload, allow_nan=False, ensure_ascii=False)
    conn = psycopg2.connect(get_database_url(database_url))
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE model_runs SET metrics = coalesce(metrics, '{}'::jsonb) || %s::jsonb "
                "WHERE version = %s;",
                (body, model_version),
            )
            if cur.rowcount == 0:
                raise LookupError(
                    f"model_runs nu are versiunea '{model_version}'; "
                    "rulează întâi load_results.py --model-version " + model_version
                )
    finally:
        conn.close()
