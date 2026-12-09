# SARF AI Operations Dashboard

Streamlit operations center for SARF AI. It shows flood risk for the three Alexandria pilot areas, takes citizen reports (Egyptian Arabic text plus an optional photo), displays the proposed emergency response plan, and lets an operator approve or reject it.

The dashboard contains **no business logic**. It does not calculate the official risk score, extract report details, or allocate resources. It calls the FastAPI backend and renders what comes back. If your module returns the right fields (see [Section 4](#4-what-each-teammates-module-must-return)), the dashboard shows it with no dashboard code changes.

---

## 1. Run it

The backend is **optional**. With no API running, the dashboard uses the built-in `mock_backend.py` (same response shapes as the contract below) and shows a blue "built-in mock backend" banner. When the real FastAPI backend is running on port 8000, the dashboard detects it by itself (re-checked every 5 seconds) and uses it. No code change is needed on merge.

```bash

dashboard (must be run from inside dashboard/)
cd dashboard
pip install -r ../requirements.txt
streamlit run app.py
```

Open `http://localhost:8501`.

For the real demo, start with `SARF_API_MODE=live` so a dead backend shows an error instead of silently falling back to mock data.

### Tests

```bash
# from repo root; forces the built-in mock backend and turns OSRM off, so no backend, keys or network are needed
pytest tests/test_dashboard.py
```

The smoke test loads the page, runs an assessment, approves and rejects a plan, resets, submits a photo report (vision card), checks the infrastructure callout, and tests `routing.py` with a mocked OSRM.

| Setting | How | Default |
| :--- | :--- | :--- |
| Backend address | environment variable `SARF_API_URL` | `http://127.0.0.1:8000` |
| Backend selection | environment variable `SARF_API_MODE`: `auto` (real API if it answers `/health`, else mock), `live` (real API only, errors are shown), `mock` (always mock) | `auto` |
| OSRM server | environment variable `OSRM_BASE_URL` | `https://router.project-osrm.org` (public demo server, fair use only) |
| OSRM on/off | `OSRM_ENABLED` (`true`/`false`): `false` always draws straight lines (offline demos, tests) | `false` |
| OSRM timeout | `OSRM_TIMEOUT_SECONDS` | `2.5` |
| `.env` | The dashboard reads the same `.env` as the backend (repo root, then `dashboard/`). Real environment variables win over `.env`. | none |
| Theme | `dashboard/.streamlit/config.toml` (light theme) | Only read when Streamlit is started from inside `dashboard/` |

The backend CORS allows `http://localhost:8501`. If you run Streamlit on another port, add it to the backend CORS settings.

### Verify the connection

```bash
cd dashboard
python probe_api.py
```

This calls every endpoint the dashboard uses once and writes the real responses to `probe_output.json`. Run it after any backend change. If a line says `FAIL`, the error text shows what the endpoint expects. `probe_output.json` is also the best way to share exact response shapes with the dashboard owner.

---

## 2. How the dashboard works

### 2.1 Files

```
dashboard/
├── app.py                    # Page layout, sidebar, session state, button callbacks
├── api_client.py             # One function per backend endpoint. Real API, or mock_backend if it is down.
├── routing.py                # Optional OSRM road routes for the map (display only, falls back to straight lines)
├── mock_backend.py           # In-process stand-in for the whole backend. Safe to delete after integration.
├── data_source.py            # Reads areas/weather/resources/scenarios into dashboard dicts
├── probe_api.py              # Calls every endpoint once, saves probe_output.json
├── requirements.txt
├── .streamlit/config.toml    # Light theme
└── components/
    ├── risk_cards.py         # The three area cards (severity, score, rain vs drainage bar, response priority)
    ├── map_view.py           # OpenStreetMap: areas, report pins, units, assignment routes (OSRM or straight line)
    ├── report_input.py       # Arabic report form, received reports, photo assessment card
    ├── response_plan.py      # Verification, assignments, unassigned tasks, Approve/Reject
    └── agent_activity.py     # Backend module status + agent logs from the latest run
```

### 2.2 Data flow

```
Sidebar: scenario (or live forecast)
        │
        ▼
GET /areas + GET /weather?scenario=...  ──►  area cards (preview risk, same formula)
        │
        ▼  user presses "Run assessment"
POST /operations/assess {"scenario": ...}
        │
        ├─ weather_result.predictions  ──►  area cards (official risk replaces preview)
        ├─ planning_result             ──►  Response plan tab, map lines, "Plan" box
        └─ agent_logs / errors / used_stub_components  ──►  Agent activity tab

User sends a report  ──►  POST /reports  ──►  assessment is re-run automatically
User presses Approve/Reject  ──►  POST /operations/plans/{plan_id}/decision
User presses Reset demo  ──►  POST /operations/reset
```

### 2.3 Rules the dashboard follows

- **The backend is the source of truth.** Reports, resources, and plans are fetched from the API on every page refresh. Nothing important is stored only in the browser.
- **Preview risk vs official risk.** Before the first assessment, `data_source.calc_risk()` computes a preview with the agreed formula (`R = 0.55·S_r + 0.45·(100 − Q_i)`, below 1 mm/h forces Low) so the cards are not empty. As soon as an assessment run exists for the current scenario, the cards use `weather_result.predictions` from the backend instead. When the real risk engine lands, the cards show its numbers automatically.
- **Runs are tied to a scenario.** The dashboard stores the last run together with the scenario it was run for. If you change the scenario in the sidebar, the old run and plan are hidden until you press **Run assessment** again.
- **Sending a report re-runs the assessment** so the plan includes the new report.
- **Plan decisions are per plan.** Approve/Reject applies to the whole plan, not individual assignments, matching the backend API. Buttons are disabled if `verification_passed` is false or `approval_status` is not `pending_approval`.
- **Infrastructure callout.** When the riskiest area has less rain than the rainiest area, a note under the cards says so (computed from the current numbers, nothing hardcoded). It is the demo's key moment: infrastructure, not rainfall alone, decides severity.
- **Response priority.** If the backend returns `recommended_priority_score`, the area card shows it with the exposure bonus and the critical facilities behind it. It is what the planner ranks by and is separate from the risk score, which stays `R = 0.55·S_r + 0.45·(100 − Q_i)`.
- **Map routes.** Each assignment line is an OSRM road route when OSRM answers (solid, tooltip shows km and minutes), otherwise a dashed straight line. This is map-only: the distances and ETAs on the plan cards always come from the backend. Failures are remembered for 30 s so an offline venue does not slow the page.
- **Mock data is labeled.** A banner states that infrastructure, resources, and demo rainfall are simulated. When `used_stub_components` is non-empty, the dashboard also lists which modules are placeholders.
- **Caching.** Areas and weather are cached for 60 seconds per scenario (`@st.cache_data(ttl=60)`). Reports, resources, and health are fetched fresh on every rerun.

### 2.4 Session state keys

| Key | Meaning |
| :--- | :--- |
| `run` | Full response of the last `POST /operations/assess` |
| `run_key` | The scenario that run was made for (`"__none__"` if no run) |
| `cur_scenario` | Scenario currently selected in the sidebar (`None` = live forecast) |
| `notice` | Last error message shown as a warning at the top |
| `draft`, `sample_i` | Report text box content and sample-report rotation |

---

## 3. API contract the dashboard depends on

These are the exact fields the dashboard reads, taken from real responses (`probe_output.json`). Extra fields are ignored. **Renaming or removing a field listed here breaks the dashboard.**

### `GET /health`
Reads `integration_modes` (a dict of module name to `"live_module"` or `"stub_fallback"`). If the call fails, the dashboard shows a red "Backend unreachable" banner.

### `GET /areas`
List of `{ "area": {...}, "infrastructure": {...} }`.

| Field | Used for |
| :--- | :--- |
| `area.area_id`, `area.name_en`, `area.name_ar` | Identification, card titles |
| `area.latitude`, `area.longitude` | Map position |
| `area.aliases_ar` | First alias is appended to a report when the user picks a location manually |
| `infrastructure.quality_score` | Preview risk calculation and card |
| `infrastructure.drainage_capacity_class` | Card text (`very_poor` is shown as "Very poor") |
| `infrastructure.known_bottlenecks`, `infrastructure.disclaimer` | Loaded, available for display |

### `GET /weather?scenario=<id>` (omit `scenario` for the live forecast)
Reads `areas[]`:

| Field | Used for |
| :--- | :--- |
| `area_id` | Matching to the area |
| `max_precipitation_mm_3h` | Rainfall value shown on the card (mm/h) |
| `provider`, `source_type` | Sidebar caption ("open-meteo (forecast)", "mock_fallback (demo_override)") |
| `forecast_timestamp` | Sidebar caption |
| `fallback_reason` | If set, a warning appears in the sidebar |

### `GET /weather/scenarios`
List of objects. The dashboard reads `scenario_id` for the dropdown. If the call fails or returns nothing usable, it falls back to `default`, `clear_sky`, `severe_squall_contention`.

### `GET /operations/resources`
List of units. Reads `resource_id`, `name`, `resource_type` (the map uses an icon for any type containing `pump`), `status` (`available` / `assigned`), `latitude`, `longitude`. If the response cannot be parsed, the dashboard falls back to a built-in fleet.

### `POST /reports`
Request body: `{"raw_text": str, "image_base64": str | null, "image_mime_type": str | null}`. The dashboard base64-encodes the uploaded file and sends the browser's MIME type.

Response (and each item of `GET /reports`):

```json
{
  "report": { "report_id", "raw_text", "area_id", "severity_estimate", "road_blocked",
              "water_depth_category", "summary_en", "needs_human_review", "status", ... },
  "vision_assessment": null,
  "location_match": { "matched", "confidence", ... },
  "used_stub": true
}
```

The dashboard shows `raw_text`, the area (from `report.area_id`), `location_match.confidence`, `severity_estimate`, `road_blocked`, `water_depth_category`, `summary_en`, `status`, and a review warning when `needs_human_review` is true. `report.area_id` may be `null`; the dashboard then asks the user to choose a location. `vision_assessment`, when not null, is shown as a card (water visible, confidence, severity, evidence, review warning) with the raw JSON underneath. The card accepts several field-name aliases; see [4.2](#42-hofy-citizen-report-and-vision-agents).

### `POST /operations/assess`
Request body: `{"scenario": "<id>"}` or `{"scenario": null}` for the live forecast. (`null` has not been verified against the backend; if it fails, the dashboard shows the error and demo scenarios still work.)

Response fields read:

| Field | Used for |
| :--- | :--- |
| `weather_result.predictions[]` | `area_id`, `risk_score`, `severity`, `rainfall_score`, `infrastructure_quality_score` → area cards. Optional: `recommended_priority_score`, `exposure_bonus`, `critical_facilities` → response priority line |
| `planning_result` | The plan (below) |
| `agent_logs[]` | `agent_name`, `stage`, `message` → Agent activity tab |
| `errors[]` | Shown as errors in Agent activity |
| `used_stub_components[]` | Placeholder note under the banner |

### Plan object (`planning_result`, `GET /operations/plans/latest`, and the decision response)

| Field | Used for |
| :--- | :--- |
| `plan_id` | Decision URL |
| `approval_status` | `pending_approval`, `approved`, `rejected` |
| `verification_passed`, `verification_errors[]` | Verification block; gates the Approve/Reject buttons |
| `summary` | Caption under the plan status |
| `tasks_considered[]` | `task_id`, `origin_type`, `severity`, `priority_score` → shown on each assignment card |
| `assignments[]` | `task_id`, `resource_id`, `area_id`, `distance_km`, `estimated_eta_minutes`, `routing_method`, `rationale` |
| `unassigned_tasks[]` | Each item is shown as a warning. A dict with `task_id` (and optionally `reason`) or a plain string are both accepted. |

### `POST /operations/plans/{plan_id}/decision`
Request body: `{"decision": "approved" | "rejected"}`. Response: the updated plan object. The dashboard replaces its stored plan with the response. A `422` (verification failed) is shown as a warning message.

### `POST /operations/reset`
Clears reports and plans and frees all units. The dashboard also clears its stored run.

---

## 4. What each teammate's module must return

The dashboard reads backend responses, so teammates integrate by returning the fields above from their module. Nothing changes in `dashboard/` as long as the fields stay the same.

### 4.1 Esraa: risk engine and workflow

- `weather_result.predictions[]` must include, per area: `area_id`, `risk_score`, `severity` (`Low` / `Moderate` / `Critical`), `rainfall_score`, `infrastructure_quality_score`.
- The area cards draw a bar splitting the score into a rainfall part (`0.55 × rainfall_score`) and a drainage-weakness part (`0.45 × (100 − infrastructure_quality_score)`). If you change the weights, update `risks_from_run()` in `data_source.py` so the bar matches.
- Optional `recommended_priority_score`, `exposure_bonus` and `critical_facilities` (list of names or objects with `name_en`/`name`) on each prediction are shown as "Response priority 75 (+10 exposure: ...)". The line only appears when the bonus is above zero or the priority differs from the risk score.
- `agent_logs[]` entries need `agent_name`, `stage`, `message`. Known names get friendly labels (`weather_risk_agent`, `citizen_report_agent`, `vision_agent`, `planning_agent`); other names are shown as-is. Add labels in `components/agent_activity.py` (`NAMES`).
- Put real failures in `errors[]`; they are shown in red.
- Leave stub names out of `used_stub_components` once the real module is bound.

### 4.2 Hofy: citizen report and vision agents

- Report fields the dashboard displays: `area_id`, `severity_estimate`, `road_blocked`, `water_depth_category`, `summary_en`, `needs_human_review`, `status`. Set `area_id` to `null` when the location cannot be matched.
- Vision output: the photo card reads the first matching field of each group below. Use these names, or an alias, and nothing in `dashboard/` changes. Anything else still appears in the "Raw model output" expander.

  | Shown as | Accepted fields |
  | :--- | :--- |
  | Water visible | `water_visible`, `water_detected`, `water_present`, `water_accumulation_detected`, `flooding_visible` |
  | Confidence (0 to 1) | `confidence`, `confidence_score` |
  | Severity | `visual_severity`, `estimated_depth_category`, `severity_estimate`, `severity`, `water_severity`, `water_depth_category`, `depth_category` |
  | Evidence text | `scene_summary_en`, `evidence`, `evidence_text`, `explanation`, `rationale`, `summary_en` |
  | Review warning | `photo_plausibility == "uncertain"`, `needs_human_review`, `uncertain` |
- Photos arrive as `image_base64` with `image_mime_type` (`image/jpeg` or `image/png`).

### 4.3 Gamal: allocator and verifier

- Return the plan object in Section 3. Keep `approval_status` as `pending_approval` when you create a plan.
- Set `verification_passed` to `false` and fill `verification_errors` whenever a check fails. The dashboard disables Approve and allows the operator to reject a failed proposal.
- `unassigned_tasks[]` should preferably be objects with `task_id` and `reason`. The dashboard will show the reason next to the area name.
- Each `assignment` needs a `resource_id` that exists in `/operations/resources`, otherwise the unit name shows as the raw id.
- `routing_method` and `rationale` are displayed on each assignment card.

### 4.4 Hana: backend

- Keep the response shapes in Section 3 stable. If a field must change, post it to the team first and update this document.
- New demo scenarios appear in the sidebar dropdown automatically if they are listed in `/weather/scenarios` with a `scenario_id`.
- `/operations/resources` should keep `status` values `available` and `assigned`.

---

## 5. Common changes

| I want to... | Change this |
| :--- | :--- |
| Point the dashboard at another server | Set `SARF_API_URL` |
| Add a new field to the report card | `components/report_input.py` (the block that prints `r['...']`) |
| Add or rename a vision field | `_vision_card()` in `components/report_input.py` |
| Change or disable OSRM routes | `routing.py`, or set `OSRM_ENABLED` / `OSRM_BASE_URL` / `OSRM_TIMEOUT_SECONDS` |
| Change risk colors | `COLORS` in `components/risk_cards.py` and `components/map_view.py` |
| Change the page styling | The `<style>` block at the top of `app.py` |
| Add an API call | Add a function to `api_client.py`, then call it from a component or callback |
| Add a new tab | Add it to the `st.tabs([...])` line in `app.py` and write a `render()` in `components/` |

---

## 6. Troubleshooting

| Symptom | Likely cause |
| :--- | :--- |
| Red banner "Backend unreachable" | Backend not running, or wrong `SARF_API_URL` |
| The dashboard reports that the backend is unreachable | Same as above; the page shows sample areas only |
| Cards all Low, rainfall around 0.3 mm/h | You are on the live forecast and it is dry. Switch to a demo scenario. |
| "Plan" box says "Not run" after changing the scenario | Expected. Press **Run assessment** again. |
| Approve/Reject greyed out | Plan already decided, or verification failed. Press **Reset demo**, then run again. |
| "Assessment failed: ... 422" | The backend rejected the request body. Check `probe_api.py` output. |
| Text hard to read, dark top bar | Streamlit theme not applied. Start Streamlit from inside `dashboard/`, or choose Light in the Streamlit settings menu. |
| Map lines are dashed, not solid | `OSRM_ENABLED` is not `true`, or OSRM is unreachable (offline, blocked, or timed out). Expected on venue Wi-Fi that blocks it; the plan itself is unaffected |
| Photo card shows "Unknown" or "n/a" | The agent's field names are not in the accepted list in 4.2. Add the alias in `_vision_card()` |
| Unit names show as ids like `pump_01` | `/operations/resources` could not be parsed, or the assignment's `resource_id` is not in the fleet |

---

## 7. Testing without a backend

The dashboard can be tested with Streamlit's headless test runner by replacing `api_client` functions with recorded responses from `probe_output.json`:

```python
import json, api_client
from streamlit.testing.v1 import AppTest

D = json.load(open("probe_output.json", encoding="utf-8"))
api_client.health = lambda: D["health"]
api_client.areas = lambda: D["areas"]
api_client.weather = lambda sc=None: D["weather_default"]
api_client.scenarios = lambda: D["weather_scenarios"]
api_client.resources = lambda: D["operations_resources"]
api_client.reports = lambda: [D["post_report"]]
api_client.submit_report = lambda *a, **k: D["post_report"]
api_client.assess = lambda sc=None: D["assess_default"]
api_client.decide = lambda pid, d: D["decision_approved"]
api_client.reset = lambda: {"status": "reset"}

at = AppTest.from_file("app.py", default_timeout=30).run()
assert not at.exception
```

Button labels you can click in a test: `Run assessment`, `Use a sample report`, `Send report`, `Approve plan`, `Reject plan`, `Reset demo`.

---

## 8. Known limitations

- `mock_backend.py` is a simulation written from the contract, not from the teammates' code. Its scores follow the agreed formula, but its allocator and report parser are simple stand-ins, so exact outputs (who gets which unit, severity wording) will differ from the real modules.
- Depending on which branches are merged, risk, report extraction, vision or planning may still be placeholder stubs on the backend. The Agent activity tab and the `used_stub_components` note show which.
- Map routes use the public OSRM demo server, which is fair-use and best-effort. They are drawn only for plans that are pending approval or approved. Route length and time on the map are not the plan's ETAs.
- `{"scenario": null}` (live forecast assessment) depends on the backend accepting null.
- Vision field names are matched by alias (see 4.2), so a new name needs one line in `_vision_card()`.
- Area and unit coordinates are approximate demo points, not surveyed flood locations.
- All infrastructure and fleet data is simulated and must not be presented as official municipal data.
