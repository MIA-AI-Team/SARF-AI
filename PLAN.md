# SARF-AI implementation plan for Gamal

Gamal owns the resource planning slice. Deliver a planning agent that turns area risk and incident evidence into response tasks, ranks them, assigns the nearest compatible available mock resource, and returns a structured plan checked by an independent verifier. The first milestone is a three-task run that works offline and shows priority, distance, fleet limits, and unassigned work.

The project brief is `SARF AI.docx`. It describes the architecture in section 4, planning contracts in sections 6.7–6.10, and Gamal's detailed assignment in section 8.2.

## Integration base and handoffs

At kickoff, `main` (`9736c8e`) is a scaffold. `origin/feat/esraa-orchestration` (`1582e17`) includes `origin/feat/hana-backend` (`d067dd3`) plus the risk engine and orchestration. Start implementation from the latest base containing both sets of changes. Recheck the refs and contracts if they have merged.

Hana's branch provides FastAPI, the shared models, the pilot registry and routing service, forecast and offline scenario data, the mock fleet, and `POST /operations/reset`. Esraa's branch adds the risk engine and graph. The weather/risk node runs alongside the citizen-report and optional vision path. The graph joins them at planning, then runs `verify_plan`. The planner and citizen/vision integrations still use stubs on these refs. Esraa reported 60 passing tests on her branch.

| Person | Interface with Gamal |
| --- | --- |
| Hana | Owns Pydantic contracts, pilot coordinates, mock fleet, routing service, and the FastAPI approval endpoint. |
| Esraa | Provides `WeatherRiskAgentOutput`, including `recommended_priority_score` when available. The graph calls the planner through `get_planner()` and exposes `planning_result`. |
| Hofy | Provides structured `CitizenReport` and optional `VisionAssessment`. Use local fixtures for both while the live agents are in development. |
| Dandy | Consumes assignments, rationale, route method, ETA, unassigned tasks, verification status and errors, and approval status from `FinalResponsePlan`. |
| Gamal | Owns `backend/app/agents/planning_agent.py`, `backend/app/planning/allocator.py`, `backend/app/planning/verifier.py`, and planning tests. |

The API's live adapter expects a synchronous, keyword-only function in `planning_agent.py`.

```python
def build_verified_plan(
    *,
    weather_result: WeatherRiskAgentOutput,
    reports: list[CitizenReport],
    vision_assessments: list[VisionAssessment],
    resources: list[EmergencyResource],
    map_service: MapService,
    scenario_name: str | None = None,
) -> FinalResponsePlan:
    ...
```

## Implementation status

Implementation and independent review are complete in the attached `feat/gamal-resource-planning` worktree. `python -m pytest tests/gamal -q` passed 69 cases. The full offline suite passed 128 cases with the live weather check deselected. The FastAPI and LangGraph smoke confirmed the planner is live and approval is gated by verification.

## First four hours

1. [x] **Pin the fixture and expected response.** Use three prebuilt pumping tasks with descending priorities at `smouha`, `sporting`, and `raml`, plus Hana's two pumps and one water-removal vehicle. With offline routing, expect Smouha to get `pump_01`, Sporting to get `pump_02`, and Raml to appear in `unassigned_tasks`. The vehicle is incompatible with pumping. Use the same payload shape for Dandy's development fixture.
2. [x] **Implement the allocator.** Accept validated tasks and the inventory snapshot. Rank by descending `priority_score`, then severity, then stable task ID as a proposed tie-break. Filter on `ResourceStatus.AVAILABLE`, `EmergencyResource.can_handle()`, and remaining slots. Choose the shortest route distance. Use resource ID to break distance ties for the first demo. Reuse `MapService.estimate_route_sync()` for distance, ETA, and `routing_method`, with Haversine fallback as the offline default. The mock fleet expresses `capacity` in cubic meters per hour. Use one active assignment per resource for the demo because the schema has no concurrent slot or task-demand field. Keep unassigned tasks explicit and leave the input inventory untouched.
3. [x] **Implement independent verification.** Check the finished assignments against the supplied tasks, area registry, and inventory. Verify that each task and resource exists, the destination and task type match the task, the resource type and availability match the inventory, compatibility holds, and no task or resource is assigned beyond its limit. Each considered task must appear once as assigned or unassigned. Return actionable errors. A valid partial plan can pass verification with unassigned tasks, and a failed verification must block approval.
4. [x] **Wire the planning agent.** Build preventive tasks from Critical area predictions. Set `ResponseTask.priority_score` to `pred.recommended_priority_score` when it is supplied and use `pred.risk_score` when it is `None`. This preserves a supplied `0.0` and uses Esraa's critical-facility exposure adjustment, such as the Raml Children's Hospital bonus, exactly once. Keep the published `risk_score` and weather severity unchanged. Turn actionable, located reports into incident tasks regardless of area risk and preserve the source reference and incident status. Match photo evidence to its report before using it. Keep unresolved locations available for review. Use the existing `StubPlannerVerifier` task-type and incident-priority rules as the first baseline. Call the allocator and verifier and return a `FinalResponsePlan` for operator review.
5. [x] **Prove the milestone offline.** Run the three-task fixture and cover equal distances, unavailable or incompatible units, resource reuse, a missing or mismatched task reference, and accurate accounting for unassigned work. Check that preventive tasks use Esraa's recommended priority when supplied and the base risk when it is missing. Check report-only input with low weather risk and verify the plan round-trips through the shared schema. Run `python -m pytest tests/gamal -q`.

For parallel implementation, share the three-task fixture first. Give allocator and verifier work separate file ownership, then have one agent wire the entry point and exercise the real workflow.

## Day 1 integration and Day 2 demo

- [x] After wiring, run `python -m pytest -m "not live"` from the integrated checkout. Check `GET /health` shows `planning_agent` set to `live_module` and `POST /operations/assess` returns the real `planning_result` with no planning stub listed. Keep `OSRM_ENABLED=false` for the offline smoke test. Optional road routing can reuse Hana's existing OSRM adapter after the offline flow passes.
- [ ] With Hana and Esraa, add `langgraph` to the integration environment through the shared dependency setup. It is imported by the graph and is missing from the inspected branch's `requirements.txt`. Forward saved `VisionAssessment` objects through the orchestration state. The API already passes them to the adapter. An offline reproduction confirmed the inline photo reaches planning and the saved photo is omitted on a later assessment. Coordinate any verifier reuse at the graph's existing gate with Esraa.
- [ ] With Dandy, show the `default` scenario where Smouha outranks rainier Sporting because of poorer drainage. Submit a located Egyptian Arabic report and optionally a photo, then show the plan, provenance, route estimates, and verification. Use the contention fixture to demonstrate unassigned work. Call `POST /operations/reset` between demo runs to restore unit availability. Confirm a verified proposal can be approved or rejected and a failed one cannot be approved. Approval changes simulated state only.
