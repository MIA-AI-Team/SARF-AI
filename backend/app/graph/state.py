"""Shared LangGraph state re-exports and initial-state builder.

The canonical TypedDict (`SARFGraphState`) and API snapshot model
(`GraphExecutionSnapshot`) live in `backend/app/schemas/graph_state.py`.
"""

from __future__ import annotations

import uuid
from typing import Mapping, Optional, Union

from ..schemas import (
    AgentLogEntry,
    AreaId,
    AreaWeatherSnapshot,
    CitizenReport,
    CitizenReportCreate,
    EmergencyResource,
    GraphExecutionSnapshot,
    InfrastructureProfile,
    SARFGraphState,
    STATE_OUTPUT_KEYS,
    VisionAssessment,
)

AreaKey = Union[AreaId, str]


def build_initial_state(
    *,
    weather_snapshots: Mapping[AreaKey, AreaWeatherSnapshot],
    infrastructure_profiles: Mapping[AreaKey, InfrastructureProfile],
    available_resources: Optional[list[EmergencyResource]] = None,
    report_input: Optional[CitizenReportCreate] = None,
    existing_reports: Optional[list[CitizenReport]] = None,
    existing_vision_assessments: Optional[list[VisionAssessment]] = None,
    scenario_name: Optional[str] = None,
    run_id: Optional[str] = None,
) -> SARFGraphState:
    """Create a clean, schema-aligned SARFGraphState ready for `workflow.ainvoke`."""
    return {
        "run_id": run_id or f"run_{uuid.uuid4().hex[:8]}",
        "scenario_name": scenario_name,
        "weather_snapshots": {AreaId(k).value: v for k, v in weather_snapshots.items()},
        "infrastructure_profiles": {AreaId(k).value: v for k, v in infrastructure_profiles.items()},
        "available_resources": list(available_resources or []),
        "report_input": report_input,
        "existing_reports": list(existing_reports or []),
        "existing_vision_assessments": list(existing_vision_assessments or []),
        "weather_result": None,
        "report_result": None,
        "vision_result": None,
        "planning_result": None,
        "agent_logs": [],
        "errors": [],
    }


__all__ = [
    "AgentLogEntry",
    "GraphExecutionSnapshot",
    "SARFGraphState",
    "STATE_OUTPUT_KEYS",
    "build_initial_state",
]
