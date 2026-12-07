from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

# A decade is ~10 days, a season spans months. Anything longer than this is a season.
SEASON_MIN_DAYS = 11


class PeriodResponse(BaseModel):
    id: int
    start_date: date
    end_date: date
    label: str
    # Number of high-risk cells in the period (0 when it has none).
    high_cells: int = 0

    model_config = ConfigDict(from_attributes=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def kind(self) -> Literal["decade", "season"]:
        """Lets the frontend slider tell decades and seasons apart."""
        days = (self.end_date - self.start_date).days
        return "season" if days > SEASON_MIN_DAYS else "decade"


class PeriodsResponse(BaseModel):
    periods: list[PeriodResponse]


class LayerInfo(BaseModel):
    id: str
    name: str
    type: Literal["risk", "no2"]
    description: str


class LayersResponse(BaseModel):
    layers: list[LayerInfo]


class RiskCellProperties(BaseModel):
    ambrosia_score: float
    no2_normalized: float | None
    risk_value: float
    risk_level: str
    model_version: str
    period_id: int


class RiskCellFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: dict[str, Any]
    properties: RiskCellProperties


class RiskFeatureCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[RiskCellFeature]
    count: int
    # True when more cells matched than ``limit``; the response holds only the
    # first ``limit`` ones in the endpoint's sort order (highest risk first).
    truncated: bool = False


class No2CellProperties(BaseModel):
    no2_mol_m2: float
    no2_normalized: float
    period_id: int


class No2CellFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: dict[str, Any]
    properties: No2CellProperties


class No2FeatureCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[No2CellFeature]
    count: int
    # True when more cells matched than ``limit`` (highest NO2 first).
    truncated: bool = False


class PointRiskResponse(BaseModel):
    """Risk level at a point, plus distance to the nearest high-risk cell (meters)."""

    lon: float
    lat: float
    risk_level: str
    risk_value: float
    ambrosia_score: float
    no2_normalized: float | None
    nearest_high_risk_m: float | None
    model_version: str
    period_id: int
    # Bucharest sector containing the point (OpenStreetMap, ODbL); None outside the
    # sectors or when none are loaded.
    sector: str | None = None


class PlotResponse(BaseModel):
    """A high-risk plot: touching high-risk cells of one period, merged (issue #26)."""

    sector: str | None
    # 1 = highest priority within its sector.
    rank: int
    cells: int
    area_ha: float
    max_risk: float
    mean_risk: float
    # Sum of risk_value over the plot's cells: a risk-weighted area, used for the ranking.
    priority: float
    # A point guaranteed to lie on the plot (for "zoom to plot" / labels).
    lon: float
    lat: float
    # [minx, miny, maxx, maxy] in EPSG:4326.
    bbox: list[float]


class PlotsResponse(BaseModel):
    period_id: int
    per_sector: int
    plots: list[PlotResponse]


class BBoxQuery(BaseModel):
    minx: float = Field(..., ge=-180, le=180)
    miny: float = Field(..., ge=-90, le=90)
    maxx: float = Field(..., ge=-180, le=180)
    maxy: float = Field(..., ge=-90, le=90)

    @model_validator(mode="after")
    def _check_order(self) -> BBoxQuery:
        if self.minx >= self.maxx:
            raise ValueError("minx must be less than maxx")
        if self.miny >= self.maxy:
            raise ValueError("miny must be less than maxy")
        return self

    def to_polygon_wkt(self) -> str:
        return (
            f"POLYGON(({self.minx} {self.miny}, "
            f"{self.maxx} {self.miny}, "
            f"{self.maxx} {self.maxy}, "
            f"{self.minx} {self.maxy}, "
            f"{self.minx} {self.miny}))"
        )
