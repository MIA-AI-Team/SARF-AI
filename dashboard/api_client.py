"""Thin client for  FastAPI (endpoints from her README). Returns raw JSON.
Field mapping into the dashboard happens in data_source.py.

Backend selection (env var SARF_API_MODE):
  auto (default)  use the real API when /health answers, otherwise the built-in mock_backend.py
  live            always use the real API (errors are shown, no mock)
  mock            always use mock_backend.py
So the dashboard runs without  backend, and switches to it by itself once it is running.
"""
import os
import time

import requests

import env  # Load dashboard settings before reading environment variables.
import mock_backend

BASE = os.getenv("SARF_API_URL", "http://127.0.0.1:8000")
MODE = os.getenv("SARF_API_MODE", "auto").strip().lower()


class ApiError(Exception):
    pass


_probe = {"t": 0.0, "live": None}


def using_mock():
    """True when calls go to the built-in mock. In auto mode the real API is re-checked every 5 seconds."""
    if MODE == "mock":
        return True
    if MODE == "live":
        return False
    now = time.time()
    if _probe["live"] is None or now - _probe["t"] > 5:
        try:
            _probe["live"] = requests.get(f"{BASE}/health", timeout=1.5).ok
        except requests.RequestException:
            _probe["live"] = False
        _probe["t"] = now
    return not _probe["live"]


def _call(method, path, **kw):
    try:
        r = requests.request(method, f"{BASE}{path}", timeout=kw.pop("timeout", 10), **kw)
    except requests.RequestException as e:
        raise ApiError(f"API unreachable at {BASE}: {e}") from e
    if not r.ok:
        raise ApiError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
    return r.json()


def _mock(fn, *a, **k):
    try:
        return fn(*a, **k)
    except mock_backend.MockApiError as e:
        raise ApiError(str(e)) from e


def health():
    return _mock(mock_backend.health) if using_mock() else _call("GET", "/health")


def areas():
    return _mock(mock_backend.areas) if using_mock() else _call("GET", "/areas")


def scenarios():
    return _mock(mock_backend.scenarios) if using_mock() else _call("GET", "/weather/scenarios")


def weather(scenario=None):
    if using_mock():
        return _mock(mock_backend.weather, scenario)
    return _call("GET", "/weather", params={"scenario": scenario} if scenario else None)


def resources():
    return _mock(mock_backend.resources) if using_mock() else _call("GET", "/operations/resources")


def reports():
    return _mock(mock_backend.reports) if using_mock() else _call("GET", "/reports")


def submit_report(raw_text, image_b64=None, mime=None, *, area_hint=None):
    if using_mock():
        return _mock(mock_backend.submit_report, raw_text, image_b64, mime, area_hint=area_hint)
    body = {"raw_text": raw_text}
    if area_hint is not None:
        body["reporter_hint_area_id"] = area_hint
    if image_b64:
        body.update(image_base64=image_b64, image_mime_type=mime or "image/jpeg")
    return _call("POST", "/reports", json=body, timeout=150)


def assess(scenario="default"):
    if using_mock():
        return _mock(mock_backend.assess, scenario)
    return _call("POST", "/operations/assess", json={"scenario": scenario}, timeout=150)


def latest_plan():
    return _mock(mock_backend.latest_plan) if using_mock() else _call("GET", "/operations/plans/latest")


def decide(plan_id, decision):  # decision: "approved" | "rejected"
    if using_mock():
        return _mock(mock_backend.decide, plan_id, decision)
    return _call("POST", f"/operations/plans/{plan_id}/decision", json={"decision": decision})


def reset():
    return _mock(mock_backend.reset) if using_mock() else _call("POST", "/operations/reset")
