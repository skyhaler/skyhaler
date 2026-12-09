"""Load ambrosia score and NO2 rasters into PostGIS (periods, risk_cells, no2_cells)."""

from __future__ import annotations

import csv
import io
import json
import math
import os
import warnings
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import yaml
from dotenv import load_dotenv

from skyhaler_processing.config import Config, load_config
from skyhaler_processing.grid import NODATA, snap_grid

REPO_ROOT = Path(__file__).resolve().parents[2]

# SQLAlchemy uses ``postgresql+psycopg2://``; libpq/psycopg2 only understand ``postgresql://``.
_DIALECT_PREFIXES = ("postgresql+", "postgres+")

# Identifies how risk_value was computed. Stored in model_runs.params so a version
# cannot silently mix cells produced with different formulas.
RISK_FORMULA = "multiplicative_amplifier"


@dataclass(frozen=True)
class PeriodInput:
    """Input raster paths and metadata for a single period."""

    start_date: date
    end_date: date
    label: str
    score_raster: Path
    no2_raster: Path
    no2_norm_raster: Path | None = None


@dataclass(frozen=True)
class CellGridResult:
    """Aligned cell rows ready for bulk insertion into PostGIS.

    ``risk_rows`` entries are ``(ewkt, ambrosia_score, no2_normalized, risk_value,
    risk_level)``. ``no2_normalized`` is ``None`` when the cell has no valid NO2.
    """

    risk_rows: list[tuple[str, float, float | None, float, str]]
    no2_rows: list[tuple[str, float, float]]


def _libpq_url(url: str) -> str:
    """Drop a SQLAlchemy driver suffix (``+psycopg2``) so psycopg2 can parse the URL."""
    parts = urlsplit(url)
    if not parts.scheme.startswith(_DIALECT_PREFIXES):
        return url
    scheme = parts.scheme.split("+", 1)[0]
    return urlunsplit((scheme, parts.netloc, parts.path, parts.query, parts.fragment))


def get_database_url(database_url: str | None = None) -> str:
    """Resolve the PostgreSQL/PostGIS connection URL from args, env, or .env."""
    if database_url:
        return _libpq_url(database_url)

    load_dotenv(REPO_ROOT / ".env")

    env_url = os.getenv("DATABASE_URL")
    if env_url:
        return _libpq_url(env_url)

    user = os.getenv("POSTGRES_USER", "skyhaler")
    password = os.getenv("POSTGRES_PASSWORD", "skyhaler")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    db = os.getenv("POSTGRES_DB", "skyhaler")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


def classify_risk(risk_value: float, thresholds: tuple[float, float]) -> str:
    """Classify a numeric risk value into low, medium, or high.

    The breaks in ``config.yaml`` (0.33 / 0.66) were calibrated on the old additive
    formula (``score + k * no2_norm``). The current multiplicative-amplifier formula
    (``score * (1 + k * no2_norm)``) has range ``[0, 1 + k]``, so these breaks are only
    a placeholder: ``run_loader`` warns about it and they should be recalibrated with
    ``scripts/suggest_thresholds.py``.
    """
    low_max, med_max = thresholds
    if risk_value < low_max:
        return "low"
    if risk_value < med_max:
        return "medium"
    return "high"


def compute_risk(score: float, no2_norm: float | None, k: float) -> float:
    """Combine the ambrosia score and normalized NO2 into a risk value.

    The formula makes NO2 a multiplier of pollen risk instead of a risk source of its
    own::

        risk = score * (1 + k * no2_norm)

    so ``score = 0`` yields ``0``, ``no2_norm = 0`` yields ``score`` and
    ``no2_norm = 1`` yields ``score * (1 + k)``. The result therefore lies in
    ``[0, 1 + k]`` and is intentionally **not** clamped to 1.

    A missing or non-finite NO2 value is treated as ``0`` (no amplification), so the
    risk stays equal to the score. ``k`` must be ``>= 0``.
    """
    if k < 0.0:
        raise ValueError(f"k must be >= 0, got {k}")
    no2 = 0.0 if no2_norm is None or not math.isfinite(no2_norm) else float(no2_norm)
    return float(score) * (1.0 + k * no2)


def percentile_bounds(
    arr: Any,
    valid_mask: Any,
    percentiles: tuple[float, float] = (5.0, 95.0),
) -> tuple[float, float] | None:
    """Return the ``(low, high)`` percentiles of the valid values, or None if none are valid."""
    import numpy as np

    if not np.any(valid_mask):
        return None
    low, high = (float(p) for p in np.percentile(arr[valid_mask], percentiles))
    return low, high


def apply_bounds(arr: Any, valid_mask: Any, bounds: tuple[float, float] | None) -> Any:
    """Scale valid values to [0, 1] with fixed ``(low, high)`` bounds; invalid values are 0.

    Degenerate bounds (``high <= low``, e.g. a constant raster) give 0 everywhere instead
    of dividing by zero, as ``normalize_array`` always did.
    """
    import numpy as np

    out = np.zeros_like(arr, dtype=np.float64)
    if bounds is None or not np.any(valid_mask):
        return out
    low, high = bounds
    if high <= low:
        return out
    out[valid_mask] = np.clip((arr[valid_mask] - low) / (high - low), 0.0, 1.0)
    return out


def normalize_array(
    arr: Any,
    valid_mask: Any,
    percentiles: tuple[float, float] = (5.0, 95.0),
) -> Any:
    """Scale valid values to [0, 1] using the configured percentiles."""
    return apply_bounds(arr, valid_mask, percentile_bounds(arr, valid_mask, percentiles))


def _valid_mask(values: Any, nodata: float | None = None) -> Any:
    """Mask non-finite values and the project's Drive export fill value (-9999)."""
    import numpy as np

    mask = np.isfinite(values)
    if nodata is not None:
        mask &= values != nodata
    mask &= np.abs(values - NODATA) > 1e-6
    return mask


def compute_target_grid(
    src_crs: str | None,
    src_bounds: tuple[float, float, float, float],
    src_width: int,
    src_height: int,
    metric_crs: str,
    resolution: float | None,
) -> tuple[Any, int, int]:
    """Return the destination transform/width/height in ``metric_crs``.

    With an explicit resolution the grid is snapped to multiples of it (shared
    ``grid.snap_grid``), so every period lands on the same cell lattice and cells line
    up across periods. Without a resolution the source extent/resolution is kept.
    """
    from rasterio.transform import Affine
    from rasterio.warp import calculate_default_transform, transform_bounds

    if not src_crs:
        raise ValueError("Source raster has no CRS; cannot reproject it to the metric CRS.")

    if resolution and resolution > 0:
        left, bottom, right, top = transform_bounds(
            src_crs, metric_crs, *src_bounds, densify_pts=21
        )
        grid = snap_grid(metric_crs, left, bottom, right, top, resolution)
        return Affine(*grid.transform), grid.width, grid.height

    dst_transform, dst_width, dst_height = calculate_default_transform(
        src_crs,
        metric_crs,
        src_width,
        src_height,
        *src_bounds,
    )
    return dst_transform, dst_width, dst_height


def _cell_polygon_ewkt(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    transformer: Any,
) -> str:
    """Transform a metric cell rectangle to EPSG:4326 EWKT."""
    xs = [x0, x1, x1, x0, x0]
    ys = [y0, y0, y1, y1, y0]
    lons, lats = transformer.transform(xs, ys)
    coords = ", ".join(f"{lon:.7f} {lat:.7f}" for lon, lat in zip(lons, lats))
    return f"SRID=4326;POLYGON(({coords}))"


def _pixel_polygon_ewkt(transform: Any, col: int, row: int, transformer: Any) -> str:
    """Polygon of one source pixel (any affine transform) as EPSG:4326 EWKT."""
    corners = [(col, row), (col + 1, row), (col + 1, row + 1), (col, row + 1), (col, row)]
    xs, ys = zip(*(transform @ corner for corner in corners))
    lons, lats = transformer.transform(list(xs), list(ys))
    coords = ", ".join(f"{lon:.7f} {lat:.7f}" for lon, lat in zip(lons, lats))
    return f"SRID=4326;POLYGON(({coords}))"


def _native_pixel_size_m(src: Any, metric_crs: str) -> float:
    """Approximate source pixel size in metric_crs units (the larger of the two axes)."""
    from rasterio.warp import calculate_default_transform

    transform, _, _ = calculate_default_transform(
        src.crs, metric_crs, src.width, src.height, *src.bounds
    )
    return max(abs(transform.a), abs(transform.e))


def _window_covering(
    src_transform: Any,
    src_crs: Any,
    src_width: int,
    src_height: int,
    metric_crs: str,
    metric_bounds: tuple[float, float, float, float],
) -> tuple[int, int, int, int]:
    """Row/col range ``(row0, row1, col0, col1)`` of source pixels touching metric_bounds."""
    from rasterio.warp import transform_bounds

    left, bottom, right, top = transform_bounds(metric_crs, src_crs, *metric_bounds, densify_pts=21)
    inverse = ~src_transform
    cols, rows = zip(
        *(inverse @ (x, y) for x, y in ((left, bottom), (left, top), (right, bottom), (right, top)))
    )
    col0 = max(0, math.floor(min(cols)))
    col1 = min(src_width, math.ceil(max(cols)))
    row0 = max(0, math.floor(min(rows)))
    row1 = min(src_height, math.ceil(max(rows)))
    return row0, row1, col0, col1


def _overlaps_rect(
    xs: list[float],
    ys: list[float],
    rect: tuple[float, float, float, float],
    tolerance: float = 1e-6,
) -> bool:
    """True if the convex polygon (xs, ys) and the axis-aligned rect share a positive area.

    Separating-axis test: two convex shapes are disjoint iff some edge normal of either
    shape separates their projections. Shapes that only touch along an edge or at a
    corner (overlap within ``tolerance``) count as disjoint.
    """
    left, bottom, right, top = rect
    if (
        max(xs) <= left + tolerance
        or min(xs) >= right - tolerance
        or max(ys) <= bottom + tolerance
        or min(ys) >= top - tolerance
    ):
        return False
    corners = ((left, bottom), (right, bottom), (right, top), (left, top))
    count = len(xs)
    for i in range(count):
        nx = ys[(i + 1) % count] - ys[i]
        ny = xs[i] - xs[(i + 1) % count]
        length = math.hypot(nx, ny)
        if length == 0.0:
            continue
        nx, ny = nx / length, ny / length
        poly = [x * nx + y * ny for x, y in zip(xs, ys)]
        box = [x * nx + y * ny for x, y in corners]
        if max(poly) <= min(box) + tolerance or max(box) <= min(poly) + tolerance:
            return False
    return True


def _native_no2_rows(
    period: PeriodInput,
    *,
    metric_crs: str,
    storage_crs: str,
    metric_bounds: tuple[float, float, float, float],
    norm_bounds: tuple[float, float] | None,
) -> list[tuple[str, float, float]]:
    """NO2 rows on the source raster's own pixels (no upsampling).

    Only pixels that overlap the risk grid extent with a positive area are kept (the S5P
    export is buffered beyond the study area). Each candidate pixel's corners are
    projected to ``metric_crs`` and tested exactly against the extent; pixels that only
    touch its edge are dropped. Pixel edges are treated as straight in ``metric_crs``,
    which is exact for a metric source and off by well under a millimetre for 0.01 degree
    pixels. Values are normalised with ``norm_bounds``, the same bounds used for
    the risk cells, so the NO2 layer and ``risk_cells.no2_normalized`` share one scale. A
    provided ``no2_norm_raster`` wins where it is valid, as on the risk grid.
    """
    import numpy as np
    import rasterio
    from pyproj import Transformer
    from rasterio.warp import Resampling, reproject

    with rasterio.open(period.no2_raster) as src:
        if not src.crs:
            raise ValueError(f"Raster has no CRS: {period.no2_raster}")
        values = src.read(1).astype(np.float64)
        valid = _valid_mask(values, src.nodata)
        src_transform, src_crs = src.transform, src.crs
        src_width, src_height = src.width, src.height

    norm = apply_bounds(values, valid, norm_bounds)
    if period.no2_norm_raster is not None:
        provided = np.full(values.shape, np.nan, dtype=np.float64)
        with rasterio.open(period.no2_norm_raster) as norm_src:
            if not norm_src.crs:
                raise ValueError(f"Raster has no CRS: {period.no2_norm_raster}")
            reproject(
                source=rasterio.band(norm_src, 1),
                destination=provided,
                src_transform=norm_src.transform,
                src_crs=norm_src.crs,
                src_nodata=norm_src.nodata if norm_src.nodata is not None else NODATA,
                dst_transform=src_transform,
                dst_crs=src_crs,
                dst_nodata=np.nan,
                resampling=Resampling.average,
            )
        provided_valid = _valid_mask(provided)
        norm = np.where(provided_valid, np.clip(provided, 0.0, 1.0), norm)

    row0, row1, col0, col1 = _window_covering(
        src_transform, src_crs, src_width, src_height, metric_crs, metric_bounds
    )
    if row0 >= row1 or col0 >= col1:
        return []

    # Pixel corners of the candidate window, projected once to the metric CRS.
    corner_cols, corner_rows = np.meshgrid(
        np.arange(col0, col1 + 1, dtype=np.float64),
        np.arange(row0, row1 + 1, dtype=np.float64),
    )
    a, b, c, d, e, f = src_transform[:6]
    src_xs = a * corner_cols + b * corner_rows + c
    src_ys = d * corner_cols + e * corner_rows + f
    to_metric = Transformer.from_crs(src_crs, metric_crs, always_xy=True)
    metric_xs, metric_ys = (
        np.asarray(v).reshape(src_xs.shape) for v in to_metric.transform(src_xs, src_ys)
    )

    transformer = Transformer.from_crs(src_crs, storage_crs, always_xy=True)
    rows: list[tuple[str, float, float]] = []
    for row_idx in range(row0, row1):
        for col_idx in range(col0, col1):
            if not valid[row_idx, col_idx]:
                continue
            i, j = row_idx - row0, col_idx - col0
            corner_index = ((i, j), (i, j + 1), (i + 1, j + 1), (i + 1, j))
            pixel_xs = [float(metric_xs[k]) for k in corner_index]
            pixel_ys = [float(metric_ys[k]) for k in corner_index]
            if not _overlaps_rect(pixel_xs, pixel_ys, metric_bounds):
                continue
            norm_val = float(norm[row_idx, col_idx])
            rows.append(
                (
                    _pixel_polygon_ewkt(src_transform, col_idx, row_idx, transformer),
                    float(values[row_idx, col_idx]),
                    norm_val if np.isfinite(norm_val) else 0.0,
                )
            )
    return rows


def read_and_align_rasters(
    period: PeriodInput,
    *,
    metric_crs: str,
    storage_crs: str,
    k: float,
    thresholds: tuple[float, float],
    normalise_percentiles: tuple[float, float],
    target_resolution_m: float | None,
) -> CellGridResult:
    """Read score and NO2 rasters, align in metric_crs, and build PostGIS rows.

    Risk cells always use the target grid. NO2 cells use the target grid only when the
    NO2 raster is at least as fine; a coarser raster (Sentinel-5P, ~1.1 km) is stored on
    its own pixels instead of being repeated ~100 times on the 100 m grid. "Native" below
    means the raster's own grid (for S5P the 0.01° L3 grid, itself regridded from the
    ~3.5 x 5.5 km TROPOMI footprint), not the instrument resolution.
    """
    import numpy as np
    import rasterio
    from pyproj import Transformer
    from rasterio.warp import Resampling, reproject

    with rasterio.open(period.score_raster) as score_src:
        dst_transform, dst_width, dst_height = compute_target_grid(
            score_src.crs,
            score_src.bounds,
            score_src.width,
            score_src.height,
            metric_crs,
            target_resolution_m,
        )
        score_arr = np.full((dst_height, dst_width), np.nan, dtype=np.float64)
        score_src_nodata = score_src.nodata if score_src.nodata is not None else NODATA
        reproject(
            source=rasterio.band(score_src, 1),
            destination=score_arr,
            src_transform=score_src.transform,
            src_crs=score_src.crs,
            src_nodata=score_src_nodata,
            dst_transform=dst_transform,
            dst_crs=metric_crs,
            dst_nodata=np.nan,
            resampling=Resampling.average,
        )
        score_src_nodata = score_src.nodata

    def _reproject_to_grid(path: Path) -> Any:
        arr = np.full((dst_height, dst_width), np.nan, dtype=np.float64)
        with rasterio.open(path) as src:
            if not src.crs:
                raise ValueError(f"Raster has no CRS: {path}")
            src_nodata = src.nodata if src.nodata is not None else NODATA
            reproject(
                source=rasterio.band(src, 1),
                destination=arr,
                src_transform=src.transform,
                src_crs=src.crs,
                src_nodata=src_nodata,
                dst_transform=dst_transform,
                dst_crs=metric_crs,
                dst_nodata=np.nan,
                resampling=Resampling.average,
            )
        return arr

    score_valid = _valid_mask(score_arr, score_src_nodata)
    no2_arr = _reproject_to_grid(period.no2_raster)
    no2_valid = _valid_mask(no2_arr)

    no2_bounds = percentile_bounds(no2_arr, no2_valid, normalise_percentiles)
    no2_norm_arr = apply_bounds(no2_arr, no2_valid, no2_bounds)
    if period.no2_norm_raster is not None:
        provided_norm = _reproject_to_grid(period.no2_norm_raster)
        provided_valid = _valid_mask(provided_norm)
        no2_norm_arr = np.where(provided_valid, np.clip(provided_norm, 0.0, 1.0), no2_norm_arr)

    if np.any(score_valid):
        score_min = float(np.min(score_arr[score_valid]))
        score_max = float(np.max(score_arr[score_valid]))
        if score_min < -1e-6 or score_max > 1.0 + 1e-6:
            warnings.warn(
                f"Score raster {period.score_raster} has values outside [0, 1] "
                f"({score_min:.3g}..{score_max:.3g}); the risk thresholds assume a 0-1 score.",
                RuntimeWarning,
                stacklevel=2,
            )

    with rasterio.open(period.no2_raster) as no2_src:
        no2_is_coarser = _native_pixel_size_m(no2_src, metric_crs) > max(
            abs(dst_transform.a), abs(dst_transform.e)
        ) * (1.0 + 1e-6)

    transformer = Transformer.from_crs(metric_crs, storage_crs, always_xy=True)

    risk_rows: list[tuple[str, float, float | None, float, str]] = []
    no2_rows: list[tuple[str, float, float]] = []

    for row_idx in range(dst_height):
        for col_idx in range(dst_width):
            has_score = bool(score_valid[row_idx, col_idx])
            has_no2 = bool(no2_valid[row_idx, col_idx])
            if not has_score and not has_no2:
                continue

            x0, y1 = dst_transform @ (col_idx, row_idx)
            x1, y0 = dst_transform @ (col_idx + 1, row_idx + 1)
            ewkt = _cell_polygon_ewkt(x0, y0, x1, y1, transformer)

            # Cells without valid NO2 carry no normalized value (NULL in the DB); a
            # missing observation is not the same as clean air.
            no2_norm_val: float | None = None
            if has_no2:
                candidate = float(no2_norm_arr[row_idx, col_idx])
                no2_norm_val = candidate if np.isfinite(candidate) else None

            if has_no2 and not no2_is_coarser:
                no2_rows.append(
                    (
                        ewkt,
                        float(no2_arr[row_idx, col_idx]),
                        0.0 if no2_norm_val is None else no2_norm_val,
                    )
                )

            if has_score:
                score_val = float(score_arr[row_idx, col_idx])
                risk_val = compute_risk(score_val, no2_norm_val, k)
                risk_rows.append(
                    (
                        ewkt,
                        score_val,
                        no2_norm_val,
                        risk_val,
                        classify_risk(risk_val, thresholds),
                    )
                )

    if no2_is_coarser:
        left, top = dst_transform.c, dst_transform.f
        right = left + dst_transform.a * dst_width
        bottom = top + dst_transform.e * dst_height
        no2_rows = _native_no2_rows(
            period,
            metric_crs=metric_crs,
            storage_crs=storage_crs,
            metric_bounds=(min(left, right), min(bottom, top), max(left, right), max(bottom, top)),
            norm_bounds=no2_bounds,
        )

    return CellGridResult(risk_rows=risk_rows, no2_rows=no2_rows)


def _copy_rows(cur: Any, table: str, columns: list[str], rows: list[tuple[Any, ...]]) -> None:
    """Bulk-insert rows into PostgreSQL using COPY FROM STDIN (CSV).

    Python ``None`` is written by csv.writer as an empty, unquoted field, which
    COPY ... FORMAT csv reads as NULL.
    """
    if not rows:
        return
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerows(rows)
    buf.seek(0)
    cols_sql = ", ".join(columns)
    cur.copy_expert(f"COPY {table} ({cols_sql}) FROM STDIN WITH (FORMAT csv)", buf)


def truncate_tables(conn: Any) -> None:
    """Truncate loader-managed tables for a clean reload.

    The caller owns the transaction and must commit (or roll back) afterwards.
    """
    with conn.cursor() as cur:
        cur.execute("TRUNCATE TABLE risk_cells, no2_cells, periods RESTART IDENTITY CASCADE;")


def load_period_to_db(
    conn: Any,
    period: PeriodInput,
    cells: CellGridResult,
    model_version: str = "v2",
    k: float = 0.5,
    params: dict[str, Any] | None = None,
    metrics: dict[str, Any] | None = None,
    replace: bool = True,
) -> tuple[int, int, int]:
    """Upsert period and bulk-insert risk_cells and no2_cells.

    The caller owns the transaction and must commit afterwards. Returns
    (period_id, inserted_risk_count, inserted_no2_count).

    Note: model_runs is upserted by the caller (run_loader) before the loop,
    so this function only handles periods, risk_cells, and no2_cells.
    """

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id FROM periods
            WHERE start_date = %s AND end_date = %s AND label = %s
            ORDER BY id ASC
            LIMIT 1;
            """,
            (period.start_date, period.end_date, period.label),
        )
        existing = cur.fetchone()
        if existing is not None:
            period_id = int(existing[0])
            if replace:
                cur.execute("DELETE FROM risk_cells WHERE period_id = %s;", (period_id,))
                cur.execute("DELETE FROM no2_cells WHERE period_id = %s;", (period_id,))
        else:
            cur.execute(
                """
                INSERT INTO periods (start_date, end_date, label)
                VALUES (%s, %s, %s)
                RETURNING id;
                """,
                (period.start_date, period.end_date, period.label),
            )
            period_id = int(cur.fetchone()[0])

        risk_copy_rows = [
            (geom, period_id, score, no2_norm, risk_val, risk_lvl, model_version)
            for geom, score, no2_norm, risk_val, risk_lvl in cells.risk_rows
        ]
        _copy_rows(
            cur,
            "risk_cells",
            [
                "geom",
                "period_id",
                "ambrosia_score",
                "no2_normalized",
                "risk_value",
                "risk_level",
                "model_version",
            ],
            risk_copy_rows,
        )

        no2_copy_rows = [
            (geom, period_id, no2_mol, no2_norm) for geom, no2_mol, no2_norm in cells.no2_rows
        ]
        _copy_rows(
            cur,
            "no2_cells",
            ["geom", "period_id", "no2_mol_m2", "no2_normalized"],
            no2_copy_rows,
        )

    return period_id, len(cells.risk_rows), len(cells.no2_rows)


def discover_periods_from_manifest(manifest_path: Path) -> list[PeriodInput]:
    """Load period definitions from a YAML or JSON manifest file."""
    raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    items = raw["periods"] if isinstance(raw, dict) and "periods" in raw else raw
    if not isinstance(items, list):
        raise ValueError("Manifest must be a list of periods or a mapping with a 'periods' key.")

    base_dir = manifest_path.parent
    periods: list[PeriodInput] = []
    for item in items:
        score_p = Path(item["score_raster"])
        no2_p = Path(item["no2_raster"])
        no2_norm_p = Path(item["no2_norm_raster"]) if item.get("no2_norm_raster") else None
        if item.get("risk_raster"):
            warnings.warn(
                f"Ignoring risk_raster '{item['risk_raster']}' from {manifest_path}: it was "
                "produced with the old formula and risk is recomputed from score and NO2.",
                RuntimeWarning,
                stacklevel=2,
            )
        periods.append(
            PeriodInput(
                start_date=date.fromisoformat(str(item["start_date"])),
                end_date=date.fromisoformat(str(item["end_date"])),
                label=str(item["label"]),
                score_raster=score_p if score_p.is_absolute() else base_dir / score_p,
                no2_raster=no2_p if no2_p.is_absolute() else base_dir / no2_p,
                no2_norm_raster=(
                    None
                    if no2_norm_p is None
                    else (no2_norm_p if no2_norm_p.is_absolute() else base_dir / no2_norm_p)
                ),
            )
        )
    return periods


def _period_dates(
    label: str, config_periods: dict[str, tuple[date, date]]
) -> tuple[date, date] | None:
    """Dates for a directory label, or None when the label is not a period name."""
    if label in config_periods:
        return config_periods[label]
    try:
        start_text, end_text = label.split("_", 1)
        return date.fromisoformat(start_text), date.fromisoformat(end_text)
    except ValueError:
        return None


def discover_periods_from_dir(data_dir: Path, config: Config) -> list[PeriodInput]:
    """Discover period rasters from subdirectories in data_dir.

    Expected layout:
      <data_dir>/<label>/score.tif
      <data_dir>/<label>/no2.tif
    Where <label> is either 'YYYY-MM-DD_YYYY-MM-DD' or matched against config.periods().
    A directory that looks like a period but is missing a raster raises instead of being
    silently skipped, so a partial export cannot masquerade as a successful load.
    """
    config_periods = {
        f"{start.isoformat()}_{end.isoformat()}": (start, end) for start, end in config.periods()
    }
    discovered: list[PeriodInput] = []
    for sub in sorted(data_dir.iterdir()):
        if not sub.is_dir():
            continue

        label = sub.name
        dates = _period_dates(label, config_periods)
        score_path = sub / "score.tif"
        no2_path = sub / "no2.tif"
        missing = [path.name for path in (score_path, no2_path) if not path.exists()]

        if dates is None:
            if missing == ["score.tif", "no2.tif"]:
                continue  # not a period directory at all (e.g. quicklooks)
            raise ValueError(
                f"Cannot infer start/end dates for directory '{label}'. "
                "Name it 'YYYY-MM-DD_YYYY-MM-DD' or use --manifest."
            )
        if missing:
            raise ValueError(
                f"Period directory '{label}' is incomplete: missing {', '.join(missing)}."
            )

        start_d, end_d = dates
        no2_norm = sub / "no2_normalized.tif"
        risk_path = sub / "risk.tif"
        if risk_path.exists():
            warnings.warn(
                f"Ignoring {risk_path}: pre-computed risk rasters use the old additive "
                "formula and are not comparable; risk is recomputed from score and NO2.",
                RuntimeWarning,
                stacklevel=2,
            )
        discovered.append(
            PeriodInput(
                start_date=start_d,
                end_date=end_d,
                label=label,
                score_raster=score_path,
                no2_raster=no2_path,
                no2_norm_raster=no2_norm if no2_norm.exists() else None,
            )
        )
    return discovered


class LoaderDataWarning(UserWarning):
    """Data or configuration that loads, but probably not as intended."""


def no2_normalisation_mode(periods: list[PeriodInput]) -> str:
    """How NO2 is normalised in a load, stored in ``model_runs.params``.

    ``season`` when every period has ``no2_normalized.tif`` (season percentiles, windows
    comparable), ``per_window`` when none has (the loader normalises each window on its own),
    ``mixed`` otherwise.
    """
    missing = sum(period.no2_norm_raster is None for period in periods)
    if missing == 0:
        return "season"
    return "per_window" if missing == len(periods) else "mixed"


def run_loader(
    periods: list[PeriodInput],
    config: Config | None = None,
    target_resolution_m: float | None = None,
    model_version: str = "v2",
    truncate: bool = False,
    database_url: str | None = None,
) -> list[tuple[int, int, int]]:
    """Load all given periods into PostGIS in a single transaction.

    Either every period is loaded, or the database is left untouched (including the
    optional truncate).
    """
    import psycopg2

    cfg = config or load_config()
    db_url = get_database_url(database_url)

    if target_resolution_m is None:
        target_resolution_m = cfg.risk.resolution_m
    resolution = target_resolution_m if target_resolution_m > 0 else None

    if cfg.risk.thresholds_calibrated_for != RISK_FORMULA:
        warnings.warn(
            "risk thresholds "
            f"{list(cfg.risk.thresholds)} were calibrated for the "
            f"'{cfg.risk.thresholds_calibrated_for}' formula, but risk_formula is "
            f"'{RISK_FORMULA}' (risk in [0, 1 + k]); classes may be skewed. "
            "Recalibrate with scripts/suggest_thresholds.py and set "
            "risk.thresholds_calibrated_for.",
            RuntimeWarning,
            stacklevel=2,
        )

    thresholds_model = cfg.risk.thresholds_model
    if thresholds_model is not None and thresholds_model != model_version:
        warnings.warn(
            f"risk.thresholds {list(cfg.risk.thresholds)} were computed for model "
            f"'{thresholds_model}', but this load is '{model_version}': its risk_level would use "
            "another model's class breaks. Set risk.thresholds and risk.thresholds_model for "
            f"'{model_version}' first (scripts/suggest_thresholds.py).",
            LoaderDataWarning,
            stacklevel=2,
        )

    no2_normalisation = no2_normalisation_mode(periods)
    if no2_normalisation != "season":
        missing = [period.label for period in periods if period.no2_norm_raster is None]
        warnings.warn(
            f"No no2_normalized.tif for {len(missing)} of {len(periods)} period(s) "
            f"({', '.join(missing)}): NO2 is normalised within each window instead of on the "
            "season scale, so risk_value and risk_level differ from a season-normalised load. "
            "Put no2_normalized.tif next to each no2.tif.",
            LoaderDataWarning,
            stacklevel=2,
        )

    params = {
        "risk_formula": RISK_FORMULA,
        "k": cfg.risk.k,
        "resolution_m": resolution,
        "crs": cfg.crs.metric,
        "storage_crs": cfg.crs.storage,
        "thresholds": list(cfg.risk.thresholds),
        "thresholds_model": thresholds_model,
        "normalise_percentiles": list(cfg.sentinel5p.normalise_percentiles),
        "no2_normalisation": no2_normalisation,
    }

    results: list[tuple[int, int, int]] = []
    with closing(psycopg2.connect(db_url)) as conn:
        try:
            if truncate:
                truncate_tables(conn)

            # Upsert model_runs once: merge params/k into the row, preserve existing metrics.
            # Params are merged (||), not replaced, so keys written by the trainer
            # (params.model, risk_formula) survive a later load of the same version.
            params_json = json.dumps(params)
            metrics_json = json.dumps({})
            with conn.cursor() as cur:
                # Never mix cells computed with different formulas in one version.
                cur.execute("SELECT params FROM model_runs WHERE version = %s;", (model_version,))
                existing = cur.fetchone()
                existing_formula = None
                if existing is not None:
                    existing_params = existing[0] or {}
                    if isinstance(existing_params, str):
                        existing_params = json.loads(existing_params)
                    existing_formula = existing_params.get("risk_formula")
                    if existing_formula != RISK_FORMULA:
                        raise ValueError(
                            f"model_runs version '{model_version}' was computed with "
                            f"risk_formula={existing_formula!r}, not {RISK_FORMULA!r}. "
                            "Use a new --model-version instead of overwriting it."
                        )

                cur.execute(
                    """
                    INSERT INTO model_runs (version, params, k, metrics)
                    VALUES (%s, %s::jsonb, %s, %s::jsonb)
                    ON CONFLICT (version) DO UPDATE
                    SET params = model_runs.params || EXCLUDED.params,
                        k = EXCLUDED.k
                        -- metrics intentionally not updated: preserve provenance
                    """,
                    (model_version, params_json, cfg.risk.k, metrics_json),
                )

            for period in periods:
                cells = read_and_align_rasters(
                    period,
                    metric_crs=cfg.crs.metric,
                    storage_crs=cfg.crs.storage,
                    k=cfg.risk.k,
                    thresholds=cfg.risk.thresholds,
                    normalise_percentiles=cfg.sentinel5p.normalise_percentiles,
                    target_resolution_m=resolution,
                )
                res = load_period_to_db(
                    conn=conn,
                    period=period,
                    cells=cells,
                    model_version=model_version,
                    k=cfg.risk.k,
                    params=params,
                    metrics={},  # unused; kept for signature compatibility
                    replace=True,
                )
                results.append(res)

            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return results
