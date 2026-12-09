"""Built-in stand-in for the FastAPI backend.

Used by api_client.py ONLY when the real backend is unreachable (or SARF_API_MODE=mock).
It returns the same JSON shapes as the agreed contract, so the dashboard code never knows the difference.
When the real backend is up, this file is never called. It is safe to delete after integration.

Everything here is simulated. State lives in this Python process (shared by all browser tabs, like a real
backend) and is cleared by reset().
"""
import math
import uuid
from datetime import datetime, timezone

MOCK_NAME = "dashboard_mock_backend"


class MockApiError(Exception):
    pass


# --------------------------------------------------------------------------- static demo data
_DISCLAIMER = "Mock data for demo purposes. Not an official municipal measurement."

_AREAS = [
    {"area": {"area_id": "smouha", "name_en": "Smouha / Victor Emmanuel Square",
              "name_ar": "سموحة / ميدان فيكتور عمانويل", "latitude": 31.2156, "longitude": 29.942,
              "aliases_ar": ["سموحة", "ميدان فيكتور عمانويل", "فيكتور عمانويل"]},
     "infrastructure": {"area_id": "smouha", "quality_score": 10.0, "drainage_capacity_class": "very_poor",
                        "known_bottlenecks": ["Low-lying junction", "Blocked storm drains (simulated)"],
                        "critical_facilities": [], "is_mock": True, "data_source": "mock", "disclaimer": _DISCLAIMER}},
    {"area": {"area_id": "sporting", "name_en": "Sporting Club Perimeter", "name_ar": "محيط نادي سبورتنج",
              "latitude": 31.2235, "longitude": 29.9362,
              "aliases_ar": ["نادي سبورتنج", "سبورتنج", "سبورتينج", "سور النادي"]},
     "infrastructure": {"area_id": "sporting", "quality_score": 75.0, "drainage_capacity_class": "good",
                        "known_bottlenecks": ["Club wall low point (simulated)"],
                        "critical_facilities": [], "is_mock": True, "data_source": "mock", "disclaimer": _DISCLAIMER}},
    {"area": {"area_id": "raml", "name_en": "Raml Children's Hospital Area", "name_ar": "منطقة مستشفى أطفال الرمل",
              "latitude": 31.2319, "longitude": 29.9575,
              "aliases_ar": ["مستشفى أطفال الرمل", "أطفال الرمل", "اطفال الرمل", "الرمل"]},
     "infrastructure": {"area_id": "raml", "quality_score": 55.0, "drainage_capacity_class": "fair",
                        "known_bottlenecks": ["Hospital access road (simulated)"],
                        "critical_facilities": ["Raml Children's Hospital"], "is_mock": True,
                        "data_source": "mock", "disclaimer": _DISCLAIMER}},
]

_SCENARIOS = {
    "default": {"smouha": 5.0, "sporting": 10.0, "raml": 2.0},
    "clear_sky": {"smouha": 0.3, "sporting": 0.4, "raml": 0.2},
    "severe_squall_contention": {"smouha": 16.0, "sporting": 18.0, "raml": 15.5},
}
_SCENARIO_TEXT = {
    "default": "Flagship demo: Smouha outranks Sporting despite less rain",
    "clear_sky": "All areas under 1 mm/h: low-rain override",
    "severe_squall_contention": "All areas critical: fleet contention",
}
_LIVE_FALLBACK = {"smouha": 0.3, "sporting": 0.3, "raml": 0.3}

_FLEET = [
    {"resource_id": "pump_01", "name": "Pump 01", "resource_type": "mobile_pump", "latitude": 31.2050, "longitude": 29.9500},
    {"resource_id": "pump_02", "name": "Pump 02", "resource_type": "mobile_pump", "latitude": 31.2250, "longitude": 29.9300},
    {"resource_id": "vehicle_01", "name": "Vehicle 01", "resource_type": "water_removal_vehicle",
     "latitude": 31.2120, "longitude": 29.9380},
]

# --------------------------------------------------------------------------- session state
_state = {"reports": [], "plan": None, "status": {}}


def _init_state():
    _state["reports"] = []
    _state["plan"] = None
    _state["status"] = {r["resource_id"]: "available" for r in _FLEET}


_init_state()


def _now():
    return datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0).isoformat()


# --------------------------------------------------------------------------- simple endpoints
def health():
    modes = {k: "stub_fallback" for k in
             ("risk_engine", "workflow_orchestrator", "citizen_report_agent", "vision_agent", "planning_agent")}
    return {"status": "ok", "mode": MOCK_NAME, "integration_modes": modes}


def areas():
    return [dict(a) for a in _AREAS]


def scenarios():
    return [{"scenario_id": k, "description": _SCENARIO_TEXT[k]} for k in _SCENARIOS]


def weather(scenario=None):
    values = _SCENARIOS.get(scenario) if scenario else None
    if scenario and values is None:
        raise MockApiError(f"GET /weather -> 404: unknown scenario '{scenario}'")
    live = values is None
    values = values or _LIVE_FALLBACK
    return {"areas": [{
        "area_id": aid, "max_precipitation_mm_3h": mm,
        "provider": "mock_fallback", "source_type": "forecast" if live else "demo_override",
        "forecast_timestamp": _now(),
        "fallback_reason": "Mock backend: no network forecast available" if live else None,
    } for aid, mm in values.items()]}


def resources():
    return [{**r, "status": _state["status"][r["resource_id"]], "is_mock": True} for r in _FLEET]


def reports():
    return list(_state["reports"])


# --------------------------------------------------------------------------- reports (Hofy stub)
_ALIASES = {a["area"]["area_id"]: a["area"]["aliases_ar"] for a in _AREAS}


def _match_area(text):
    for aid, aliases in _ALIASES.items():
        for al in aliases:
            if al in text:
                return aid, (1.0 if al == aliases[0] else 0.85)
    return None, 0.0


def submit_report(raw_text, image_b64=None, mime=None, *, area_hint=None):
    text = (raw_text or "").strip()
    if not text:
        raise MockApiError("POST /reports -> 422: raw_text is required")
    area_id, conf = _match_area(text)
    if area_id is None and area_hint is not None:
        area_id, conf = area_hint, 0.75
    blocked = any(w in text for w in ("مقطوع", "مش عارفة", "مش قادرة", "مش قادر", "مسدود"))
    if any(w in text for w in ("وسط", "خصر", "غرقانة")):
        depth, sev = "waist", "high"
    elif any(w in text for w in ("ركبة", "ركبه")):
        depth, sev = "knee", "high"
    elif any(w in text for w in ("كتير", "متجمعة", "وصلت")):
        depth, sev = "ankle", "moderate"
    else:
        depth, sev = "unknown", "low"
    if blocked and sev == "low":
        sev = "moderate"
    report_id = "rpt_" + uuid.uuid4().hex[:8]
    review = area_id is None or conf < 0.9
    name = next((a["area"]["name_en"] for a in _AREAS if a["area"]["area_id"] == area_id), "unknown area")
    report = {
        "report_id": report_id, "raw_text": text, "area_id": area_id, "severity_estimate": sev,
        "road_blocked": blocked, "water_depth_category": depth,
        "summary_en": f"Citizen reports {depth if depth != 'unknown' else 'unspecified'} water near {name}"
                      + (", road blocked." if blocked else "."),
        "needs_human_review": review, "status": "reported_incident",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    vision = None
    if image_b64:
        vision = {"report_id": report_id, "area_id": area_id, "water_visible": True, "confidence": 0.78,
                  "severity_estimate": sev, "evidence": "Mock vision result: standing water visible on road surface.",
                  "needs_human_review": True, "resulting_status": "reported_incident"}
    item = {"report": report, "vision_assessment": vision,
            "location_match": {"matched": area_id is not None, "confidence": conf, "method": "alias_dictionary"},
            "used_stub": True}
    _state["reports"].append(item)
    return item


# --------------------------------------------------------------------------- risk (Esraa stub)
def _rain_score(mm):
    for limit, score in ((1, 0), (3, 20), (7, 45), (15, 75)):
        if mm < limit:
            return score
    return 100


def _rain_label(mm):
    return ("no significant", "light", "moderate", "heavy", "very heavy")[
        sum(mm >= m for m in (1, 3, 7, 15))]


def _risk(area, mm):
    inf = area["infrastructure"]
    q, sr = inf["quality_score"], _rain_score(mm)
    raw = 0.55 * sr + 0.45 * (100 - q)
    score = 0.0 if mm < 1 else round(raw, 2)
    sev = "Low" if mm < 1 or score < 35 else "Moderate" if score < 65 else "Critical"
    bonus = 10.0 if (inf["critical_facilities"] and mm >= 1) else 0.0
    return {
        "area_id": area["area"]["area_id"], "risk_score": score, "severity": sev, "rainfall_score": sr,
        "infrastructure_quality_score": q, "max_precipitation_mm_3h": mm,
        "explanation": f"{_rain_label(mm).capitalize()} rain ({mm:.1f} mm/h, rainfall score {sr}) combined with "
                       f"{inf['drainage_capacity_class'].replace('_', ' ')} drainage ({q:.0f}/100) gives R = {score:.2f}.",
        "critical_facilities": inf["critical_facilities"], "exposure_bonus": bonus,
        "recommended_priority_score": round(score + bonus, 2),
    }


# --------------------------------------------------------------------------- planning (Gamal stub)
def _haversine(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


_REPORT_BASE = {"low": 30, "moderate": 50, "high": 70, "critical": 85}


def _build_tasks(preds):
    tasks = {}
    for p in preds:
        if p["severity"] == "Critical":
            tasks[p["area_id"]] = {"task_id": f"task_{p['area_id']}_risk", "area_id": p["area_id"],
                                   "origin_type": "area_risk", "severity": "Critical",
                                   "priority_score": p["recommended_priority_score"], "road_blocked": False}
    for it in _state["reports"]:
        r = it["report"]
        if not r["area_id"]:
            continue
        prio = _REPORT_BASE.get(r["severity_estimate"], 40) + (10 if r["road_blocked"] else 0)
        cur = tasks.get(r["area_id"])
        if cur is None or prio > cur["priority_score"]:
            tasks[r["area_id"]] = {"task_id": f"task_{r['area_id']}_report", "area_id": r["area_id"],
                                   "origin_type": "citizen_report", "severity": r["severity_estimate"].capitalize(),
                                   "priority_score": float(prio), "road_blocked": r["road_blocked"]}
    return sorted(tasks.values(), key=lambda t: -t["priority_score"])


def _compatible(res, task):
    if res["resource_type"] == "mobile_pump":
        return True
    return task["origin_type"] == "citizen_report" and task["road_blocked"]


def _plan(preds):
    area_xy = {a["area"]["area_id"]: (a["area"]["latitude"], a["area"]["longitude"]) for a in _AREAS}
    free = {r["resource_id"]: r for r in resources() if r["status"] == "available"}
    tasks, assignments, unassigned = _build_tasks(preds), [], []
    for t in tasks:
        lat, lon = area_xy[t["area_id"]]
        options = sorted(((_haversine(r["latitude"], r["longitude"], lat, lon), rid)
                          for rid, r in free.items() if _compatible(r, t)))
        if not options:
            unassigned.append({"task_id": t["task_id"], "area_id": t["area_id"],
                               "reason": "No compatible unit is free."})
            continue
        dist, rid = options[0]
        del free[rid]
        assignments.append({"task_id": t["task_id"], "resource_id": rid, "area_id": t["area_id"],
                            "distance_km": round(dist, 2), "estimated_eta_minutes": round(dist / 30 * 60 + 3, 1),
                            "routing_method": "haversine",
                            "rationale": f"Nearest compatible available unit ({dist:.2f} km) for a "
                                         f"{t['origin_type'].replace('_', ' ')} task, priority {t['priority_score']:.0f}."})
    # independent verification (same checks as spec section 6.9)
    errors, seen = [], set()
    known = {r["resource_id"]: r for r in resources()}
    for a in assignments:
        r = known.get(a["resource_id"])
        if r is None:
            errors.append(f"Unknown resource {a['resource_id']}")
        elif r["status"] != "available":
            errors.append(f"{a['resource_id']} is not available")
        if a["resource_id"] in seen:
            errors.append(f"{a['resource_id']} assigned more than once")
        seen.add(a["resource_id"])
        if a["area_id"] not in area_xy:
            errors.append(f"Invalid area {a['area_id']}")
    return {
        "plan_id": "plan_" + uuid.uuid4().hex[:8], "approval_status": "pending_approval",
        "verification_passed": not errors, "verification_errors": errors,
        "summary": f"{len(assignments)} assignment(s) proposed, {len(unassigned)} task(s) unassigned (simulated).",
        "tasks_considered": [{k: t[k] for k in ("task_id", "area_id", "origin_type", "severity", "priority_score")}
                             for t in tasks],
        "assignments": assignments, "unassigned_tasks": unassigned,
    }


# --------------------------------------------------------------------------- operations
def assess(scenario="default"):
    w = weather(scenario)
    by_area = {x["area_id"]: x["max_precipitation_mm_3h"] for x in w["areas"]}
    preds = [_risk(a, by_area[a["area"]["area_id"]]) for a in _AREAS]
    plan = _plan(preds)
    _state["plan"] = plan
    logs = [{"agent_name": "weather_risk_agent", "stage": "risk_assessment",
             "message": f"Scored {len(preds)} areas; {sum(p['severity'] == 'Critical' for p in preds)} critical."}]
    if _state["reports"]:
        logs.append({"agent_name": "citizen_report_agent", "stage": "report_extraction",
                     "message": f"{len(_state['reports'])} report(s) processed."})
        n_img = sum(1 for it in _state["reports"] if it["vision_assessment"])
        if n_img:
            logs.append({"agent_name": "vision_agent", "stage": "image_assessment",
                         "message": f"{n_img} photo assessment(s) attached."})
    logs.append({"agent_name": "planning_agent", "stage": "resource_allocation", "message": plan["summary"]})
    logs.append({"agent_name": "verify_plan", "stage": "verification",
                 "message": "Passed" if plan["verification_passed"] else "Failed: " + "; ".join(plan["verification_errors"])})
    return {"weather_result": {"predictions": preds}, "planning_result": plan, "agent_logs": logs,
            "errors": [], "used_stub_components": [MOCK_NAME]}


def latest_plan():
    if not _state["plan"]:
        raise MockApiError("GET /operations/plans/latest -> 404: no plan yet")
    return _state["plan"]


def decide(plan_id, decision):
    plan = _state["plan"]
    if not plan or plan["plan_id"] != plan_id:
        raise MockApiError(f"POST /operations/plans/{plan_id}/decision -> 404: plan not found")
    if decision not in ("approved", "rejected"):
        raise MockApiError("POST decision -> 422: decision must be approved or rejected")
    if plan["approval_status"] != "pending_approval":
        raise MockApiError("POST decision -> 409: plan already decided")
    if decision == "approved" and not plan["verification_passed"]:
        raise MockApiError("POST decision -> 422: verification failed, plan cannot be approved")
    plan["approval_status"] = decision
    if decision == "approved":
        for a in plan["assignments"]:
            _state["status"][a["resource_id"]] = "assigned"
    return plan


def reset():
    _init_state()
    return {"status": "reset"}
