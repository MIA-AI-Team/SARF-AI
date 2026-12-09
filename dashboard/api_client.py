"""Thin client for Hana's FastAPI (endpoints from her README). Returns raw JSON.
Field mapping into the dashboard happens in data_source.py once the real shapes are confirmed."""
import os

import requests

BASE = os.getenv("SARF_API_URL", "http://127.0.0.1:8000")


class ApiError(Exception):
    pass


def _call(method, path, **kw):
    try:
        r = requests.request(method, f"{BASE}{path}", timeout=kw.pop("timeout", 10), **kw)
    except requests.RequestException as e:
        raise ApiError(f"API unreachable at {BASE}: {e}") from e
    if not r.ok:
        raise ApiError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
    return r.json()


def health():                 return _call("GET", "/health")
def areas():                  return _call("GET", "/areas")
def scenarios():              return _call("GET", "/weather/scenarios")
def weather(scenario=None):   return _call("GET", "/weather", params={"scenario": scenario} if scenario else None)
def resources():              return _call("GET", "/operations/resources")
def reports():                return _call("GET", "/reports")
def submit_report(raw_text, image_b64=None, mime=None):
    body = {"raw_text": raw_text}
    if image_b64:
        body.update(image_base64=image_b64, image_mime_type=mime or "image/jpeg")
    return _call("POST", "/reports", json=body)
def assess(scenario="default"): return _call("POST", "/operations/assess", json={"scenario": scenario}, timeout=60)
def latest_plan():            return _call("GET", "/operations/plans/latest")
def decide(plan_id, decision):  # decision: "approved" | "rejected"; body shape unverified
    return _call("POST", f"/operations/plans/{plan_id}/decision", json={"decision": decision})
def reset():                  return _call("POST", "/operations/reset")
