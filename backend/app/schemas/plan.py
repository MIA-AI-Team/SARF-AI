"""Planning contracts: response tasks, assignments and the final plan."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import Field

from ._base import CaseInsensitiveEnum, SarfModel, utc_now
from .area import AreaId
from .resource import ResourceType, TaskType
from .risk import RiskSeverity, SituationStatus


class TaskOriginType(CaseInsensitiveEnum):
    CRITICAL_AREA_RISK = "critical_area_risk"
    CITIZEN_INCIDENT = "citizen_incident"
    VERIFIED_VISION_INCIDENT = "verified_vision_incident"
    HUMAN_REVIEWED_INCIDENT = "human_reviewed_incident"


class PlanApprovalStatus(CaseInsensitiveEnum):
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"


class ResponseTask(SarfModel):
    task_id: str
    area_id: AreaId
    task_type: TaskType
    origin_type: TaskOriginType
    situation_status: SituationStatus
    severity: RiskSeverity
    priority_score: float = Field(..., ge=0.0, le=100.0)
    target_latitude: float = Field(..., ge=-90.0, le=90.0)
    target_longitude: float = Field(..., ge=-180.0, le=180.0)
    source_reference_id: Optional[str] = None
    description: str
    created_at: datetime = Field(default_factory=utc_now)


class ResourceAssignment(SarfModel):
    assignment_id: str
    task_id: str
    resource_id: str
    resource_type: ResourceType
    area_id: AreaId
    task_type: TaskType
    distance_km: float = Field(..., ge=0.0)
    estimated_eta_minutes: float = Field(..., ge=0.0)
    routing_method: Literal["osrm", "haversine_fallback"] = "haversine_fallback"
    rationale: str


class PlanApprovalDecision(SarfModel):
    decision: Literal["approved", "rejected"]
    operator_name: str = "Alexandria Operations Duty Officer"
    operator_notes: Optional[str] = None


class FinalResponsePlan(SarfModel):
    plan_id: str
    scenario_name: Optional[str] = None
    tasks_considered: list[ResponseTask] = Field(default_factory=list)
    assignments: list[ResourceAssignment] = Field(default_factory=list)
    unassigned_tasks: list[ResponseTask] = Field(default_factory=list)
    verification_passed: bool
    verification_errors: list[str] = Field(default_factory=list)
    approval_status: PlanApprovalStatus = PlanApprovalStatus.PENDING_APPROVAL
    reviewed_by: Optional[str] = None
    operator_notes: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    summary: str
    generated_at: datetime = Field(default_factory=utc_now)
