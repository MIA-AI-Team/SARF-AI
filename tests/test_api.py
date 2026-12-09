"""Phase 4 acceptance tests: FastAPI endpoints via TestClient (100% offline)."""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from backend.app.agents import vision_agent
from backend.app.main import app
from backend.app.schemas import FinalResponsePlan, PlanApprovalStatus
from backend.app.services.state_store import get_session_store


@pytest.fixture(autouse=True)
def reset_demo_state() -> None:
    store = get_session_store()
    store.reset()
    yield
    store.reset()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_health_cors_and_v1_alias(client: TestClient) -> None:
    resp = client.get("/health", headers={"Origin": "http://localhost:8501"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:8501"
    body = resp.json()
    assert body["status"] == "ok"
    assert body["pilot_areas_count"] == 3
    assert body["mock_resources_count"] == 3
    assert set(body["integration_modes"].keys()) == {
        "risk_engine",
        "citizen_report_agent",
        "planning_agent",
        "workflow_orchestrator",
    }

    assert client.get("/api/v1/health").json() == body


def test_areas_endpoints_and_v1_parity(client: TestClient) -> None:
    root_areas = client.get("/areas")
    v1_areas = client.get("/api/v1/areas")
    assert root_areas.status_code == 200
    assert v1_areas.status_code == 200
    assert root_areas.json() == v1_areas.json()
    assert len(root_areas.json()) == 3

    smouha = client.get("/areas/smouha")
    assert smouha.status_code == 200
    assert smouha.json()["infrastructure"]["quality_score"] == 10.0
    assert smouha.json()["infrastructure"]["is_mock"] is True

    assert client.get("/areas/nonexistent").status_code == 404

    match = client.post("/areas/match-location", json={"text": "الميه قدام مستشفي اطفال الرمل"})
    assert match.status_code == 200
    assert match.json()["area_id"] == "raml"


def test_weather_endpoints_and_route_precedence(client: TestClient) -> None:
    # /weather/scenarios must resolve before /weather/{area_id}
    scenarios = client.get("/weather/scenarios")
    assert scenarios.status_code == 200
    ids = {s["scenario_id"] for s in scenarios.json()}
    assert {"default", "clear_sky", "severe_squall_contention"}.issubset(ids)

    city = client.get("/weather?scenario=default")
    assert city.status_code == 200
    by_area = {a["area_id"]: a["max_precipitation_mm_3h"] for a in city.json()["areas"]}
    assert by_area == {"smouha": 5.0, "sporting": 10.0, "raml": 2.0}

    offline = client.get("/weather/smouha?force_offline=true")
    assert offline.status_code == 200
    assert offline.json()["provider"] == "mock_fallback"

    assert client.get("/weather/invalid_area").status_code == 404
    assert client.get("/weather?scenario=does_not_exist").status_code == 404


def test_reports_json_and_multipart_upload(client: TestClient, monkeypatch) -> None:
    async def fixture_vision(*args, **kwargs):
        return {
            "water_accumulation_detected": True,
            "photo_plausibility": "plausible",
            "scene_summary_en": "Fixture shows floodwater on the road.",
            "confidence": 0.9,
            "corroborates_text_report": True,
        }

    monkeypatch.setattr(vision_agent, "generate_json", fixture_vision)
    # 1. Primary JSON + base64 contract
    r1 = client.post(
        "/reports",
        json={
            "raw_text": "الميه غرقت ميدان فكتور عمانويل في سموحه والعربيات عطلانه",
            "image_base64": base64.b64encode(b"mock-jpeg-payload").decode("ascii"),
            "image_mime_type": "image/jpeg",
            "image_filename": "smouha_flood.jpg",
        },
    )
    assert r1.status_code == 201
    data1 = r1.json()
    assert data1["report"]["area_id"] == "smouha"
    assert data1["report"]["status"] == "reported_incident"
    assert data1["vision_assessment"]["resulting_status"] == "verified_incident"

    # 2. Multipart convenience endpoint
    r2 = client.post(
        "/reports/upload",
        data={"raw_text": "تجمع مياه قدام مستشفي اطفال الرمل"},
        files={"image": ("raml.png", b"mock-png-payload", "image/png")},
    )
    assert r2.status_code == 201
    assert r2.json()["report"]["area_id"] == "raml"

    # 3. Listing & lookup
    assert len(client.get("/reports").json()) == 2
    assert len(client.get("/reports?area_id=smouha").json()) == 1
    assert len(client.get("/reports?status=verified_incident").json()) == 2
    assert client.get(f"/reports/{data1['report']['report_id']}").status_code == 200
    assert client.get("/reports/rep_missing").status_code == 404


def test_operations_end_to_end_hitl_lifecycle_and_verification_gate(client: TestClient) -> None:
    # Run assessment on flagship default scenario
    assess = client.post("/operations/assess", json={"scenario": "default"})
    assert assess.status_code == 200
    snap = assess.json()
    preds = {p["area_id"]: (p["risk_score"], p["severity"]) for p in snap["weather_result"]["predictions"]}
    assert preds == {
        "smouha": (65.25, "Critical"),
        "sporting": (52.5, "Moderate"),
        "raml": (31.25, "Low"),
    }

    plan = snap["planning_result"]
    assert plan["verification_passed"] is True
    assert plan["approval_status"] == "pending_approval"
    assert len(plan["assignments"]) >= 1

    # Latest plan lookup
    latest = client.get("/operations/plans/latest")
    assert latest.status_code == 200
    assert latest.json()["plan_id"] == plan["plan_id"]

    # Operator approves verified plan -> assigned resources become 'assigned'
    decision = client.post(
        f"/operations/plans/{plan['plan_id']}/decision",
        json={"decision": "approved", "operator_name": "Hana"},
    )
    assert decision.status_code == 200
    assert decision.json()["approval_status"] == "approved"

    # Re-deciding an already-finalized plan returns 409 Conflict
    dup = client.post(
        f"/operations/plans/{plan['plan_id']}/decision",
        json={"decision": "rejected"},
    )
    assert dup.status_code == 409

    fleet = {r["resource_id"]: r["status"] for r in client.get("/operations/resources").json()}
    for asgn in plan["assignments"]:
        assert fleet[asgn["resource_id"]] == "assigned"

    # Unverified plan cannot be approved (422)
    store = get_session_store()
    store.save_plan(
        FinalResponsePlan(
            plan_id="plan_failed_verify",
            verification_passed=False,
            verification_errors=["Constraint violation"],
            approval_status=PlanApprovalStatus.PENDING_APPROVAL,
            summary="Unverified plan",
        )
    )
    blocked = client.post(
        "/operations/plans/plan_failed_verify/decision",
        json={"decision": "approved"},
    )
    assert blocked.status_code == 422

    # Reset restores all 3 mock resources to available
    reset = client.post("/operations/reset")
    assert reset.status_code == 200
    assert reset.json()["resources_available"] == 3
    assert client.get("/operations/plans/latest").status_code == 404
