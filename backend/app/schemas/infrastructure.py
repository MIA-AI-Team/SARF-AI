"""Infrastructure contracts (mock drainage profiles — never official data)."""

from __future__ import annotations

from typing import Optional

from pydantic import Field

from ._base import CaseInsensitiveEnum, SarfModel
from .area import AreaId


class DrainageCapacityClass(CaseInsensitiveEnum):
    VERY_POOR = "very_poor"
    FAIR = "fair"
    GOOD = "good"


class InfrastructureProfile(SarfModel):
    area_id: AreaId
    quality_score: float = Field(
        ..., ge=0.0, le=100.0, description="Q_i in R = 0.55*S_r + 0.45*(100 - Q_i)."
    )
    drainage_capacity_class: DrainageCapacityClass
    known_bottlenecks: list[str] = Field(default_factory=list)
    critical_facilities: list[str] = Field(default_factory=list)
    is_mock: bool = True
    data_source: str = Field(..., min_length=1)
    disclaimer: Optional[str] = None
