"""Weather service: Open-Meteo live forecasts, demo overrides and offline fallback.

Resolution order for every request:
  1. Named demo scenario (explicit `scenario`, or WEATHER_DEFAULT_MODE=scenario)
  2. Offline samples (explicit `force_offline`, or WEATHER_DEFAULT_MODE=offline)
  3. Live Open-Meteo -> on ANY failure, automatic fallback to offline samples
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx

from ..config import Settings, get_settings
from ..schemas import (
    AreaId,
    AreaWeatherSnapshot,
    CityWeatherResponse,
    DemoScenarioSummary,
    HourlyForecastPoint,
    WeatherProvider,
    WeatherSourceType,
    utc_now,
)
from . import data_loader

logger = logging.getLogger(__name__)


class WeatherParseError(ValueError):
    """Raised when the Open-Meteo payload is missing expected fields."""


class WeatherService:
    def __init__(
        self,
        settings: Optional[Settings] = None,
        transport: Optional[httpx.BaseTransport] = None,
        async_transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.settings = settings or get_settings()
        # Transports are injectable so tests can simulate Open-Meteo / outages.
        self._transport = transport
        self._async_transport = async_transport

    # ------------------------------------------------------------------ helpers
    def _resolve_scenario(self, scenario: Optional[str]) -> Optional[str]:
        if scenario:
            return scenario
        if self.settings.weather_default_mode == "scenario":
            return self.settings.default_demo_scenario
        return None

    def _offline_requested(self, force_offline: bool) -> bool:
        return force_offline or self.settings.weather_default_mode == "offline"

    def _params(self, area_id: AreaId) -> dict[str, Any]:
        area = data_loader.load_areas()[area_id]
        return {
            "latitude": area.latitude,
            "longitude": area.longitude,
            "hourly": "precipitation,precipitation_probability",
            "forecast_hours": self.settings.forecast_hours,
            "timezone": self.settings.timezone,
        }

    def _parse_open_meteo(self, area_id: AreaId, payload: dict[str, Any]) -> AreaWeatherSnapshot:
        try:
            hourly = payload["hourly"]
            times: list[str] = hourly["time"]
            precip_raw: list[Optional[float]] = hourly["precipitation"]
        except (KeyError, TypeError) as exc:
            raise WeatherParseError(f"Unexpected Open-Meteo payload: missing {exc}") from exc
        probs_raw: list[Optional[float]] = hourly.get("precipitation_probability") or []
        if not times or not precip_raw:
            raise WeatherParseError("Open-Meteo returned an empty hourly series")

        n = min(self.settings.forecast_hours, len(times), len(precip_raw))
        tz = timezone(timedelta(seconds=int(payload.get("utc_offset_seconds", 0))))
        points: list[HourlyForecastPoint] = []
        for i in range(n):
            ts = datetime.fromisoformat(times[i])
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=tz)
            prob = probs_raw[i] if i < len(probs_raw) else None
            points.append(
                HourlyForecastPoint(
                    timestamp=ts,
                    precipitation_mm=float(precip_raw[i] or 0.0),
                    precipitation_probability_pct=None if prob is None else float(prob),
                )
            )
        return AreaWeatherSnapshot(
            area_id=area_id,
            source_type=WeatherSourceType.FORECAST,
            provider=WeatherProvider.OPEN_METEO,
            forecast_timestamp=points[0].timestamp,
            hourly_precipitation_mm=[p.precipitation_mm for p in points],
            hourly_precipitation_probability_pct=[
                p.precipitation_probability_pct
                for p in points
                if p.precipitation_probability_pct is not None
            ],
            hourly_points=points,
        )

    @staticmethod
    def _fallback(area_id: AreaId, reason: str) -> AreaWeatherSnapshot:
        return data_loader.load_rainfall_samples(fallback_reason=reason)[area_id]

    # ------------------------------------------------------------- async API
    async def _fetch_live_async(self, client: httpx.AsyncClient, area_id: AreaId) -> AreaWeatherSnapshot:
        try:
            resp = await client.get(self.settings.open_meteo_base_url, params=self._params(area_id))
            resp.raise_for_status()
            return self._parse_open_meteo(area_id, resp.json())
        except (httpx.HTTPError, WeatherParseError, ValueError) as exc:
            reason = f"open_meteo_unavailable: {type(exc).__name__}: {exc}"[:300]
            logger.warning("Weather fallback for %s: %s", area_id.value, reason)
            return self._fallback(area_id, reason)

    def _async_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.settings.open_meteo_timeout_seconds, transport=self._async_transport
        )

    async def get_area_weather(
        self, area_id: AreaId | str, scenario: Optional[str] = None, force_offline: bool = False
    ) -> AreaWeatherSnapshot:
        area_id = AreaId(area_id)
        scenario_name = self._resolve_scenario(scenario)
        if scenario_name:
            return data_loader.scenario_snapshot(scenario_name, area_id)
        if self._offline_requested(force_offline):
            return self._fallback(area_id, "offline_mode_requested")
        async with self._async_client() as client:
            return await self._fetch_live_async(client, area_id)

    async def get_all_areas_weather(
        self, scenario: Optional[str] = None, force_offline: bool = False
    ) -> CityWeatherResponse:
        area_ids = list(data_loader.load_areas().keys())
        scenario_name = self._resolve_scenario(scenario)
        if scenario_name:
            snaps = [data_loader.scenario_snapshot(scenario_name, a) for a in area_ids]
        elif self._offline_requested(force_offline):
            snaps = [self._fallback(a, "offline_mode_requested") for a in area_ids]
        else:
            async with self._async_client() as client:
                snaps = list(await asyncio.gather(*(self._fetch_live_async(client, a) for a in area_ids)))
        return CityWeatherResponse(fetched_at=utc_now(), scenario_name=scenario_name, areas=snaps)

    # -------------------------------------------------------------- sync API
    def _fetch_live_sync(self, client: httpx.Client, area_id: AreaId) -> AreaWeatherSnapshot:
        try:
            resp = client.get(self.settings.open_meteo_base_url, params=self._params(area_id))
            resp.raise_for_status()
            return self._parse_open_meteo(area_id, resp.json())
        except (httpx.HTTPError, WeatherParseError, ValueError) as exc:
            reason = f"open_meteo_unavailable: {type(exc).__name__}: {exc}"[:300]
            logger.warning("Weather fallback for %s: %s", area_id.value, reason)
            return self._fallback(area_id, reason)

    def get_area_weather_sync(
        self, area_id: AreaId | str, scenario: Optional[str] = None, force_offline: bool = False
    ) -> AreaWeatherSnapshot:
        area_id = AreaId(area_id)
        scenario_name = self._resolve_scenario(scenario)
        if scenario_name:
            return data_loader.scenario_snapshot(scenario_name, area_id)
        if self._offline_requested(force_offline):
            return self._fallback(area_id, "offline_mode_requested")
        with httpx.Client(timeout=self.settings.open_meteo_timeout_seconds, transport=self._transport) as c:
            return self._fetch_live_sync(c, area_id)

    def get_all_areas_weather_sync(
        self, scenario: Optional[str] = None, force_offline: bool = False
    ) -> CityWeatherResponse:
        area_ids = list(data_loader.load_areas().keys())
        scenario_name = self._resolve_scenario(scenario)
        if scenario_name:
            snaps = [data_loader.scenario_snapshot(scenario_name, a) for a in area_ids]
        elif self._offline_requested(force_offline):
            snaps = [self._fallback(a, "offline_mode_requested") for a in area_ids]
        else:
            with httpx.Client(timeout=self.settings.open_meteo_timeout_seconds, transport=self._transport) as c:
                snaps = [self._fetch_live_sync(c, a) for a in area_ids]
        return CityWeatherResponse(fetched_at=utc_now(), scenario_name=scenario_name, areas=snaps)

    # ------------------------------------------------------------- scenarios
    @staticmethod
    def list_scenarios() -> list[DemoScenarioSummary]:
        return data_loader.list_demo_scenarios()


def get_weather_service() -> WeatherService:
    return WeatherService()
