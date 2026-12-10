"""FastAPI dependency providers, teammate integration Protocols, and stub fallbacks.

Teammate ownership (out of scope for Hana's backend module):
  - Esraa: backend/app/core/risk_engine.py, backend/app/graph/workflow.py
  - Hofy:  backend/app/agents/citizen_report_agent.py, backend/app/agents/vision_agent.py
  - Gamal: backend/app/agents/planning_agent.py, backend/app/planning/allocator.py,
           backend/app/planning/verifier.py

When a teammate's module is not yet present, these providers automatically fall
back to lightweight, schema-validated stubs tagged with `used_stub` /
`used_stub_components` so the API and Streamlit dashboard work end-to-end from
hour 1 without changing any HTTP contracts later.
"""

from __future__ import annotations

import importlib
import inspect
import logging
import uuid
from typing import Any, Callable, Literal, Optional, Protocol, runtime_checkable

from ..schemas import (
    AgentLogEntry,
    AreaId,
    AreaWeatherSnapshot,
    CitizenReport,
    CitizenReportCreate,
    EmergencyResource,
    FinalResponsePlan,
    GraphExecutionSnapshot,
    InfrastructureProfile,
    LocationMatchResult,
    PlanApprovalStatus,
    ResourceAssignment,
    ResourceStatus,
    ResponseTask,
    RiskPrediction,
    RiskSeverity,
    SARFGraphState,
    SituationStatus,
    TaskOriginType,
    TaskType,
    VisionAssessment,
    WaterDepthCategory,
    WeatherRiskAgentOutput,
    utc_now,
)
from ..services.map_service import MapService, get_map_service, normalize_arabic_and_latin
from ..services.state_store import DemoSessionStore, get_session_store
from ..services.weather_service import WeatherService, get_weather_service

logger = logging.getLogger(__name__)

IntegrationMode = Literal["live_module", "stub_fallback"]


# ---------------------------------------------------------------------------
# Protocols for teammate plug-in components
# ---------------------------------------------------------------------------
@runtime_checkable
class RiskEvaluatorProtocol(Protocol):
    is_stub: bool

    def evaluate(
        self,
        weather_snapshots: dict[AreaId, AreaWeatherSnapshot],
        infrastructure_profiles: dict[AreaId, InfrastructureProfile],
    ) -> WeatherRiskAgentOutput: ...


@runtime_checkable
class ReportIntelligenceProtocol(Protocol):
    is_stub: bool

    async def analyze_report(
        self,
        payload: CitizenReportCreate,
        location_match: LocationMatchResult,
    ) -> tuple[CitizenReport, Optional[VisionAssessment]]: ...


@runtime_checkable
class PlannerVerifierProtocol(Protocol):
    is_stub: bool

    def build_plan(
        self,
        weather_result: WeatherRiskAgentOutput,
        reports: list[CitizenReport],
        vision_assessments: list[VisionAssessment],
        resources: list[EmergencyResource],
        map_service: MapService,
        scenario_name: Optional[str] = None,
    ) -> FinalResponsePlan: ...


@runtime_checkable
class OrchestratorProtocol(Protocol):
    is_stub: bool

    async def run_assessment(
        self,
        *,
        run_id: str,
        scenario_name: Optional[str],
        weather_snapshots: dict[AreaId, AreaWeatherSnapshot],
        infrastructure_profiles: dict[AreaId, InfrastructureProfile],
        available_resources: list[EmergencyResource],
        existing_reports: list[CitizenReport],
        existing_vision_assessments: list[VisionAssessment],
        map_service: MapService,
        inline_report_input: Optional[CitizenReportCreate] = None,
    ) -> GraphExecutionSnapshot: ...


# ---------------------------------------------------------------------------
# Lightweight schema-validated stub implementations (used until teammates plug in)
# ---------------------------------------------------------------------------
def _stub_rainfall_score(mm_3h: float) -> float:
    if mm_3h < 1.0:
        return 0.0
    if mm_3h < 3.0:
        return 20.0
    if mm_3h < 7.0:
        return 45.0
    if mm_3h < 15.0:
        return 75.0
    return 100.0


def _stub_classify_severity(risk_score: float, mm_3h: float) -> tuple[RiskSeverity, bool]:
    if mm_3h < 1.0:
        return RiskSeverity.LOW, True
    if risk_score < 35.0:
        return RiskSeverity.LOW, False
    if risk_score < 65.0:
        return RiskSeverity.MODERATE, False
    return RiskSeverity.CRITICAL, False


class StubRiskEvaluator:
    """Placeholder risk evaluator aligned with the shared calibration contract."""

    is_stub: bool = True

    def evaluate(
        self,
        weather_snapshots: dict[AreaId, AreaWeatherSnapshot],
        infrastructure_profiles: dict[AreaId, InfrastructureProfile],
    ) -> WeatherRiskAgentOutput:
        predictions: list[RiskPrediction] = []
        for area_id, snap in weather_snapshots.items():
            infra = infrastructure_profiles[area_id]
            sr = _stub_rainfall_score(snap.max_precipitation_mm_3h)
            qi = infra.quality_score
            risk_score = round(0.55 * sr + 0.45 * (100.0 - qi), 2)
            severity, low_override = _stub_classify_severity(risk_score, snap.max_precipitation_mm_3h)
            note = (
                "Low-rainfall override (< 1 mm/h) forced Low severity."
                if low_override
                else f"3h max rainfall {snap.max_precipitation_mm_3h:.1f} mm/h (S_r={sr:.0f}) "
                f"fused with drainage quality Q_i={qi:.0f} ({infra.drainage_capacity_class.value})."
            )
            predictions.append(
                RiskPrediction(
                    area_id=area_id,
                    status=SituationStatus.PREDICTED_RISK,
                    max_precipitation_mm_3h=snap.max_precipitation_mm_3h,
                    rainfall_score=sr,
                    infrastructure_quality_score=qi,
                    risk_score=risk_score,
                    severity=severity,
                    low_rainfall_override_applied=low_override,
                    weather_source_type=snap.source_type,
                    explanation=f"[STUB risk_engine] {note}",
                )
            )
        highest = max(predictions, key=lambda p: p.risk_score).area_id if predictions else None
        return WeatherRiskAgentOutput(predictions=predictions, highest_risk_area=highest)


_SEVERE_AR_KEYWORDS = ("غرق", "غرقان", "غرقانه", "الركبه", "ركبه", "عربيات عطلانه", "عطلانه", "محاصر", "كارثه")
_BLOCKED_AR_KEYWORDS = ("مقفول", "مقطوع", "واقف", "مسدود", "مغلق", "شلل")
_HOSPITAL_AR_KEYWORDS = ("مستشفي", "اسعاف", "اطفال", "طوارئ")


class StubReportIntelligence:
    """Placeholder citizen report & vision analyzer until Hofy's Gemini agents land."""

    is_stub: bool = True

    async def analyze_report(
        self,
        payload: CitizenReportCreate,
        location_match: LocationMatchResult,
    ) -> tuple[CitizenReport, Optional[VisionAssessment]]:
        norm = normalize_arabic_and_latin(payload.raw_text)
        matched_kw = [
            kw
            for kw in (*_SEVERE_AR_KEYWORDS, *_BLOCKED_AR_KEYWORDS, *_HOSPITAL_AR_KEYWORDS)
            if kw in norm
        ]
        severe_hit = any(k in norm for k in _SEVERE_AR_KEYWORDS) or any(
            k in norm for k in ("flood", "submerged", "deep", "trapped", "knee", "waist")
        )
        road_blocked = any(k in norm for k in _BLOCKED_AR_KEYWORDS) or "blocked" in norm
        near_hospital = (
            any(k in norm for k in _HOSPITAL_AR_KEYWORDS)
            or "hospital" in norm
            or location_match.area_id == AreaId.RAML
        )
        trapped = any(k in norm for k in ("عطلانه", "محاصر", "trapped", "stuck"))

        if severe_hit or trapped:
            severity = RiskSeverity.CRITICAL
            depth = WaterDepthCategory.KNEE
            urgency = 0.85
        elif road_blocked or near_hospital:
            severity = RiskSeverity.MODERATE
            depth = WaterDepthCategory.ANKLE
            urgency = 0.65
        else:
            severity = RiskSeverity.MODERATE
            depth = WaterDepthCategory.UNKNOWN
            urgency = 0.50

        report_id = f"rep_{uuid.uuid4().hex[:8]}"
        area_label = location_match.area_id.value if location_match.area_id else "unmatched area"
        report = CitizenReport(
            report_id=report_id,
            raw_text=payload.raw_text,
            area_id=location_match.area_id,
            extracted_location_text=location_match.matched_alias,
            location_match_confidence=location_match.confidence,
            status=SituationStatus.REPORTED_INCIDENT,
            severity_estimate=severity,
            urgency_score=urgency,
            water_depth_category=depth,
            road_blocked=road_blocked,
            trapped_vehicles_or_persons=trapped,
            near_critical_facility=near_hospital,
            summary_en=(
                f"[STUB citizen_report_agent] Flood report in {area_label} "
                f"(estimated {severity.value}, road_blocked={road_blocked})."
            ),
            keywords_ar=matched_kw,
            extraction_confidence=0.6 if location_match.matched else 0.4,
            has_photo=payload.has_photo,
            needs_human_review=not location_match.matched,
        )

        vision: Optional[VisionAssessment] = None
        if payload.has_photo:
            vision = VisionAssessment(
                assessment_id=f"vis_{uuid.uuid4().hex[:8]}",
                report_id=report_id,
                area_id=location_match.area_id,
                water_accumulation_detected=True,
                estimated_depth_category=depth if depth != WaterDepthCategory.UNKNOWN else WaterDepthCategory.KNEE,
                visual_severity=severity,
                submerged_vehicles_detected=trapped,
                road_impassable=road_blocked,
                photo_plausibility="plausible",
                scene_summary_en=(
                    f"[STUB vision_agent] Photo received ({payload.image_mime_type}); "
                    f"placeholder visual corroboration for {area_label}."
                ),
                confidence=0.75,
                corroborates_text_report=True,
                resulting_status=SituationStatus.VERIFIED_INCIDENT,
            )

        return report, vision


class StubPlannerVerifier:
    """Placeholder greedy allocator + rule verifier until Gamal's planner lands."""

    is_stub: bool = True

    def build_plan(
        self,
        weather_result: WeatherRiskAgentOutput,
        reports: list[CitizenReport],
        vision_assessments: list[VisionAssessment],
        resources: list[EmergencyResource],
        map_service: MapService,
        scenario_name: Optional[str] = None,
    ) -> FinalResponsePlan:
        tasks: list[ResponseTask] = []
        verified_report_ids = {
            v.report_id
            for v in vision_assessments
            if v.report_id and v.resulting_status == SituationStatus.VERIFIED_INCIDENT
        }

        # 1. Proactive tasks from Critical predicted area risks
        for pred in weather_result.predictions:
            if pred.severity == RiskSeverity.CRITICAL:
                area = map_service.get_area(pred.area_id)
                task_type = (
                    TaskType.CRITICAL_ACCESS_CLEARANCE
                    if pred.area_id == AreaId.RAML
                    else TaskType.FLOOD_WATER_PUMPING
                )
                tasks.append(
                    ResponseTask(
                        task_id=f"task_risk_{pred.area_id.value}_{uuid.uuid4().hex[:6]}",
                        area_id=pred.area_id,
                        task_type=task_type,
                        origin_type=TaskOriginType.CRITICAL_AREA_RISK,
                        situation_status=SituationStatus.PREDICTED_RISK,
                        severity=pred.severity,
                        priority_score=min(
                        100.0,
                        round(
                            pred.recommended_priority_score
                            if pred.recommended_priority_score is not None
                            else pred.risk_score,
                            2,
                        ),
                    ),
                        target_latitude=area.latitude,
                        target_longitude=area.longitude,
                        source_reference_id=pred.area_id.value,
                        description=f"Pre-position dewatering support for Critical area risk in {area.name_en}.",
                    )
                )

        # 2. Incident tasks from citizen reports (verified vision reports get higher priority)
        for rep in reports:
            if rep.area_id is None:
                continue
            area = map_service.get_area(rep.area_id)
            is_verified = rep.report_id in verified_report_ids or rep.status == SituationStatus.VERIFIED_INCIDENT
            origin = (
                TaskOriginType.VERIFIED_VISION_INCIDENT
                if is_verified
                else TaskOriginType.CITIZEN_INCIDENT
            )
            sit_status = (
                SituationStatus.VERIFIED_INCIDENT if is_verified else SituationStatus.REPORTED_INCIDENT
            )
            task_type = (
                TaskType.CRITICAL_ACCESS_CLEARANCE
                if rep.near_critical_facility
                else (TaskType.MOBILE_WATER_REMOVAL if rep.road_blocked else TaskType.FLOOD_WATER_PUMPING)
            )
            base_priority = 85.0 if is_verified else 70.0
            if rep.severity_estimate == RiskSeverity.CRITICAL:
                base_priority += 10.0
            if rep.near_critical_facility:
                base_priority += 5.0
            tasks.append(
                ResponseTask(
                    task_id=f"task_rep_{rep.report_id}",
                    area_id=rep.area_id,
                    task_type=task_type,
                    origin_type=origin,
                    situation_status=sit_status,
                    severity=rep.severity_estimate,
                    priority_score=min(100.0, round(base_priority, 2)),
                    target_latitude=area.latitude,
                    target_longitude=area.longitude,
                    source_reference_id=rep.report_id,
                    description=f"Respond to {sit_status.value} in {area.name_en}: {rep.summary_en}",
                )
            )

        tasks.sort(key=lambda t: t.priority_score, reverse=True)

        # 3. Greedy nearest compatible available resource assignment
        available_pool = [r for r in resources if r.status == ResourceStatus.AVAILABLE]
        used_ids: set[str] = set()
        assignments: list[ResourceAssignment] = []
        unassigned: list[ResponseTask] = []

        for task in tasks:
            candidates = [
                r for r in available_pool if r.resource_id not in used_ids and r.can_handle(task.task_type)
            ]
            if not candidates:
                unassigned.append(task)
                continue
            scored = [
                (
                    map_service.estimate_route_sync(
                        r.latitude,
                        r.longitude,
                        task.target_latitude,
                        task.target_longitude,
                        avg_speed_kmh=r.average_speed_kmh,
                    ),
                    r,
                )
                for r in candidates
            ]
            best_route, best_res = min(scored, key=lambda item: (item[0].driving_distance_km, -item[1].capacity))
            used_ids.add(best_res.resource_id)
            assignments.append(
                ResourceAssignment(
                    assignment_id=f"asgn_{uuid.uuid4().hex[:8]}",
                    task_id=task.task_id,
                    resource_id=best_res.resource_id,
                    resource_type=best_res.resource_type,
                    area_id=task.area_id,
                    task_type=task.task_type,
                    distance_km=best_route.driving_distance_km,
                    estimated_eta_minutes=best_route.estimated_eta_minutes,
                    routing_method=best_route.routing_method,
                    rationale=(
                        f"[STUB planner] Nearest compatible {best_res.resource_type.value} "
                        f"({best_route.driving_distance_km:.2f} km, ETA {best_route.estimated_eta_minutes:.1f} min)."
                    ),
                )
            )

        # 4. Deterministic rule verification (no double-assignment, all compatible & available)
        errors: list[str] = []
        seen_resources: set[str] = set()
        res_by_id = {r.resource_id: r for r in resources}
        for asgn in assignments:
            if asgn.resource_id in seen_resources:
                errors.append(f"Duplicate assignment of resource '{asgn.resource_id}'")
            seen_resources.add(asgn.resource_id)
            res = res_by_id.get(asgn.resource_id)
            if res is None:
                errors.append(f"Assigned resource '{asgn.resource_id}' not found")
            elif res.status != ResourceStatus.AVAILABLE:
                errors.append(f"Assigned resource '{asgn.resource_id}' is not available ({res.status.value})")
            elif not res.can_handle(asgn.task_type):
                errors.append(
                    f"Resource '{asgn.resource_id}' cannot handle task_type '{asgn.task_type.value}'"
                )

        summary = (
            f"[STUB planner] Considered {len(tasks)} task(s): "
            f"{len(assignments)} assigned, {len(unassigned)} unassigned."
        )
        return FinalResponsePlan(
            plan_id=f"plan_{uuid.uuid4().hex[:8]}",
            scenario_name=scenario_name,
            tasks_considered=tasks,
            assignments=assignments,
            unassigned_tasks=unassigned,
            verification_passed=len(errors) == 0,
            verification_errors=errors,
            approval_status=PlanApprovalStatus.PENDING_APPROVAL,
            summary=summary,
        )


class StubWorkflowOrchestrator:
    """Sequential fallback orchestrator mirroring `SARFGraphState` until LangGraph lands."""

    is_stub: bool = True

    def __init__(
        self,
        risk_evaluator: RiskEvaluatorProtocol,
        report_processor: ReportIntelligenceProtocol,
        planner: PlannerVerifierProtocol,
    ) -> None:
        self._risk = risk_evaluator
        self._reports = report_processor
        self._planner = planner

    async def run_assessment(
        self,
        *,
        run_id: str,
        scenario_name: Optional[str],
        weather_snapshots: dict[AreaId, AreaWeatherSnapshot],
        infrastructure_profiles: dict[AreaId, InfrastructureProfile],
        available_resources: list[EmergencyResource],
        existing_reports: list[CitizenReport],
        existing_vision_assessments: list[VisionAssessment],
        map_service: MapService,
        inline_report_input: Optional[CitizenReportCreate] = None,
    ) -> GraphExecutionSnapshot:
        state: SARFGraphState = {
            "run_id": run_id,
            "scenario_name": scenario_name,
            "weather_snapshots": {k.value: v for k, v in weather_snapshots.items()},
            "infrastructure_profiles": {k.value: v for k, v in infrastructure_profiles.items()},
            "available_resources": available_resources,
            "report_input": inline_report_input,
            "existing_reports": list(existing_reports),
            "weather_result": None,
            "report_result": None,
            "vision_result": None,
            "planning_result": None,
            "agent_logs": [],
            "errors": [],
        }
        stubs_used: list[str] = ["workflow_orchestrator"]

        # Step 1: Weather & Risk evaluation
        weather_result = self._risk.evaluate(weather_snapshots, infrastructure_profiles)
        state["weather_result"] = weather_result
        if self._risk.is_stub:
            stubs_used.append("risk_engine")
        state["agent_logs"].append(
            AgentLogEntry(
                agent_name="weather_risk_agent",
                stage="risk_evaluation",
                message=(
                    f"Evaluated {len(weather_result.predictions)} areas; "
                    f"highest risk={weather_result.highest_risk_area.value if weather_result.highest_risk_area else 'none'}."
                ),
            )
        )

        # Step 2: Optional inline citizen report + vision assessment
        all_reports = list(existing_reports)
        all_vision = list(existing_vision_assessments)
        if inline_report_input is not None:
            loc = map_service.match_location(
                inline_report_input.raw_text,
                hint_area_id=inline_report_input.reporter_hint_area_id,
                latitude=inline_report_input.latitude,
                longitude=inline_report_input.longitude,
            )
            rep, vis = await self._reports.analyze_report(inline_report_input, loc)
            state["report_result"] = rep
            state["vision_result"] = vis
            all_reports.append(rep)
            if vis is not None:
                all_vision.append(vis)
            if self._reports.is_stub:
                stubs_used.append("citizen_report_agent")
                if vis is not None:
                    stubs_used.append("vision_agent")
            state["agent_logs"].append(
                AgentLogEntry(
                    agent_name="citizen_report_agent",
                    stage="report_extraction",
                    message=f"Processed inline report {rep.report_id} (area={rep.area_id.value if rep.area_id else 'unmatched'}).",
                )
            )
            if vis is not None:
                state["agent_logs"].append(
                    AgentLogEntry(
                        agent_name="vision_agent",
                        stage="visual_verification",
                        message=f"Assessed photo {vis.assessment_id}: resulting_status={vis.resulting_status.value}.",
                    )
                )

        # Step 3: Deterministic planning & verification
        plan = self._planner.build_plan(
            weather_result=weather_result,
            reports=all_reports,
            vision_assessments=all_vision,
            resources=available_resources,
            map_service=map_service,
            scenario_name=scenario_name,
        )
        state["planning_result"] = plan
        if self._planner.is_stub:
            stubs_used.append("planning_agent")
        state["agent_logs"].append(
            AgentLogEntry(
                agent_name="planning_agent",
                stage="allocation_and_verification",
                message=(
                    f"Generated plan {plan.plan_id}: {len(plan.assignments)} assignment(s), "
                    f"verification_passed={plan.verification_passed}."
                ),
            )
        )

        return GraphExecutionSnapshot.from_state(dict(state), used_stub_components=sorted(set(stubs_used)))


# ---------------------------------------------------------------------------
# Auto-discovery adapters for live teammate modules
# ---------------------------------------------------------------------------
def _try_import(module_name: str) -> Optional[Any]:
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        # Only swallow when the target teammate module itself doesn't exist yet.
        if exc.name and module_name.startswith(exc.name):
            return None
        logger.warning("Teammate module '%s' failed to import due to missing dependency: %s", module_name, exc)
        return None
    except Exception as exc:  # pragma: no cover - defensive guard for WIP teammate code
        logger.warning("Teammate module '%s' raised during import; falling back to stub: %s", module_name, exc)
        return None


def _find_callable(module: Any, names: tuple[str, ...]) -> Optional[Callable[..., Any]]:
    if module is None:
        return None
    for name in names:
        fn = getattr(module, name, None)
        if callable(fn):
            return fn
    return None


class _LiveRiskEvaluatorAdapter:
    is_stub: bool = False

    def __init__(self, fn: Callable[..., Any]) -> None:
        self._fn = fn

    def evaluate(
        self,
        weather_snapshots: dict[AreaId, AreaWeatherSnapshot],
        infrastructure_profiles: dict[AreaId, InfrastructureProfile],
    ) -> WeatherRiskAgentOutput:
        result = self._fn(weather_snapshots, infrastructure_profiles)
        if isinstance(result, WeatherRiskAgentOutput):
            return result
        return WeatherRiskAgentOutput.model_validate(result)


class _LiveReportIntelligenceAdapter:
    is_stub: bool = False

    def __init__(
        self,
        report_fn: Callable[..., Any],
        vision_fn: Optional[Callable[..., Any]] = None,
    ) -> None:
        self._report_fn = report_fn
        self._vision_fn = vision_fn

    async def analyze_vision(
        self,
        payload: CitizenReportCreate,
        report: CitizenReport,
    ) -> Optional[VisionAssessment]:
        if not payload.has_photo or self._vision_fn is None:
            return None
        raw_vis = self._vision_fn(payload, report)
        if inspect.isawaitable(raw_vis):
            raw_vis = await raw_vis
        if raw_vis is None:
            return None
        return raw_vis if isinstance(raw_vis, VisionAssessment) else VisionAssessment.model_validate(raw_vis)

    async def analyze_report(
        self,
        payload: CitizenReportCreate,
        location_match: LocationMatchResult,
    ) -> tuple[CitizenReport, Optional[VisionAssessment]]:
        raw_rep = self._report_fn(payload, location_match)
        if inspect.isawaitable(raw_rep):
            raw_rep = await raw_rep
        report = raw_rep if isinstance(raw_rep, CitizenReport) else CitizenReport.model_validate(raw_rep)

        vision = await self.analyze_vision(payload, report)
        return report, vision


class _LivePlannerAdapter:
    is_stub: bool = False

    def __init__(self, fn: Callable[..., Any]) -> None:
        self._fn = fn

    def build_plan(
        self,
        weather_result: WeatherRiskAgentOutput,
        reports: list[CitizenReport],
        vision_assessments: list[VisionAssessment],
        resources: list[EmergencyResource],
        map_service: MapService,
        scenario_name: Optional[str] = None,
    ) -> FinalResponsePlan:
        raw = self._fn(
            weather_result=weather_result,
            reports=reports,
            vision_assessments=vision_assessments,
            resources=resources,
            map_service=map_service,
            scenario_name=scenario_name,
        )
        return raw if isinstance(raw, FinalResponsePlan) else FinalResponsePlan.model_validate(raw)


class _LiveOrchestratorAdapter:
    is_stub: bool = False

    def __init__(self, fn: Callable[..., Any]) -> None:
        self._fn = fn

    async def run_assessment(
        self,
        *,
        run_id: str,
        scenario_name: Optional[str],
        weather_snapshots: dict[AreaId, AreaWeatherSnapshot],
        infrastructure_profiles: dict[AreaId, InfrastructureProfile],
        available_resources: list[EmergencyResource],
        existing_reports: list[CitizenReport],
        existing_vision_assessments: list[VisionAssessment],
        map_service: MapService,
        inline_report_input: Optional[CitizenReportCreate] = None,
    ) -> GraphExecutionSnapshot:
        initial_state: SARFGraphState = {
            "run_id": run_id,
            "scenario_name": scenario_name,
            "weather_snapshots": {k.value: v for k, v in weather_snapshots.items()},
            "infrastructure_profiles": {k.value: v for k, v in infrastructure_profiles.items()},
            "available_resources": available_resources,
            "report_input": inline_report_input,
            "existing_reports": existing_reports,
            "existing_vision_assessments": list(existing_vision_assessments),
            "agent_logs": [],
            "errors": [],
        }
        result = self._fn(initial_state)
        if inspect.isawaitable(result):
            result = await result
        if isinstance(result, GraphExecutionSnapshot):
            return result
        return GraphExecutionSnapshot.from_state(dict(result), used_stub_components=[])


# ---------------------------------------------------------------------------
# Explicit override registry + FastAPI Depends getters
# ---------------------------------------------------------------------------
_risk_override: Optional[RiskEvaluatorProtocol] = None
_report_override: Optional[ReportIntelligenceProtocol] = None
_planner_override: Optional[PlannerVerifierProtocol] = None
_orchestrator_override: Optional[OrchestratorProtocol] = None


def register_risk_evaluator(provider: Optional[RiskEvaluatorProtocol]) -> None:
    global _risk_override
    _risk_override = provider


def register_report_processor(provider: Optional[ReportIntelligenceProtocol]) -> None:
    global _report_override
    _report_override = provider


def register_planner(provider: Optional[PlannerVerifierProtocol]) -> None:
    global _planner_override
    _planner_override = provider


def register_orchestrator(provider: Optional[OrchestratorProtocol]) -> None:
    global _orchestrator_override
    _orchestrator_override = provider


def reset_integration_overrides() -> None:
    register_risk_evaluator(None)
    register_report_processor(None)
    register_planner(None)
    register_orchestrator(None)


def get_risk_evaluator() -> RiskEvaluatorProtocol:
    if _risk_override is not None:
        return _risk_override
    mod = _try_import("backend.app.core.risk_engine")
    fn = _find_callable(mod, ("evaluate_city_risk", "evaluate_areas_risk", "evaluate_risk"))
    if fn is not None:
        return _LiveRiskEvaluatorAdapter(fn)
    return StubRiskEvaluator()


def get_report_processor() -> ReportIntelligenceProtocol:
    if _report_override is not None:
        return _report_override
    rep_mod = _try_import("backend.app.agents.citizen_report_agent")
    vis_mod = _try_import("backend.app.agents.vision_agent")
    rep_fn = _find_callable(rep_mod, ("analyze_citizen_report", "run_citizen_report_agent"))
    vis_fn = _find_callable(vis_mod, ("analyze_flood_image", "run_vision_agent"))
    if rep_fn is not None:
        return _LiveReportIntelligenceAdapter(rep_fn, vis_fn)
    return StubReportIntelligence()


def get_planner() -> PlannerVerifierProtocol:
    if _planner_override is not None:
        return _planner_override
    mod = _try_import("backend.app.agents.planning_agent")
    fn = _find_callable(mod, ("build_verified_plan", "create_verified_plan", "run_planning_agent"))
    if fn is not None:
        return _LivePlannerAdapter(fn)
    return StubPlannerVerifier()


def get_orchestrator() -> OrchestratorProtocol:
    if _orchestrator_override is not None:
        return _orchestrator_override
    mod = _try_import("backend.app.graph.workflow")
    fn = _find_callable(mod, ("run_sarf_workflow", "run_workflow"))
    if fn is not None:
        return _LiveOrchestratorAdapter(fn)
    return StubWorkflowOrchestrator(
        risk_evaluator=get_risk_evaluator(),
        report_processor=get_report_processor(),
        planner=get_planner(),
    )


def get_integration_modes() -> dict[str, IntegrationMode]:
    return {
        "risk_engine": "stub_fallback" if get_risk_evaluator().is_stub else "live_module",
        "citizen_report_agent": "stub_fallback" if get_report_processor().is_stub else "live_module",
        "planning_agent": "stub_fallback" if get_planner().is_stub else "live_module",
        "workflow_orchestrator": "stub_fallback" if get_orchestrator().is_stub else "live_module",
    }


# Standard service dependencies for routers
def get_weather_service_dep() -> WeatherService:
    return get_weather_service()


def get_map_service_dep() -> MapService:
    return get_map_service()


def get_session_store_dep() -> DemoSessionStore:
    return get_session_store()
