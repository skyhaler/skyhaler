"""Response of ``GET /model/metrics`` (issue #25).

The shape is the contract agreed with the frontend ("About the data" panel). Do not
rename, drop or move fields without updating ``AboutView`` at the same time.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Optional, Union

from pydantic import BaseModel


class FormulaInfo(BaseModel):
    name: str
    expression: str
    k: float
    thresholds: list[float]
    levels: list[str]


class SourceInfo(BaseModel):
    id: str
    name: str
    # int when the resolution is a whole number of meters (10, 100, 1100), so the JSON
    # reads 10 and not 10.0.
    resolution_m: Union[int, float]
    role: str


class CoverageInfo(BaseModel):
    periods: int
    # None when the model version has no risk cells yet.
    start_date: Optional[date]
    end_date: Optional[date]
    risk_cells: int


class ValidationInfo(BaseModel):
    # None when the metric is undefined (e.g. Boyce with a constant score).
    auc: Optional[float]
    boyce: Optional[float]
    n_presence: int
    n_background: int
    points_source: str
    evaluated_at: date


class ModelMetricsResponse(BaseModel):
    model_version: str
    created_at: datetime
    formula: FormulaInfo
    sources: list[SourceInfo]
    coverage: CoverageInfo
    # None until scripts/validate_score.py has stored a validation for this version.
    validation: Optional[ValidationInfo]
    limitations: list[str]
