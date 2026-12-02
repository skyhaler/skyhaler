import json
from datetime import date
from typing import Any, Optional

from geoalchemy2 import Geography
from geoalchemy2.functions import (
    ST_AsGeoJSON,
    ST_Contains,
    ST_Intersects,
    ST_MakeEnvelope,
    ST_MakePoint,
    ST_SetSRID,
)
from sqlalchemy import and_, cast, func, select
from sqlalchemy.orm import Session

from app.models import No2Cell, Period, RiskCell

BBox = tuple[float, float, float, float]


class RiskRepository:
    """Data access for risk and NO2 cells.

    All geometry is converted to GeoJSON in SQL via ``ST_AsGeoJSON`` — no reliance on
    GeoAlchemy2 private attributes.

    Feature queries are ordered (most important cells first) and fetch ``limit + 1``
    rows so the caller can tell whether the result was truncated.
    """

    def __init__(self, session: Session):
        self.session = session

    def get_periods(self) -> list[Period]:
        stmt = select(Period).order_by(Period.start_date)
        return list(self.session.execute(stmt).scalars().all())

    @staticmethod
    def _period_conditions(
        cell_period_column: Any,
        period_id: Optional[int],
        start_date: Optional[date],
        end_date: Optional[date],
    ) -> list[Any]:
        """``period_id`` selects exactly one period.

        A date range selects every period overlapping it, which can be several
        (e.g. a decade AND the season containing it).
        """
        if period_id is not None:
            return [cell_period_column == period_id]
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

    @staticmethod
    def _truncate(rows: list[Any], limit: Optional[int]) -> tuple[list[Any], bool]:
        if limit is not None and len(rows) > limit:
            return rows[:limit], True
        return rows, False

    @staticmethod
    def _geometry(geometry_json: Optional[str]) -> dict[str, Any]:
        return json.loads(geometry_json) if geometry_json else {}

    def get_risk_features(
        self,
        bbox: Optional[BBox] = None,
        period_id: Optional[int] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        model_version: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Return ``(features, truncated)``, highest ``risk_value`` first."""
        stmt = select(RiskCell, ST_AsGeoJSON(RiskCell.geom).label("geojson")).join(
            Period, RiskCell.period_id == Period.id
        )

        conditions = self._spatial_condition(bbox, RiskCell.geom)
        conditions += self._period_conditions(RiskCell.period_id, period_id, start_date, end_date)
        if model_version is not None:
            conditions.append(RiskCell.model_version == model_version)
        if conditions:
            stmt = stmt.where(and_(*conditions))

        stmt = stmt.order_by(RiskCell.risk_value.desc(), RiskCell.id)
        if limit is not None:
            stmt = stmt.limit(limit + 1)

        rows, truncated = self._truncate(list(self.session.execute(stmt).all()), limit)

        features = [
            {
                "type": "Feature",
                "geometry": self._geometry(geometry_json),
                "properties": {
                    "ambrosia_score": cell.ambrosia_score,
                    "no2_normalized": cell.no2_normalized,
                    "risk_value": cell.risk_value,
                    "risk_level": cell.risk_level,
                    "model_version": cell.model_version,
                    "period_id": cell.period_id,
                },
            }
            for cell, geometry_json in rows
        ]
        return features, truncated

    def get_no2_features(
        self,
        bbox: Optional[BBox] = None,
        period_id: Optional[int] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        limit: Optional[int] = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Return ``(features, truncated)``, highest ``no2_mol_m2`` first.

        Known issue: every 100 m cell is its own polygon, so one S5P pixel (~1.1 km)
        appears as ~100 near-identical polygons. See README.
        """
        stmt = select(No2Cell, ST_AsGeoJSON(No2Cell.geom).label("geojson")).join(
            Period, No2Cell.period_id == Period.id
        )

        conditions = self._spatial_condition(bbox, No2Cell.geom)
        conditions += self._period_conditions(No2Cell.period_id, period_id, start_date, end_date)
        if conditions:
            stmt = stmt.where(and_(*conditions))

        stmt = stmt.order_by(No2Cell.no2_mol_m2.desc(), No2Cell.id)
        if limit is not None:
            stmt = stmt.limit(limit + 1)

        rows, truncated = self._truncate(list(self.session.execute(stmt).all()), limit)

        features = [
            {
                "type": "Feature",
                "geometry": self._geometry(geometry_json),
                "properties": {
                    "no2_mol_m2": cell.no2_mol_m2,
                    "no2_normalized": cell.no2_normalized,
                    "period_id": cell.period_id,
                },
            }
            for cell, geometry_json in rows
        ]
        return features, truncated

    def get_point_risk(
        self,
        lon: float,
        lat: float,
        period_id: Optional[int] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> Optional[dict[str, Any]]:
        """Return the risk cell containing (lon, lat) plus distance to nearest high-risk cell.

        Returns ``None`` when no cell contains the point. Distance is computed on the
        geography type so the result is in meters (WGS 84 spheroid).
        """
        point = ST_SetSRID(ST_MakePoint(lon, lat), 4326)
        period_conds = self._period_conditions(RiskCell.period_id, period_id, start_date, end_date)

        # 1. Cell containing the point (highest risk first if several overlap).
        cell_stmt = (
            select(RiskCell)
            .join(Period, RiskCell.period_id == Period.id)
            .where(ST_Contains(RiskCell.geom, point), *period_conds)
            .order_by(RiskCell.risk_value.desc(), RiskCell.id)
            .limit(1)
        )
        row = self.session.execute(cell_stmt).first()
        if row is None:
            return None
        cell: RiskCell = row[0]

        # 2. Distance to the nearest high-risk cell, in meters.
        dist_expr = func.ST_Distance(
            cast(RiskCell.geom, Geography),
            cast(point, Geography),
        )
        dist_stmt = (
            select(dist_expr)
            .where(RiskCell.risk_level == "high", *period_conds)
            .order_by(dist_expr)
            .limit(1)
        )
        nearest_m = self.session.execute(dist_stmt).scalar()

        return {
            "lon": lon,
            "lat": lat,
            "risk_level": cell.risk_level,
            "risk_value": cell.risk_value,
            "ambrosia_score": cell.ambrosia_score,
            "no2_normalized": cell.no2_normalized,
            "nearest_high_risk_m": float(nearest_m) if nearest_m is not None else None,
            "model_version": cell.model_version,
            "period_id": cell.period_id,
        }
