"""Milestone three: the real planner through FastAPI and the live LangGraph."""

import pytest
from fastapi.testclient import TestClient

from backend.app.agents import planning_agent
from backend.app.api import deps
from backend.app.graph import workflow
from backend.app.main import app
from backend.app.planning.allocator import allocate_tasks
from backend.app.planning.verifier import verify_plan
from backend.app.schemas import (
    AreaId, CitizenReport, FinalResponsePlan, GraphExecutionSnapshot, ResourceStatus,
    RiskSeverity, SituationStatus, VisionAssessment,
)
from backend.app.services.state_store import DemoSessionStore


@pytest.fixture
def live_client(offline_map, monkeypatch):
    """Use local state and the real discovery/graph; force routing offline."""
    store = DemoSessionStore()
    deps.reset_integration_overrides()
    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[deps.get_map_service_dep] = lambda: offline_map
    app.dependency_overrides[deps.get_session_store_dep] = lambda: store
    monkeypatch.setattr(workflow, "get_map_service", lambda: offline_map)
    calls = []
    original = planning_agent.build_verified_plan

    def traced_build(**kwargs):
        plan = original(**kwargs)
        calls.append((kwargs, plan))
        return plan

    monkeypatch.setattr(planning_agent, "build_verified_plan", traced_build)
    with TestClient(app) as client:
        yield client, store, calls
    app.dependency_overrides.clear()
    app.dependency_overrides.update(previous_overrides)
    deps.reset_integration_overrides()


def assess(client, **updates):
    response = client.post("/operations/assess", json={"scenario": "default", "force_offline": True} | updates)
    assert response.status_code == 200, response.text
    snapshot = GraphExecutionSnapshot.model_validate(response.json())
    assert snapshot.errors == []
    assert snapshot.planning_result is not None
    return snapshot


def test_api_discovers_real_planner_and_langgraph_and_shared_output(live_client):
    client, store, calls = live_client
    modes = client.get("/health").json()["integration_modes"]
    assert modes["planning_agent"] == modes["workflow_orchestrator"] == "live_module"
    snapshot = assess(client)
    plan = snapshot.planning_result
    assert len(calls) == 1
    assert calls[0][1].plan_id == plan.plan_id
    assert "planning_agent" not in snapshot.used_stub_components
    assert "workflow_orchestrator" not in snapshot.used_stub_components
    assert {log.agent_name for log in snapshot.agent_logs} >= {"planning_agent", "verification_layer"}
    assert plan.verification_passed and plan.verification_errors == []
    assert [(task.area_id, task.priority_score) for task in plan.tasks_considered] == [(AreaId.SMOUHA, 65.25)]
    assert plan.assignments[0].resource_id == "pump_01"
    assert plan.assignments[0].routing_method == "haversine_fallback"
    assert plan.assignments[0].distance_km > 0
    assert plan.assignments[0].estimated_eta_minutes > 0
    assert plan.assignments[0].rationale
    assert plan.approval_status.value == "pending_approval"
    assert all(resource.status == ResourceStatus.AVAILABLE for resource in store.list_resources())
    latest = client.get("/operations/plans/latest")
    assert FinalResponsePlan.model_validate(latest.json()) == plan
    assert FinalResponsePlan.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_real_plan_operator_decision_controls_simulated_fleet(decision, live_client):
    client, store, calls = live_client
    plan = assess(client).planning_result
    response = client.post(f"/operations/plans/{plan.plan_id}/decision",
                           json={"decision": decision, "operator_name": "Offline operator", "operator_notes": "Fixture review"})
    assert response.status_code == 200
    reviewed = FinalResponsePlan.model_validate(response.json())
    assert reviewed.approval_status.value == decision
    assert reviewed.reviewed_by == "Offline operator"
    assert reviewed.operator_notes == "Fixture review" and reviewed.reviewed_at is not None
    assigned = {item.resource_id for item in plan.assignments}
    for resource in store.list_resources():
        expected = ResourceStatus.ASSIGNED if decision == "approved" and resource.resource_id in assigned else ResourceStatus.AVAILABLE
        assert resource.status == expected
    assert client.post(f"/operations/plans/{plan.plan_id}/decision", json={"decision": decision}).status_code == 409
    reset = client.post("/operations/reset")
    assert reset.status_code == 200 and reset.json()["resources_available"] == 3
    assert client.get("/operations/plans/latest").status_code == 404


def test_corrupt_allocator_output_fails_real_planner_graph_and_api_approval(live_client, monkeypatch):
    client, store, calls = live_client
    original = planning_agent.allocate_tasks

    def corrupt_assignment(**kwargs):
        assignments, unassigned = original(**kwargs)
        assignments[0] = assignments[0].model_copy(update={"area_id": AreaId.RAML})
        return assignments, unassigned

    monkeypatch.setattr(planning_agent, "allocate_tasks", corrupt_assignment)
    snapshot = assess(client)
    plan = snapshot.planning_result
    assert calls and plan.verification_passed is False
    assert any("area_id does not match" in error for error in plan.verification_errors)
    assert "approval is blocked" in plan.summary
    assert any("FAILED" in log.message for log in snapshot.agent_logs if log.agent_name == "verification_layer")
    blocked = client.post(f"/operations/plans/{plan.plan_id}/decision", json={"decision": "approved"})
    assert blocked.status_code == 422
    assert "area_id does not match" in blocked.json()["detail"]
    assert all(resource.status == ResourceStatus.AVAILABLE for resource in store.list_resources())
    # An operator can dismiss a failed proposal without changing the fleet.
    assert client.post(f"/operations/plans/{plan.plan_id}/decision", json={"decision": "rejected"}).status_code == 200
    assert all(resource.status == ResourceStatus.AVAILABLE for resource in store.list_resources())


def test_stale_verified_proposal_cannot_reuse_a_committed_resource(live_client):
    client, store, calls = live_client
    first = assess(client).planning_result
    second = assess(client).planning_result
    assert first.assignments[0].resource_id == second.assignments[0].resource_id
    assert client.post(f"/operations/plans/{first.plan_id}/decision", json={"decision": "approved"}).status_code == 200
    response = client.post(f"/operations/plans/{second.plan_id}/decision", json={"decision": "approved"})
    assert response.status_code == 409
    assert store.get_plan(second.plan_id).approval_status.value == "pending_approval"


class FixtureReportIntelligence:
    is_stub = False

    async def analyze_report(self, payload, location_match):
        report = CitizenReport(
            report_id="rep_e2e", raw_text=payload.raw_text, area_id=location_match.area_id,
            location_match_confidence=location_match.confidence, severity_estimate=RiskSeverity.CRITICAL,
            near_critical_facility=location_match.area_id == AreaId.RAML,
            summary_en="Locally supplied flood incident", has_photo=payload.has_photo,
        )
        vision = VisionAssessment(
            assessment_id="vis_e2e", report_id=report.report_id, area_id=report.area_id,
            water_accumulation_detected=True, visual_severity=RiskSeverity.CRITICAL,
            scene_summary_en="Fixture photo shows water blocking access", confidence=0.95,
            corroborates_text_report=True, resulting_status=SituationStatus.VERIFIED_INCIDENT,
        ) if payload.has_photo else None
        return report, vision


@pytest.mark.parametrize("with_photo", [False, True])
def test_located_report_in_clear_weather_survives_real_graph_with_provenance(with_photo, live_client):
    client, store, calls = live_client
    deps.register_report_processor(FixtureReportIntelligence())
    payload = {"raw_text": "الميه قافلة مدخل مستشفى أطفال الرمل", "reporter_hint_area_id": "raml"}
    if with_photo:
        payload |= {"image_base64": "bG9jYWxfZml4dHVyZQ==", "image_mime_type": "image/jpeg"}
    snapshot = assess(client, scenario="clear_sky", inline_report=payload)
    assert all(prediction.severity == RiskSeverity.LOW for prediction in snapshot.weather_result.predictions)
    plan = snapshot.planning_result
    assert len(plan.tasks_considered) == 1 and plan.verification_passed
    task = plan.tasks_considered[0]
    assert task.source_reference_id == "rep_e2e" and task.area_id == AreaId.RAML
    assert task.situation_status.value == ("verified_incident" if with_photo else "reported_incident")
    assert task.origin_type.value == ("verified_vision_incident" if with_photo else "citizen_incident")
    assert "rep_e2e" in task.description
    assert len(calls[0][0]["vision_assessments"]) == int(with_photo)
    if with_photo:
        assert "vis_e2e" in task.description
    assert plan.assignments


def test_contention_fixture_exposes_assignments_unassigned_and_verification_for_dashboard(pumping_tasks, fleet, offline_map):
    assignments, unassigned = allocate_tasks(tasks=pumping_tasks, resources=fleet, map_service=offline_map)
    plan = FinalResponsePlan(plan_id="plan_dashboard_contention", tasks_considered=pumping_tasks,
                             assignments=assignments, unassigned_tasks=unassigned,
                             verification_passed=False, summary="Simulated three-area contention")
    errors = verify_plan(plan=plan, tasks=pumping_tasks, resources=fleet, map_service=offline_map)
    plan = plan.model_copy(update={"verification_passed": not errors, "verification_errors": errors})
    payload = plan.model_dump(mode="json")
    assert payload["verification_passed"] is True and payload["verification_errors"] == []
    assert payload["approval_status"] == "pending_approval"
    assert [item["resource_id"] for item in payload["assignments"]] == ["pump_01", "pump_02"]
    assert [item["area_id"] for item in payload["unassigned_tasks"]] == ["raml"]
    assert [item["priority_score"] for item in payload["tasks_considered"]] == [95, 85, 75]
    assert FinalResponsePlan.model_validate(payload) == plan
