"""End-to-end real-API integration tests across the full SARF AI pipeline.

Exercises live external services (no mocks, no stubs, no silent offline fallbacks):
  1. Open-Meteo live 3-hour precipitation forecasts for Alexandria pilot areas
  2. Google Gemini live structured extraction on Egyptian Arabic citizen reports
  3. Google Gemini live multimodal vision verification (flooded vs. dry street photos)
  4. OSRM live road routing in Alexandria (backend allocator + dashboard polylines)
  5. Full LangGraph parallel workflow -> deterministic plan verifier -> HITL approval & reset

Run with:
    .venv/bin/pytest -v -s -m live tests/test_live_pipeline.py
"""

from __future__ import annotations

import base64
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

from backend.app.api import deps
from backend.app.config import get_settings
from backend.app.core.risk_engine import evaluate_city_risk
from backend.app.graph import workflow
from backend.app.main import app
from backend.app.schemas import (
    AreaId,
    AreaWeatherSnapshot,
    FinalResponsePlan,
    GraphExecutionSnapshot,
    PlanApprovalStatus,
    ResourceStatus,
    RiskSeverity,
    SituationStatus,
    TaskOriginType,
    WaterDepthCategory,
    WeatherProvider,
    WeatherSourceType,
)
from backend.app.services import data_loader
from backend.app.services.gemini_key_manager import get_gemini_key_manager, reset_gemini_key_manager
from backend.app.services.map_service import MapService, reset_map_service
from backend.app.services.state_store import get_session_store

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
FLOODED_IMAGE_PATH = FIXTURES_DIR / "flooded_street.jpg"
DRY_IMAGE_PATH = FIXTURES_DIR / "dry_street.jpg"

OFFLINE_REPORT_FALLBACK_SUMMARY = (
    "Citizen reported possible water accumulation. Details require operator review."
)
OFFLINE_VISION_UNAVAILABLE_PREFIX = "Photo analysis is unavailable"


@pytest.fixture(autouse=True)
def _clean_live_environment(monkeypatch: pytest.MonkeyPatch):
    """Reset session state, integration overrides, and enable OSRM for live tests."""
    get_settings.cache_clear()
    reset_gemini_key_manager()
    settings = get_settings()
    if not get_gemini_key_manager().get_keys(settings):
        pytest.fail(
            "No Gemini API keys configured in .env/env — real-API pipeline tests require at least one valid key."
        )

    # Enable live OSRM road routing for the full pipeline run
    monkeypatch.setattr(settings, "osrm_enabled", True)
    monkeypatch.setattr(settings, "osrm_timeout_seconds", 8.0)
    monkeypatch.setattr(settings, "open_meteo_timeout_seconds", 10.0)

    reset_map_service()
    deps.reset_integration_overrides()
    store = get_session_store()
    store.reset()
    yield
    store.reset()
    deps.reset_integration_overrides()
    reset_map_service()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.mark.live
def test_live_health_confirms_zero_stub_modules(client: TestClient) -> None:
    """Verify every backend subsystem resolves to its real implementation, not a stub."""
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["integration_modes"] == {
        "risk_engine": "live_module",
        "citizen_report_agent": "live_module",
        "planning_agent": "live_module",
        "workflow_orchestrator": "live_module",
    }


@pytest.mark.live
def test_live_open_meteo_forecasts_and_risk_engine_fusion(client: TestClient) -> None:
    """Fetch real 3-hour Alexandria forecasts from Open-Meteo and fuse with drainage profiles."""
    resp = client.get("/weather", params={"force_offline": "false"})
    assert resp.status_code == 200, resp.text
    payload = resp.json()

    assert payload["scenario_name"] is None
    assert len(payload["areas"]) == 3

    snapshots: dict[AreaId, AreaWeatherSnapshot] = {}
    for raw_area in payload["areas"]:
        snap = AreaWeatherSnapshot.model_validate(raw_area)
        # Prove live Open-Meteo answered (no silent fallback to rainfall_samples.json)
        assert snap.provider == WeatherProvider.OPEN_METEO, (
            f"Expected live open-meteo for {snap.area_id}, got {snap.provider} "
            f"(fallback_reason={snap.fallback_reason})"
        )
        assert snap.source_type == WeatherSourceType.FORECAST
        assert snap.fallback_reason is None
        assert len(snap.hourly_points) == 3
        assert len(snap.hourly_precipitation_mm) == 3
        assert snap.max_precipitation_mm_3h >= 0.0
        snapshots[snap.area_id] = snap

    assert set(snapshots.keys()) == {AreaId.SMOUHA, AreaId.SPORTING, AreaId.RAML}

    infra = data_loader.load_infrastructure()
    risk_output = evaluate_city_risk(snapshots, infra)
    assert len(risk_output.predictions) == 3
    assert risk_output.highest_risk_area in {AreaId.SMOUHA, AreaId.SPORTING, AreaId.RAML}
    for pred in risk_output.predictions:
        if pred.max_precipitation_mm_3h < 1.0:
            assert pred.low_rainfall_override_applied is True
            assert pred.severity == RiskSeverity.LOW


@pytest.mark.live
def test_live_osrm_road_routing_backend_and_dashboard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify live OSRM driving distances/ETAs in Alexandria for backend & dashboard."""
    map_service = MapService(settings=get_settings())
    resources = data_loader.load_resources()
    areas = {a.area_id: a for a in map_service.list_areas()}

    # Backend allocator route check: East Alexandria Depot -> Smouha & Raml
    pump_01 = next(r for r in resources if r.resource_id == "pump_01")
    for target_id in (AreaId.SMOUHA, AreaId.SPORTING, AreaId.RAML):
        area = areas[target_id]
        route = map_service.estimate_route_sync(
            pump_01.latitude,
            pump_01.longitude,
            area.latitude,
            area.longitude,
            avg_speed_kmh=pump_01.average_speed_kmh,
            use_osrm=True,
        )
        assert route.routing_method == "osrm", (
            f"Expected live OSRM route to {target_id.value}, got fallback {route.routing_method}"
        )
        assert route.straight_line_km > 0.0
        assert route.driving_distance_km >= route.straight_line_km
        assert 0.5 <= route.estimated_eta_minutes <= 60.0

    # Dashboard GeoJSON polyline routing check
    dash_dir = str(Path(__file__).resolve().parents[1] / "dashboard")
    if dash_dir not in sys.path:
        sys.path.insert(0, dash_dir)
    import routing as dashboard_routing  # noqa: WPS433

    monkeypatch.setenv("OSRM_ENABLED", "true")
    monkeypatch.setenv("OSRM_TIMEOUT_SECONDS", "8.0")
    dashboard_routing._cache.clear()
    poly = dashboard_routing.route(
        pump_01.latitude,
        pump_01.longitude,
        areas[AreaId.SMOUHA].latitude,
        areas[AreaId.SMOUHA].longitude,
    )
    assert poly is not None, "Live OSRM polyline fetch in dashboard/routing.py returned None"
    assert poly["km"] > 0.0
    assert poly["minutes"] > 0.0
    assert len(poly["points"]) >= 5
    # Verify [lat, lon] coordinate orientation for Alexandria (~31.2 N, ~29.9 E)
    first_lat, first_lon = poly["points"][0]
    assert 31.0 < first_lat < 31.4
    assert 29.7 < first_lon < 30.2


@pytest.mark.live
def test_live_gemini_citizen_report_arabic_extraction(client: TestClient) -> None:
    """Verify real Gemini LLM structured extraction on an Egyptian Arabic flood report."""
    arabic_report = (
        "الميه غرقت الشارع قدام مستشفى أطفال الرمل لحد الركبة "
        "والطريق مقفول خالص وفيه عربيات عطلانة ومحبوسة في الميه"
    )
    resp = client.post("/reports", json={"raw_text": arabic_report})
    assert resp.status_code == 201, resp.text
    record = resp.json()

    assert record["used_stub"] is False
    assert record["stub_components"] == []
    report = record["report"]

    # Prove real Gemini responded rather than `_fallback_extract`
    assert report["summary_en"] != OFFLINE_REPORT_FALLBACK_SUMMARY, (
        "CitizenReportAgent fell back to offline regex extraction instead of live Gemini!"
    )
    assert report["extraction_confidence"] > 0.6, (
        f"Expected high live Gemini extraction confidence (>0.6), got {report['extraction_confidence']}"
    )

    # Grounded pilot area + extracted incident semantics
    assert report["area_id"] == "raml"
    assert report["status"] == "reported_incident"
    assert report["severity_estimate"] == "Critical"
    assert report["water_depth_category"] == WaterDepthCategory.KNEE.value
    assert report["road_blocked"] is True
    assert report["trapped_vehicles_or_persons"] is True
    assert report["near_critical_facility"] is True
    assert report["urgency_score"] >= 0.7


@pytest.mark.live
def test_live_gemini_vision_corroborates_flood_and_rejects_dry_street(client: TestClient) -> None:
    """Verify real Gemini multimodal vision upgrades a flooded street photo and rejects a dry street photo."""
    assert FLOODED_IMAGE_PATH.is_file(), f"Missing fixture {FLOODED_IMAGE_PATH}"
    assert DRY_IMAGE_PATH.is_file(), f"Missing fixture {DRY_IMAGE_PATH}"

    # 1. Realistic flooded Alexandria street -> verified_incident
    with FLOODED_IMAGE_PATH.open("rb") as fh:
        flood_resp = client.post(
            "/reports/upload",
            data={
                "raw_text": (
                    "الميه مغرقة الشارع في سموحة عند ميدان فيكتور عمانويل "
                    "والعربية عطلانة في نص الميه والطريق واقف"
                ),
            },
            files={"image": ("flooded_street.jpg", fh, "image/jpeg")},
        )
    assert flood_resp.status_code == 201, flood_resp.text
    flood_rec = flood_resp.json()
    assert flood_rec["used_stub"] is False
    assert flood_rec["report"]["area_id"] == "smouha"
    assert flood_rec["report"]["summary_en"] != OFFLINE_REPORT_FALLBACK_SUMMARY

    flood_vis = flood_rec["vision_assessment"]
    assert flood_vis is not None
    assert not flood_vis["scene_summary_en"].startswith(OFFLINE_VISION_UNAVAILABLE_PREFIX), (
        f"VisionAgent fell back to offline uncertain mode: {flood_vis['scene_summary_en']}"
    )
    assert flood_vis["water_accumulation_detected"] is True
    assert flood_vis["photo_plausibility"] == "plausible"
    assert flood_vis["corroborates_text_report"] is True
    assert flood_vis["confidence"] >= 0.75
    assert flood_vis["resulting_status"] == SituationStatus.VERIFIED_INCIDENT.value

    # 2. Realistic dry sunny Alexandria street paired with a flood claim -> stays reported_incident
    with DRY_IMAGE_PATH.open("rb") as fh:
        dry_resp = client.post(
            "/reports/upload",
            data={
                "raw_text": "الشارع غرقان ميه لحد الركبة قدام نادي سبورتنج والعربيات غرقانة",
            },
            files={"image": ("dry_street.jpg", fh, "image/jpeg")},
        )
    assert dry_resp.status_code == 201, dry_resp.text
    dry_rec = dry_resp.json()
    dry_vis = dry_rec["vision_assessment"]
    assert dry_vis is not None
    assert not dry_vis["scene_summary_en"].startswith(OFFLINE_VISION_UNAVAILABLE_PREFIX), (
        f"VisionAgent fell back to offline uncertain mode on dry photo: {dry_vis['scene_summary_en']}"
    )
    assert dry_vis["water_accumulation_detected"] is False
    assert dry_vis["corroborates_text_report"] is False
    assert dry_vis["resulting_status"] == SituationStatus.REPORTED_INCIDENT.value


@pytest.mark.live
def test_live_end_to_end_pipeline_open_meteo_gemini_osrm_langgraph_hitl(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full pipeline E2E: live Open-Meteo + live Gemini (Arabic + Vision) + live OSRM + LangGraph + HITL."""
    # Ensure workflow uses a fresh MapService configured with OSRM enabled
    live_map = MapService(settings=get_settings())
    monkeypatch.setattr(workflow, "get_map_service", lambda: live_map)

    # Step 1: Reset session and verify all 3 fleet units start available
    reset_resp = client.post("/operations/reset")
    assert reset_resp.status_code == 200
    assert reset_resp.json()["resources_available"] == 3

    flood_bytes = FLOODED_IMAGE_PATH.read_bytes()
    flood_b64 = base64.b64encode(flood_bytes).decode("ascii")

    # Step 2: Submit a session citizen report + photo in Smouha (live Gemini text + vision)
    smouha_intake = client.post(
        "/reports",
        json={
            "raw_text": (
                "شارع فوزي معاذ في سموحة غرقان ميه والطريق مقفول "
                "وعربية عطلانة في نص الشارع"
            ),
            "image_base64": flood_b64,
            "image_mime_type": "image/jpeg",
            "image_filename": "smouha_live.jpg",
        },
    )
    assert smouha_intake.status_code == 201, smouha_intake.text
    smouha_rec = smouha_intake.json()
    assert smouha_rec["used_stub"] is False
    assert smouha_rec["report"]["area_id"] == "smouha"
    assert smouha_rec["report"]["summary_en"] != OFFLINE_REPORT_FALLBACK_SUMMARY
    assert smouha_rec["vision_assessment"]["resulting_status"] == "verified_incident"

    # Step 3: Run full LangGraph assessment cycle with:
    #   - scenario=None & force_offline=False -> LIVE Open-Meteo 3h forecast
    #   - include_session_reports=True -> includes saved Smouha verified report
    #   - inline_report -> second LIVE Arabic report + photo near Raml Children's Hospital
    #   - OSRM enabled -> LIVE Alexandria road routing during fleet allocation
    assess_resp = client.post(
        "/operations/assess",
        json={
            "scenario": None,
            "force_offline": False,
            "include_session_reports": True,
            "inline_report": {
                "raw_text": (
                    "الميه مغرقة مدخل الطوارئ قدام مستشفى أطفال الرمل "
                    "وعربية محاصرة في الميه ومحتاجين شفط فوري"
                ),
                "image_base64": flood_b64,
                "image_mime_type": "image/jpeg",
                "image_filename": "raml_hospital_live.jpg",
            },
        },
    )
    assert assess_resp.status_code == 200, assess_resp.text
    snapshot = GraphExecutionSnapshot.model_validate(assess_resp.json())

    # Prove zero errors & zero stubs across the entire parallel LangGraph run
    assert snapshot.errors == []
    assert snapshot.used_stub_components == []
    assert snapshot.scenario_name is None

    logged_agents = {entry.agent_name for entry in snapshot.agent_logs}
    assert {
        "weather_risk_agent",
        "citizen_report_agent",
        "vision_agent",
        "planning_agent",
        "verification_layer",
    }.issubset(logged_agents)

    # Prove live Open-Meteo forecasts powered the risk predictions
    assert snapshot.weather_result is not None
    assert len(snapshot.weather_result.predictions) == 3
    assert all(
        p.weather_source_type == WeatherSourceType.FORECAST
        for p in snapshot.weather_result.predictions
    )

    # Prove inline report & photo ran through live Gemini inside LangGraph (without fallback)
    assert snapshot.report_result is not None
    assert snapshot.report_result.area_id == AreaId.RAML
    assert snapshot.report_result.has_photo is True
    assert snapshot.report_result.near_critical_facility is True
    assert snapshot.report_result.summary_en != OFFLINE_REPORT_FALLBACK_SUMMARY
    assert snapshot.report_result.extraction_confidence > 0.6

    assert snapshot.vision_result is not None
    assert snapshot.vision_result.report_id == snapshot.report_result.report_id
    assert snapshot.vision_result.area_id == AreaId.RAML
    assert not snapshot.vision_result.scene_summary_en.startswith(OFFLINE_VISION_UNAVAILABLE_PREFIX)
    assert snapshot.vision_result.water_accumulation_detected is True
    assert snapshot.vision_result.resulting_status == SituationStatus.VERIFIED_INCIDENT

    # Prove both reports (saved Smouha + inline Raml) are persisted in session store
    all_reports = client.get("/reports").json()
    assert len(all_reports) == 2

    # Prove planning & deterministic verification succeeded with live OSRM routes
    plan = snapshot.planning_result
    assert plan is not None
    assert plan.verification_passed is True
    assert plan.verification_errors == []
    assert plan.approval_status == PlanApprovalStatus.PENDING_APPROVAL

    incident_tasks = {
        t.area_id: t
        for t in plan.tasks_considered
        if t.origin_type == TaskOriginType.VERIFIED_VISION_INCIDENT
    }
    assert AreaId.SMOUHA in incident_tasks
    assert AreaId.RAML in incident_tasks
    # Raml hospital verified incident gets higher/top priority (>= 90)
    assert incident_tasks[AreaId.RAML].priority_score >= 90.0

    assert len(plan.assignments) >= 2
    for asgn in plan.assignments:
        assert asgn.routing_method == "osrm", (
            f"Expected live OSRM routing on assignment {asgn.assignment_id}, got {asgn.routing_method}"
        )
        assert asgn.distance_km > 0.0
        assert asgn.estimated_eta_minutes > 0.0

    # Step 4: Verify GET /operations/plans/latest matches & exercise HITL operator approval
    latest_resp = client.get("/operations/plans/latest")
    assert latest_resp.status_code == 200
    assert FinalResponsePlan.model_validate(latest_resp.json()).plan_id == plan.plan_id

    approve_resp = client.post(
        f"/operations/plans/{plan.plan_id}/decision",
        json={
            "decision": "approved",
            "operator_name": "Alexandria Ops Lead",
            "operator_notes": "Live E2E verification passed across Open-Meteo, Gemini, and OSRM.",
        },
    )
    assert approve_resp.status_code == 200, approve_resp.text
    approved_plan = FinalResponsePlan.model_validate(approve_resp.json())
    assert approved_plan.approval_status == PlanApprovalStatus.APPROVED

    # Assigned fleet units transition to `assigned`; unassigned units remain `available`
    assigned_ids = {a.resource_id for a in approved_plan.assignments}
    fleet_after = client.get("/operations/resources").json()
    for unit in fleet_after:
        expected = (
            ResourceStatus.ASSIGNED.value
            if unit["resource_id"] in assigned_ids
            else ResourceStatus.AVAILABLE.value
        )
        assert unit["status"] == expected

    # Step 5: Reset restores fleet and clears session artifacts
    final_reset = client.post("/operations/reset")
    assert final_reset.status_code == 200
    assert final_reset.json()["resources_available"] == 3


@pytest.mark.live
def test_live_key_manager_rotates_past_bad_railway_key_to_working_key(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live Gemini proof: key#1 (GEMINI_API_KEY_1) is invalid -> automatically rotates to real key#2."""
    settings = get_settings()
    real_keys = get_gemini_key_manager().get_keys(settings)
    assert real_keys, "Need at least one valid Gemini key"
    working_key = real_keys[0]

    reset_gemini_key_manager()
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "gemini_api_keys", "")
    monkeypatch.setattr(settings, "gemini_read_env_key_pool", True)
    monkeypatch.setenv("GEMINI_API_KEY_1", "AIzaSyINVALID_RAILWAY_TEST_KEY_0000")
    monkeypatch.setenv("GEMINI_API_KEY_2", working_key)

    resp = client.post(
        "/reports",
        json={"raw_text": "الميه قافلة الشارع عند ميدان فيكتور عمانويل في سموحة والعربيات واقفة"},
    )
    assert resp.status_code == 201, resp.text
    report = resp.json()["report"]
    assert report["area_id"] == "smouha"
    assert report["summary_en"] != OFFLINE_REPORT_FALLBACK_SUMMARY
    assert report["extraction_confidence"] > 0.6
    assert get_gemini_key_manager().is_key_permanently_unhealthy("AIzaSyINVALID_RAILWAY_TEST_KEY_0000")
