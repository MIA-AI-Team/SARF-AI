"""Area risk contracts: predicted susceptibility (NOT reported incidents)."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import Field

from ._base import CaseInsensitiveEnum, SarfModel, utc_now
from .area import AreaId
from .weather import WeatherSourceType


class RiskSeverity(CaseInsensitiveEnum):
    LOW = "Low"
    MODERATE = "Moderate"
    CRITICAL = "Critical"


class SituationStatus(CaseInsensitiveEnum):
    """Strictly separates predictions, citizen claims and verified evidence."""

    PREDICTED_RISK = "predicted_risk"
    REPORTED_INCIDENT = "reported_incident"
    VERIFIED_INCIDENT = "verified_incident"


class RiskPrediction(SarfModel):
    area_id: AreaId
    status: SituationStatus = SituationStatus.PREDICTED_RISK
    max_precipitation_mm_3h: float = Field(..., ge=0.0)
    rainfall_score: float = Field(..., ge=0.0, le=100.0, description="S_r")
    infrastructure_quality_score: float = Field(..., ge=0.0, le=100.0, description="Q_i")
    risk_score: float = Field(..., ge=0.0, le=100.0, description="R")
    severity: RiskSeverity
    low_rainfall_override_applied: bool = False
    exposure_bonus: float = Field(default=0.0, ge=0.0, le=15.0)
    recommended_priority_score: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    weather_source_type: WeatherSourceType
    explanation: str
    assessed_at: datetime = Field(default_factory=utc_now)


class WeatherRiskAgentOutput(SarfModel):
    predictions: list[RiskPrediction] = Field(default_factory=list)
    highest_risk_area: Optional[AreaId] = None
    generated_at: datetime = Field(default_factory=utc_now)
