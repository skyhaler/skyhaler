from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.v1.risk import get_db
from app.core.model_info import build_model_metrics
from app.repositories.model import ModelRepository
from app.schemas.model import ModelMetricsResponse

router = APIRouter(prefix="/model", tags=["model"])


def get_model_repository(db: Session = Depends(get_db)) -> ModelRepository:
    return ModelRepository(db)


@router.get("/metrics", response_model=ModelMetricsResponse)
def get_model_metrics(
    model_version: Optional[str] = Query(
        None, description="Model version (default: the most recently created one)."
    ),
    repo: ModelRepository = Depends(get_model_repository),
):
    """Sources, resolutions, risk formula, validation scores and limitations (#25).

    Feeds the "About the data" panel. ``validation`` is ``null`` until
    ``scripts/validate_score.py --store-db`` has run for the version.
    """
    run = repo.get_model_run(model_version)
    if run is None:
        detail = (
            f"model version '{model_version}' not found"
            if model_version is not None
            else "no model run has been loaded yet"
        )
        raise HTTPException(status_code=404, detail=detail)

    return build_model_metrics(
        version=run.version,
        created_at=run.created_at,
        params=run.params,
        k=run.k,
        metrics=run.metrics,
        coverage=repo.get_coverage(run.version),
    )
