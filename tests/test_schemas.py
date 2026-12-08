"""Phase 4 acceptance tests: shared Pydantic v2 schemas, LangGraph state & calibrated mock data."""

from __future__ import annotations

import operator
from typing import get_type_hints

import pytest
from pydantic import ValidationError

from backend.app.schemas import (
    STATE_OUTPUT_KEYS,
    AgentLogEntry,
    AreaId,
    AreaWeatherSnapshot,
    CitizenReport,
    CitizenReportCreate,
    EmergencyResource,
    FinalResponsePlan,
    GeoPoint,
    GraphExecutionSnapshot,
    InfrastructureProfile,
    PlanApprovalStatus,
    ResourceAssignment,
    ResourceStatus,
    ResourceType,
    ResponseTask,
    RiskPrediction,
    RiskSeverity,
    SARFGraphState,
    SituationStatus,
    TaskOriginType,
    TaskType,
    VisionAssessment,
    WaterDepthCategory,
    WeatherProvider,
    WeatherRiskAgentOutput,
    WeatherSourceType,
    utc_now,
)
from backend.app.services import data_loader


def test_pilot_areas_and_mock_data_loaders() -> None:
    areas = data_loader.load_areas()
    infra = data_loader.load_infrastructure()
    resources = data_loader.load_resources()
    scenarios = data_loader.load_demo_scenarios()
    samples = data_loader.load_rainfall_samples()

    assert set(areas.keys()) == {AreaId.SMOUHA, AreaId.SPORTING, AreaId.RAML}
    assert set(infra.keys()) == {AreaId.SMOUHA, AreaId.SPORTING, AreaId.RAML}
    assert [r.resource_id for r in resources] == ["pump_01", "pump_02", "vehicle_01"]
    assert set(samples.keys()) == {AreaId.SMOUHA, AreaId.SPORTING, AreaId.RAML}
    assert {"default", "clear_sky", "severe_squall_contention"}.issubset(scenarios.keys())

    # Explicit mock data disclosure required on every infrastructure & resource record
    for profile in infra.values():
        assert isinstance(profile, InfrastructureProfile)
        assert profile.is_mock is True
        assert profile.data_source
        assert profile.disclaimer

    for res in resources:
        assert isinstance(res, EmergencyResource)
        assert res.is_mock is True
        assert res.data_source
        assert res.disclaimer
        assert res.status == ResourceStatus.AVAILABLE


def test_flagship_default_scenario_calibration_math() -> None:
    """Verify R = 0.55 * S_r + 0.45 * (100 - Q_i) proves Smouha > Sporting despite less rain."""
    infra = data_loader.load_infrastructure()

    def rainfall_score(mm: float) -> float:
        if mm < 1.0:
            return 0.0
        if mm < 3.0:
            return 20.0
        if mm < 7.0:
            return 45.0
        if mm < 15.0:
            return 75.0
        return 100.0

    def classify(score: float, mm: float) -> RiskSeverity:
        if mm < 1.0 or score < 35.0:
            return RiskSeverity.LOW
        if score < 65.0:
            return RiskSeverity.MODERATE
        return RiskSeverity.CRITICAL

    expected = {
        AreaId.SMOUHA: (5.0, 10.0, 65.25, RiskSeverity.CRITICAL),
        AreaId.SPORTING: (10.0, 75.0, 52.50, RiskSeverity.MODERATE),
        AreaId.RAML: (2.0, 55.0, 31.25, RiskSeverity.LOW),
    }
    for area_id, (exp_mm, exp_qi, exp_r, exp_sev) in expected.items():
        snap = data_loader.scenario_snapshot("default", area_id)
        qi = infra[area_id].quality_score
        sr = rainfall_score(snap.max_precipitation_mm_3h)
        r = round(0.55 * sr + 0.45 * (100.0 - qi), 2)
        assert snap.max_precipitation_mm_3h == exp_mm
        assert qi == exp_qi
        assert r == exp_r
        assert classify(r, snap.max_precipitation_mm_3h) == exp_sev


def test_situation_status_separation_and_validators() -> None:
    # RiskPrediction is predicted_risk
    pred = RiskPrediction(
        area_id=AreaId.SMOUHA,
        max_precipitation_mm_3h=5.0,
        rainfall_score=45.0,
        infrastructure_quality_score=10.0,
        risk_score=65.25,
        severity="critical",  # case-insensitive enum check
        weather_source_type=WeatherSourceType.DEMO_OVERRIDE,
        explanation="Poor drainage amplifies moderate rain.",
    )
    assert pred.status == SituationStatus.PREDICTED_RISK
    assert pred.severity == RiskSeverity.CRITICAL

    # CitizenReport cannot be predicted_risk
    with pytest.raises(ValidationError):
        CitizenReport(
            report_id="rep_1",
            raw_text="ميه كتير في سموحة",
            status=SituationStatus.PREDICTED_RISK,
            summary_en="Invalid status",
        )

    # VisionAssessment verified_incident requires water_accumulation_detected=True
    with pytest.raises(ValidationError):
        VisionAssessment(
            assessment_id="vis_1",
            water_accumulation_detected=False,
            scene_summary_en="Dry street",
            confidence=0.9,
            resulting_status=SituationStatus.VERIFIED_INCIDENT,
        )

    # CitizenReportCreate requires mime type when base64 image is sent
    with pytest.raises(ValidationError):
        CitizenReportCreate(raw_text="ميه في سموحة", image_base64="YWJj")

    # GeoPoint bounds check
    with pytest.raises(ValidationError):
        GeoPoint(latitude=95.0, longitude=29.9)


def test_weather_snapshot_auto_aggregates() -> None:
    snap = AreaWeatherSnapshot(
        area_id=AreaId.SPORTING,
        source_type=WeatherSourceType.FORECAST,
        provider=WeatherProvider.OPEN_METEO,
        forecast_timestamp=utc_now(),
        hourly_precipitation_mm=[2.5, 8.0, 4.5],
        hourly_precipitation_probability_pct=[60, 90, 75],
    )
    assert snap.max_precipitation_mm_3h == 8.0
    assert snap.total_precipitation_mm_3h == 15.0


def test_plan_and_langgraph_state_parallel_reducers() -> None:
    task = ResponseTask(
        task_id="task_1",
        area_id=AreaId.SMOUHA,
        task_type=TaskType.FLOOD_WATER_PUMPING,
        origin_type=TaskOriginType.CRITICAL_AREA_RISK,
        situation_status=SituationStatus.PREDICTED_RISK,
        severity=RiskSeverity.CRITICAL,
        priority_score=65.25,
        target_latitude=31.2156,
        target_longitude=29.9420,
        description="Deploy pump to Victor Emmanuel Square.",
    )
    asgn = ResourceAssignment(
        assignment_id="asgn_1",
        task_id=task.task_id,
        resource_id="pump_01",
        resource_type=ResourceType.MOBILE_PUMP,
        area_id=AreaId.SMOUHA,
        task_type=TaskType.FLOOD_WATER_PUMPING,
        distance_km=1.1,
        estimated_eta_minutes=2.6,
        rationale="Nearest compatible pump.",
    )
    plan = FinalResponsePlan(
        plan_id="plan_1",
        tasks_considered=[task],
        assignments=[asgn],
        unassigned_tasks=[],
        verification_passed=True,
        verification_errors=[],
        summary="1 task assigned.",
    )
    assert plan.approval_status == PlanApprovalStatus.PENDING_APPROVAL

    # LangGraph parallel-safe state contract
    hints = get_type_hints(SARFGraphState, include_extras=True)
    for key in STATE_OUTPUT_KEYS:
        assert key in hints
    assert operator.add in hints["agent_logs"].__metadata__
    assert operator.add in hints["errors"].__metadata__

    # Simulate parallel fan-out writes merged via operator.add
    log_a = [AgentLogEntry(agent_name="weather_risk_agent", stage="done", message="ok")]
    log_b = [AgentLogEntry(agent_name="citizen_report_agent", stage="done", message="ok")]
    merged_logs = operator.add(log_a, log_b)
    snap = GraphExecutionSnapshot.from_state(
        {
            "run_id": "run_test",
            "weather_result": WeatherRiskAgentOutput(predictions=[]),
            "planning_result": plan,
            "agent_logs": merged_logs,
            "errors": [],
        },
        used_stub_components=["risk_engine"],
    )
    assert len(snap.agent_logs) == 2
    assert snap.planning_result is not None
    assert snap.planning_result.plan_id == "plan_1"
