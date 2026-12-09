"""Dashboard data layer: reads  API (shapes confirmed from probe_output.json).
Risk cards use the API's own risk scores once an assessment has run; calc_risk() is only a preview
(same formula) so cards show something before the first run."""
import api_client

def load_areas(scenario=None):
    """Return areas with the forecast and infrastructure data from the selected backend."""
    raw = api_client.areas()
    weather = {row["area_id"]: row for row in api_client.weather(scenario)["areas"]}
    areas = []
    for item in raw:
        area, infrastructure = item["area"], item["infrastructure"]
        rainfall = weather.get(area["area_id"])
        if rainfall is None:
            raise api_client.ApiError(f"Rainfall is unavailable for {area['name_en']}.")
        areas.append({
            "area_id": area["area_id"], "name_en": area["name_en"], "name_ar": area["name_ar"],
            "lat": area["latitude"], "lon": area["longitude"],
            "infra_quality": float(infrastructure["quality_score"]),
            "drainage": infrastructure["drainage_capacity_class"].replace("_", " ").capitalize(),
            "rain_mm_h": float(rainfall["max_precipitation_mm_3h"]),
            "rain_source": f"{rainfall.get('provider', '?')} ({rainfall.get('source_type', '?')})",
            "forecast_timestamp": rainfall.get("forecast_timestamp"),
            "fallback_reason": rainfall.get("fallback_reason"),
            "bottlenecks": infrastructure.get("known_bottlenecks", []),
            "critical_facilities": infrastructure.get("critical_facilities", []),
            "disclaimer": infrastructure.get("disclaimer"),
        })
    if not areas:
        raise api_client.ApiError("No pilot areas were returned.")
    return areas


def load_scenarios():
    return [scenario["scenario_id"] for scenario in api_client.scenarios()]


def load_resources():
    return [
        {"resource_id": unit["resource_id"], "name": unit["name"], "type": unit["resource_type"],
         "lat": unit["latitude"], "lon": unit["longitude"], "status": unit["status"]}
        for unit in api_client.resources()
    ]


def rain_score(mm):
    for limit, score in ((1, 0), (3, 20), (7, 45), (15, 75)):
        if mm < limit:
            return score
    return 100


def calc_risk(mm, quality):
    sr = rain_score(mm)
    rain_part, infra_part = 0.55 * sr, 0.45 * (100 - quality)
    score = round(rain_part + infra_part, 2)
    sev = "Low" if mm < 1 or score < 35 else "Moderate" if score < 65 else "Critical"
    return {"score": score, "severity": sev, "rain_part": round(rain_part, 1),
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