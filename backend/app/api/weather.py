"""Weather endpoints (`/weather`): live Open-Meteo, offline fallback & demo scenarios.

NOTE: `/weather/scenarios` is intentionally registered BEFORE `/weather/{area_id}`
so FastAPI never treats `"scenarios"` as an `area_id` path parameter.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from ..schemas import AreaId, AreaWeatherSnapshot, CityWeatherResponse, DemoScenarioSummary
from ..services.weather_service import WeatherService
from .deps import get_weather_service_dep

router = APIRouter(prefix="/weather", tags=["weather"])


@router.get("", response_model=CityWeatherResponse)
async def get_city_weather(
    scenario: Optional[str] = Query(
        default=None,
        description="Optional demo scenario ID (e.g. 'default', 'clear_sky', 'severe_squall_contention').",
    ),
    force_offline: bool = Query(
        default=False,
        description="Force local offline rainfall samples without calling Open-Meteo.",
    ),
    weather_service: WeatherService = Depends(get_weather_service_dep),
) -> CityWeatherResponse:
    """Fetch 3-hour precipitation forecasts for all 3 Alexandria pilot areas."""
    try:
        return await weather_service.get_all_areas_weather(
            scenario=scenario, force_offline=force_offline
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/scenarios", response_model=list[DemoScenarioSummary])
def list_weather_scenarios(
    weather_service: WeatherService = Depends(get_weather_service_dep),
) -> list[DemoScenarioSummary]:
    """List named demo scenarios available for the Streamlit scenario selector."""
    return weather_service.list_scenarios()


@router.get("/{area_id}", response_model=AreaWeatherSnapshot)
async def get_area_weather(
    area_id: str,
    scenario: Optional[str] = Query(default=None),
    force_offline: bool = Query(default=False),
    weather_service: WeatherService = Depends(get_weather_service_dep),
) -> AreaWeatherSnapshot:
    """Fetch 3-hour precipitation forecast for a single pilot area."""
    try:
        validated_id = AreaId(area_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown area '{area_id}'"
        ) from exc
    try:
        return await weather_service.get_area_weather(
            validated_id, scenario=scenario, force_offline=force_offline
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
