from datetime import date
from typing import Any, Optional

from geoalchemy2.functions import ST_AsGeoJSON, ST_Intersects, ST_MakeEnvelope
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models import No2Cell, Period, RiskCell

BBox = tuple[float, float, float, float]


class RiskRepository:
    """Data access for risk and NO2 cells.

    All geometry is converted to GeoJSON in SQL via ``ST_AsGeoJSON`` — no reliance on
    GeoAlchemy2 private attributes.
    """

    def __init__(self, session: Session):
        self.session = session

    def get_periods(self) -> list[Period]:
        stmt = select(Period).order_by(Period.start_date)
        return list(self.session.execute(stmt).scalars().all())

    @staticmethod
    def _overlap_conditions(start_date: Optional[date], end_date: Optional[date]) -> list[Any]:
        """Periods overlapping the requested date range (not strictly contained)."""
        conditions: list[Any] = []
        if start_date is not None:
            conditions.append(Period.end_date >= start_date)
        if end_date is not None:
            conditions.append(Period.start_date <= end_date)
        return conditions

    @staticmethod
    def _spatial_condition(bbox: Optional[BBox], column: Any) -> list[Any]:
        if bbox is None:
            return []
        minx, miny, maxx, maxy = bbox
        envelope = ST_MakeEnvelope(minx, miny, maxx, maxy, 4326)
        return [ST_Intersects(column, envelope)]

    def get_risk_features(
        self,
        bbox: Optional[BBox] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        model_version: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        stmt = select(RiskCell, ST_AsGeoJSON(RiskCell.geom).label("geojson")).join(
            Period, RiskCell.period_id == Period.id
        )

        conditions = self._spatial_condition(bbox, RiskCell.geom)
        conditions += self._overlap_conditions(start_date, end_date)
        if model_version is not None:
            conditions.append(RiskCell.model_version == model_version)
        if conditions:
            stmt = stmt.where(and_(*conditions))
        if limit is not None:
            stmt = stmt.limit(limit)

        features: list[dict[str, Any]] = []
        for cell, geometry_json in self.session.execute(stmt).all():
            import json

            features.append(
                {
                    "type": "Feature",
                    "geometry": json.loads(geometry_json) if geometry_json else {},
                    "properties": {
                        "ambrosia_score": cell.ambrosia_score,
                        "no2_normalized": cell.no2_normalized,
                        "risk_value": cell.risk_value,
                        "risk_level": cell.risk_level,
                        "model_version": cell.model_version,
                        "period_id": cell.period_id,
                    },
                }
            )
        return features

    def get_no2_features(
        self,
        bbox: Optional[BBox] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        limit: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        stmt = select(No2Cell, ST_AsGeoJSON(No2Cell.geom).label("geojson")).join(
            Period, No2Cell.period_id == Period.id
        )

        conditions = self._spatial_condition(bbox, No2Cell.geom)
        conditions += self._overlap_conditions(start_date, end_date)
        if conditions:
            stmt = stmt.where(and_(*conditions))
        if limit is not None:
            stmt = stmt.limit(limit)

        features: list[dict[str, Any]] = []
        for cell, geometry_json in self.session.execute(stmt).all():
            import json

            features.append(
                {
                    "type": "Feature",
                    "geometry": json.loads(geometry_json) if geometry_json else {},
                    "properties": {
                        "no2_mol_m2": cell.no2_mol_m2,
                        "no2_normalized": cell.no2_normalized,
                        "period_id": cell.period_id,
                    },
                }
            )
        return features
