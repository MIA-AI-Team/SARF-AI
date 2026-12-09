# SARF AI — Autonomous Urban Flood Management System

**SARF AI** is a 2-day hackathon multi-agent urban flood assessment and emergency resource allocation system piloted on three micro-areas in eastern/central **Alexandria, Egypt**: **Smouha** (Victor Emmanuel Square), **Sporting** (Sporting Club Perimeter), and **Raml** (Raml Children's Hospital Area).

### End-to-End Flow
- **Weather & Infrastructure Fusion:** Combines live Open-Meteo 3-hour precipitation forecasts (with named demo overrides and automatic offline fallback) with calibrated mock drainage profiles to prove infrastructure drives flood urgency.
- **Multimodal Citizen Inputs:** Accepts Egyptian Arabic flood reports and optional flood photos via JSON (`base64`) or `multipart/form-data`, grounded to pilot zones using an offline Arabic/English alias dictionary.
- **Parallel Specialist Agents:** Shares a parallel-safe LangGraph state (`SARFGraphState`) across the `Weather & Risk Agent`, `Citizen Report Agent`, and `Vision Agent` with disjoint output keys and `operator.add` reducers.
- **Deterministic Allocation & Human-in-the-Loop Approval:** Generates verified dispatch plans for a 3-unit mock fleet (`pump_01`, `pump_02`, `vehicle_01`) and enforces a deterministic verification gate before operator **Approve / Reject** in Streamlit.

---

## What’s Included in This Branch (Real vs. Mock vs. Plug-In Stubs)

| Layer / Component | Status | Details |
| :--- | :--- | :--- |
| FastAPI app, CORS (localhost:8501) and /api/v1 aliases | **Implemented** | See /health and the offline test suite. |
| All 9 shared Pydantic v2 schemas & LangGraph `SARFGraphState` | **Real (Live)** | `backend/app/schemas/` — Python 3.10 compatible |
| Open-Meteo 3-hour precipitation service + automatic offline fallback | **Real (Live)** | `backend/app/services/weather_service.py` |
| Pilot area registry, Arabic alias matcher, Haversine & optional OSRM | **Real (Live)** | `backend/app/services/map_service.py` (no external geocoder) |
| In-memory demo session store & one-click reset | **Real (Live)** | `backend/app/services/state_store.py` (`POST /operations/reset`) |
| Areas, drainage profiles, 3-unit fleet, demo scenarios & rainfall samples | **Mock Data** | `data/mock/*.json` & `data/samples/rainfall_samples.json` — every infrastructure & resource record carries `is_mock: true`, `data_source`, and `disclaimer` |
| Risk engine & LangGraph workflow | **Implemented** | Computes susceptibility and orchestrates report and photo evidence, planning, and verification. |
| Citizen Report & Vision Gemini agents | **Implemented** | Uses Gemini when configured. Offline text is marked for human review and photo evidence stays unverified. |
| Resource allocator & verifier | **Implemented** | Ranks tasks, allocates compatible mock resources, and blocks invalid approvals. |
| Streamlit operations dashboard | **Implemented** | Connects to the local FastAPI service or a labelled built-in simulation. |

---

## Quickstart

### 1. Environment Setup
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### 2. Run the FastAPI Server
```bash
uvicorn backend.app.main:app --reload --port 8000
```
- Interactive Swagger UI: `http://127.0.0.1:8000/docs`
- Health & live/stub status: `http://127.0.0.1:8000/health`

### 3. Run the dashboard

From a second terminal in the same environment:

```bash
cd dashboard
streamlit run app.py
```

Set `SARF_API_MODE=live` in the environment to require FastAPI for the demo. In the example `.env` file, set `GEMINI_API_KEY` with your own Gemini credential to enable live text and photo analysis. The default `GEMINI_MODEL` is `gemini-3.8-flash`.

### 4. Run the test suite
```bash
# Offline acceptance suite
pytest -v -m "not live"

# Live Open-Meteo network smoke test (1 test)
pytest -v -m "live"

# Full test suite
pytest -v
```

---

## API Endpoints & Demo Scenarios Reference

All routes are served at the root path and mirrored under `/api/v1/...`.

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Service status, loaded area/resource counts, and `integration_modes` (`live_module` vs. `stub_fallback`) |
| `GET` | `/areas` | All 3 pilot areas paired with mock drainage profiles (`is_mock: true`) |
| `GET` | `/areas/{area_id}` | Single pilot area + infrastructure profile (`smouha`, `sporting`, `raml`) |
| `POST` | `/areas/match-location` | Normalize & match Egyptian Arabic or English text to a pilot area |
| `GET` | `/weather` | 3-hour precipitation for all 3 areas (`?scenario=...`, `?force_offline=true`) |
| `GET` | `/weather/scenarios` | List available named demo scenarios |
| `GET` | `/weather/{area_id}` | 3-hour precipitation snapshot for one area |
| `POST` | `/reports` | Primary JSON citizen report intake (`raw_text` + optional `image_base64` / `image_mime_type`) |
| `POST` | `/reports/upload` | `multipart/form-data` convenience wrapper converting file uploads into `CitizenReportCreate` |
| `GET` | `/reports` | List session reports (filterable by `?area_id=` and `?status=`) |
| `GET` | `/operations/resources` | Current session statuses for `pump_01`, `pump_02`, and `vehicle_01` |
| `POST` | `/operations/assess` | Run end-to-end risk assessment, task planning, and verification (`{"scenario": "default"}`) |
| `GET` | `/operations/plans/latest` | Fetch the most recently generated `FinalResponsePlan` |
| `POST` | `/operations/plans/{plan_id}/decision` | Operator `approved` / `rejected` gate (blocks approval with `422` if `verification_passed` is `false`; marks assigned units `assigned` on approval) |
| `POST` | `/operations/reset` | Clear session reports/plans and restore all 3 mock units to `available` |

### Risk Formula & Demo Scenarios
Area susceptibility follows the deterministic fusion formula:

```text
R = 0.55 * S_r + 0.45 * (100 - Q_i)
```
where `S_r` maps max 3-hour precipitation (`<1 -> 0`, `1–<3 -> 20`, `3–<7 -> 45`, `7–<15 -> 75`, `>=15 -> 100`), severity thresholds are `0–34 Low`, `35–64 Moderate`, `65–100 Critical`, and `< 1 mm/h` forces `Low` risk.

- **`default` (Flagship Demo):** Smouha (`5.0 mm/h`, `Q_i=10` → **`65.25 Critical`**) outranks Sporting (`10.0 mm/h`, `Q_i=75` → **`52.50 Moderate`**) and Raml (`2.0 mm/h`, `Q_i=55` → **`31.25 Low`**).
- **`clear_sky`:** All areas `< 1.0 mm/h` — verifies the low-rainfall `Low` override rule on Smouha.
- **`severe_squall_contention`:** Heavy rainfall pushes all 3 areas to `Critical` (`16.0`, `18.0`, `15.5 mm/h`) to test greedy fleet contention across `pump_01`, `pump_02`, and `vehicle_01`.

---

## Repository Structure

```text
SARF-AI/
├── .env.example
├── .gitignore
├── pytest.ini
├── README.md
├── requirements.txt
├── backend/
│   ├── __init__.py
│   └── app/
│       ├── __init__.py
│       ├── config.py
│       ├── main.py
│       ├── agents/                
│       ├── api/
│       │   ├── __init__.py
│       │   ├── areas.py
│       │   ├── deps.py            # Auto-discovery DI hooks & stubs
│       │   ├── operations.py
│       │   ├── reports.py
│       │   └── weather.py
│       ├── core/                  
│       ├── graph/                 
│       ├── planning/              
│       │   ├── __init__.py
│       │   ├── _base.py
│       │   ├── area.py
│       │   ├── graph_state.py
│       │   ├── infrastructure.py
│       │   ├── plan.py
│       │   ├── report.py
│       │   ├── resource.py
│       │   ├── risk.py
│       │   ├── vision.py
│       │   └── weather.py
│       └── services/
│           ├── __init__.py
│           ├── data_loader.py
│           ├── map_service.py
│           ├── state_store.py
│           └── weather_service.py
├── dashboard/                    
│   ├── assets/
│   └── components/
├── data/
│   ├── mock/
│   │   ├── areas.json
│   │   ├── demo_scenarios.json
│   │   ├── infrastructure.json
│   │   └── resources.json
│   └── samples/
│       └── rainfall_samples.json
└── tests/
    ├── test_api.py
    ├── test_schemas.py
    └── test_services.py
```
