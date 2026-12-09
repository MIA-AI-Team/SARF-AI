"""Build deterministic response tasks, allocate the fleet, and verify the proposal."""

from __future__ import annotations

from uuid import uuid4

from ..planning.allocator import allocate_tasks, rank_tasks
from ..planning.verifier import verify_plan
from ..schemas import (
    AreaId, CitizenReport, EmergencyResource, FinalResponsePlan, PlanApprovalStatus,
    ResponseTask, RiskSeverity, SituationStatus, TaskOriginType, TaskType,
    VisionAssessment, WeatherRiskAgentOutput,
)
from ..services.map_service import MapService


def build_verified_plan(
    *,
    weather_result: WeatherRiskAgentOutput,
    reports: list[CitizenReport],
    vision_assessments: list[VisionAssessment],
    resources: list[EmergencyResource],
    map_service: MapService,
    scenario_name: str | None = None,
) -> FinalResponsePlan:
    """Synchronous keyword-only entry point consumed by the live API adapter.

    Keep weather predictions separate from incident evidence. A located citizen
    incident remains actionable even in clear weather or while evidence needs
    review. Unlocated reports remain visible in the summary for operator review.
    """
    tasks: list[ResponseTask] = []
    review_notes: list[str] = []
    for prediction in weather_result.predictions:
        if prediction.severity != RiskSeverity.CRITICAL:
            continue
        area = map_service.get_area(prediction.area_id)
        tasks.append(ResponseTask(
            task_id=f"task_risk_{prediction.area_id.value}",
            area_id=prediction.area_id,
            task_type=(TaskType.CRITICAL_ACCESS_CLEARANCE if prediction.area_id == AreaId.RAML
                       else TaskType.FLOOD_WATER_PUMPING),
            origin_type=TaskOriginType.CRITICAL_AREA_RISK,
            situation_status=SituationStatus.PREDICTED_RISK,
            severity=prediction.severity,
            priority_score=(prediction.recommended_priority_score
                            if prediction.recommended_priority_score is not None
                            else prediction.risk_score),
            target_latitude=area.latitude,
            target_longitude=area.longitude,
            source_reference_id=prediction.area_id.value,
            description=f"Pre-position dewatering support for Critical predicted area risk in {area.name_en}.",
        ))

    for report in sorted(reports, key=lambda item: item.report_id):
        if report.area_id is None:
            review_notes.append(f"Report {report.report_id}: unresolved location; operator location review required ({report.summary_en}).")
            continue
        area = map_service.get_area(report.area_id)
        matched = sorted([
            vision for vision in vision_assessments
            if vision.report_id == report.report_id
            and (vision.area_id is None or vision.area_id == report.area_id)
        ], key=lambda item: item.assessment_id)
        verified_vision = any(
            vision.resulting_status == SituationStatus.VERIFIED_INCIDENT
            and vision.water_accumulation_detected
            and vision.photo_plausibility == "plausible"
            for vision in matched
        )
        verified = verified_vision or report.status == SituationStatus.VERIFIED_INCIDENT
        status = SituationStatus.VERIFIED_INCIDENT if verified else SituationStatus.REPORTED_INCIDENT
        origin = (
            TaskOriginType.VERIFIED_VISION_INCIDENT if verified_vision
            else TaskOriginType.CITIZEN_INCIDENT
        )
        priority = 85.0 if verified else 70.0
        if report.severity_estimate == RiskSeverity.CRITICAL:
            priority += 10.0
        if report.near_critical_facility:
            priority += 5.0
        evidence = [f"Report {report.report_id} ({report.status.value}); location confidence "
                    f"{report.location_match_confidence:g}, extraction confidence {report.extraction_confidence:g}."]
        for vision in matched:
            evidence.append(f"Photo assessment {vision.assessment_id}: {vision.resulting_status.value}, "
                            f"{vision.photo_plausibility}, confidence {vision.confidence:g}; {vision.scene_summary_en}.")
        mismatched = sorted(vision.assessment_id for vision in vision_assessments
                            if vision.report_id == report.report_id and vision not in matched)
        if mismatched:
            evidence.append(f"Photo area mismatch excluded: {', '.join(mismatched)}; operator review required.")
        needs_review = report.needs_human_review or bool(mismatched) or any(
            vision.photo_plausibility != "plausible" for vision in matched
        )
        if needs_review:
            evidence.append("Human review required; incident evidence retains its stated uncertainty.")
            review_notes.append(f"Report {report.report_id}: human review required; see task evidence.")
        tasks.append(ResponseTask(
            task_id=f"task_rep_{report.report_id}",
            area_id=report.area_id,
            task_type=(TaskType.CRITICAL_ACCESS_CLEARANCE if report.near_critical_facility
                       else TaskType.MOBILE_WATER_REMOVAL if report.road_blocked
                       else TaskType.FLOOD_WATER_PUMPING),
            origin_type=origin,
            situation_status=status,
            severity=report.severity_estimate,
            priority_score=min(100.0, priority),
            target_latitude=area.latitude,
            target_longitude=area.longitude,
            source_reference_id=report.report_id,
            description=f"Respond to {status.value} in {area.name_en}: {report.summary_en}. " + " ".join(evidence),
        ))

    tasks = rank_tasks(tasks)
    assignments, unassigned = allocate_tasks(tasks=tasks, resources=resources, map_service=map_service)
    counts = (f"Considered {len(tasks)} task(s): {len(assignments)} assigned, "
              f"{len(unassigned)} unassigned.")
    plan = FinalResponsePlan(
        plan_id=f"plan_{uuid4().hex[:12]}",
        scenario_name=scenario_name,
        tasks_considered=tasks,
        assignments=assignments,
        unassigned_tasks=unassigned,
        verification_passed=False,
        approval_status=PlanApprovalStatus.PENDING_APPROVAL,
        summary=counts,
    )
    errors = verify_plan(plan=plan, tasks=tasks, resources=resources, map_service=map_service)
    status_note = ("Verification failed; approval is blocked until the proposal is corrected."
                   if errors else "Fleet proposal awaits operator decision.")
    summary = f"{counts} {status_note}" + (" Review: " + " ".join(review_notes) if review_notes else "")
    return plan.model_copy(update={
        "verification_passed": not errors, "verification_errors": errors, "summary": summary,
    })
