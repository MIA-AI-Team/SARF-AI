"""Citizen report contracts (Egyptian Arabic text intake + structured extraction)."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import Field, model_validator

from ._base import CaseInsensitiveEnum, SarfModel, utc_now
from .area import AreaId
from .risk import RiskSeverity, SituationStatus


class WaterDepthCategory(CaseInsensitiveEnum):
    UNKNOWN = "unknown"
    ANKLE = "ankle"
    KNEE = "knee"
    WAIST_OR_HIGHER = "waist_or_higher"


class CitizenReportCreate(SarfModel):
    """HTTP intake payload from the Streamlit dashboard."""

    raw_text: str = Field(..., min_length=3, max_length=2000)
    reporter_hint_area_id: Optional[AreaId] = None
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    image_base64: Optional[str] = None
    image_mime_type: Optional[str] = None
    image_filename: Optional[str] = None

    @model_validator(mode="after")
    def _check_pairs(self) -> "CitizenReportCreate":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        if self.image_base64 and not self.image_mime_type:
            raise ValueError("image_mime_type is required when image_base64 is provided")
        if self.image_mime_type and not self.image_mime_type.startswith("image/"):
            raise ValueError("image_mime_type must be an image/* MIME type")
        return self

    @property
    def has_photo(self) -> bool:
        return bool(self.image_base64)


class CitizenReport(SarfModel):
    """Structured extraction produced by the Citizen Report Agent."""

    report_id: str
    raw_text: str
    area_id: Optional[AreaId] = None
    extracted_location_text: Optional[str] = None
    location_match_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    status: SituationStatus = SituationStatus.REPORTED_INCIDENT
    severity_estimate: RiskSeverity = RiskSeverity.MODERATE
    urgency_score: float = Field(default=0.5, ge=0.0, le=1.0)
    water_depth_category: WaterDepthCategory = WaterDepthCategory.UNKNOWN
    road_blocked: bool = False
    trapped_vehicles_or_persons: bool = False
    near_critical_facility: bool = False
    summary_en: str
    keywords_ar: list[str] = Field(default_factory=list)
    extraction_confidence: float = Field(default=0.7, ge=0.0, le=1.0)
    has_photo: bool = False
    needs_human_review: bool = False
    created_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _not_a_prediction(self) -> "CitizenReport":
        if self.status == SituationStatus.PREDICTED_RISK:
            raise ValueError("CitizenReport.status cannot be 'predicted_risk'")
        return self
