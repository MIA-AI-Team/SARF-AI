"""Milestone two: independently validate plans and adversarial alterations."""

import pytest

from backend.app.planning.allocator import allocate_tasks
from backend.app.planning.verifier import verify_plan
from backend.app.schemas import AreaId, FinalResponsePlan, ResourceStatus, ResourceType, TaskType


@pytest.fixture
def proposal(pumping_tasks, fleet, offline_map):
    assignments, unassigned = allocate_tasks(tasks=pumping_tasks, resources=fleet, map_service=offline_map)
    return FinalResponsePlan(plan_id="plan_fixture", tasks_considered=pumping_tasks,
                             assignments=assignments, unassigned_tasks=unassigned,
                             verification_passed=False, summary="Simulated contention fixture")


def verify(proposal, pumping_tasks, fleet, offline_map):
    return verify_plan(plan=proposal, tasks=pumping_tasks, resources=fleet, map_service=offline_map)


def test_valid_partial_plan_passes_without_trusting_flag(proposal, pumping_tasks, fleet, offline_map):
    assert proposal.unassigned_tasks
    assert verify(proposal, pumping_tasks, fleet, offline_map) == []
    assert proposal.verification_passed is False  # verifier is a read-only check


@pytest.mark.parametrize("field,value,expected", [
    ("task_id", "missing_task", "unknown task"),
    ("resource_id", "missing_unit", "unknown resource"),
    ("area_id", AreaId.RAML, "area_id does not match"),
    ("task_type", TaskType.MOBILE_WATER_REMOVAL, "task_type does not match"),
    ("resource_type", ResourceType.WATER_REMOVAL_VEHICLE, "resource_type does not match"),
])
def test_forged_assignment_fields_fail(field, value, expected, proposal, pumping_tasks, fleet, offline_map):
    proposal.assignments[0] = proposal.assignments[0].model_copy(update={field: value})
    proposal.verification_passed = True
    errors = verify(proposal, pumping_tasks, fleet, offline_map)
    assert any(expected in error for error in errors), errors


@pytest.mark.parametrize("field,value", [
    ("target_latitude", 1.0), ("target_longitude", 2.0), ("priority_score", 1.0),
    ("source_reference_id", "forged"), ("description", "forged"),
    ("area_id", AreaId.RAML), ("task_type", TaskType.MOBILE_WATER_REMOVAL),
])
def test_considered_task_cannot_rewrite_original(field, value, proposal, pumping_tasks, fleet, offline_map):
    proposal.tasks_considered = list(proposal.tasks_considered)
    proposal.tasks_considered[0] = proposal.tasks_considered[0].model_copy(update={field: value})
    assert any(f"differs from original fields: {field}" in error for error in verify(proposal, pumping_tasks, fleet, offline_map))


def test_unassigned_task_must_match_original(proposal, pumping_tasks, fleet, offline_map):
    proposal.unassigned_tasks[0] = proposal.unassigned_tasks[0].model_copy(update={"priority_score": 0})
    assert any("Unassigned task" in error and "priority_score" in error for error in verify(proposal, pumping_tasks, fleet, offline_map))


@pytest.mark.parametrize("mutation,expected", [
    ("missing_considered", "missing from tasks_considered"),
    ("duplicate_considered", "Duplicate considered task"),
    ("missing_coverage", "found 0"),
    ("assigned_and_unassigned", "found 2"),
    ("duplicate_assignment", "Duplicate assigned task"),
    ("duplicate_unassigned", "Duplicate unassigned task"),
    ("duplicate_resource", "Duplicate assigned resource"),
    ("duplicate_assignment_id", "Duplicate assignment ID"),
    ("unknown_unassigned", "not in the original tasks"),
])
def test_exact_coverage_and_uniqueness(mutation, expected, proposal, pumping_tasks, fleet, offline_map):
    if mutation == "missing_considered":
        proposal.tasks_considered = proposal.tasks_considered[1:]
    elif mutation == "duplicate_considered":
        proposal.tasks_considered = [*proposal.tasks_considered, proposal.tasks_considered[0]]
    elif mutation == "missing_coverage":
        proposal.unassigned_tasks = []
    elif mutation == "assigned_and_unassigned":
        proposal.unassigned_tasks = [*proposal.unassigned_tasks, pumping_tasks[0]]
    elif mutation == "duplicate_assignment":
        proposal.assignments.append(proposal.assignments[0])
    elif mutation == "duplicate_unassigned":
        proposal.unassigned_tasks.append(proposal.unassigned_tasks[0])
    elif mutation == "duplicate_resource":
        proposal.assignments[1] = proposal.assignments[1].model_copy(update={"resource_id": "pump_01"})
    elif mutation == "duplicate_assignment_id":
        proposal.assignments[1] = proposal.assignments[1].model_copy(update={"assignment_id": proposal.assignments[0].assignment_id})
    elif mutation == "unknown_unassigned":
        proposal.unassigned_tasks.append(pumping_tasks[0].model_copy(update={"task_id": "unknown"}))
    errors = verify(proposal, pumping_tasks, fleet, offline_map)
    assert any(expected in error for error in errors), errors


@pytest.mark.parametrize("status", [ResourceStatus.ASSIGNED, ResourceStatus.UNAVAILABLE])
def test_available_inventory_is_required(status, proposal, pumping_tasks, fleet, offline_map):
    fleet[0].status = status
    assert any("is not available" in error for error in verify(proposal, pumping_tasks, fleet, offline_map))


def test_compatibility_checked_against_original_task(proposal, pumping_tasks, fleet, offline_map):
    proposal.assignments[0] = proposal.assignments[0].model_copy(update={
        "resource_id": "vehicle_01", "resource_type": ResourceType.WATER_REMOVAL_VEHICLE,
        "task_type": TaskType.MOBILE_WATER_REMOVAL,
    })
    assert any("incompatible" in error for error in verify(proposal, pumping_tasks, fleet, offline_map))


def test_duplicate_original_ids_are_rejected(proposal, pumping_tasks, fleet, offline_map):
    errors = verify(proposal, [*pumping_tasks, pumping_tasks[0]], [*fleet, fleet[0]], offline_map)
    assert any("Duplicate original task ID" in error for error in errors)
    assert any("Duplicate inventory resource ID" in error for error in errors)


def test_area_must_exist_in_supplied_registry(proposal, pumping_tasks, fleet, offline_map, monkeypatch):
    from backend.app.services.map_service import AreaNotFoundError

    def missing_area(area_id):
        raise AreaNotFoundError(str(area_id))

    monkeypatch.setattr(offline_map, "get_area", missing_area)
    assert any("unknown area" in error for error in verify(proposal, pumping_tasks, fleet, offline_map))


def test_no_tasks_is_a_valid_empty_plan(offline_map, fleet):
    plan = FinalResponsePlan(plan_id="empty", verification_passed=False, summary="No incidents")
    assert verify_plan(plan=plan, tasks=[], resources=fleet, map_service=offline_map) == []
