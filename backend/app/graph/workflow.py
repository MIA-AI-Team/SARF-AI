"""LangGraph orchestrator for SARF AI.

Graph topology:
    START ──▶ weather_risk_agent ──────────────────────┐
          └──▶ citizen_report_agent ──▶ vision_agent ──┴──▶ planning_agent ──▶ verify_plan ──▶ END

- `weather_risk_agent` and the citizen-intelligence branch run in parallel.
- Each node writes only to its own state key (`weather_result`, `report_result`,
  `vision_result`, `planning_result`) plus `agent_logs` / `errors`.
- Teammate agents (Hofy's report/vision, Gamal's planner/verifier) are resolved
  through `backend.app.api.deps`, so stubs run today and live modules plug in
  automatically when merged.

Public entry point auto-discovered by `backend/app/api/deps.py`:
    run_sarf_workflow(state)
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from ..agents.weather_risk_agent import run_weather_risk_node
from ..api.deps import get_planner, get_report_processor, get_risk_evaluator
from ..schemas import (
    AgentLogEntry,
    AreaId,
    EmergencyResource,
    FinalResponsePlan,
    GraphExecutionSnapshot,
    SARFGraphState,
    WeatherRiskAgentOutput,
)
from ..services.map_service import get_map_service


# ---------------------------------------------------------------------------
# Specialist & planning nodes
# ---------------------------------------------------------------------------
async def citizen_report_node(state: SARFGraphState) -> dict[str, Any]:
    """Extract structured incident fields from an Egyptian Arabic report."""
    payload = state.get("report_input")
    if payload is None:
        return {}

    try:
        map_service = get_map_service()
        loc = map_service.match_location(
            payload.raw_text,
            hint_area_id=payload.reporter_hint_area_id,
            latitude=payload.latitude,
            longitude=payload.longitude,
        )
        # Strip image fields here so vision runs exclusively in `vision_node`.
        text_only = payload.model_copy(update={"image_base64": None, "image_filename": None})
        processor = get_report_processor()
        report, _ = await processor.analyze_report(text_only, loc)
        if payload.has_photo and not report.has_photo:
            report = report.model_copy(update={"has_photo": True})
        area_label = report.area_id.value if report.area_id else "unmatched"
        return {
            "report_result": report,
            "agent_logs": [
                AgentLogEntry(
                    agent_name="citizen_report_agent",
                    stage="report_extraction",
                    message=(
                        f"Processed report {report.report_id} "
                        f"(area={area_label}, severity={report.severity_estimate.value})."
                    ),
                )
            ],
        }
    except Exception as exc:
        err = f"citizen_report_agent failed: {exc}"
        return {
            "report_result": None,
            "errors": [err],
            "agent_logs": [
                AgentLogEntry(
                    agent_name="citizen_report_agent",
                    stage="report_extraction",
                    message=f"ERROR: {err}",
                )
            ],
        }


async def vision_node(state: SARFGraphState) -> dict[str, Any]:
    """Analyze an uploaded citizen photo for visible water accumulation."""
    payload = state.get("report_input")
    if payload is None or not payload.has_photo:
        return {}

    try:
        map_service = get_map_service()
        loc = map_service.match_location(
            payload.raw_text,
            hint_area_id=payload.reporter_hint_area_id,
            latitude=payload.latitude,
            longitude=payload.longitude,
        )
        processor = get_report_processor()
        report_res = state.get("report_result")
        analyze_vision = getattr(processor, "analyze_vision", None)
        if report_res is not None and callable(analyze_vision):
            vision = await analyze_vision(payload, report_res)
        else:
            _, vision = await processor.analyze_report(payload, loc)
        if vision is None:
            return {
                "vision_result": None,
                "agent_logs": [
                    AgentLogEntry(
                        agent_name="vision_agent",
                        stage="visual_verification",
                        message="No vision assessment returned for uploaded photo.",
                    )
                ],
            }
        # Link to the extracted report_result if available.
        report_res = state.get("report_result")
        if report_res is not None and vision.report_id != report_res.report_id:
            vision = vision.model_copy(
                update={
                    "report_id": report_res.report_id,
                    "area_id": vision.area_id or report_res.area_id,
                }
            )
        return {
            "vision_result": vision,
            "agent_logs": [
                AgentLogEntry(
                    agent_name="vision_agent",
                    stage="visual_verification",
                    message=(
                        f"Assessed photo {vision.assessment_id}: "
                        f"water_detected={vision.water_accumulation_detected}, "
                        f"status={vision.resulting_status.value}."
                    ),
                )
            ],
        }
    except Exception as exc:
        err = f"vision_agent failed: {exc}"
        return {
            "vision_result": None,
            "errors": [err],
            "agent_logs": [
                AgentLogEntry(
                    agent_name="vision_agent",
                    stage="visual_verification",
                    message=f"ERROR: {err}",
                )
            ],
        }


def planning_node(state: SARFGraphState) -> dict[str, Any]:
    """Allocate available emergency resources across risk and incident tasks."""
    try:
        weather_result = state.get("weather_result") or WeatherRiskAgentOutput()
        reports = list(state.get("existing_reports") or [])
        if state.get("report_result") is not None:
            reports.append(state["report_result"])  # type: ignore[arg-type]

        vision_assessments = list(state.get("existing_vision_assessments") or [])
        if state.get("vision_result") is not None:
            vision_assessments.append(state["vision_result"])  # type: ignore[arg-type]

        resources = list(state.get("available_resources") or [])
        planner = get_planner()
        plan = planner.build_plan(
            weather_result=weather_result,
            reports=reports,
            vision_assessments=vision_assessments,
            resources=resources,
            map_service=get_map_service(),
            scenario_name=state.get("scenario_name"),
        )
        return {
            "planning_result": plan,
            "agent_logs": [
                AgentLogEntry(
                    agent_name="planning_agent",
                    stage="resource_allocation",
                    message=(
                        f"Built plan {plan.plan_id}: {len(plan.assignments)} assignment(s), "
                        f"{len(plan.unassigned_tasks)} unassigned task(s)."
                    ),
                )
            ],
        }
    except Exception as exc:
        err = f"planning_agent failed: {exc}"
        return {
            "planning_result": None,
            "errors": [err],
            "agent_logs": [
                AgentLogEntry(
                    agent_name="planning_agent",
                    stage="resource_allocation",
                    message=f"ERROR: {err}",
                )
            ],
        }


def _check_plan_invariants(
    plan: FinalResponsePlan, resources: list[EmergencyResource]
) -> list[str]:
    """Independent deterministic safety checks before human approval."""
    issues = list(plan.verification_errors)
    by_id = {r.resource_id: r for r in resources}
    seen_resources: set[str] = set()

    for assignment in plan.assignments:
        res = by_id.get(assignment.resource_id)
        if res is None:
            issues.append(f"Assigned resource '{assignment.resource_id}' not in available inventory.")
        else:
            if res.resource_type != assignment.resource_type:
                issues.append(
                    f"Resource '{assignment.resource_id}' type mismatch: "
                    f"{res.resource_type.value} vs {assignment.resource_type.value}."
                )
            if assignment.task_type not in res.compatible_task_types:
                issues.append(
                    f"Resource '{assignment.resource_id}' incompatible with task '{assignment.task_type.value}'."
                )
        if assignment.resource_id in seen_resources:
            issues.append(f"Duplicate assignment detected for resource '{assignment.resource_id}'.")
        seen_resources.add(assignment.resource_id)

        try:
            AreaId(assignment.area_id)
        except ValueError:
            issues.append(f"Assignment references invalid area '{assignment.area_id}'.")

    # Deduplicate while preserving order
    return list(dict.fromkeys(issues))


def verify_plan_node(state: SARFGraphState) -> dict[str, Any]:
    """Deterministic verification gate prior to human-in-the-loop approval."""
    plan = state.get("planning_result")
    if plan is None:
        return {
            "agent_logs": [
                AgentLogEntry(
                    agent_name="verification_layer",
                    stage="plan_verification",
                    message="Skipped verification: no response plan was generated.",
                )
            ]
        }

    resources = list(state.get("available_resources") or [])
    issues = _check_plan_invariants(plan, resources)
    passed = len(issues) == 0 and plan.verification_passed
    if issues != plan.verification_errors or passed != plan.verification_passed:
        plan = plan.model_copy(
            update={"verification_passed": passed, "verification_errors": issues}
        )

    status_word = "PASSED" if passed else f"FAILED ({len(issues)} issue(s))"
    return {
        "planning_result": plan,
        "agent_logs": [
            AgentLogEntry(
                agent_name="verification_layer",
                stage="plan_verification",
                message=f"Deterministic verification {status_word} for plan {plan.plan_id}.",
            )
        ],
    }


# ---------------------------------------------------------------------------
# Graph compilation & entry point
# ---------------------------------------------------------------------------
def build_sarf_graph():
    """Compile and return the SARF AI LangGraph StateGraph."""
    builder = StateGraph(SARFGraphState)

    builder.add_node("weather_risk_agent", run_weather_risk_node)
    builder.add_node("citizen_report_agent", citizen_report_node)
    builder.add_node("vision_agent", vision_node)
    builder.add_node("planning_agent", planning_node)
    builder.add_node("verify_plan", verify_plan_node)

    # Parallel fan-out from START
    builder.add_edge(START, "weather_risk_agent")
    builder.add_edge(START, "citizen_report_agent")

    # Citizen branch: report -> optional vision (no-op when no photo)
    builder.add_edge("citizen_report_agent", "vision_agent")

    # Join barrier: wait for BOTH parallel branches before planning
    builder.add_edge(["weather_risk_agent", "vision_agent"], "planning_agent")

    # Planning -> deterministic verification -> END
    builder.add_edge("planning_agent", "verify_plan")
    builder.add_edge("verify_plan", END)

    return builder.compile()


_COMPILED_GRAPH = build_sarf_graph()


def _detect_stub_components(final_state: dict[str, Any]) -> list[str]:
    stubs: list[str] = []
    if get_risk_evaluator().is_stub:
        stubs.append("risk_engine")
    if final_state.get("report_result") is not None and get_report_processor().is_stub:
        stubs.append("citizen_report_agent")
    if final_state.get("vision_result") is not None and get_report_processor().is_stub:
        stubs.append("vision_agent")
    if get_planner().is_stub:
        stubs.append("planning_agent")
    return stubs


async def run_sarf_workflow(state: SARFGraphState) -> GraphExecutionSnapshot:
    """Execute the full SARF AI multi-agent workflow and return a snapshot."""
    final_state = await _COMPILED_GRAPH.ainvoke(state)
    stubs = _detect_stub_components(final_state)
    return GraphExecutionSnapshot.from_state(dict(final_state), used_stub_components=stubs)
