"""Operations endpoints (`/operations`): fleet, assessment cycle, HITL plan approval & reset.

NOTE: `/operations/plans/latest` is intentionally registered BEFORE
`/operations/plans/{plan_id}` so `"latest"` is never parsed as a plan ID.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import Field

from ..schemas import (
    CitizenReportCreate,
    EmergencyResource,
    FinalResponsePlan,
    GraphExecutionSnapshot,
    PlanApprovalDecision,
    PlanApprovalStatus,
    ResourceStatus,
    SarfModel,
    utc_now,
)
from ..services import data_loader
from ..services.map_service import MapService
from ..services.state_store import DemoSessionStore, ReportRecord
from ..services.weather_service import WeatherService
from .deps import (
    OrchestratorProtocol,
    get_map_service_dep,
    get_orchestrator,
    get_session_store_dep,
    get_weather_service_dep,
)

router = APIRouter(prefix="/operations", tags=["operations"])


class AssessCycleRequest(SarfModel):
    scenario: Optional[str] = Field(
        default="default",
        description="Demo scenario ID, or null to fetch live Open-Meteo weather (with offline fallback).",
    )
    force_offline: bool = False
    include_session_reports: bool = True
    inline_report: Optional[CitizenReportCreate] = None


class OperationsResetResponse(SarfModel):
    status: Literal["reset"] = "reset"
    resources_available: int
    reports_cleared: int
    plans_cleared: int
    reset_at: datetime = Field(default_factory=utc_now)


@router.get("/resources", response_model=list[EmergencyResource])
def list_emergency_resources(
    store: DemoSessionStore = Depends(get_session_store_dep),
) -> list[EmergencyResource]:
    """Return the mock fleet (`pump_01`, `pump_02`, `vehicle_01`) with live session statuses."""
    return store.list_resources()


@router.post("/assess", response_model=GraphExecutionSnapshot)
async def run_operations_assessment(
    payload: AssessCycleRequest = Body(default_factory=AssessCycleRequest),
    scenario: Optional[str] = Query(
        default=None,
        description="Optional query override for `payload.scenario`.",
    ),
    force_offline: Optional[bool] = Query(
        default=None,
        description="Optional query override for `payload.force_offline`.",
    ),
    weather_service: WeatherService = Depends(get_weather_service_dep),
    map_service: MapService = Depends(get_map_service_dep),
    store: DemoSessionStore = Depends(get_session_store_dep),
    orchestrator: OrchestratorProtocol = Depends(get_orchestrator),
) -> GraphExecutionSnapshot:
    """Run the end-to-end assessment, allocation, and verification cycle."""
    effective_scenario = scenario if scenario is not None else payload.scenario
    effective_offline = force_offline if force_offline is not None else payload.force_offline

    try:
        weather_resp = await weather_service.get_all_areas_weather(
            scenario=effective_scenario,
            force_offline=effective_offline,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    weather_by_area = {snap.area_id: snap for snap in weather_resp.areas}
    infra_by_area = data_loader.load_infrastructure()
    resources = store.available_resources()

    session_records = store.list_reports() if payload.include_session_reports else []
    existing_reports = [rec.report for rec in session_records]
    existing_vision = [rec.vision_assessment for rec in session_records if rec.vision_assessment is not None]

    snapshot = await orchestrator.run_assessment(
        run_id=f"run_{uuid.uuid4().hex[:8]}",
        scenario_name=weather_resp.scenario_name,
        weather_snapshots=weather_by_area,
        infrastructure_profiles=infra_by_area,
        available_resources=resources,
        existing_reports=existing_reports,
        existing_vision_assessments=existing_vision,
        map_service=map_service,
        inline_report_input=payload.inline_report,
    )

    # Persist any inline report generated during the cycle so GET /reports stays consistent.
    if payload.inline_report is not None and snapshot.report_result is not None:
        loc_match = map_service.match_location(
            payload.inline_report.raw_text,
            hint_area_id=payload.inline_report.reporter_hint_area_id,
            latitude=payload.inline_report.latitude,
            longitude=payload.inline_report.longitude,
        )
        store.add_report(
            ReportRecord(
                report=snapshot.report_result,
                vision_assessment=snapshot.vision_result,
                location_match=loc_match,
                used_stub="citizen_report_agent" in snapshot.used_stub_components,
                stub_components=[
                    c for c in snapshot.used_stub_components if c in ("citizen_report_agent", "vision_agent")
                ],
            )
        )

    if snapshot.planning_result is not None:
        store.save_plan(snapshot.planning_result)

    return snapshot


@router.get("/plans/latest", response_model=FinalResponsePlan)
def get_latest_plan(
    store: DemoSessionStore = Depends(get_session_store_dep),
) -> FinalResponsePlan:
    """Return the most recently generated response plan."""
    plan = store.latest_plan()
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No response plan has been generated in this session yet.",
        )
    return plan


@router.get("/plans/{plan_id}", response_model=FinalResponsePlan)
def get_plan_by_id(
    plan_id: str,
    store: DemoSessionStore = Depends(get_session_store_dep),
) -> FinalResponsePlan:
    """Return a specific response plan by ID."""
    plan = store.get_plan(plan_id)
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Plan '{plan_id}' not found"
        )
    return plan


@router.post("/plans/{plan_id}/decision", response_model=FinalResponsePlan)
def decide_response_plan(
    plan_id: str,
    decision: PlanApprovalDecision,
    store: DemoSessionStore = Depends(get_session_store_dep),
) -> FinalResponsePlan:
    """Human-in-the-loop operator Approve/Reject gate for a verified response plan."""
    plan = store.get_plan(plan_id)
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Plan '{plan_id}' not found"
        )
    if plan.approval_status != PlanApprovalStatus.PENDING_APPROVAL:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Plan '{plan_id}' has already been {plan.approval_status.value}.",
        )

    if decision.decision == "approved":
        if not plan.verification_passed:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Cannot approve a plan that failed deterministic verification: "
                    + "; ".join(plan.verification_errors or ["unknown verification failure"])
                ),
            )
        # Ensure all assigned resources are still available before mutating state.
        for asgn in plan.assignments:
            res = store.get_resource(asgn.resource_id)
            if res is None or res.status != ResourceStatus.AVAILABLE:
                current = res.status.value if res else "missing"
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Resource '{asgn.resource_id}' is no longer available (status={current}).",
                )
        for asgn in plan.assignments:
            store.set_resource_status(asgn.resource_id, ResourceStatus.ASSIGNED)
        new_status = PlanApprovalStatus.APPROVED
    else:
        new_status = PlanApprovalStatus.REJECTED

    updated_plan = plan.model_copy(
        update={
            "approval_status": new_status,
            "reviewed_by": decision.operator_name,
            "operator_notes": decision.operator_notes,
            "reviewed_at": utc_now(),
        }
    )
    return store.save_plan(updated_plan)


@router.post("/reset", response_model=OperationsResetResponse)
def reset_operations_state(
    store: DemoSessionStore = Depends(get_session_store_dep),
) -> OperationsResetResponse:
    """Reset reports, plans, and mock fleet statuses back to initial seed state for demos."""
    before = store.counts()
    store.reset()
    return OperationsResetResponse(
        resources_available=len(store.available_resources()),
        reports_cleared=before["reports"],
        plans_cleared=before["plans"],
    )
