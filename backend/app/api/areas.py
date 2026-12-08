"""Pilot areas & infrastructure endpoints (`/areas`)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field, model_validator

from ..schemas import AreaId, InfrastructureProfile, LocationMatchResult, PilotArea, SarfModel
from ..services.map_service import AreaNotFoundError, MapService
from .deps import get_map_service_dep

router = APIRouter(prefix="/areas", tags=["areas"])


class AreaWithInfrastructureResponse(SarfModel):
    area: PilotArea
    infrastructure: InfrastructureProfile


class LocationMatchRequest(SarfModel):
    text: str = Field(..., min_length=1, max_length=2000)
    hint_area_id: Optional[AreaId] = None
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0)

    @model_validator(mode="after")
    def _check_coords(self) -> "LocationMatchRequest":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


@router.get("", response_model=list[AreaWithInfrastructureResponse])
def list_pilot_areas(
    map_service: MapService = Depends(get_map_service_dep),
) -> list[AreaWithInfrastructureResponse]:
    """Return all 3 Alexandria pilot micro-areas paired with their mock drainage profiles."""
    return [
        AreaWithInfrastructureResponse(
            area=area,
            infrastructure=map_service.get_infrastructure(area.area_id),
        )
        for area in map_service.list_areas()
    ]


@router.post("/match-location", response_model=LocationMatchResult)
def match_location(
    payload: LocationMatchRequest,
    map_service: MapService = Depends(get_map_service_dep),
) -> LocationMatchResult:
    """Resolve an Egyptian Arabic or English location phrase to a pilot micro-area."""
    return map_service.match_location(
        text=payload.text,
        hint_area_id=payload.hint_area_id,
        latitude=payload.latitude,
        longitude=payload.longitude,
    )


@router.get("/{area_id}", response_model=AreaWithInfrastructureResponse)
def get_pilot_area(
    area_id: str,
    map_service: MapService = Depends(get_map_service_dep),
) -> AreaWithInfrastructureResponse:
    """Return a single pilot area and its mock infrastructure profile."""
    try:
        area = map_service.get_area(area_id)
        infra = map_service.get_infrastructure(area.area_id)
    except AreaNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return AreaWithInfrastructureResponse(area=area, infrastructure=infra)


@router.get("/{area_id}/infrastructure", response_model=InfrastructureProfile)
def get_area_infrastructure(
    area_id: str,
    map_service: MapService = Depends(get_map_service_dep),
) -> InfrastructureProfile:
    """Return only the mock drainage infrastructure profile for one pilot area."""
    try:
        return map_service.get_infrastructure(area_id)
    except AreaNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
