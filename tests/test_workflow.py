"""Tests for the LangGraph orchestrator and Weather & Risk Agent node."""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from backend.app.agents.weather_risk_agent import run_weather_risk_node
from backend.app.api.deps import get_integration_modes, get_orchestrator
from backend.app.graph.state import build_initial_state
from backend.app.graph.workflow import run_sarf_workflow
from backend.app.main import app
from backend.app.schemas import (
    AreaId,
    CitizenReportCreate,
    RiskSeverity,
    SituationStatus,
)
from backend.app.services.data_loader import (
    load_infrastructure,
    load_resources,
    scenario_snapshot,
)

AREAS = (AreaId.SMOUHA, AreaId.SPORTING, AreaId.RAML)


def _scenario(name: str = "default"):
    return {a: scenario_snapshot(name, a) for a in AREAS}


# ---------------------------------------------------------------------------
# Weather & Risk Agent node
# ---------------------------------------------------------------------------
def test_weather_risk_node_evaluates_and_logs() -> None:
    state = build_initial_state(
        weather_snapshots=_scenario("default"),
        infrastructure_profiles=load_infrastructure(),
        scenario_name="default",
    )
    update = run_weather_risk_node(state)

    assert update["weather_result"].highest_risk_area == AreaId.SMOUHA
    assert len(update["weather_result"].predictions) == 3
    assert len(update["agent_logs"]) == 1
    assert update["agent_logs"][0].agent_name == "weather_risk_agent"
    assert "errors" not in update


def test_weather_risk_node_captures_errors_without_crashing() -> None:
    # Corrupt weather_snapshots type intentionally to verify try/except guard
    bad_state = {"weather_snapshots": "not-a-dict", "infrastructure_profiles": {}}  # type: ignore[typeddict-item]
    update = run_weather_risk_node(bad_state)
    assert update["weather_result"] is None
    assert len(update["errors"]) == 1
    assert "weather_risk_agent failed" in update["errors"][0]


# ---------------------------------------------------------------------------
# Full LangGraph workflow (end-to-end)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_workflow_default_scenario_no_report() -> None:
    state = build_initial_state(
        weather_snapshots=_scenario("default"),
        infrastructure_profiles=load_infrastructure(),
        available_resources=load_resources(),
        scenario_name="default",
    )
    snap = await run_sarf_workflow(state)

    assert snap.errors == []
    assert snap.weather_result is not None
    assert snap.weather_result.highest_risk_area == AreaId.SMOUHA
    assert snap.report_result is None
    assert snap.vision_result is None
    assert snap.planning_result is not None
    assert snap.planning_result.verification_passed is True
    assert len(snap.planning_result.assignments) >= 1

    # Citizen & vision nodes were skipped; weather, planning & verification ran
    logged_agents = [entry.agent_name for entry in snap.agent_logs]
    assert "weather_risk_agent" in logged_agents
    assert "planning_agent" in logged_agents
    assert "verification_layer" in logged_agents
    assert "citizen_report_agent" not in logged_agents
    assert "vision_agent" not in logged_agents


@pytest.mark.asyncio
async def test_workflow_with_arabic_report_only() -> None:
    report = CitizenReportCreate(
        raw_text="المية مغرقة نفق سموحة والعربيات واقفة",
        reporter_hint_area_id=AreaId.SMOUHA,
    )
    state = build_initial_state(
        weather_snapshots=_scenario("default"),
        infrastructure_profiles=load_infrastructure(),
        available_resources=load_resources(),
        report_input=report,
        scenario_name="default",
    )
    snap = await run_sarf_workflow(state)

    assert snap.errors == []
    assert snap.report_result is not None
    assert snap.report_result.area_id == AreaId.SMOUHA
    assert snap.vision_result is None

    logged_agents = [entry.agent_name for entry in snap.agent_logs]
    assert "citizen_report_agent" in logged_agents
    assert "vision_agent" not in logged_agents


@pytest.mark.asyncio
async def test_workflow_with_arabic_report_and_photo() -> None:
    report = CitizenReportCreate(
        raw_text="المية قافلة مدخل مستشفى أطفال الرمل",
        image_base64="ZmFrZV9pbWFnZV9ieXRlcw==",
        image_mime_type="image/jpeg",
        image_filename="raml.jpg",
    )
    state = build_initial_state(
        weather_snapshots=_scenario("default"),
        infrastructure_profiles=load_infrastructure(),
        available_resources=load_resources(),
        report_input=report,
        scenario_name="default",
    )
    snap = await run_sarf_workflow(state)

    assert snap.errors == []
    assert snap.report_result is not None
    assert snap.report_result.area_id == AreaId.RAML
    assert snap.vision_result is not None
    assert snap.vision_result.report_id == snap.report_result.report_id
    assert snap.vision_result.resulting_status in (
        SituationStatus.REPORTED_INCIDENT,
        SituationStatus.VERIFIED_INCIDENT,
    )

    logged_agents = [entry.agent_name for entry in snap.agent_logs]
    assert {
        "weather_risk_agent",
        "citizen_report_agent",
        "vision_agent",
        "planning_agent",
        "verification_layer",
    }.issubset(set(logged_agents))


# ---------------------------------------------------------------------------
# Integration with Hana's FastAPI backend
# ---------------------------------------------------------------------------
def test_backend_uses_live_langgraph_orchestrator() -> None:
    assert get_orchestrator().is_stub is False
    assert get_integration_modes()["workflow_orchestrator"] == "live_module"


def test_api_assess_runs_live_workflow() -> None:
    with TestClient(app) as client:
        resp = client.post("/operations/assess", json={"scenario": "default"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["weather_result"]["highest_risk_area"] == "smouha"
        assert data["planning_result"]["verification_passed"] is True
        assert "workflow_orchestrator" not in data["used_stub_components"]
        assert "risk_engine" not in data["used_stub_components"]
