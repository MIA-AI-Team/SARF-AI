"""Weather contracts: forecasts, observations and demo overrides."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import Field, model_validator

from ._base import CaseInsensitiveEnum, SarfModel
from .area import AreaId


class WeatherSourceType(CaseInsensitiveEnum):
    FORECAST = "forecast"
    OBSERVATION = "observation"
    DEMO_OVERRIDE = "demo_override"


class WeatherProvider(CaseInsensitiveEnum):
    OPEN_METEO = "open-meteo"
    MOCK_FALLBACK = "mock_fallback"


class HourlyForecastPoint(SarfModel):
    timestamp: datetime
    precipitation_mm: float = Field(..., ge=0.0)
    precipitation_probability_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)


class AreaWeatherSnapshot(SarfModel):
    area_id: AreaId
    source_type: WeatherSourceType
    provider: WeatherProvider
    forecast_timestamp: datetime
    hourly_precipitation_mm: list[float] = Field(
        ..., min_length=1, description="Hourly precipitation (mm/h) over the next ~3 hours."
    )
    hourly_precipitation_probability_pct: list[float] = Field(default_factory=list)
    hourly_points: list[HourlyForecastPoint] = Field(default_factory=list)
    max_precipitation_mm_3h: float = Field(..., ge=0.0)
    total_precipitation_mm_3h: float = Field(..., ge=0.0)
    scenario_name: Optional[str] = None
    fallback_reason: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _derive_aggregates(cls, data):
        """Auto-compute max/total from the hourly series when omitted."""
        if isinstance(data, dict):
            hourly = data.get("hourly_precipitation_mm") or []
            if hourly:
                if data.get("max_precipitation_mm_3h") is None:
                    data["max_precipitation_mm_3h"] = round(max(hourly), 2)
                if data.get("total_precipitation_mm_3h") is None:
                    data["total_precipitation_mm_3h"] = round(sum(hourly), 2)
        return data

    @model_validator(mode="after")
    def _check_values(self) -> "AreaWeatherSnapshot":
        if any(v < 0 for v in self.hourly_precipitation_mm):
            raise ValueError("hourly_precipitation_mm values must be >= 0")
        if any(not 0 <= p <= 100 for p in self.hourly_precipitation_probability_pct):
            raise ValueError("hourly_precipitation_probability_pct values must be within 0..100")
        return self


class DemoScenarioSummary(SarfModel):
    scenario_id: str
    title: str
    description: str
    expected_outcomes: dict[AreaId, str] = Field(default_factory=dict)


class CityWeatherResponse(SarfModel):
    fetched_at: datetime
    scenario_name: Optional[str] = None
    areas: list[AreaWeatherSnapshot]
