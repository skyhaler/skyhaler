"""Per-period NO2 inputs for the loader, staged from the Sentinel-5P exports (issue #58).

The Sentinel-5P exports carry three bands (``NO2``, ``NO2_norm``, ``n_obs``). The loader needs,
in every period folder next to ``score.tif``:

- ``no2.tif``: the tropospheric NO2 column (mol/m2), one band;
- ``no2_normalized.tif``: ``NO2_norm``, scaled with the *season* percentiles, so every dekad
  shares one scale. Without it the loader would normalise each window on its own, and the
  dekads would no longer be comparable.

A dekad pixel without a valid orbit, or a dekad whose export is missing, is filled from the
season layer, as the Sentinel-5P section of the README describes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from skyhaler_processing.ambrosia_rules import read_band
from skyhaler_processing.config import Config
from skyhaler_processing.grid import window_name
from skyhaler_processing.sentinel5p import NORMALISED_BAND, OUTPUT_BANDS, SEASON, VALUE_BAND

NO2_FILE = "no2.tif"
NO2_NORM_FILE = "no2_normalized.tif"
SCORE_FILE = "score.tif"


@dataclass(frozen=True)
class StagedPeriod:
    """What was written for one period folder (``source`` is empty when it was skipped)."""

    label: str
    source: str  # "dekad", "dekad+season", "season" or "" (skipped)
    valid_pixels: int = 0
    filled_pixels: int = 0  # pixels taken from the season layer
    note: str = ""


def period_label(start: date, end: date) -> str:
    return f"{start.isoformat()}_{end.isoformat()}"


def s5p_path(s5p_dir: Path, start: date, end: date, composite: str) -> Path:
    return s5p_dir / f"{window_name('s5p', start, end, composite)}.tif"


def _read_layers(path: Path) -> tuple[Any, Any, tuple[Any, ...]]:
    import rasterio

    with rasterio.open(path) as dataset:
        value = read_band(dataset, VALUE_BAND, OUTPUT_BANDS)
        norm = read_band(dataset, NORMALISED_BAND, OUTPUT_BANDS)
        grid = (dataset.width, dataset.height, dataset.transform, dataset.crs)
    return value, norm, grid


def _write_band(path: Path, values: Any, grid: tuple[Any, ...], description: str) -> None:
    import rasterio

    width, height, transform, crs = grid
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=width,
        height=height,
        count=1,
        dtype="float32",
        crs=crs,
        transform=transform,
        nodata=float("nan"),
        compress="deflate",
    ) as dst:
        dst.write(np.asarray(values, dtype=np.float32), 1)
        dst.set_band_description(1, description)


def stage_period(
    label: str, dekad_path: Path | None, season_path: Path, period_dir: Path
) -> StagedPeriod:
    """Write ``no2.tif`` and ``no2_normalized.tif`` for one period folder."""
    season_value, season_norm, grid = _read_layers(season_path)

    if dekad_path is not None:
        value, norm, dekad_grid = _read_layers(dekad_path)
        if dekad_grid != grid:
            raise ValueError(
                f"{dekad_path.name} nu este pe aceeași grilă ca {season_path.name}; "
                "exportă toate ferestrele S5P pe aceeași grilă."
            )
        # A pixel keeps its value and its normalised value from the same layer.
        missing = ~np.isfinite(value) | ~np.isfinite(norm)
        fillable = missing & np.isfinite(season_value) & np.isfinite(season_norm)
        value = np.where(missing, season_value, value)
        norm = np.where(missing, season_norm, norm)
        filled = int(fillable.sum())
        source = "dekad+season" if filled else "dekad"
    else:
        value, norm = season_value, season_norm
        filled = int((np.isfinite(value) & np.isfinite(norm)).sum())
        source = "season"

    valid = np.isfinite(value) & np.isfinite(norm)
    value = np.where(valid, value, np.nan)
    norm = np.where(valid, np.clip(norm, 0.0, 1.0), np.nan)
    _write_band(period_dir / NO2_FILE, value, grid, VALUE_BAND)
    _write_band(period_dir / NO2_NORM_FILE, norm, grid, NORMALISED_BAND)
    return StagedPeriod(label, source, int(valid.sum()), filled)


def stage_all(
    config: Config, s5p_dir: Path, data_dir: Path, dry_run: bool = False
) -> list[StagedPeriod]:
    """Stage NO2 for every season window that already has a ``score.tif``.

    The season export is required (it fills gaps and missing dekads). Windows without a
    ``score.tif`` are skipped, since the loader needs both files.
    """
    season_start, season_end = config.season.start_date, config.season.end_date
    season_path = s5p_path(s5p_dir, season_start, season_end, SEASON)
    if not season_path.exists():
        raise FileNotFoundError(
            f"Lipsește exportul S5P pe tot sezonul: {season_path}. Fără el nu se pot umple "
            "golurile din decade."
        )

    results = []
    for start, end in config.periods():
        label = period_label(start, end)
        period_dir = data_dir / label
        if not (period_dir / SCORE_FILE).exists():
            results.append(StagedPeriod(label, "", note=f"lipsește {SCORE_FILE}"))
            continue
        dekad = s5p_path(s5p_dir, start, end, config.season.composite)
        dekad_path = dekad if dekad.exists() else None
        if dry_run:
            source = "dekad (+season)" if dekad_path else "season"
            results.append(StagedPeriod(label, source, note="dry-run"))
            continue
        results.append(stage_period(label, dekad_path, season_path, period_dir))
    return results
