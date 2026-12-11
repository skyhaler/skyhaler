from fastapi import APIRouter

from app.api.v1.auth import router as auth_router
from app.api.v1.health import router as health_router
from app.api.v1.model import router as model_router
from app.api.v1.reports import router as reports_router
from app.api.v1.risk import router as risk_router

router = APIRouter()

router.include_router(health_router)
router.include_router(risk_router)
router.include_router(model_router)
router.include_router(auth_router)
router.include_router(reports_router)
