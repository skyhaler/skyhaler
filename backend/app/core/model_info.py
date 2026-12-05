"""Static facts about the model and the assembly of ``GET /model/metrics`` (issue #25).

What changes per model version (formula, k, thresholds, grid size, validation scores)
is read from ``model_runs``. What does not (the satellite sources, the wording of the
limitations) lives here, so the "About the data" panel has a single place to update.

``model_runs.metrics`` layout, written by ``scripts/validate_score.py --store-db``::

    {
      "validation": {"auc": 0.71, "boyce": 0.84, "n_presence": 42,
                     "n_background": 22000, "points_source": "ragweed_pts",
                     "evaluated_at": "2026-12-06"},
      "limitations": ["Validation points are from 2025-2026; the map is for 2023."]
    }

Both keys are optional. A ``validation`` that is missing or malformed is reported as
``null`` rather than failing the endpoint.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Optional, Union

from pydantic import ValidationError

from app.schemas.model import (
    CoverageInfo,
    FormulaInfo,
    ModelMetricsResponse,
    SourceInfo,
    ValidationInfo,
)

logger = logging.getLogger(__name__)

# Human-readable form of each ``params.risk_formula`` the loader can write.
FORMULA_EXPRESSIONS = {
    "multiplicative_amplifier": "risk = score × (1 + k · NO2_norm)",
    "additive": "risk = score + k · NO2_norm",
}

RISK_LEVELS = ["low", "medium", "high"]

# Size of the risk cells when the loader ran without aggregation (resolution_m = 0):
# the score raster stays on the Sentinel-2 grid.
NATIVE_GRID_RESOLUTION_M = 10

SATELLITE_SOURCES = [
    SourceInfo(id="s2", name="Sentinel-2", resolution_m=10, role="vegetation indices"),
    SourceInfo(id="s1", name="Sentinel-1", resolution_m=10, role="radar backscatter"),
    SourceInfo(id="s5p", name="Sentinel-5P", resolution_m=1100, role="NO2"),
]

# Fewer presence cells than this and AUC/Boyce move a lot with a handful of points.
MIN_STABLE_PRESENCE = 30

LIMITATION_HABITAT = (
    "The ambrosia score flags likely ragweed habitat from satellite data, "
    "not confirmed plants; field checks are still needed."
)
LIMITATION_NO2 = (
    "NO2 comes from Sentinel-5P on a ~1.1 km grid, so neighbouring 100 m cells "
    "share the same NO2 value."
)
LIMITATION_NOT_VALIDATED = "The model has not been validated against field observations yet."
LIMITATION_FEW_PRESENCES = (
    "Validation uses fewer than {n} presence cells, so AUC and Boyce are unstable."
)
LIMITATION_PRESENCE_BACKGROUND = (
    "AUC is computed against background cells, not confirmed absences, so it cannot reach 1."
)
LIMITATION_THRESHOLDS = (
    "Risk thresholds were calibrated for the '{calibrated}' formula, not '{formula}'; "
    "risk classes may be skewed until they are recalibrated."
)
LIMITATION_MEDICAL = "Not medical advice."


@dataclass(frozen=True)
class Coverage:
    """What the risk cells of one model version cover (filled by ``ModelRepository``)."""

    periods: int
    start_date: Optional[date]
    end_date: Optional[date]
    risk_cells: int


def _as_number(value: Any) -> Union[int, float, None]:
    """``value`` as int when whole, float otherwise; None for missing/invalid/NaN."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return int(number) if number.is_integer() else number


def grid_resolution_m(params: Mapping[str, Any]) -> Union[int, float]:
    resolution = _as_number(params.get("resolution_m"))
    if resolution is None or resolution <= 0:
        return NATIVE_GRID_RESOLUTION_M
    return resolution


def build_formula(params: Mapping[str, Any], k: float) -> FormulaInfo:
    name = str(params.get("risk_formula") or "unknown")
    thresholds = [float(t) for t in (params.get("thresholds") or []) if _as_number(t) is not None]
    return FormulaInfo(
        name=name,
        expression=FORMULA_EXPRESSIONS.get(name, name),
        k=float(k),
        thresholds=thresholds,
        levels=list(RISK_LEVELS),
    )


def build_sources(params: Mapping[str, Any]) -> list[SourceInfo]:
    grid = SourceInfo(
        id="grid",
        name="Risk grid",
        resolution_m=grid_resolution_m(params),
        role="output cells",
    )
    return [*(s.model_copy() for s in SATELLITE_SOURCES), grid]


def parse_validation(metrics: Mapping[str, Any]) -> Optional[ValidationInfo]:
    raw = metrics.get("validation")
    if not isinstance(raw, Mapping):
        return None
    data = dict(raw)
    # JSON has no NaN: an undefined metric may be stored as null or as a non-finite value.
    for key in ("auc", "boyce"):
        data[key] = _as_number(data.get(key))
    try:
        return ValidationInfo.model_validate(data)
    except ValidationError:
        logger.warning("model_runs.metrics.validation is malformed; reporting it as null")
        return None


def build_limitations(
    formula: FormulaInfo,
    params: Mapping[str, Any],
    metrics: Mapping[str, Any],
    validation: Optional[ValidationInfo],
) -> list[str]:
    limitations = [LIMITATION_HABITAT, LIMITATION_NO2]

    if validation is None:
        limitations.append(LIMITATION_NOT_VALIDATED)
    else:
        limitations.append(LIMITATION_PRESENCE_BACKGROUND)
        if validation.n_presence < MIN_STABLE_PRESENCE:
            limitations.append(LIMITATION_FEW_PRESENCES.format(n=MIN_STABLE_PRESENCE))

    calibrated = params.get("thresholds_calibrated_for")
    if calibrated and calibrated != formula.name:
        limitations.append(
            LIMITATION_THRESHOLDS.format(calibrated=calibrated, formula=formula.name)
        )

    # Notes written next to the validation (e.g. the years of the points vs the map).
    extra = metrics.get("limitations")
    if isinstance(extra, list):
        limitations.extend(str(item) for item in extra if isinstance(item, str) and item.strip())

    limitations.append(LIMITATION_MEDICAL)
    return limitations


def build_model_metrics(
    *,
    version: str,
    created_at: datetime,
    params: Optional[Mapping[str, Any]],
    k: float,
    metrics: Optional[Mapping[str, Any]],
    coverage: Coverage,
) -> ModelMetricsResponse:
    params = params if isinstance(params, Mapping) else {}
    metrics = metrics if isinstance(metrics, Mapping) else {}

    formula = build_formula(params, k)
    validation = parse_validation(metrics)
    return ModelMetricsResponse(
        model_version=version,
        created_at=created_at,
        formula=formula,
        sources=build_sources(params),
        coverage=CoverageInfo(
            periods=coverage.periods,
            start_date=coverage.start_date,
            end_date=coverage.end_date,
            risk_cells=coverage.risk_cells,
        ),
        validation=validation,
        limitations=build_limitations(formula, params, metrics, validation),
    )
