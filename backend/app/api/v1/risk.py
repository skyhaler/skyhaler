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
    RiskFeatureCollection,
)

router = APIRouter(prefix="/risk", tags=["risk"])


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


@router.get("/periods", response_model=PeriodsResponse)
def get_periods(repo: RiskRepository = Depends(get_repository)):
    """Get all available periods."""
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
    start_date: Optional[date] = Query(None, description="Periods overlapping this start date"),
    end_date: Optional[date] = Query(None, description="Periods overlapping this end date"),
    model_version: Optional[str] = Query(None, description="Filter by model version"),
    limit: int = Query(10000, ge=1, le=50000, description="Max features to return"),
    repo: RiskRepository = Depends(get_repository),
):
    """Get risk cells as a GeoJSON FeatureCollection filtered by bbox and period."""
    validate_bbox(minx, miny, maxx, maxy)
    features = repo.get_risk_features(
        bbox=(minx, miny, maxx, maxy),
        start_date=start_date,
        end_date=end_date,
        model_version=model_version,
        limit=limit,
    )
    return RiskFeatureCollection(type="FeatureCollection", features=features, count=len(features))


@router.get("/no2", response_model=No2FeatureCollection)
def get_no2(
    minx: float = Query(..., ge=-180, le=180, description="Min longitude"),
    miny: float = Query(..., ge=-90, le=90, description="Min latitude"),
    maxx: float = Query(..., ge=-180, le=180, description="Max longitude"),
    maxy: float = Query(..., ge=-90, le=90, description="Max latitude"),
    start_date: Optional[date] = Query(None, description="Periods overlapping this start date"),
    end_date: Optional[date] = Query(None, description="Periods overlapping this end date"),
    limit: int = Query(10000, ge=1, le=50000, description="Max features to return"),
    repo: RiskRepository = Depends(get_repository),
):
    """Get NO2 cells as a GeoJSON FeatureCollection filtered by bbox and period."""
    validate_bbox(minx, miny, maxx, maxy)
    features = repo.get_no2_features(
        bbox=(minx, miny, maxx, maxy),
        start_date=start_date,
        end_date=end_date,
        limit=limit,
    )
    return No2FeatureCollection(type="FeatureCollection", features=features, count=len(features))
