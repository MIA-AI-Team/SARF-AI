"""SARF AI shared data contracts.

Usage:
    from backend.app.schemas import AreaId, RiskPrediction, CitizenReport, SARFGraphState
"""

from ._base import CaseInsensitiveEnum, SarfModel, utc_now
from .area import AreaId, GeoPoint, LocationMatchResult, PilotArea
from .graph_state import STATE_OUTPUT_KEYS, AgentLogEntry, GraphExecutionSnapshot, SARFGraphState
from .infrastructure import DrainageCapacityClass, InfrastructureProfile
from .plan import (
    FinalResponsePlan,
    PlanApprovalDecision,
    PlanApprovalStatus,
    ResourceAssignment,
    ResponseTask,
    TaskOriginType,
)
from .report import CitizenReport, CitizenReportCreate, WaterDepthCategory
from .resource import EmergencyResource, ResourceStatus, ResourceType, TaskType
from .risk import RiskPrediction, RiskSeverity, SituationStatus, WeatherRiskAgentOutput
from .vision import VisionAssessment
from .weather import (
    AreaWeatherSnapshot,
    CityWeatherResponse,
    DemoScenarioSummary,
    HourlyForecastPoint,
    WeatherProvider,
    WeatherSourceType,
)

__all__ = [
    # base
    "CaseInsensitiveEnum",
    "SarfModel",
    "utc_now",
    # area
    "AreaId",
    "GeoPoint",
    "PilotArea",
    "LocationMatchResult",
    # weather
    "WeatherSourceType",
    "WeatherProvider",
    "HourlyForecastPoint",
    "AreaWeatherSnapshot",
    "DemoScenarioSummary",
    "CityWeatherResponse",
    # infrastructure
    "DrainageCapacityClass",
    "InfrastructureProfile",
    # risk
    "RiskSeverity",
    "SituationStatus",
    "RiskPrediction",
    "WeatherRiskAgentOutput",
    # report
    "WaterDepthCategory",
    "CitizenReportCreate",
    "CitizenReport",
    # vision
    "VisionAssessment",
    # resource
    "ResourceType",
    "ResourceStatus",
    "TaskType",
    "EmergencyResource",
    # plan
    "TaskOriginType",
    "PlanApprovalStatus",
    "ResponseTask",
    "ResourceAssignment",
    "PlanApprovalDecision",
    "FinalResponsePlan",
    # graph state
    "AgentLogEntry",
    "SARFGraphState",
    "STATE_OUTPUT_KEYS",
    "GraphExecutionSnapshot",
]
