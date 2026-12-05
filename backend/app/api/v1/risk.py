from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.repositories.risk import RiskRepository
from app.schemas.risk import (
    LayerInfo,
    LayersResponse,
    No2FeatureCollection,
    PeriodResponse,
    PeriodsResponse,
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


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_repository(db: Session = Depends(get_db)) -> RiskRepository:
    return RiskRepository(db)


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
    """
    validate_bbox(minx, miny, maxx, maxy)
    validate_period_selection(period_id, start_date, end_date)
    features, truncated = repo.get_risk_features(
        bbox=(minx, miny, maxx, maxy),
        period_id=period_id,
        start_date=start_date,
        end_date=end_date,
        model_version=model_version,
        limit=limit,
    )
    return RiskFeatureCollection(
        type="FeatureCollection",
        features=features,
        count=len(features),
        truncated=truncated,
    )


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
    larger areas are cut to the highest NO2 values with ``truncated: true``.

    Cells are the native Sentinel-5P pixels (~1.1 km), not the 100 m risk grid, so a
    city view is a few hundred polygons and each one is a real measurement.
    """
    validate_bbox(minx, miny, maxx, maxy)
    validate_period_selection(period_id, start_date, end_date)
    features, truncated = repo.get_no2_features(
        bbox=(minx, miny, maxx, maxy),
        period_id=period_id,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
    )
    return No2FeatureCollection(
        type="FeatureCollection",
        features=features,
        count=len(features),
        truncated=truncated,
    )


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
