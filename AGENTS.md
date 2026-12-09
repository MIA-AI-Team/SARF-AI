# SARF-AI agent guidance

SARF-AI is a two-day flood assessment and resource planning demo for three Alexandria pilot areas in Smouha, Sporting, and Raml. The workflow combines weather forecasts and mock infrastructure with Egyptian Arabic citizen reports and optional photos. It proposes assignments from a mock fleet, verifies them, then presents the plan for an operator decision.

## Work in this repo

- Start with `git status --short --branch` and inspect the code and tests on the active branch. If `main` contains only the scaffold, check the relevant teammate branch before writing replacement modules or models.
- For Gamal's work, use [PLAN.md](PLAN.md) for the current integration base, first milestone, and open handoffs. Keep this file for project-wide guidance and record implementation progress in the plan.
- Use the shared Pydantic models and enum values in `backend/app/schemas/`. Reuse the area registry, mock fleet, and routing service. Coordinate changes to shared contracts with their owners because the graph, API, and dashboard consume the same payloads.
- Keep each change small enough to review against one behavior. When multiple agents are working, give one agent ownership of each path and give the others a concrete interface or mock fixture. Have a review pass check the real caller and failure cases before integration.
- Run focused tests for the files you change, then `python -m pytest -m "not live"` from the repo root once the backend and test dependencies are present. Record the result and any remaining blockers before marking a plan item complete.

## Demo behavior

- Keep flood-risk calculations, task ranking, allocation, and plan verification deterministic. Use model output as structured evidence for interpreting citizen text or photos.
- Preserve `predicted_risk`, `reported_incident`, and `verified_incident` throughout the workflow. A credible incident can require a response even when weather-based risk is low. Label mock infrastructure, resources, and scenarios as simulated. Identify distances and ETAs as estimates and show the routing method.
- The planner recommends assignments without mutating the fleet. Verification checks the proposal against the inputs. The operator's approve or reject action controls the simulated response. Keep a failed plan visible with its errors and disable approval.
- Keep the main demo usable offline with local fixtures, mock AI outputs, and Haversine-based routing. Put optional live calls behind existing configuration and keep real credentials out of the repo.
