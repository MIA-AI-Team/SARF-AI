"""Cached, schema-validated loaders for the mock and sample JSON datasets."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..config import get_settings
from ..schemas import (
    AreaId,
    AreaWeatherSnapshot,
    DemoScenarioSummary,
    EmergencyResource,
    HourlyForecastPoint,
    InfrastructureProfile,
    PilotArea,
    WeatherProvider,
    WeatherSourceType,
    utc_now,
)


class DataLoadError(RuntimeError):
    """Raised when a mock/sample data file is missing or invalid."""


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise DataLoadError(f"Data file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise DataLoadError(f"Invalid JSON in {path}: {exc}") from exc


@lru_cache
def _areas_cached() -> dict[AreaId, PilotArea]:
    raw = _read_json(get_settings().mock_dir / "areas.json")
    areas = [PilotArea.model_validate(a) for a in raw["areas"]]
    return {a.area_id: a for a in areas}


@lru_cache
def _infrastructure_cached() -> dict[AreaId, InfrastructureProfile]:
    raw = _read_json(get_settings().mock_dir / "infrastructure.json")
    profiles = [InfrastructureProfile.model_validate(p) for p in raw["profiles"]]
    return {p.area_id: p for p in profiles}


@lru_cache
def _resources_cached() -> tuple[EmergencyResource, ...]:
    raw = _read_json(get_settings().mock_dir / "resources.json")
    return tuple(EmergencyResource.model_validate(r) for r in raw["resources"])


@lru_cache
def _scenarios_cached() -> dict[str, dict[str, Any]]:
    raw = _read_json(get_settings().mock_dir / "demo_scenarios.json")
    scenarios = raw.get("scenarios", {})
    for name, scenario in scenarios.items():
        for area_key in scenario.get("areas", {}):
            AreaId(area_key)  # fail fast on unknown area ids
        if not scenario.get("areas"):
            raise DataLoadError(f"Scenario '{name}' has no area data")
    return scenarios


@lru_cache
def _rainfall_samples_cached() -> dict[str, Any]:
    return _read_json(get_settings().samples_dir / "rainfall_samples.json")


def load_areas() -> dict[AreaId, PilotArea]:
    return {k: v.model_copy(deep=True) for k, v in _areas_cached().items()}


def load_infrastructure() -> dict[AreaId, InfrastructureProfile]:
    return {k: v.model_copy(deep=True) for k, v in _infrastructure_cached().items()}


def load_resources() -> list[EmergencyResource]:
    """Fresh deep copies, so session mutations never corrupt the seed data."""
    return [r.model_copy(deep=True) for r in _resources_cached()]


def load_demo_scenarios() -> dict[str, dict[str, Any]]:
    return json.loads(json.dumps(_scenarios_cached()))


def list_demo_scenarios() -> list[DemoScenarioSummary]:
    return [
        DemoScenarioSummary(
            scenario_id=name,
            title=s.get("title", name),
            description=s.get("description", ""),
            expected_outcomes=s.get("expected_outcomes", {}),
        )
        for name, s in _scenarios_cached().items()
    ]


def _hourly_points(
    start: datetime, precip: list[float], probs: list[float]
) -> list[HourlyForecastPoint]:
    return [
        HourlyForecastPoint(
            timestamp=start + timedelta(hours=i),
            precipitation_mm=mm,
            precipitation_probability_pct=probs[i] if i < len(probs) else None,
        )
        for i, mm in enumerate(precip)
    ]


def scenario_snapshot(scenario_name: str, area_id: AreaId) -> AreaWeatherSnapshot:
    scenarios = _scenarios_cached()
    if scenario_name not in scenarios:
        raise KeyError(f"Unknown demo scenario '{scenario_name}'. Available: {sorted(scenarios)}")
    area_data = scenarios[scenario_name]["areas"].get(area_id.value)
    if area_data is None:
        raise KeyError(f"Scenario '{scenario_name}' has no data for area '{area_id.value}'")
    now = utc_now().replace(minute=0, second=0, microsecond=0)
    precip = list(area_data["hourly_precipitation_mm"])
    probs = list(area_data.get("hourly_precipitation_probability_pct", []))
    return AreaWeatherSnapshot(
        area_id=area_id,
        source_type=WeatherSourceType.DEMO_OVERRIDE,
        provider=WeatherProvider.MOCK_FALLBACK,
        forecast_timestamp=now,
        hourly_precipitation_mm=precip,
        hourly_precipitation_probability_pct=probs,
        hourly_points=_hourly_points(now, precip, probs),
        scenario_name=scenario_name,
    )


def load_rainfall_samples(fallback_reason: str | None = None) -> dict[AreaId, AreaWeatherSnapshot]:
    """Offline fallback snapshots, timestamped from the current hour."""
    raw = _rainfall_samples_cached()["areas"]
    now = utc_now().replace(minute=0, second=0, microsecond=0)
    result: dict[AreaId, AreaWeatherSnapshot] = {}
    for key, data in raw.items():
        area_id = AreaId(key)
        precip = list(data["hourly"]["precipitation"])
        probs = list(data["hourly"].get("precipitation_probability", []))
        result[area_id] = AreaWeatherSnapshot(
            area_id=area_id,
            source_type=WeatherSourceType.FORECAST,
            provider=WeatherProvider.MOCK_FALLBACK,
            forecast_timestamp=now,
            hourly_precipitation_mm=precip,
            hourly_precipitation_probability_pct=probs,
            hourly_points=_hourly_points(now, precip, probs),
            fallback_reason=fallback_reason,
        )
    return result


def clear_loader_caches() -> None:
    for fn in (
        _areas_cached,
        _infrastructure_cached,
        _resources_cached,
        _scenarios_cached,
        _rainfall_samples_cached,
    ):
        fn.cache_clear()
