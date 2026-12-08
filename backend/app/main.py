"""SARF AI FastAPI application entrypoint.

Mounts primary routes at `/health`, `/areas`, `/weather`, `/reports`, `/operations`
and mirrors them under `/api/v1/...` so both conventions work seamlessly.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import __version__
from .api import areas, operations, reports, weather
from .api.deps import IntegrationMode, get_integration_modes
from .config import get_settings
from .schemas import SarfModel
from .services import data_loader


class HealthResponse(SarfModel):
    status: Literal["ok"] = "ok"
    version: str
    app_env: str
    pilot_areas_count: int
    mock_resources_count: int
    integration_modes: dict[str, IntegrationMode]


def _build_health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(
        status="ok",
        version=__version__,
        app_env=settings.app_env,
        pilot_areas_count=len(data_loader.load_areas()),
        mock_resources_count=len(data_loader.load_resources()),
        integration_modes=get_integration_modes(),
    )


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "SARF AI multi-agent urban flood management backend "
            "(Alexandria pilot: Smouha, Sporting, Raml)."
        ),
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        return _build_health()

    # Primary root routers
    for router in (areas.router, weather.router, reports.router, operations.router):
        application.include_router(router)

    # `/api/v1` alias mount (hidden from OpenAPI docs to keep Swagger clean)
    v1_router = APIRouter(prefix="/api/v1", include_in_schema=False)

    @v1_router.get("/health", response_model=HealthResponse)
    def health_v1() -> HealthResponse:
        return _build_health()

    for router in (areas.router, weather.router, reports.router, operations.router):
        v1_router.include_router(router)

    application.include_router(v1_router)
    return application


app = create_app()
