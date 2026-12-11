from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware

from app.api.v1.router import router as api_v1_router
from app.core.config import settings

app = FastAPI(title=settings.APP_NAME)

# GeoJSON responses are large but compress ~10x; a city-wide risk view drops from
# ~6.6 MB to ~0.6 MB on the wire.
app.add_middleware(GZipMiddleware, minimum_size=1024)

app.include_router(api_v1_router, prefix=settings.API_V1_PREFIX)
