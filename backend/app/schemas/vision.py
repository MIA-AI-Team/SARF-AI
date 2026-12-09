"""Vision contracts: visual evidence of water accumulation from citizen photos."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import Field, model_validator

from ._base import SarfModel, utc_now
from .area import AreaId
from .report import WaterDepthCategory
from .risk import RiskSeverity, SituationStatus


class VisionAssessment(SarfModel):
    assessment_id: str
    report_id: Optional[str] = None
    area_id: Optional[AreaId] = None
    water_accumulation_detected: bool
    estimated_depth_category: WaterDepthCategory = WaterDepthCategory.UNKNOWN
    visual_severity: RiskSeverity = RiskSeverity.LOW
    submerged_vehicles_detected: bool = False
    road_impassable: bool = False
    photo_plausibility: Literal["plausible", "uncertain", "unrelated"] = "plausible"
    scene_summary_en: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    corroborates_text_report: bool = False
    resulting_status: SituationStatus = SituationStatus.REPORTED_INCIDENT
    assessed_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _check_status(self) -> "VisionAssessment":
        if self.resulting_status == SituationStatus.PREDICTED_RISK:
            raise ValueError("VisionAssessment.resulting_status cannot be 'predicted_risk'")
        if (
            self.resulting_status == SituationStatus.VERIFIED_INCIDENT
            and not self.water_accumulation_detected
        ):
            raise ValueError("verified_incident requires water_accumulation_detected=True")
        return self
