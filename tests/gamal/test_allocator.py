"""Milestone one: offline contention and deterministic allocation rules."""

from itertools import permutations

import pytest

from backend.app.planning.allocator import allocate_tasks
from backend.app.schemas import ResourceStatus, RiskSeverity


def test_three_pumping_tasks_use_two_pumps_without_mutation(pumping_tasks, fleet, offline_map):
    before_tasks = [task.model_dump() for task in pumping_tasks]
    before_fleet = [resource.model_dump() for resource in fleet]
    assignments, unassigned = allocate_tasks(tasks=list(reversed(pumping_tasks)), resources=fleet, map_service=offline_map)
    assert [(item.area_id.value, item.resource_id) for item in assignments] == [
        ("smouha", "pump_01"), ("sporting", "pump_02"),
    ]
    assert [task.area_id.value for task in unassigned] == ["raml"]
    assert all(item.routing_method == "haversine_fallback" for item in assignments)
    assert all(item.distance_km > 0 and item.estimated_eta_minutes > 0 for item in assignments)
    assert all("Estimated" in item.rationale and "Simulated" in item.rationale for item in assignments)
    assert [task.model_dump() for task in pumping_tasks] == before_tasks
    assert [resource.model_dump() for resource in fleet] == before_fleet


def test_input_permutations_produce_identical_results(pumping_tasks, fleet, offline_map):
    expected = allocate_tasks(tasks=pumping_tasks, resources=fleet, map_service=offline_map)
    for task_order in permutations(pumping_tasks):
        for resource_order in permutations(fleet):
            assert allocate_tasks(tasks=list(task_order), resources=list(resource_order), map_service=offline_map) == expected


def test_equal_distance_tie_uses_id_rather_than_capacity(pumping_tasks, fleet, offline_map):
    fleet[1].latitude, fleet[1].longitude = fleet[0].latitude, fleet[0].longitude
    fleet[1].capacity = 99999
    assignments, _ = allocate_tasks(tasks=pumping_tasks[:1], resources=list(reversed(fleet)), map_service=offline_map)
    assert assignments[0].resource_id == "pump_01"


def test_equal_priority_tie_uses_severity_then_task_id(pumping_tasks, fleet, offline_map):
    task = pumping_tasks[0]
    tasks = [task.model_copy(update={"task_id": identifier, "priority_score": 80, "severity": severity})
             for identifier, severity in [("a_low", RiskSeverity.LOW), ("c_critical", RiskSeverity.CRITICAL),
                                           ("b_critical", RiskSeverity.CRITICAL)]]
    assignments, unassigned = allocate_tasks(tasks=tasks, resources=fleet, map_service=offline_map)
    assert [item.task_id for item in assignments] == ["b_critical", "c_critical"]
    assert [item.task_id for item in unassigned] == ["a_low"]


@pytest.mark.parametrize("status", [ResourceStatus.UNAVAILABLE, ResourceStatus.ASSIGNED])
def test_unavailable_and_incompatible_units_cannot_fill_pumping_task(status, pumping_tasks, fleet, offline_map):
    for resource in fleet[:2]:
        resource.status = status
    assignments, unassigned = allocate_tasks(tasks=pumping_tasks, resources=fleet, map_service=offline_map)
    assert assignments == []
    assert unassigned == pumping_tasks
    assert fleet[2].status == ResourceStatus.AVAILABLE


def test_capacity_is_not_concurrency_and_eta_uses_resource_speed(pumping_tasks, fleet, offline_map):
    pump = fleet[0]
    pump.capacity = 100000
    pump.average_speed_kmh = 12
    assignments, unassigned = allocate_tasks(tasks=pumping_tasks, resources=[pump], map_service=offline_map)
    assert len(assignments) == 1
    assert len(unassigned) == 2
    area_task = pumping_tasks[0]
    route = offline_map.estimate_route_sync(pump.latitude, pump.longitude, area_task.target_latitude,
                                           area_task.target_longitude, avg_speed_kmh=12)
    assert assignments[0].estimated_eta_minutes == route.estimated_eta_minutes


def test_assignment_ids_are_unique_for_ambiguous_identifier_pairs(pumping_tasks, fleet, offline_map):
    tasks = [pumping_tasks[0].model_copy(update={"task_id": "a_b"}),
             pumping_tasks[1].model_copy(update={"task_id": "a"})]
    resources = [fleet[0].model_copy(update={"resource_id": "c"}),
                 fleet[1].model_copy(update={"resource_id": "b_c"})]
    assignments, _ = allocate_tasks(tasks=tasks, resources=resources, map_service=offline_map)
    assert len({assignment.assignment_id for assignment in assignments}) == 2


def test_empty_tasks_and_empty_inventory(pumping_tasks, fleet, offline_map):
    assert allocate_tasks(tasks=[], resources=fleet, map_service=offline_map) == ([], [])
    assert allocate_tasks(tasks=pumping_tasks, resources=[], map_service=offline_map) == ([], pumping_tasks)
