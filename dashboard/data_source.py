"""Dashboard data layer: reads  API (shapes confirmed from probe_output.json).
Risk cards use the API's own risk scores once an assessment has run; calc_risk() is only a preview
(same formula) so cards show something before the first run."""
import api_client

AREAS = [
    {"area_id": "smouha", "name_en": "Smouha / Victor Emmanuel Square", "name_ar": "سموحة / ميدان فيكتور عمانويل",
     "lat": 31.2156, "lon": 29.942, "infra_quality": 10.0, "drainage": "Very poor", "rain_mm_h": 5.0},
    {"area_id": "sporting", "name_en": "Sporting Club Perimeter", "name_ar": "محيط نادي سبورتنج",
     "lat": 31.2235, "lon": 29.9362, "infra_quality": 75.0, "drainage": "Good", "rain_mm_h": 10.0},
    {"area_id": "raml", "name_en": "Raml Children's Hospital Area", "name_ar": "منطقة مستشفى أطفال الرمل",
     "lat": 31.2319, "lon": 29.9575, "infra_quality": 55.0, "drainage": "Fair", "rain_mm_h": 2.0},
]
RESOURCES = [
    {"resource_id": "pump_01", "name": "Pump 01", "type": "mobile_pump", "lat": 31.2050, "lon": 29.9500, "status": "available"},
    {"resource_id": "pump_02", "name": "Pump 02", "type": "mobile_pump", "lat": 31.2250, "lon": 29.9300, "status": "available"},
    {"resource_id": "vehicle_01", "name": "Vehicle 01", "type": "water_removal_vehicle", "lat": 31.2120, "lon": 29.9380, "status": "available"},
]
DEFAULT_SCENARIOS = ["default", "clear_sky", "severe_squall_contention"]



def load_areas(scenario=None):
    """Returns (areas, source_label). scenario=None means the live Open-Meteo forecast."""
    try:
        raw = api_client.areas()
        weather = {w["area_id"]: w for w in api_client.weather(scenario).get("areas", [])}
        areas = []
        for item in raw:
            a, inf = item["area"], item.get("infrastructure", {})
            w = weather.get(a["area_id"], {})
            areas.append({
                "area_id": a["area_id"], "name_en": a["name_en"], "name_ar": a["name_ar"],
                "lat": a["latitude"], "lon": a["longitude"],
                "infra_quality": float(inf.get("quality_score", 50)),
                "drainage": str(inf.get("drainage_capacity_class", "unknown")).replace("_", " ").capitalize(),
                "rain_mm_h": float(w.get("max_precipitation_mm_3h", 0.0)),
                "rain_source": f"{w.get('provider', '?')} ({w.get('source_type', '?')})",
                "forecast_timestamp": w.get("forecast_timestamp"),
                "fallback_reason": w.get("fallback_reason"),
                "bottlenecks": inf.get("known_bottlenecks", []), "aliases_ar": a.get("aliases_ar", []),
                "disclaimer": inf.get("disclaimer"),
            })
        if areas:
            return areas, "API-provided data"
    except Exception:
        pass
    return [dict(a) for a in AREAS], "built-in sample (API unreachable)"


def load_scenarios():
    try:
        s = api_client.scenarios()
        if isinstance(s, dict):
            s = s.get("scenarios", list(s))
        names = [x if isinstance(x, str) else (x.get("scenario_id") or x.get("name") or x.get("scenario_name") or x.get("id")) for x in s]
        names = [n for n in names if n]
        return names or DEFAULT_SCENARIOS
    except Exception:
        return DEFAULT_SCENARIOS


def load_resources():
    """Shape of /operations/resources is unconfirmed, so accept common field names and fall back if unusable."""
    try:
        data = api_client.resources()
        if isinstance(data, dict):
            data = data.get("resources", [])
        out = []
        for r in data:
            out.append({"resource_id": r["resource_id"], "name": r.get("name") or r["resource_id"].replace("_", " ").title(),
                        "type": r.get("resource_type") or r.get("type") or "unknown",
                        "lat": r.get("latitude", r.get("lat")), "lon": r.get("longitude", r.get("lon")),
                        "status": r.get("status", "available")})
        if out and all(x["lat"] is not None and x["lon"] is not None for x in out):
            return out
    except Exception:
        pass
    return [dict(r) for r in RESOURCES]



def rain_score(mm):
    for limit, score in ((1, 0), (3, 20), (7, 45), (15, 75)):
        if mm < limit:
            return score
    return 100


def calc_risk(mm, quality):
    sr = rain_score(mm)
    rain_part, infra_part = 0.55 * sr, 0.45 * (100 - quality)
    score = 0.0 if mm < 1 else rain_part + infra_part
    sev = "Low" if mm < 1 or score < 35 else "Moderate" if score < 65 else "Critical"
    return {"score": round(score, 1), "severity": sev, "rain_part": round(rain_part, 1),
            "infra_part": round(infra_part, 1), "rain_score": sr}


def risks_from_run(run):
    """Risk results from /operations/assess (weather_result.predictions), keyed by area_id."""
    out = {}
    try:
        for p in run["weather_result"]["predictions"]:
            rs, q = p["rainfall_score"], p["infrastructure_quality_score"]
            fac = p.get("critical_facilities") or []
            fac = [f if isinstance(f, str) else (f.get("name_en") or f.get("name") or f.get("facility_id") or "") for f in fac]
            out[p["area_id"]] = {"score": p["risk_score"], "severity": p["severity"],
                                 "rain_part": round(0.55 * rs, 1), "infra_part": round(0.45 * (100 - q), 1), "rain_score": rs,
                                 "priority": p.get("recommended_priority_score"), "exposure_bonus": p.get("exposure_bonus") or 0,
                                 "facilities": [f for f in fac if f]}
    except Exception:
        return {}
    return out