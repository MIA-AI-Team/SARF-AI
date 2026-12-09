"""Offline fixtures scoped to Gamal's planning tests."""

from datetime import datetime, timezone

import pytest

from backend.app.config import Settings
from backend.app.schemas import (
    AreaId, CitizenReport, ResponseTask, RiskPrediction, RiskSeverity,
    SituationStatus, TaskOriginType, TaskType, WeatherSourceType,
)
from backend.app.services.data_loader import load_resources
from backend.app.services.map_service import MapService


@pytest.fixture
def offline_map():
    return MapService(Settings(_env_file=None, osrm_enabled=False))


@pytest.fixture
def fleet():
    return load_resources()


@pytest.fixture
def pumping_tasks(offline_map):
    """Dashboard-compatible milestone: pump_01, pump_02, then unassigned."""
    tasks = []
    for area_id, priority in [(AreaId.SMOUHA, 95), (AreaId.SPORTING, 85), (AreaId.RAML, 75)]:
        area = offline_map.get_area(area_id)
        tasks.append(ResponseTask(
            task_id=f"task_demo_{area_id.value}",
            area_id=area_id,
            task_type=TaskType.FLOOD_WATER_PUMPING,
            origin_type=TaskOriginType.CRITICAL_AREA_RISK,
            situation_status=SituationStatus.PREDICTED_RISK,
            severity=RiskSeverity.CRITICAL,
            priority_score=priority,
            target_latitude=area.latitude,
            target_longitude=area.longitude,
            source_reference_id=area_id.value,
            description=f"Simulated pumping response at {area.name_en}.",
            created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        ))
    return tasks


@pytest.fixture
def make_report():
    def make(**updates):
        values = dict(
            report_id="rep_local", raw_text="الميه مغرقة سموحة",
            area_id=AreaId.SMOUHA, location_match_confidence=0.95,
            severity_estimate=RiskSeverity.MODERATE,
            summary_en="Water accumulating at Smouha",
        )
        return CitizenReport(**(values | updates))
    return make


@pytest.fixture
def make_prediction():
    def make(**updates):
        values = dict(
            area_id=AreaId.SMOUHA, max_precipitation_mm_3h=10,
            rainfall_score=70, infrastructure_quality_score=10,
            risk_score=65, severity=RiskSeverity.CRITICAL,
            weather_source_type=WeatherSourceType.FORECAST,
            explanation="Offline prediction fixture",
        )
        return RiskPrediction(**(values | updates))
    return make
