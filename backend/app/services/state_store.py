"""In-memory demo session store (resources, reports, plans) with one-click reset."""

from __future__ import annotations

import threading
from typing import Optional

from pydantic import Field

from ..schemas import (
    AreaId,
    CitizenReport,
    EmergencyResource,
    FinalResponsePlan,
    LocationMatchResult,
    ResourceStatus,
    SarfModel,
    SituationStatus,
    VisionAssessment,
)
from . import data_loader


class ReportRecord(SarfModel):
    """A processed citizen report as stored and returned by `/reports`."""

    report: CitizenReport
    vision_assessment: Optional[VisionAssessment] = None
    location_match: LocationMatchResult
    used_stub: bool = False
    stub_components: list[str] = Field(default_factory=list)


class DemoSessionStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._resources: dict[str, EmergencyResource] = {r.resource_id: r for r in data_loader.load_resources()}
            self._reports: dict[str, ReportRecord] = {}
            self._plans: dict[str, FinalResponsePlan] = {}
            self._latest_plan_id: Optional[str] = None

    # --------------------------------------------------------------- resources
    def list_resources(self) -> list[EmergencyResource]:
        with self._lock:
            return [r.model_copy(deep=True) for r in self._resources.values()]

    def available_resources(self) -> list[EmergencyResource]:
        return [r for r in self.list_resources() if r.status == ResourceStatus.AVAILABLE]

    def get_resource(self, resource_id: str) -> Optional[EmergencyResource]:
        with self._lock:
            r = self._resources.get(resource_id)
            return r.model_copy(deep=True) if r else None

    def set_resource_status(self, resource_id: str, status: ResourceStatus) -> EmergencyResource:
        with self._lock:
            if resource_id not in self._resources:
                raise KeyError(resource_id)
            updated = self._resources[resource_id].model_copy(update={"status": status})
            self._resources[resource_id] = updated
            return updated.model_copy(deep=True)

    # ----------------------------------------------------------------- reports
    def add_report(self, record: ReportRecord) -> ReportRecord:
        with self._lock:
            self._reports[record.report.report_id] = record
            return record

    def get_report(self, report_id: str) -> Optional[ReportRecord]:
        with self._lock:
            return self._reports.get(report_id)

    def list_reports(
        self, area_id: Optional[AreaId] = None, status: Optional[SituationStatus] = None
    ) -> list[ReportRecord]:
        with self._lock:
            records = list(self._reports.values())
        if area_id is not None:
            records = [r for r in records if r.report.area_id == area_id]
        if status is not None:
            records = [r for r in records if self.effective_status(r) == status]
        return records

    @staticmethod
    def effective_status(record: ReportRecord) -> SituationStatus:
        if record.vision_assessment and record.vision_assessment.resulting_status == SituationStatus.VERIFIED_INCIDENT:
            return SituationStatus.VERIFIED_INCIDENT
        return record.report.status

    # ------------------------------------------------------------------- plans
    def save_plan(self, plan: FinalResponsePlan) -> FinalResponsePlan:
        with self._lock:
            self._plans[plan.plan_id] = plan
            self._latest_plan_id = plan.plan_id
            return plan

    def get_plan(self, plan_id: str) -> Optional[FinalResponsePlan]:
        with self._lock:
            return self._plans.get(plan_id)

    def latest_plan(self) -> Optional[FinalResponsePlan]:
        with self._lock:
            return self._plans.get(self._latest_plan_id) if self._latest_plan_id else None

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {"reports": len(self._reports), "plans": len(self._plans), "resources": len(self._resources)}


_store: Optional[DemoSessionStore] = None
_store_lock = threading.Lock()


def get_session_store() -> DemoSessionStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = DemoSessionStore()
        return _store
