from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

MODEL_VERSION = "rf-v1"
POSITIVE_LABEL = "ruderal"  # the one positive D002 class; all others are negatives
NODATA = -9999.0
DECISION_THRESHOLD = 0.5

DEFAULT_S2_FEATURES: tuple[str, ...] = ("NDVI", "NDMI", "MNDWI", "BSI", "B4", "B8", "B11")
DEFAULT_S1_FEATURES: tuple[str, ...] = ("VV", "VH")


@dataclass(frozen=True)
class WindowInput:
    """Sentinel-2 composite of one window; one score.tif is written per window."""

    start: date
    end: date
    s2_path: Path

    @property
    def label(self) -> str:
        return f"{self.start.isoformat()}_{self.end.isoformat()}"


@dataclass(frozen=True)
class S1Composite:
    """Sentinel-1 composite. Its windows need not match the S2 ones (e.g. monthly vs dekad)."""

    start: date
    end: date
    path: Path


@dataclass(frozen=True)
class FeatureSpec:
    s2_features: tuple[str, ...] = DEFAULT_S2_FEATURES
    s1_features: tuple[str, ...] = DEFAULT_S1_FEATURES
    s1_composites: tuple[S1Composite, ...] = ()
    # Band order of files without band descriptions (as exported by the compositing scripts).
    s2_order: tuple[str, ...] = ()
    s1_order: tuple[str, ...] = ()


@dataclass(frozen=True)
class RfParams:
    n_estimators: int = 300
    min_samples_leaf: int = 5
    max_features: str = "sqrt"
    max_depth: int | None = None
    class_weight: str = "balanced_subsample"
    max_pixels_per_polygon: int = 500
    min_valid_share: float = 0.5
    random_state: int = 14
    n_jobs: int = -1

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TrainingPolygon:
    id: int
    label: str
    split: str  # "train" | "test"
    geometry: dict[str, Any]  # GeoJSON geometry in the raster CRS (EPSG:32635)


@dataclass(frozen=True)
class Grid:
    height: int
    width: int
    transform: Any
    crs: Any


@dataclass
class TrainingData:
    X: np.ndarray  # (n, F) float32
    polygon: np.ndarray  # (n,) index into the polygon list
    y: np.ndarray  # (n,) 1 = ruderal, 0 = other
    split: np.ndarray  # (n,) "train" | "test"


@dataclass
class Evaluation:
    pixel: dict[str, Any] = field(default_factory=dict)
    polygon: dict[str, Any] = field(default_factory=dict)
    per_class: dict[str, Any] = field(default_factory=dict)


# ------------------------------------------------------------------------------ features


def feature_names(windows: Sequence[WindowInput], spec: FeatureSpec) -> list[str]:
    names: list[str] = []
    for window in windows:
        tag = f"{window.start:%m%d}_{window.end:%m%d}"
        names += [f"{tag}_s2_{band}" for band in spec.s2_features]
    for composite in spec.s1_composites:
        tag = f"{composite.start:%m%d}_{composite.end:%m%d}"
        names += [f"{tag}_s1_{band}" for band in spec.s1_features]
    return names


def read_grid(path: Path) -> Grid:
    import rasterio

    with rasterio.open(path) as src:
        return Grid(height=src.height, width=src.width, transform=src.transform, crs=src.crs)


def check_same_grid(windows: Sequence[WindowInput], spec: FeatureSpec | None = None) -> Grid:
    paths = [w.s2_path for w in windows]
    if spec is not None:
        paths += [c.path for c in spec.s1_composites]
    if not paths:
        raise ValueError("no composites to read")
    reference = read_grid(paths[0])
    for path in paths[1:]:
        grid = read_grid(path)
        if (grid.height, grid.width, grid.transform) != (
            reference.height,
            reference.width,
            reference.transform,
        ):
            raise ValueError(
                f"{path} is not on the same grid as {paths[0]} "
                f"({grid.width}x{grid.height} vs {reference.width}x{reference.height})"
            )
    return reference


def _band_indexes(src: Any, wanted: Sequence[str], order: Sequence[str], path: Path) -> list[int]:
    names = list(src.descriptions)
    if not any(names):
        names = list(order)
    missing = [band for band in wanted if band not in names]
    if missing:
        raise ValueError(f"{path}: missing bands {missing}; available: {names}")
    return [names.index(band) + 1 for band in wanted]


def _read_bands(
    path: Path,
    wanted: Sequence[str],
    order: Sequence[str],
    row_off: int,
    n_rows: int,
) -> np.ndarray:
    """Bands as (n_rows, width, len(wanted)) float32; nodata becomes NaN."""
    import rasterio
    from rasterio.windows import Window

    with rasterio.open(path) as src:
        indexes = _band_indexes(src, wanted, order, path)
        data = src.read(indexes, window=Window(0, row_off, src.width, n_rows)).astype("float32")
        nodata = src.nodata
    invalid = ~np.isfinite(data) | (np.abs(data - NODATA) < 1e-6)
    if nodata is not None:
        invalid |= data == nodata
    data[invalid] = np.nan
    return np.moveaxis(data, 0, -1)


def read_feature_block(
    windows: Sequence[WindowInput], spec: FeatureSpec, row_off: int, n_rows: int, width: int
) -> np.ndarray:
    """Seasonal signature of ``n_rows`` image rows as (n_rows, width, F) float32."""
    parts: list[np.ndarray] = []
    for window in windows:
        parts.append(_read_bands(window.s2_path, spec.s2_features, spec.s2_order, row_off, n_rows))
    for composite in spec.s1_composites:
        parts.append(_read_bands(composite.path, spec.s1_features, spec.s1_order, row_off, n_rows))
    return np.concatenate(parts, axis=-1)


_S1_NAME = re.compile(r"^s1_(\d{4})_(dekad|month)_(\d{2})(\d{2})_(\d{2})(\d{2})\.tif$")


def find_s1_composites(s1_dir: Path, year: int) -> list[S1Composite]:
    by_type: dict[str, list[S1Composite]] = {}
    for path in sorted(Path(s1_dir).glob("s1_*.tif")):
        match = _S1_NAME.match(path.name)
        if not match or int(match.group(1)) != year:
            continue
        kind, m1, d1, m2, d2 = match.group(2), *(int(g) for g in match.groups()[2:])
        composite = S1Composite(date(year, m1, d1), date(year, m2, d2), path)
        by_type.setdefault(kind, []).append(composite)
    if not by_type:
        return []
    best = max(by_type, key=lambda kind: len(by_type[kind]))
    return sorted(by_type[best], key=lambda c: c.start)


def iter_blocks(
    windows: Sequence[WindowInput], spec: FeatureSpec, grid: Grid, block_rows: int = 256
):
    for row_off in range(0, grid.height, block_rows):
        n_rows = min(block_rows, grid.height - row_off)
        yield row_off, n_rows, read_feature_block(windows, spec, row_off, n_rows, grid.width)


# ------------------------------------------------------------------------------- samples


def polygon_index_raster(
    polygons: Sequence[TrainingPolygon], shape: tuple[int, int], transform: Any
) -> np.ndarray:
    """Raster of polygon indexes (-1 outside every polygon), on the analysis grid."""
    from rasterio.features import rasterize

    shapes = [(polygon.geometry, index) for index, polygon in enumerate(polygons)]
    if not shapes:
        return np.full(shape, -1, dtype="int32")
    return rasterize(shapes, out_shape=shape, transform=transform, fill=-1, dtype="int32")


def subsample_mask(poly_index: np.ndarray, max_per_polygon: int, seed: int) -> np.ndarray:
    ys, xs = np.nonzero(poly_index >= 0)
    ids = poly_index[ys, xs]
    if max_per_polygon > 0 and len(ids):
        permutation = np.random.default_rng(seed).permutation(len(ids))
        order = permutation[np.argsort(ids[permutation], kind="stable")]
        sorted_ids = ids[order]
        starts = np.concatenate(([0], np.flatnonzero(np.diff(sorted_ids)) + 1))
        counts = np.diff(np.concatenate((starts, [len(sorted_ids)])))
        rank = np.arange(len(sorted_ids)) - np.repeat(starts, counts)
        keep = np.sort(order[rank < max_per_polygon])
        ys, xs = ys[keep], xs[keep]
    mask = np.zeros(poly_index.shape, dtype=bool)
    mask[ys, xs] = True
    return mask


def valid_rows(X: np.ndarray, min_valid_share: float) -> np.ndarray:
    return np.isfinite(X).mean(axis=1) >= min_valid_share


def collect_training_data(
    windows: Sequence[WindowInput],
    spec: FeatureSpec,
    polygons: Sequence[TrainingPolygon],
    grid: Grid,
    params: RfParams,
    block_rows: int = 256,
) -> TrainingData:
    """Feature vectors of the pixels inside the labelled polygons."""
    poly_index = polygon_index_raster(polygons, (grid.height, grid.width), grid.transform)
    mask = subsample_mask(poly_index, params.max_pixels_per_polygon, params.random_state)

    xs: list[np.ndarray] = []
    ids: list[np.ndarray] = []
    for row_off, n_rows, block in iter_blocks(windows, spec, grid, block_rows):
        block_mask = mask[row_off : row_off + n_rows]
        if block_mask.any():
            xs.append(block[block_mask])
            ids.append(poly_index[row_off : row_off + n_rows][block_mask])
    n_features = len(feature_names(windows, spec))
    X = np.concatenate(xs) if xs else np.empty((0, n_features), np.float32)
    polygon = np.concatenate(ids) if ids else np.empty((0,), np.int32)

    keep = valid_rows(X, params.min_valid_share) if len(X) else np.zeros(0, dtype=bool)
    X, polygon = X[keep], polygon[keep]
    labels = np.array([p.label for p in polygons])
    splits = np.array([p.split for p in polygons])
    return TrainingData(
        X=X,
        polygon=polygon,
        y=(labels[polygon] == POSITIVE_LABEL).astype(int) if len(polygon) else polygon,
        split=splits[polygon] if len(polygon) else np.array([], dtype=str),
    )


# --------------------------------------------------------------------------------- model


def make_model(params: RfParams) -> Any:
    from sklearn.ensemble import RandomForestClassifier

    return RandomForestClassifier(
        n_estimators=params.n_estimators,
        min_samples_leaf=params.min_samples_leaf,
        max_features=params.max_features,
        max_depth=params.max_depth,
        class_weight=params.class_weight,
        random_state=params.random_state,
        n_jobs=params.n_jobs,
    )


def fit_model(X: np.ndarray, y: np.ndarray, params: RfParams) -> Any:
    if len(X) == 0:
        raise ValueError("no training pixels")
    if len(set(y.tolist())) < 2:
        raise ValueError("training data needs both the ruderal class and at least one negative")
    model = make_model(params)
    model.fit(X, y)
    return model


def _positive_proba(model: Any, X: np.ndarray) -> np.ndarray:
    column = list(model.classes_).index(1)
    return model.predict_proba(X)[:, column]


def _num(value: float | None, digits: int = 4) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits)


def _binary_metrics(y: np.ndarray, p: np.ndarray) -> dict[str, Any]:
    from sklearn.metrics import (
        accuracy_score,
        average_precision_score,
        brier_score_loss,
        confusion_matrix,
        precision_recall_fscore_support,
        roc_auc_score,
    )

    out: dict[str, Any] = {
        "n": int(len(y)),
        "n_positive": int(y.sum()),
        "threshold": DECISION_THRESHOLD,
    }
    if len(y) == 0:
        return out
    predicted = (p >= DECISION_THRESHOLD).astype(int)
    precision, recall, f1, _ = precision_recall_fscore_support(
        y, predicted, average="binary", zero_division=0
    )
    tn, fp, fn, tp = confusion_matrix(y, predicted, labels=[0, 1]).ravel()
    out.update(
        accuracy=_num(accuracy_score(y, predicted)),
        precision=_num(precision),
        recall=_num(recall),
        f1=_num(f1),
        brier=_num(brier_score_loss(y, p)),
        confusion={"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
    )
    if 0 < y.sum() < len(y):
        out.update(
            auc=_num(roc_auc_score(y, p)), average_precision=_num(average_precision_score(y, p))
        )
    else:  # AUC is undefined with a single class
        out.update(auc=None, average_precision=None)
    return out


def evaluate(
    model: Any, data: TrainingData, polygons: Sequence[TrainingPolygon], split: str = "test"
) -> Evaluation:
    """Metrics on the pixels of the ``split`` polygons, per pixel, per polygon and per class."""
    chosen = data.split == split
    X, y, poly = data.X[chosen], data.y[chosen], data.polygon[chosen]
    result = Evaluation()
    if len(X) == 0:
        return result

    p = _positive_proba(model, X)
    result.pixel = _binary_metrics(y, p)

    polygon_ids = np.unique(poly)
    mean_p = np.array([p[poly == i].mean() for i in polygon_ids])
    polygon_y = np.array([int(polygons[i].label == POSITIVE_LABEL) for i in polygon_ids])
    result.polygon = _binary_metrics(polygon_y, mean_p)

    for label in sorted({polygons[i].label for i in polygon_ids}):
        in_class = np.array([polygons[i].label == label for i in poly])
        result.per_class[label] = {
            "polygons": int(sum(polygons[i].label == label for i in polygon_ids)),
            "pixels": int(in_class.sum()),
            "mean_score": _num(p[in_class].mean()),
            "share_above_0_5": _num((p[in_class] >= DECISION_THRESHOLD).mean()),
        }
    return result


def top_features(model: Any, names: Sequence[str], n: int = 15) -> list[dict[str, Any]]:
    order = np.argsort(model.feature_importances_)[::-1][:n]
    return [
        {"feature": names[i], "importance": _num(model.feature_importances_[i], 5)} for i in order
    ]


# ----------------------------------------------------------------------------- prediction


def predict_probability(
    model: Any,
    windows: Sequence[WindowInput],
    spec: FeatureSpec,
    grid: Grid,
    params: RfParams,
    block_rows: int = 256,
) -> np.ndarray:
    """Seasonal ruderal probability on the whole grid; NaN where too few observations."""
    out = np.full((grid.height, grid.width), np.nan, dtype="float32")
    for row_off, n_rows, block in iter_blocks(windows, spec, grid, block_rows):
        flat = block.reshape(-1, block.shape[-1])
        valid = valid_rows(flat, params.min_valid_share)
        scores = np.full(len(flat), np.nan, dtype="float32")
        if valid.any():
            scores[valid] = _positive_proba(model, flat[valid])
        out[row_off : row_off + n_rows] = scores.reshape(n_rows, grid.width)
    return out


def _write_raster(
    path: Path, data: np.ndarray, grid: Grid, description: str, tags: dict[str, str]
) -> None:
    import rasterio

    path.parent.mkdir(parents=True, exist_ok=True)
    filled = np.where(np.isfinite(data), data, NODATA).astype("float32")
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=grid.height,
        width=grid.width,
        count=1,
        dtype="float32",
        crs=grid.crs,
        transform=grid.transform,
        nodata=NODATA,
        compress="deflate",
    ) as dst:
        dst.write(filled, 1)
        dst.set_band_description(1, description)
        dst.update_tags(**tags)


def write_score_rasters(
    probability: np.ndarray,
    grid: Grid,
    windows: Sequence[WindowInput],
    out_dir: Path,
    weight_for: Callable[[date, date], float],
    model_version: str = MODEL_VERSION,
) -> list[tuple[str, float, Path]]:
    """Write ``<out_dir>/<start>_<end>/score.tif`` (the layout ``load_results.py`` expects).

    ``score = seasonal probability x season weight`` of the window, like ``rules-v1``, so the
    score stays in [0, 1]. The unweighted seasonal probability goes to
    ``<out_dir>/ambrosia_probability.tif``.
    """
    out_dir = Path(out_dir)
    _write_raster(
        out_dir / "ambrosia_probability.tif",
        probability,
        grid,
        "ambrosia_probability",
        {"MODEL_VERSION": model_version},
    )
    written: list[tuple[str, float, Path]] = []
    for window in windows:
        weight = float(weight_for(window.start, window.end))
        path = out_dir / window.label / "score.tif"
        _write_raster(
            path,
            probability * weight,
            grid,
            "ambrosia_score",
            {
                "MODEL_VERSION": model_version,
                "SEASON_WEIGHT": f"{weight:.4f}",
                "SOURCE_S2": window.s2_path.name,
            },
        )
        written.append((window.label, weight, path))
    return written


# ------------------------------------------------------------------------------ database


def fetch_training_polygons(
    conn: Any, metric_epsg: int = 32635, acquired_from: date | None = None
) -> list[TrainingPolygon]:
    """Training polygons from PostGIS, reprojected to the raster CRS.

    ``acquired_from`` keeps only polygons drawn on imagery acquired on or after that date, e.g.
    to drop labels from years before the 2023 composites (land cover changes between years).
    """
    import json

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, label, split, ST_AsGeoJSON(ST_Transform(geom, %s))
            FROM training_polygons
            WHERE %s::date IS NULL OR acquired_on >= %s::date
            ORDER BY id
            """,
            (metric_epsg, acquired_from, acquired_from),
        )
        return [
            TrainingPolygon(int(pid), str(label), str(split), json.loads(geojson))
            for pid, label, split, geojson in cur.fetchall()
        ]


def save_model_run(
    conn: Any, version: str, k: float, params: dict[str, Any], metrics: dict[str, Any]
) -> None:
    """Upsert ``model_runs``; the caller commits.

    ``params`` are merged into the existing JSON (``||``), so the keys the loader writes
    (resolution, thresholds ...) and the ones written here survive each other. ``metrics`` is
    replaced by this training run but only under the ``training`` key, so the ``validation``
    block written by ``validate_score.py`` is kept.
    """
    import json

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO model_runs (version, params, k, metrics)
            VALUES (%s, %s::jsonb, %s, %s::jsonb)
            ON CONFLICT (version) DO UPDATE
            SET params = model_runs.params || EXCLUDED.params,
                k = EXCLUDED.k,
                metrics = model_runs.metrics || EXCLUDED.metrics
            """,
            (version, json.dumps(params), k, json.dumps(metrics)),
        )
