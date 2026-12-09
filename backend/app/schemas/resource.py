"""Emergency resource contracts (mock pumps and water-removal vehicle)."""

from __future__ import annotations

from typing import Optional

from pydantic import Field

from ._base import CaseInsensitiveEnum, SarfModel


class ResourceType(CaseInsensitiveEnum):
    MOBILE_PUMP = "mobile_pump"
    WATER_REMOVAL_VEHICLE = "water_removal_vehicle"


class ResourceStatus(CaseInsensitiveEnum):
    AVAILABLE = "available"
    ASSIGNED = "assigned"
    UNAVAILABLE = "unavailable"


class TaskType(CaseInsensitiveEnum):
    FLOOD_WATER_PUMPING = "flood_water_pumping"
    MOBILE_WATER_REMOVAL = "mobile_water_removal"
    CRITICAL_ACCESS_CLEARANCE = "critical_access_clearance"


class EmergencyResource(SarfModel):
    resource_id: str = Field(..., min_length=1)
    name: str
    resource_type: ResourceType
    status: ResourceStatus = ResourceStatus.AVAILABLE
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    depot_name: str
    capacity: float = Field(..., gt=0.0)
    capacity_unit: str
    average_speed_kmh: float = Field(default=30.0, gt=0.0)
    compatible_task_types: list[TaskType] = Field(..., min_length=1)
    is_mock: bool = True
    data_source: str = Field(..., min_length=1)
    disclaimer: Optional[str] = None

    def can_handle(self, task_type: TaskType) -> bool:
        return task_type in self.compatible_task_types
