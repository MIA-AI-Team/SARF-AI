"""Pilot area contracts: the three Alexandria micro-areas."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import Field

from ._base import CaseInsensitiveEnum, SarfModel


class AreaId(CaseInsensitiveEnum):
    SMOUHA = "smouha"
    SPORTING = "sporting"
    RAML = "raml"


class GeoPoint(SarfModel):
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)


class PilotArea(SarfModel):
    area_id: AreaId
    name_en: str
    name_ar: str
    district: str
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    aliases_ar: list[str] = Field(default_factory=list)
    aliases_en: list[str] = Field(default_factory=list)
    critical_landmarks: list[str] = Field(default_factory=list)
    description: Optional[str] = None

    @property
    def point(self) -> GeoPoint:
        return GeoPoint(latitude=self.latitude, longitude=self.longitude)


class LocationMatchResult(SarfModel):
    matched: bool
    area_id: Optional[AreaId] = None
    matched_alias: Optional[str] = None
    match_method: Literal["exact_id", "dictionary_alias", "nearest_coordinates", "unmatched"]
    confidence: float = Field(..., ge=0.0, le=1.0)
    normalized_query: str
