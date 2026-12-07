import math
from datetime import date
from typing import Any, Optional

from geoalchemy2 import Geography
from geoalchemy2.functions import (
    ST_AsGeoJSON,
    ST_DWithin,
    ST_Intersects,
    ST_MakeEnvelope,
    ST_MakePoint,
    ST_SetSRID,
)
from sqlalchemy import JSON, Text, and_, cast, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import No2Cell, Period, RiskCell, Sector

BBox = tuple[float, float, float, float]

# Cheap fingerprint of the cell tables (and of ``sectors``, which ``/risk/plots`` uses),
# used to invalidate the response cache when the loader runs. The loader either deletes
# and re-inserts a period's cells (new ids from the sequence, so max(id) changes) or
# truncates the tables (a new relfilenode, even with RESTART IDENTITY). Both are
# transactional, unlike pg_stat counters. max(id) is an index lookup on the primary key.
DATA_VERSION_SQL = text(
    """
    SELECT
        (SELECT coalesce(max(id), 0) FROM risk_cells),
        (SELECT coalesce(max(id), 0) FROM no2_cells),
        (SELECT coalesce(max(id), 0) FROM periods),
        (SELECT coalesce(max(id), 0) FROM sectors),
        pg_relation_filenode('risk_cells'),
        pg_relation_filenode('no2_cells'),
        pg_relation_filenode('periods'),
        pg_relation_filenode('sectors')
    """
)

# High-risk "plots" (issue #26): high cells that touch (shared edge or corner) form one
# plot, but only within the same PLOT_TILE_M x PLOT_TILE_M square of a metric grid
# (UTM 35N, EPSG:32635; a cell belongs to the square containing its centre). Without the
# tiles, wide high-risk areas merge into "plots" of hundreds of hectares, which a mowing
# crew cannot act on; with 500 m tiles a plot is at most ~25 ha.
# The grid cells share exact vertices, so a tiny eps (~1 cm in degrees) is enough and
# only guards against floating-point noise. Each plot is assigned to the sector that
# contains a point on its surface; ``priority`` = sum of risk_value over its cells, i.e.
# a risk-weighted area (a large, very risky plot ranks first).
PLOT_CLUSTER_EPS_DEG = 1e-7
PLOT_TILE_M = 500
PLOT_TILE_SRID = 32635

PLOTS_SQL = text(
    """
    WITH high AS (
        SELECT geom, risk_value,
               floor(ST_X(ST_Transform(ST_Centroid(geom), :tile_srid)) / :tile_m) AS tile_x,
               floor(ST_Y(ST_Transform(ST_Centroid(geom), :tile_srid)) / :tile_m) AS tile_y
        FROM risk_cells
        WHERE period_id = :period_id
          AND risk_level = 'high'
          AND (CAST(:model_version AS text) IS NULL OR model_version = :model_version)
    ),
    clustered AS (
        SELECT geom, risk_value, tile_x, tile_y,
               ST_ClusterDBSCAN(geom, eps := :eps, minpoints := 1)
                   OVER (PARTITION BY tile_x, tile_y) AS cluster_id
        FROM high
    ),
    plots AS (
        SELECT ST_Union(geom) AS geom,
               count(*) AS cells,
               max(risk_value) AS max_risk,
               avg(risk_value) AS mean_risk,
               sum(risk_value) AS priority
        FROM clustered
        GROUP BY tile_x, tile_y, cluster_id
    ),
    located AS (
        SELECT p.*,
               ST_PointOnSurface(p.geom) AS anchor,
               ST_Area(p.geom::geography) AS area_m2,
               (SELECT s.name FROM sectors s
                WHERE ST_Intersects(s.geom, ST_PointOnSurface(p.geom))
                ORDER BY s.id LIMIT 1) AS sector
        FROM plots p
    ),
    ranked AS (
        SELECT l.*,
               row_number() OVER (
                   PARTITION BY l.sector ORDER BY l.priority DESC, l.max_risk DESC
               ) AS rank
        FROM located l
        WHERE CAST(:sector AS text) IS NULL OR l.sector = :sector
    )
    SELECT sector, rank, cells, area_m2, max_risk, mean_risk, priority,
           ST_X(anchor) AS lon, ST_Y(anchor) AS lat,
           ST_XMin(geom) AS minx, ST_YMin(geom) AS miny,
           ST_XMax(geom) AS maxx, ST_YMax(geom) AS maxy
    FROM ranked
    WHERE rank <= :per_sector
    ORDER BY sector NULLS LAST, rank
    """
)


def _feature_json(geom: Any, properties: dict[str, Any]) -> Any:
    """SQL expression building one GeoJSON Feature as JSON text inside PostgreSQL.

    Cast to ``Text`` so the driver hands back the string as-is (a ``json`` column would
    be parsed into a dict, which is the round trip this avoids).
    """
    props: list[Any] = []
    for name, column in properties.items():
        props += [name, column]
    return cast(
        func.json_build_object(
            "type",
            "Feature",
            "geometry",
            cast(ST_AsGeoJSON(geom), JSON),
            "properties",
            func.json_build_object(*props),
        ),
        Text,
    )


# KNN candidates taken from the geometry GiST index before computing exact meters.
# More than one because planar degree order and true metric order can differ on near-ties.
NEAREST_CANDIDATES = 10

# Meters per degree of latitude (lower bound) and of longitude at the equator. Longitude
# degrees shrink by cos(lat); the search radius uses the smaller meters-per-degree so a
# radius in degrees always covers the requested radius in meters.
METERS_PER_DEGREE_LAT_MIN = 110_574.0
METERS_PER_DEGREE_LON_EQUATOR = 111_320.0
# Covers the variation of cos(lat) across the search area (valid up to several hundred km).
RADIUS_MARGIN = 1.1


class RiskRepository:
    """Data access for risk and NO2 cells.

    Feature queries build each GeoJSON Feature in SQL (``json_build_object`` +
    ``ST_AsGeoJSON``) and return it as JSON text, so no feature is parsed or
    re-serialized in Python.

    Feature queries are ordered (most important cells first) and fetch ``limit + 1``
    rows so the caller can tell whether the result was truncated.
    """

    def __init__(self, session: Session):
        self.session = session

    def get_periods(self) -> list[Period]:
        """Periods ordered by start date, each with ``high_cells`` set.

        ``high_cells`` is the number of high-risk cells in the period (all model versions;
        the database holds one at a time). The frontend's "Peak" button uses it to find
        the period with the most high-risk cells without downloading every period.
        """
        high = (
            select(RiskCell.period_id, func.count().label("high_cells"))
            .where(RiskCell.risk_level == "high")
            .group_by(RiskCell.period_id)
            .subquery()
        )
        stmt = (
            select(Period, func.coalesce(high.c.high_cells, 0))
            .outerjoin(high, high.c.period_id == Period.id)
            .order_by(Period.start_date, Period.id)
        )
        periods: list[Period] = []
        for period, high_cells in self.session.execute(stmt).all():
            period.high_cells = int(high_cells)  # read by PeriodResponse (not a column)
            periods.append(period)
        return periods

    def get_sector_name(self, lon: float, lat: float) -> Optional[str]:
        """Name of the sector containing (lon, lat), or None (outside / no sectors loaded)."""
        point = ST_SetSRID(ST_MakePoint(lon, lat), 4326)
        stmt = (
            select(Sector.name)
            .where(ST_Intersects(Sector.geom, point))
            .order_by(Sector.id)
            .limit(1)
        )
        return self.session.execute(stmt).scalar()

    def get_plots(
        self,
        period_id: int,
        model_version: Optional[str] = None,
        sector: Optional[str] = None,
        per_sector: int = 10,
    ) -> list[dict[str, Any]]:
        """High-risk plots of one period, the top ``per_sector`` per sector (see PLOTS_SQL).

        Plots whose anchor point falls outside every sector get ``sector = None``; they
        are listed last (and are the only ones when no sectors are loaded).
        """
        rows = self.session.execute(
            PLOTS_SQL,
            {
                "period_id": period_id,
                "model_version": model_version,
                "sector": sector,
                "per_sector": per_sector,
                "eps": PLOT_CLUSTER_EPS_DEG,
                "tile_m": PLOT_TILE_M,
                "tile_srid": PLOT_TILE_SRID,
            },
        ).mappings()
        return [
            {
                "sector": row["sector"],
                "rank": int(row["rank"]),
                "cells": int(row["cells"]),
                "area_ha": round(float(row["area_m2"]) / 10_000, 2),
                "max_risk": float(row["max_risk"]),
                "mean_risk": float(row["mean_risk"]),
                "priority": float(row["priority"]),
                "lon": float(row["lon"]),
                "lat": float(row["lat"]),
                "bbox": [
                    float(row["minx"]),
                    float(row["miny"]),
                    float(row["maxx"]),
                    float(row["maxy"]),
                ],
            }
            for row in rows
        ]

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

    def get_data_version(self) -> Optional[tuple[Any, ...]]:
        """Fingerprint of the cell tables (see ``DATA_VERSION_SQL``); None if unavailable."""
        try:
            row = self.session.execute(DATA_VERSION_SQL).one()
        except SQLAlchemyError:
            self.session.rollback()
            return None
        return tuple(row)

    def get_risk_features(
        self,
        bbox: Optional[BBox] = None,
        period_id: Optional[int] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        model_version: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> tuple[list[str], bool]:
        """Return ``(features, truncated)``, highest ``risk_value`` first.

        Each feature is a GeoJSON Feature as a JSON string.
        """
        feature = _feature_json(
            RiskCell.geom,
            {
                "ambrosia_score": RiskCell.ambrosia_score,
                "no2_normalized": RiskCell.no2_normalized,
                "risk_value": RiskCell.risk_value,
                "risk_level": RiskCell.risk_level,
                "model_version": RiskCell.model_version,
                "period_id": RiskCell.period_id,
            },
        )
        stmt = select(feature.label("feature")).join(Period, RiskCell.period_id == Period.id)

        conditions = self._spatial_condition(bbox, RiskCell.geom)
        conditions += self._period_conditions(RiskCell.period_id, period_id, start_date, end_date)
        if model_version is not None:
            conditions.append(RiskCell.model_version == model_version)
        if conditions:
            stmt = stmt.where(and_(*conditions))

        stmt = stmt.order_by(RiskCell.risk_value.desc(), RiskCell.id)
        if limit is not None:
            stmt = stmt.limit(limit + 1)

        return self._truncate(list(self.session.execute(stmt).scalars().all()), limit)

    def get_no2_features(
        self,
        bbox: Optional[BBox] = None,
        period_id: Optional[int] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        limit: Optional[int] = None,
    ) -> tuple[list[str], bool]:
        """Return ``(features, truncated)``, highest ``no2_mol_m2`` first.

        Each feature is a GeoJSON Feature as a JSON string. Cells are the 0.01°
        Sentinel-5P L3 grid cells (~1.1 km), one polygon per grid cell.
        """
        feature = _feature_json(
            No2Cell.geom,
            {
                "no2_mol_m2": No2Cell.no2_mol_m2,
                "no2_normalized": No2Cell.no2_normalized,
                "period_id": No2Cell.period_id,
            },
        )
        stmt = select(feature.label("feature")).join(Period, No2Cell.period_id == Period.id)

        conditions = self._spatial_condition(bbox, No2Cell.geom)
        conditions += self._period_conditions(No2Cell.period_id, period_id, start_date, end_date)
        if conditions:
            stmt = stmt.where(and_(*conditions))

        stmt = stmt.order_by(No2Cell.no2_mol_m2.desc(), No2Cell.id)
        if limit is not None:
            stmt = stmt.limit(limit + 1)

        return self._truncate(list(self.session.execute(stmt).scalars().all()), limit)

    def get_point_risk(
        self,
        lon: float,
        lat: float,
        period_id: Optional[int] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        model_version: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Return the risk cell at (lon, lat) plus distance to the nearest high-risk cell.

        Returns ``None`` when no cell covers the point. Distance is in meters (geography,
        WGS 84 spheroid) and is measured within the covering cell's period and model
        version; ``nearest_high_risk_m`` is None if that scope has no high-risk cell.
        """
        point = ST_SetSRID(ST_MakePoint(lon, lat), 4326)
        conditions = self._period_conditions(RiskCell.period_id, period_id, start_date, end_date)
        if model_version is not None:
            conditions.append(RiskCell.model_version == model_version)

        # 1. Cell covering the point. ST_Intersects (not ST_Contains) so a point exactly on
        # a shared edge still resolves; the highest-risk neighbour wins.
        cell_stmt = (
            select(RiskCell)
            .join(Period, RiskCell.period_id == Period.id)
            .where(ST_Intersects(RiskCell.geom, point), *conditions)
            .order_by(RiskCell.risk_value.desc(), RiskCell.id)
            .limit(1)
        )
        row = self.session.execute(cell_stmt).first()
        if row is None:
            return None
        cell: RiskCell = row[0]

        nearest_m = self._nearest_high_risk_m(point, lat, cell)

        return {
            "lon": lon,
            "lat": lat,
            "risk_level": cell.risk_level,
            "risk_value": cell.risk_value,
            "ambrosia_score": cell.ambrosia_score,
            "no2_normalized": cell.no2_normalized,
            "nearest_high_risk_m": nearest_m,
            "model_version": cell.model_version,
            "period_id": cell.period_id,
            "sector": self.get_sector_name(lon, lat),
        }

    def _nearest_high_risk_m(self, point: Any, lat: float, cell: RiskCell) -> Optional[float]:
        """Exact distance in meters to the nearest high-risk cell in the cell's period+model.

        The GiST index orders by planar *degree* distance, which is not metric order: at
        ~44.5 N a degree of longitude is ~71% of a degree of latitude. So the KNN result is
        used only to get an upper bound, then ST_DWithin (also index-aware) collects every
        cell that could be closer, and the exact geography distance picks the minimum.
        """
        scope = [
            RiskCell.risk_level == "high",
            RiskCell.period_id == cell.period_id,
            RiskCell.model_version == cell.model_version,
        ]

        def meters(geom: Any) -> Any:
            return func.ST_Distance(cast(geom, Geography), cast(point, Geography))

        # Step 1: KNN candidates. Their exact distances are valid upper bounds on the
        # true nearest distance, even though the candidates may not include the nearest.
        candidates = (
            select(RiskCell.geom.label("geom"))
            .where(*scope)
            .order_by(RiskCell.geom.op("<->")(point))
            .limit(NEAREST_CANDIDATES)
            .subquery()
        )
        upper_bound = self.session.execute(select(func.min(meters(candidates.c.geom)))).scalar()
        if upper_bound is None:
            return None
        if upper_bound == 0:
            return 0.0

        # Step 2: every cell closer than the bound lies within this radius (in degrees).
        meters_per_degree = min(
            METERS_PER_DEGREE_LON_EQUATOR * max(math.cos(math.radians(lat)), 0.01),
            METERS_PER_DEGREE_LAT_MIN,
        )
        radius_deg = float(upper_bound) * RADIUS_MARGIN / meters_per_degree
        nearby = (
            select(RiskCell.geom.label("geom"))
            .where(*scope, ST_DWithin(RiskCell.geom, point, radius_deg))
            .subquery()
        )
        nearest = self.session.execute(select(func.min(meters(nearby.c.geom)))).scalar()
        return float(nearest) if nearest is not None else float(upper_bound)
