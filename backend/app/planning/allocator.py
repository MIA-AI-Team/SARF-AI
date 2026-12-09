"""Deterministic greedy allocation over an unchanged fleet snapshot.

Capacity is a flow rate, not a concurrency limit. Each unit can serve one task
in this proposal; operator approval is responsible for changing fleet status.
"""

from __future__ import annotations

from ..schemas import (
    EmergencyResource, ResourceAssignment, ResourceStatus, ResponseTask, RiskSeverity,
)
from ..services.map_service import MapService


_SEVERITY_ORDER = {RiskSeverity.CRITICAL: 0, RiskSeverity.MODERATE: 1, RiskSeverity.LOW: 2}


def rank_tasks(tasks: list[ResponseTask]) -> list[ResponseTask]:
    """Return a new list, ordered by priority, severity, then stable task ID."""
    return sorted(tasks, key=lambda task: (
        -task.priority_score, _SEVERITY_ORDER[task.severity], task.task_id,
    ))


def allocate_tasks(
    *,
    tasks: list[ResponseTask],
    resources: list[EmergencyResource],
    map_service: MapService,
) -> tuple[list[ResourceAssignment], list[ResponseTask]]:
    """Assign the nearest compatible available unit, without mutating inputs.

    Reuse MapService's optional OSRM and offline Haversine fallback. Route
    distance is the allocation criterion; stable unit IDs resolve equal routes.
    """
    assignments: list[ResourceAssignment] = []
    unassigned: list[ResponseTask] = []
    used_ids: set[str] = set()
    for task in rank_tasks(tasks):
        candidates = [resource for resource in resources if (
            resource.status == ResourceStatus.AVAILABLE
            and resource.resource_id not in used_ids
            and resource.can_handle(task.task_type)
        )]
        if not candidates:
            unassigned.append(task)
            continue
        scored = [(
            map_service.estimate_route_sync(
                resource.latitude, resource.longitude,
                task.target_latitude, task.target_longitude,
                avg_speed_kmh=resource.average_speed_kmh,
            ), resource,
        ) for resource in candidates]
        route, resource = min(scored, key=lambda item: (
            item[0].driving_distance_km, item[1].resource_id,
        ))
        used_ids.add(resource.resource_id)
        assignments.append(ResourceAssignment(
            assignment_id=f"asgn_{len(assignments) + 1:04d}",
            task_id=task.task_id,
            resource_id=resource.resource_id,
            resource_type=resource.resource_type,
            area_id=task.area_id,
            task_type=task.task_type,
            distance_km=route.driving_distance_km,
            estimated_eta_minutes=route.estimated_eta_minutes,
            routing_method=route.routing_method,
            rationale=(
                f"Priority {task.priority_score:g} ({task.severity.value}); nearest compatible "
                f"available {resource.resource_type.value}, with one concurrent task per unit. "
                f"Estimated {route.driving_distance_km:.2f} km, ETA "
                f"{route.estimated_eta_minutes:.1f} min via {route.routing_method}. "
                f"{'Simulated' if resource.is_mock else 'Inventory'} unit; operator approval required."
            ),
        ))
    return assignments, unassigned
