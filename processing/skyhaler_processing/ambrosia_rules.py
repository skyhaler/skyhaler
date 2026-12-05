from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from skyhaler_processing.grid import NODATA

RULES_VERSION = "rules-v1"

S2_REQUIRED = ("NDVI", "MNDWI", "BSI")
S1_BAND = "VH"  # dB, see sentinel1.output_bands

# Windows that start on or after this (month, day) count as "late season" for the NDVI rule.
LATE_SEASON_START = (8, 1)

# Ragweed season as (month, day, weight): linear in between, flat outside. Pollen peaks from
# the second half of August to mid-September in the region.
SEASON_POINTS: tuple[tuple[int, int, float], ...] = (
    (5, 1, 0.05),
    (7, 1, 0.25),
    (8, 15, 1.0),
    (9, 15, 1.0),
    (9, 30, 0.7),
    (10, 31, 0.3),
)


@dataclass(frozen=True)
class RuleParams:
    ndvi_up: tuple[float, float] = (0.30, 0.50)  # late-season NDVI: bare/dry -> green
    ndvi_dense: tuple[float, float] = (0.78, 0.90)  # herbaceous -> dense canopy (forest)
    mndwi_water: tuple[float, float] = (-0.05, 0.10)  # land -> open water
    bsi_bare: tuple[float, float] = (0.0, 0.15)  # vegetated -> bare soil / built-up
    vh_woody_db: tuple[float, float] = (-15.0, -12.0)  # herbs -> trees / buildings
    vh_mowing_db: tuple[float, float] = (1.5, 3.5)  # VH range across composites: steady -> mown
    ndmi_moist: tuple[float, float] = (0.0, 0.20)  # dry -> moist canopy
    moisture_weight: float = 0.4  # share of the score that depends on NDMI (0..1)


DEFAULT_PARAMS = RuleParams()


def ramp(values: Any, low: float, high: float) -> Any:
    if high <= low:
        raise ValueError(f"ramp needs low < high, got ({low}, {high})")
    return np.clip((np.asarray(values, dtype=np.float64) - low) / (high - low), 0.0, 1.0)


def clean(values: Any) -> Any:
    array = np.asarray(values, dtype=np.float64).copy()
    array[~np.isfinite(array)] = np.nan
    array[np.isclose(array, NODATA)] = np.nan
    return array


def _day_of_year(month: int, day: int) -> int:
    return date(2001, month, min(day, 28) if month == 2 else day).timetuple().tm_yday


def season_weight(start: date, end: date) -> float:
    middle = start + (end - start) / 2
    days = [_day_of_year(month, day) for month, day, _ in SEASON_POINTS]
    weights = [weight for _, _, weight in SEASON_POINTS]
    return float(np.interp(_day_of_year(middle.month, middle.day), days, weights))


def is_late_season(start: date) -> bool:
    return (start.month, start.day) >= LATE_SEASON_START


def ambrosia_score(
    ndvi: Any,
    mndwi: Any,
    bsi: Any,
    ndmi: Any | None = None,
    vh_db: Any | None = None,
    vh_range_db: Any | None = None,
    weight: float = 1.0,
    params: RuleParams = DEFAULT_PARAMS,
) -> Any:
    """Score 0..1 per cell as float32; ``NODATA`` where NDVI, MNDWI or BSI is invalid.

    ``ndvi`` is the late-season NDVI. ``ndmi``, ``vh_db`` (mean VH, dB) and ``vh_range_db``
    (max - min of VH across the composites, dB) are optional: where they are missing (or the
    whole input is ``None``) the matching rule is skipped instead of discarding the cell.
    """
    if not 0.0 <= weight <= 1.0:
        raise ValueError(f"weight must be in [0, 1], got {weight}")
    if not 0.0 <= params.moisture_weight <= 1.0:
        raise ValueError(f"moisture_weight must be in [0, 1], got {params.moisture_weight}")

    ndvi, mndwi, bsi = clean(ndvi), clean(mndwi), clean(bsi)
    valid = np.isfinite(ndvi) & np.isfinite(mndwi) & np.isfinite(bsi)

    with np.errstate(invalid="ignore"):
        greenness = ramp(ndvi, *params.ndvi_up) * (1.0 - ramp(ndvi, *params.ndvi_dense))
        not_water = 1.0 - ramp(mndwi, *params.mndwi_water)
        not_bare = 1.0 - ramp(bsi, *params.bsi_bare)
        not_woody = _optional(vh_db, lambda v: 1.0 - ramp(v, *params.vh_woody_db), ndvi)
        no_mowing = _optional(vh_range_db, lambda v: 1.0 - ramp(v, *params.vh_mowing_db), ndvi)
        share = params.moisture_weight
        moisture = _optional(
            ndmi, lambda v: (1.0 - share) + share * ramp(v, *params.ndmi_moist), ndvi
        )

        score = greenness * not_water * not_bare * not_woody * no_mowing * moisture * weight

    return np.where(valid, np.clip(score, 0.0, 1.0), NODATA).astype(np.float32)


def _optional(values: Any | None, membership: Any, like: Any) -> Any:
    if values is None:
        return np.ones_like(like)
    cleaned = clean(values)
    return np.where(np.isfinite(cleaned), membership(cleaned), 1.0)


# ------------------------------------------------------------------------------- GeoTIFF I/O


class _Accumulator:
    def __init__(self, shape: tuple[int, int]) -> None:
        self.total = np.zeros(shape, dtype=np.float32)
        self.count = np.zeros(shape, dtype=np.uint8)
        self.low = np.full(shape, np.inf, dtype=np.float32)
        self.high = np.full(shape, -np.inf, dtype=np.float32)

    def add(self, values: Any) -> None:
        ok = np.isfinite(values)
        data = np.where(ok, values, 0.0).astype(np.float32)
        self.total += data
        self.count += ok
        self.low = np.where(ok, np.minimum(self.low, data), self.low)
        self.high = np.where(ok, np.maximum(self.high, data), self.high)

    def mean(self) -> Any:
        out = np.full(self.total.shape, np.nan, dtype=np.float32)
        np.divide(self.total, self.count, out=out, where=self.count > 0)
        return out

    def span(self) -> Any:
        out = np.full(self.total.shape, np.nan, dtype=np.float32)
        np.subtract(self.high, self.low, out=out, where=self.count >= 2)
        return out


_S1_NAME = re.compile(r"^s1_(\d{4})_[a-z]+_\d{4}_\d{4}\.tif$")


def list_s1_composites(s1_dir: Path, year: int) -> list[Path]:
    found = []
    for path in sorted(s1_dir.glob("s1_*.tif")):
        match = _S1_NAME.match(path.name)
        if match is not None and int(match.group(1)) == year:
            found.append(path)
    return found


def read_band(dataset: Any, name: str, order: list[str] | None = None) -> Any:
    descriptions = list(dataset.descriptions)
    if name in descriptions:
        index = descriptions.index(name) + 1
    elif order is not None and name in order and len(order) == dataset.count:
        index = order.index(name) + 1
    else:
        raise ValueError(
            f"Banda «{name}» lipsește din {dataset.name}; benzi găsite: {descriptions}"
        )
    return clean(dataset.read(index))


def _has_band(dataset: Any, name: str, order: list[str] | None) -> bool:
    return name in dataset.descriptions or (
        order is not None and name in order and len(order) == dataset.count
    )


def compute_season(
    s2_files: list[tuple[date, date, Path]],
    s1_files: list[Path],
    out_dir: Path,
    params: RuleParams = DEFAULT_PARAMS,
    s2_order: list[str] | None = None,
    s1_order: list[str] | None = None,
) -> dict[str, Any]:
    """Source score of the season, written as ``<out_dir>/<start>_<end>/score.tif`` per window.

    ``s2_files`` are ``(start, end, path)`` of the Sentinel-2 composites that exist; every
    one of those windows is also written, scaled by its season weight. ``s1_files`` are the
    Sentinel-1 composites of the season (may be empty). Everything must share one grid.
    ``s2_order`` / ``s1_order`` are the band names in export order, used only when the files
    carry no band descriptions. Returns summary figures.
    """
    import rasterio

    if not s2_files:
        raise ValueError("Nu există niciun compozit Sentinel-2 de procesat.")

    grid = None
    late = mndwi = bsi = ndmi = vh = None
    late_windows = 0

    def check_grid(dataset: Any) -> tuple[Any, ...]:
        this = (dataset.width, dataset.height, dataset.transform, dataset.crs)
        if grid is not None and this != grid:
            raise ValueError(
                f"{Path(dataset.name).name} nu este pe aceeași grilă ca restul compozitelor; "
                "exportă-le pe aceeași grilă de analiză."
            )
        return this

    all_ndvi = None
    for start, _, path in s2_files:
        with rasterio.open(path) as s2:
            grid = check_grid(s2)
            if late is None:
                shape = (s2.height, s2.width)
                late, all_ndvi = _Accumulator(shape), _Accumulator(shape)
                mndwi, bsi, ndmi = _Accumulator(shape), _Accumulator(shape), _Accumulator(shape)
            ndvi = read_band(s2, "NDVI", s2_order)
            all_ndvi.add(ndvi)
            if is_late_season(start):
                late.add(ndvi)
                late_windows += 1
            mndwi.add(read_band(s2, "MNDWI", s2_order))
            bsi.add(read_band(s2, "BSI", s2_order))
            if _has_band(s2, "NDMI", s2_order):
                ndmi.add(read_band(s2, "NDMI", s2_order))

    for path in s1_files:
        with rasterio.open(path) as s1:
            grid = check_grid(s1)
            if vh is None:
                vh = _Accumulator((s1.height, s1.width))
            vh.add(read_band(s1, S1_BAND, s1_order))

    greenness = (late if late_windows else all_ndvi).mean()
    source = ambrosia_score(
        greenness,
        mndwi.mean(),
        bsi.mean(),
        ndmi=ndmi.mean() if ndmi.count.any() else None,
        vh_db=vh.mean() if vh is not None else None,
        vh_range_db=vh.span() if vh is not None else None,
        params=params,
    )

    width, height, transform, crs = grid
    valid = source != NODATA
    windows = []
    for start, end, path in s2_files:
        weight = season_weight(start, end)
        score = np.where(valid, source * np.float32(weight), np.float32(NODATA)).astype("float32")
        label = f"{start.isoformat()}_{end.isoformat()}"
        out_path = out_dir / label / "score.tif"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with rasterio.open(
            out_path,
            "w",
            driver="GTiff",
            width=width,
            height=height,
            count=1,
            dtype="float32",
            crs=crs,
            transform=transform,
            nodata=NODATA,
            compress="deflate",
            tiled=True,
            blockxsize=256,
            blockysize=256,
        ) as dst:
            dst.write(score, 1)
            dst.set_band_description(1, "ambrosia_score")
            dst.update_tags(
                RULES_VERSION=RULES_VERSION,
                SEASON_WEIGHT=f"{weight:.3f}",
                SOURCE_S2=path.name,
                S1_COMPOSITES=str(len(s1_files)),
            )
        windows.append((label, weight, out_path))

    values = source[valid]
    return {
        "windows": windows,
        "late_windows": late_windows,
        "s1_composites": len(s1_files),
        "valid_share": float(valid.mean()),
        "mean": float(values.mean()) if values.size else float("nan"),
        "p90": float(np.percentile(values, 90)) if values.size else float("nan"),
        "positive_share": float((values > 0).mean()) if values.size else float("nan"),
    }
