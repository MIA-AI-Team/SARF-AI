"""Independent checks of a proposed plan against its original inputs.

This module deliberately does not call the allocator, rerank tasks, or trust a
plan's verification flag. An incomplete allocation is valid when every original
task is accurately represented exactly once as assigned or unassigned.
"""

from __future__ import annotations

from collections import Counter

from ..schemas import EmergencyResource, FinalResponsePlan, ResourceStatus, ResponseTask
from ..services.map_service import AreaNotFoundError, MapService


def verify_plan(
    *,
    plan: FinalResponsePlan,
    tasks: list[ResponseTask],
    resources: list[EmergencyResource],
    map_service: MapService,
) -> list[str]:
    """Return actionable errors; an empty list means the proposal is valid."""
    errors: list[str] = []

    def duplicates(ids: list[str], label: str) -> None:
        for identifier, count in sorted(Counter(ids).items()):
            if count > 1:
                errors.append(f"Duplicate {label} '{identifier}' ({count} occurrences).")

    duplicates([task.task_id for task in tasks], "original task ID")
    duplicates([resource.resource_id for resource in resources], "inventory resource ID")
    duplicates([task.task_id for task in plan.tasks_considered], "considered task ID")
    duplicates([item.assignment_id for item in plan.assignments], "assignment ID")
    duplicates([item.task_id for item in plan.assignments], "assigned task ID")
    duplicates([item.resource_id for item in plan.assignments], "assigned resource ID")
    duplicates([task.task_id for task in plan.unassigned_tasks], "unassigned task ID")
    task_by_id = {task.task_id: task for task in tasks}
    resource_by_id = {resource.resource_id: resource for resource in resources}

    for task in tasks:
        try:
            map_service.get_area(task.area_id)
        except (AreaNotFoundError, ValueError):
            errors.append(f"Task '{task.task_id}' references unknown area '{task.area_id}'.")

    def check_task(task: ResponseTask, label: str) -> None:
        original = task_by_id.get(task.task_id)
        if original is None:
            errors.append(f"{label} task '{task.task_id}' is not in the original tasks.")
        else:
            actual, expected = task.model_dump(), original.model_dump()
            changed = sorted(key for key in expected if actual[key] != expected[key])
            if changed:
                errors.append(f"{label} task '{task.task_id}' differs from original fields: {', '.join(changed)}.")

    for task in plan.tasks_considered:
        check_task(task, "Considered")
    for task in plan.unassigned_tasks:
        check_task(task, "Unassigned")
    considered_ids = {task.task_id for task in plan.tasks_considered}
    for task_id in sorted(task_by_id.keys() - considered_ids):
        errors.append(f"Original task '{task_id}' is missing from tasks_considered.")

    for assignment in plan.assignments:
        task = task_by_id.get(assignment.task_id)
        if task is None:
            errors.append(f"Assignment '{assignment.assignment_id}' references unknown task '{assignment.task_id}'.")
        else:
            if assignment.area_id != task.area_id:
                errors.append(f"Assignment '{assignment.assignment_id}' area_id does not match task '{task.task_id}'.")
            if assignment.task_type != task.task_type:
                errors.append(f"Assignment '{assignment.assignment_id}' task_type does not match task '{task.task_id}'.")
        resource = resource_by_id.get(assignment.resource_id)
        if resource is None:
            errors.append(f"Assignment '{assignment.assignment_id}' references unknown resource '{assignment.resource_id}'.")
            continue
        if assignment.resource_type != resource.resource_type:
            errors.append(f"Resource '{resource.resource_id}' resource_type does not match the inventory.")
        if resource.status != ResourceStatus.AVAILABLE:
            errors.append(f"Resource '{resource.resource_id}' is not available ({resource.status.value}).")
        # Check against the original task too, so a forged assignment type cannot
        # hide incompatibility with the actual requested work.
        if not resource.can_handle(assignment.task_type) or (
            task is not None and not resource.can_handle(task.task_type)
        ):
            errors.append(f"Resource '{resource.resource_id}' is incompatible with task '{assignment.task_id}'.")

    coverage = Counter([item.task_id for item in plan.assignments] + [task.task_id for task in plan.unassigned_tasks])
    for task_id in sorted(task_by_id):
        if coverage[task_id] != 1:
            errors.append(f"Task '{task_id}' must appear exactly once as assigned or unassigned; found {coverage[task_id]}.")
    for task_id in sorted(coverage.keys() - task_by_id.keys()):
        errors.append(f"Coverage references unknown task '{task_id}'.")
    return errors
