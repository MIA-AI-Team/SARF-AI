"""Task generation preserves weather priority and incident provenance."""

import inspect

import pytest

from backend.app.agents.planning_agent import build_verified_plan
from backend.app.schemas import (
    AreaId, FinalResponsePlan, RiskSeverity, SituationStatus, TaskOriginType,
    TaskType, VisionAssessment, WeatherRiskAgentOutput,
)


def build(offline_map, fleet, *, predictions=(), reports=(), vision=()):
    return build_verified_plan(weather_result=WeatherRiskAgentOutput(predictions=list(predictions)),
                               reports=list(reports), vision_assessments=list(vision),
                               resources=fleet, map_service=offline_map, scenario_name="offline_fixture")


def photo(**updates):
    values = dict(assessment_id="vis_local", report_id="rep_local", area_id=AreaId.SMOUHA,
                  water_accumulation_detected=True, visual_severity=RiskSeverity.CRITICAL,
                  scene_summary_en="Water visible across the roadway", confidence=0.91,
                  corroborates_text_report=True, resulting_status=SituationStatus.VERIFIED_INCIDENT)
    return VisionAssessment(**(values | updates))


@pytest.mark.parametrize("recommended,expected", [(0.0, 0.0), (None, 65.0), (79.123, 79.123)])
def test_preventive_priority_preserves_recommendation_exactly_once(recommended, expected, make_prediction, fleet, offline_map):
    prediction = make_prediction(recommended_priority_score=recommended, exposure_bonus=15)
    before = prediction.model_dump()
    plan = build(offline_map, fleet, predictions=[prediction])
    task = plan.tasks_considered[0]
    assert task.priority_score == expected
    assert task.origin_type == TaskOriginType.CRITICAL_AREA_RISK
    assert task.situation_status == SituationStatus.PREDICTED_RISK
    assert task.severity == prediction.severity
    assert task.source_reference_id == "smouha"
    assert task.task_type == TaskType.FLOOD_WATER_PUMPING
    assert prediction.model_dump() == before
    assert plan.verification_passed


def test_raml_preventive_task_uses_critical_access_baseline(make_prediction, fleet, offline_map):
    plan = build(offline_map, fleet, predictions=[make_prediction(area_id=AreaId.RAML)])
    assert plan.tasks_considered[0].task_type == TaskType.CRITICAL_ACCESS_CLEARANCE


@pytest.mark.parametrize("severity", [RiskSeverity.LOW, RiskSeverity.MODERATE])
def test_only_critical_weather_creates_preventive_tasks(severity, make_prediction, fleet, offline_map):
    plan = build(offline_map, fleet, predictions=[make_prediction(severity=severity)])
    assert plan.tasks_considered == []
    assert plan.verification_passed


@pytest.mark.parametrize("updates,task_type,priority", [
    ({}, TaskType.FLOOD_WATER_PUMPING, 70),
    ({"road_blocked": True}, TaskType.MOBILE_WATER_REMOVAL, 70),
    ({"severity_estimate": RiskSeverity.CRITICAL}, TaskType.FLOOD_WATER_PUMPING, 80),
    ({"near_critical_facility": True, "road_blocked": True}, TaskType.CRITICAL_ACCESS_CLEARANCE, 75),
])
def test_report_only_is_actionable_even_under_low_weather(updates, task_type, priority, make_report, make_prediction, fleet, offline_map):
    report = make_report(**updates)
    plan = build(offline_map, fleet, predictions=[make_prediction(severity=RiskSeverity.LOW)], reports=[report])
    assert len(plan.tasks_considered) == 1
    task = plan.tasks_considered[0]
    assert task.task_type == task_type
    assert task.priority_score == priority
    assert task.severity == report.severity_estimate
    assert task.source_reference_id == report.report_id
    assert task.situation_status == SituationStatus.REPORTED_INCIDENT
    assert task.origin_type == TaskOriginType.CITIZEN_INCIDENT
    assert plan.verification_passed and plan.assignments


def test_matching_plausible_photo_upgrades_incident_and_preserves_sources(make_report, fleet, offline_map):
    report = make_report(has_photo=True, severity_estimate=RiskSeverity.CRITICAL, near_critical_facility=True)
    before = report.model_dump()
    vision = photo()
    plan = build(offline_map, fleet, reports=[report], vision=[vision])
    task = plan.tasks_considered[0]
    assert task.situation_status == SituationStatus.VERIFIED_INCIDENT
    assert task.origin_type == TaskOriginType.VERIFIED_VISION_INCIDENT
    assert task.priority_score == 100
    assert task.severity == report.severity_estimate
    assert task.source_reference_id == report.report_id
    assert "rep_local" in task.description and "vis_local" in task.description
    assert "0.91" in task.description
    assert report.model_dump() == before


@pytest.mark.parametrize("updates", [
    {"report_id": "other_report"}, {"report_id": None}, {"area_id": AreaId.RAML},
    {"photo_plausibility": "uncertain"}, {"photo_plausibility": "unrelated"},
    {"resulting_status": SituationStatus.REPORTED_INCIDENT},
])
def test_photo_cannot_verify_wrong_report_area_or_uncertain_evidence(updates, make_report, fleet, offline_map):
    plan = build(offline_map, fleet, reports=[make_report(has_photo=True)], vision=[photo(**updates)])
    assert plan.tasks_considered[0].situation_status == SituationStatus.REPORTED_INCIDENT
    assert plan.tasks_considered[0].origin_type == TaskOriginType.CITIZEN_INCIDENT
    assert plan.tasks_considered[0].priority_score == 70


def test_already_verified_report_does_not_invent_human_or_photo_provenance(make_report, fleet, offline_map):
    report = make_report(status=SituationStatus.VERIFIED_INCIDENT)
    task = build(offline_map, fleet, reports=[report]).tasks_considered[0]
    assert task.situation_status == SituationStatus.VERIFIED_INCIDENT
    assert task.origin_type == TaskOriginType.CITIZEN_INCIDENT
    assert task.priority_score == 85
    assert "Report rep_local (verified_incident)" in task.description


def test_review_flags_and_unlocated_reports_remain_visible(make_report, fleet, offline_map):
    unresolved = make_report(report_id="rep_unknown", area_id=None, needs_human_review=True,
                             summary_en="Flood reported near an unidentified building")
    located = make_report(needs_human_review=True)
    plan = build(offline_map, fleet, reports=[unresolved, located], vision=[photo(photo_plausibility="uncertain")])
    assert len(plan.tasks_considered) == 1
    assert "Human review required" in plan.tasks_considered[0].description
    assert "uncertain" in plan.tasks_considered[0].description
    assert "rep_unknown: unresolved location" in plan.summary
    assert "unidentified building" in plan.summary
    assert "rep_local: human review required" in plan.summary
    assert plan.verification_passed


def test_mismatched_area_photo_is_visible_for_review_not_used_as_evidence(make_report, fleet, offline_map):
    plan = build(offline_map, fleet, reports=[make_report()], vision=[photo(area_id=AreaId.RAML)])
    assert "Photo area mismatch excluded: vis_local" in plan.tasks_considered[0].description
    assert "human review required" in plan.summary


def test_duplicate_report_input_fails_verification_with_blocked_summary(make_report, fleet, offline_map):
    report = make_report(needs_human_review=True)
    plan = build(offline_map, fleet, reports=[report, report])
    assert not plan.verification_passed
    assert any("Duplicate original task ID" in error for error in plan.verification_errors)
    assert "approval is blocked" in plan.summary
    assert "awaits operator decision" not in plan.summary
    assert "human review required" in plan.summary


def test_plan_serializes_to_shared_dashboard_contract(make_report, fleet, offline_map):
    plan = build(offline_map, fleet, reports=[make_report()])
    restored = FinalResponsePlan.model_validate_json(plan.model_dump_json())
    assert restored == plan
    assert restored.approval_status.value == "pending_approval"
    assert restored.scenario_name == "offline_fixture"
    assert restored.assignments[0].rationale
    assert restored.assignments[0].routing_method == "haversine_fallback"


def test_api_entry_point_is_synchronous_and_keyword_only():
    assert not inspect.iscoroutinefunction(build_verified_plan)
    assert all(parameter.kind == inspect.Parameter.KEYWORD_ONLY
               for parameter in inspect.signature(build_verified_plan).parameters.values())
