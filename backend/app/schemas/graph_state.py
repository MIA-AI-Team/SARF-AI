"""LangGraph shared state for the SARF AI orchestrator.

Each parallel specialist agent writes to its OWN top-level key
(`weather_result`, `report_result`, `vision_result`), so concurrent node
updates never collide. `agent_logs` and `errors` use `operator.add`
reducers so every node can append in the same super-step.
"""

from __future__ import annotations

import operator
from datetime import datetime
from typing import Annotated, Any, Optional

from pydantic import Field
from typing_extensions import TypedDict

from ._base import SarfModel, utc_now
from .infrastructure import InfrastructureProfile
from .plan import FinalResponsePlan
from .report import CitizenReport, CitizenReportCreate
from .resource import EmergencyResource
from .risk import WeatherRiskAgentOutput
from .vision import VisionAssessment
from .weather import AreaWeatherSnapshot


class AgentLogEntry(SarfModel):
    agent_name: str
    stage: str
    message: str
    timestamp: datetime = Field(default_factory=utc_now)


class SARFGraphState(TypedDict, total=False):
    # Shared read-only inputs (keys are AreaId values: "smouha", "sporting", "raml")
    run_id: str
    scenario_name: Optional[str]
    weather_snapshots: dict[str, AreaWeatherSnapshot]
    infrastructure_profiles: dict[str, InfrastructureProfile]
    available_resources: list[EmergencyResource]
    report_input: Optional[CitizenReportCreate]
    existing_reports: list[CitizenReport]
    existing_vision_assessments: list[VisionAssessment]

    # Disjoint parallel agent output channels
    weather_result: Optional[WeatherRiskAgentOutput]
    report_result: Optional[CitizenReport]
    vision_result: Optional[VisionAssessment]
    planning_result: Optional[FinalResponsePlan]

    # Parallel-safe append channels
    agent_logs: Annotated[list[AgentLogEntry], operator.add]
    errors: Annotated[list[str], operator.add]


STATE_OUTPUT_KEYS: tuple[str, ...] = (
    "weather_result",
    "report_result",
    "vision_result",
    "planning_result",
)


class GraphExecutionSnapshot(SarfModel):
    """Serialisable view of a finished graph run (returned by the API)."""

    run_id: str
    scenario_name: Optional[str] = None
    weather_result: Optional[WeatherRiskAgentOutput] = None
    report_result: Optional[CitizenReport] = None
    vision_result: Optional[VisionAssessment] = None
    planning_result: Optional[FinalResponsePlan] = None
    agent_logs: list[AgentLogEntry] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    used_stub_components: list[str] = Field(default_factory=list)
    completed_at: datetime = Field(default_factory=utc_now)

    @classmethod
    def from_state(
        cls, state: dict[str, Any], used_stub_components: Optional[list[str]] = None
    ) -> "GraphExecutionSnapshot":
        return cls(
            run_id=state.get("run_id", "unknown"),
            scenario_name=state.get("scenario_name"),
            weather_result=state.get("weather_result"),
            report_result=state.get("report_result"),
            vision_result=state.get("vision_result"),
            planning_result=state.get("planning_result"),
            agent_logs=list(state.get("agent_logs") or []),
            errors=list(state.get("errors") or []),
            used_stub_components=list(used_stub_components or []),
        )
