"""Tests for the LangGraph orchestrator and Weather & Risk Agent node."""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from backend.app.agents.weather_risk_agent import run_weather_risk_node
from backend.app.api import deps
from backend.app.api.deps import get_integration_modes, get_orchestrator
from backend.app.graph.state import build_initial_state
from backend.app.graph.workflow import run_sarf_workflow
from backend.app.main import app
from backend.app.schemas import (
    AreaId,
    CitizenReport,
    CitizenReportCreate,
    RiskSeverity,
    SituationStatus,
    VisionAssessment,
)
from backend.app.services.data_loader import (
    load_infrastructure,
    load_resources,
    scenario_snapshot,
)
from backend.app.services.state_store import get_session_store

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


class _RecordingPlanner(deps.StubPlannerVerifier):
    """Capture the evidence handed off by the real graph, then plan offline."""

    def build_plan(self, **kwargs):
        self.inputs = kwargs
        return super().build_plan(**kwargs)


@pytest.fixture
def offline_planner(monkeypatch):
    planner = _RecordingPlanner()
    monkeypatch.setattr(deps, "_planner_override", planner)
    monkeypatch.setattr(deps, "_report_override", deps.StubReportIntelligence())
    return planner


@pytest.fixture
def clean_session():
    store = get_session_store()
    store.reset()
    yield store
    store.reset()


@pytest.mark.parametrize(
    ("inline_kind", "include_session_reports"),
    [(None, True), ("photo", True), (None, False)],
)
def test_saved_report_vision_reaches_live_graph_planner(
    offline_planner, clean_session, inline_kind, include_session_reports
) -> None:
    assert get_orchestrator().is_stub is False
    with TestClient(app) as client:
        saved = []
        for area, photo in [("smouha", True), ("raml", True), ("sporting", False)]:
            payload = {"raw_text": "Flood water blocks the road", "reporter_hint_area_id": area}
            if photo:
                payload.update(image_base64="YWJj", image_mime_type="image/jpeg")
            response = client.post("/reports", json=payload)
            assert response.status_code == 201
            saved.append(response.json())

        # Intake leaves the text report unverified: only the saved vision proves it.
        assert all(row["report"]["status"] == "reported_incident" for row in saved)
        assert all(
            row["vision_assessment"]["resulting_status"] == "verified_incident"
            for row in saved[:2]
        )
        assert saved[2]["vision_assessment"] is None

        payload = {"scenario": "clear_sky", "include_session_reports": include_session_reports}
        if inline_kind:
            inline = {"raw_text": "Flood water in Smouha", "reporter_hint_area_id": "smouha"}
            if inline_kind == "photo":
                inline.update(image_base64="ZGVm", image_mime_type="image/jpeg")
            payload["inline_report"] = inline
        response = client.post("/operations/assess", json=payload)
        assert response.status_code == 200
        snapshot = response.json()

        included_rows = saved if include_session_reports else []
        expected_reports = [CitizenReport.model_validate(row["report"]) for row in included_rows]
        expected_vision = [
            VisionAssessment.model_validate(row["vision_assessment"])
            for row in included_rows if row["vision_assessment"] is not None
        ]
        if inline_kind:
            expected_reports.append(CitizenReport.model_validate(snapshot["report_result"]))
        else:
            assert snapshot["report_result"] is None
        if inline_kind == "photo":
            vision = VisionAssessment.model_validate(snapshot["vision_result"])
            assert vision.report_id == snapshot["report_result"]["report_id"]
            expected_vision.append(vision)
        else:
            assert snapshot["vision_result"] is None

        assert offline_planner.inputs["reports"] == expected_reports
        assert offline_planner.inputs["vision_assessments"] == expected_vision
        assert snapshot["errors"] == []
        assert "workflow_orchestrator" not in snapshot["used_stub_components"]
        plan = snapshot["planning_result"]
        assert plan["verification_passed"] is True
        assert any(log["agent_name"] == "verification_layer" for log in snapshot["agent_logs"])
        tasks = {task["source_reference_id"]: task for task in plan["tasks_considered"]}
        for row in saved:
            report_id = row["report"]["report_id"]
            if include_session_reports:
                verified = row["vision_assessment"] is not None
                assert tasks[report_id]["situation_status"] == (
                    "verified_incident" if verified else "reported_incident"
                )
                assert tasks[report_id]["origin_type"] == (
                    "verified_vision_incident" if verified else "citizen_incident"
                )
            else:
                assert report_id not in tasks
        # Existing evidence stays with its original report; snapshot fields describe only inline input.
        persisted = client.get("/reports").json()
        assert persisted[:3] == saved
        assert len(persisted) == 3 + bool(inline_kind)


@pytest.mark.asyncio
async def test_saved_evidence_does_not_mutate_caller_lists(offline_planner) -> None:
    reports = [
        CitizenReport(
            report_id="rep_saved", raw_text="Flood water",
            area_id=AreaId.SMOUHA, summary_en="Saved report",
        )
    ]
    vision = [
        VisionAssessment(
            assessment_id="vis_saved", report_id="rep_saved", area_id=AreaId.SMOUHA,
            water_accumulation_detected=True, scene_summary_en="Saved photo", confidence=0.9,
            resulting_status=SituationStatus.VERIFIED_INCIDENT,
        )
    ]
    inline = CitizenReportCreate(
        raw_text="Flood water in Raml", reporter_hint_area_id=AreaId.RAML,
        image_base64="YWJj", image_mime_type="image/jpeg",
    )
    state = build_initial_state(
        weather_snapshots=_scenario("clear_sky"), infrastructure_profiles=load_infrastructure(),
        available_resources=load_resources(), existing_reports=reports,
        existing_vision_assessments=vision, report_input=inline,
    )
    assert state["existing_reports"] == reports
    assert state["existing_reports"] is not reports
    assert state["existing_vision_assessments"] == vision
    assert state["existing_vision_assessments"] is not vision
    snapshot = await run_sarf_workflow(state)
    assert state["existing_reports"] == reports
    assert state["existing_vision_assessments"] == vision
    assert snapshot.errors == []
    assert len(reports) == len(vision) == 1
    assert offline_planner.inputs["reports"] == reports + [snapshot.report_result]
    assert offline_planner.inputs["vision_assessments"] == vision + [snapshot.vision_result]
