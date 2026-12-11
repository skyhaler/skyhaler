import json
from collections.abc import Callable, Hashable
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.core.cache import response_cache
from app.database import SessionLocal
from app.repositories.risk import RiskRepository
from app.schemas.risk import (
    LayerInfo,
    LayersResponse,
    No2FeatureCollection,
    PeriodResponse,
    PeriodsResponse,
    PlotsResponse,
    PointRiskResponse,
    RiskFeatureCollection,
)

router = APIRouter(prefix="/risk", tags=["risk"])

# A whole-city view is ~26k cells on the 100 m grid, so the default is sized to return
# the complete map in one request. Anything larger (a regional bbox) is truncated in
# favour of the highest-ranked cells and flagged with ``truncated``; the frontend must
# then show a "showing top N cells, zoom in" notice instead of pretending the map is
# complete. Vector tiles are the follow-up that removes this trade-off.
DEFAULT_LIMIT = 50000
MAX_LIMIT = 50000

# /risk/plots: plots listed per sector.
DEFAULT_PLOTS_PER_SECTOR = 10
MAX_PLOTS_PER_SECTOR = 200


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_repository(db: Session = Depends(get_db)) -> RiskRepository:
    return RiskRepository(db)


def feature_collection_body(features: list[str], truncated: bool) -> bytes:
    """Assemble the FeatureCollection from features that are already JSON text.

    The shape is the one documented by ``RiskFeatureCollection`` /
    ``No2FeatureCollection``; returning a ``Response`` skips FastAPI's re-validation and
    re-serialization of every feature.
    """
    truncated_json = "true" if truncated else "false"
    return (
        '{"type":"FeatureCollection","features":['
        + ",".join(features)
        + f'],"count":{len(features)},"truncated":{truncated_json}}}'
    ).encode()


def cached_geojson(
    repo: RiskRepository, key: tuple[Hashable, ...], build: Callable[[], bytes]
) -> Response:
    """Serve ``build()`` through the response cache.

    The cache is dropped whenever the database's data version changes (a loader run), so
    a hit never returns cells from before the last load. If the version cannot be read,
    the cache is bypassed: without it a loader run would go unnoticed until the TTL.
    ``X-Cache`` is ``HIT``, ``MISS`` or ``BYPASS``.
    """
    version = repo.get_data_version() if response_cache.enabled else None
    if version is None:
        return Response(build(), media_type="application/json", headers={"X-Cache": "BYPASS"})

    response_cache.sync_version(version)
    # The version is part of the key too: a request that read the cells just before a
    # loader commit must not store them under the new version.
    key = (version, *key)
    body = response_cache.get(key)
    status = "HIT"
    if body is None:
        body = build()
        response_cache.set(key, body)
        status = "MISS"
    return Response(body, media_type="application/json", headers={"X-Cache": status})


def validate_bbox(minx: float, miny: float, maxx: float, maxy: float) -> None:
    if minx >= maxx:
        raise HTTPException(status_code=422, detail="minx must be less than maxx")
    if miny >= maxy:
        raise HTTPException(status_code=422, detail="miny must be less than maxy")


def validate_period_selection(
    period_id: Optional[int], start_date: Optional[date], end_date: Optional[date]
) -> None:
    """Require exactly one way of choosing the time: ``period_id`` XOR a date range."""
    has_dates = start_date is not None or end_date is not None
    if period_id is not None and has_dates:
        raise HTTPException(
            status_code=422,
            detail="period_id and start_date/end_date are mutually exclusive",
        )
    if period_id is None and not has_dates:
        raise HTTPException(
            status_code=422,
            detail="choose a period: pass period_id (or start_date/end_date)",
        )
    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(status_code=422, detail="start_date must not be after end_date")


@router.get("/periods", response_model=PeriodsResponse)
def get_periods(repo: RiskRepository = Depends(get_repository)):
    """Get all available periods (with ``kind``: decade or season)."""
    periods = repo.get_periods()
    return PeriodsResponse(periods=[PeriodResponse.model_validate(p) for p in periods])


@router.get("/layers", response_model=LayersResponse)
def get_layers():
    """Get available data layers."""
    return LayersResponse(
        layers=[
            LayerInfo(
                id="risk",
                name="Allergen Risk",
                type="risk",
                description="Pollen allergy risk level combining ambrosia score and NO2",
            ),
            LayerInfo(
                id="no2",
                name="NO2 Concentration",
                type="no2",
                description="Normalized NO2 concentration from Sentinel-5P",
            ),
        ]
    )


@router.get("", response_model=RiskFeatureCollection)
def get_risk(
    minx: float = Query(..., ge=-180, le=180, description="Min longitude"),
    miny: float = Query(..., ge=-90, le=90, description="Min latitude"),
    maxx: float = Query(..., ge=-180, le=180, description="Max longitude"),
    maxy: float = Query(..., ge=-90, le=90, description="Max latitude"),
    period_id: Optional[int] = Query(
        None, description="Exactly one period. Mutually exclusive with start_date/end_date"
    ),
    start_date: Optional[date] = Query(
        None, description="Periods overlapping this start date (may return several periods)"
    ),
    end_date: Optional[date] = Query(
        None, description="Periods overlapping this end date (may return several periods)"
    ),
    model_version: Optional[str] = Query(None, description="Filter by model version"),
    limit: int = Query(
        DEFAULT_LIMIT,
        ge=1,
        le=MAX_LIMIT,
        description="Max features to return (default covers a whole-city view)",
    ),
    repo: RiskRepository = Depends(get_repository),
):
    """Risk cells as GeoJSON, highest risk first.

    Choose the time with ``period_id`` (one period) or a date range (every overlapping
    period; a decade and its season both match).

    A city-wide bbox returns the complete map at the default ``limit``; a larger area
    comes back truncated to the highest-risk ``limit`` cells with ``truncated: true``.
    Clients must surface that to the user (show the top cells and ask to zoom in), not
    render an incomplete map as if it were complete.

    Responses are cached per request parameters until the loader changes the data
    (``X-Cache: HIT``/``MISS``).
    """
    validate_bbox(minx, miny, maxx, maxy)
    validate_period_selection(period_id, start_date, end_date)

    def build() -> bytes:
        features, truncated = repo.get_risk_features(
            bbox=(minx, miny, maxx, maxy),
            period_id=period_id,
            start_date=start_date,
            end_date=end_date,
            model_version=model_version,
            limit=limit,
        )
        return feature_collection_body(features, truncated)

    key = ("risk", minx, miny, maxx, maxy, period_id, start_date, end_date, model_version, limit)
    return cached_geojson(repo, key, build)


@router.get("/no2", response_model=No2FeatureCollection)
def get_no2(
    minx: float = Query(..., ge=-180, le=180, description="Min longitude"),
    miny: float = Query(..., ge=-90, le=90, description="Min latitude"),
    maxx: float = Query(..., ge=-180, le=180, description="Max longitude"),
    maxy: float = Query(..., ge=-90, le=90, description="Max latitude"),
    period_id: Optional[int] = Query(
        None, description="Exactly one period. Mutually exclusive with start_date/end_date"
    ),
    start_date: Optional[date] = Query(
        None, description="Periods overlapping this start date (may return several periods)"
    ),
    end_date: Optional[date] = Query(
        None, description="Periods overlapping this end date (may return several periods)"
    ),
    limit: int = Query(
        DEFAULT_LIMIT,
        ge=1,
        le=MAX_LIMIT,
        description="Max features to return (default covers a whole-city view)",
    ),
    repo: RiskRepository = Depends(get_repository),
):
    """NO2 cells as GeoJSON, highest NO2 first. Same period rules as ``/risk``.

    Truncation behaves like ``/risk``: the complete city fits at the default ``limit``,
    larger areas are cut to the highest NO2 values with ``truncated: true``. Cached like
    ``/risk``.

    Cells are the 0.01° Sentinel-5P L3 grid cells (~1.1 km), not the 100 m risk grid, so
    a city view is a few hundred polygons with no duplicates. The L3 grid is regridded from
    the ~3.5 x 5.5 km TROPOMI footprint, so neighbouring cells are not independent.
    """
    validate_bbox(minx, miny, maxx, maxy)
    validate_period_selection(period_id, start_date, end_date)

    def build() -> bytes:
        features, truncated = repo.get_no2_features(
            bbox=(minx, miny, maxx, maxy),
            period_id=period_id,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )
        return feature_collection_body(features, truncated)

    key = ("no2", minx, miny, maxx, maxy, period_id, start_date, end_date, limit)
    return cached_geojson(repo, key, build)


@router.get("/plots", response_model=PlotsResponse)
def get_plots(
    period_id: int = Query(..., description="The period whose high-risk cells are grouped"),
    sector: Optional[str] = Query(None, description="Only this sector, e.g. 'Sector 3'"),
    per_sector: int = Query(
        DEFAULT_PLOTS_PER_SECTOR,
        ge=1,
        le=MAX_PLOTS_PER_SECTOR,
        description="Top plots returned for each sector",
    ),
    model_version: Optional[str] = Query(None, description="Filter by model version"),
    repo: RiskRepository = Depends(get_repository),
):
    """Priority list of the riskiest plots per sector (issue #26).

    A plot is a group of touching high-risk cells of the period inside one 500 m x 500 m
    square of a metric grid (so a plot is at most ~25 ha). Plots are assigned to the
    Bucharest sector containing a point on their surface and ranked within the sector by
    ``priority`` (sum of ``risk_value`` over their cells, i.e. risk-weighted area).
    ``sector`` is null for plots outside every sector (or when no sectors are loaded).

    Cached like ``/risk`` until the loader changes the cells or the sectors.
    """

    def build() -> bytes:
        plots = repo.get_plots(
            period_id=period_id,
            model_version=model_version,
            sector=sector,
            per_sector=per_sector,
        )
        body = PlotsResponse(period_id=period_id, per_sector=per_sector, plots=plots)
        return json.dumps(body.model_dump(mode="json")).encode()

    key = ("plots", period_id, sector, per_sector, model_version)
    return cached_geojson(repo, key, build)


@router.get("/point", response_model=PointRiskResponse)
def get_point_risk(
    lon: float = Query(..., ge=-180, le=180, description="Longitude"),
    lat: float = Query(..., ge=-90, le=90, description="Latitude"),
    period_id: Optional[int] = Query(
        None, description="Exactly one period. Mutually exclusive with start_date/end_date"
    ),
    start_date: Optional[date] = Query(
        None, description="Periods overlapping this start date (may return several periods)"
    ),
    end_date: Optional[date] = Query(
        None, description="Periods overlapping this end date (may return several periods)"
    ),
    model_version: Optional[str] = Query(None, description="Filter by model version"),
    repo: RiskRepository = Depends(get_repository),
):
    """Risk level at a point, plus distance to the nearest high-risk cell in meters.

    Choose the time with ``period_id`` (one period) or a date range (every overlapping
    period). Returns 404 when no risk cell covers the point.
    """
    validate_period_selection(period_id, start_date, end_date)
    result = repo.get_point_risk(
        lon=lon,
        lat=lat,
        period_id=period_id,
        start_date=start_date,
        end_date=end_date,
        model_version=model_version,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="no risk cell at this point")
    return result
