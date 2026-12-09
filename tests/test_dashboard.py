"""Headless smoke test for the Streamlit dashboard, run against the built-in mock backend.

    pytest tests/test_dashboard.py
Place at repo root as tests/test_dashboard.py and adjust DASH below if the layout differs.
"""
import base64
import os
import sys
from pathlib import Path

import pytest

DASH = Path(__file__).resolve().parents[1] / "dashboard"
os.environ["SARF_API_MODE"] = "mock"
os.environ["OSRM_ENABLED"] = "false"  # tests never touch the network (set before import so .env cannot enable it)
sys.path.insert(0, str(DASH))

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

import api_client  # noqa: E402
import data_source as ds  # noqa: E402
import mock_backend  # noqa: E402
import routing  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_state():
    mock_backend.reset()
    yield
    mock_backend.reset()


def _app():
    return AppTest.from_file(str(DASH / "app.py"), default_timeout=60).run()


def _click(at, label):
    at.button[[b.label for b in at.button].index(label)].click()
    return at.run()


def _html(at):
    return " ".join(m.value for m in at.markdown)


def test_loads_without_exception():
    at = _app()
    assert not at.exception
    assert "SARF AI" in at.title[0].value


def test_formula_matches_spec():
    smouha = ds.calc_risk(5.0, 10.0)
    sporting = ds.calc_risk(10.0, 75.0)
    assert smouha["severity"] == "Critical" and sporting["severity"] == "Moderate"
    assert ds.calc_risk(0.5, 0.0)["severity"] == "Low"  # < 1 mm/h override


def test_assess_produces_verified_pending_plan():
    at = _click(_app(), "Run assessment")
    assert not at.exception
    plan = at.session_state["run"]["planning_result"]
    assert plan["verification_passed"] and plan["approval_status"] == "pending_approval"
    assert "Awaiting approval" in _html(at)


def test_infrastructure_callout_shown_when_it_changes_the_outcome():
    at = _app()
    # default demo scenario is expected to be the Smouha-vs-Sporting case
    assert "rainfall alone does not decide severity" in _html(at)


def test_approve_and_reject():
    at = _click(_click(_app(), "Run assessment"), "Approve plan")
    assert at.session_state["run"]["planning_result"]["approval_status"] == "approved"
    at = _click(_click(_click(at, "Reset demo"), "Run assessment"), "Reject plan")
    assert at.session_state["run"]["planning_result"]["approval_status"] == "rejected"


def test_report_with_photo_shows_vision_card():
    api_client.submit_report("المية وصلت لركبة قدام سور نادي سبورتنج",
                             base64.b64encode(b"fake").decode(), "image/jpeg")
    at = _app()
    assert not at.exception
    assert "Photo assessment" in _html(at)
    assert any(m.label == "Water visible" for m in at.metric)


def test_reset_clears_reports_and_run():
    api_client.submit_report("مياه في سموحة", None, None)
    at = _click(_click(_app(), "Run assessment"), "Reset demo")
    assert at.session_state["run"] is None
    assert api_client.reports() == []


# ---- OSRM routing (network mocked) ----
class _Resp:
    def __init__(self, data, ok=True):
        self._d, self._ok = data, ok

    def raise_for_status(self):
        if not self._ok:
            import requests
            raise requests.HTTPError("boom")

    def json(self):
        return self._d


OSRM_OK = {"code": "Ok", "routes": [{"distance": 2300.0, "duration": 360.0,
                                      "geometry": {"coordinates": [[29.95, 31.205], [29.94, 31.21], [29.942, 31.2156]]}}]}


@pytest.fixture
def osrm_on(monkeypatch):
    monkeypatch.setenv("OSRM_ENABLED", "true")
    routing._cache.clear()
    yield
    routing._cache.clear()


def test_route_disabled_returns_none():
    assert routing.route(31.2, 29.95, 31.21, 29.94) is None


def test_route_parses_osrm_and_swaps_lonlat(osrm_on, monkeypatch):
    seen = {}

    def fake_get(url, **kw):
        seen["url"] = url
        return _Resp(OSRM_OK)

    monkeypatch.setattr(routing.requests, "get", fake_get)
    r = routing.route(31.205, 29.95, 31.2156, 29.942)
    assert r["km"] == 2.3 and r["minutes"] == 6.0
    assert r["points"][0] == [31.205, 29.95]  # [lat, lon] for folium
    assert "29.95,31.205;29.942,31.2156" in seen["url"]  # OSRM wants lon,lat


def test_route_failure_falls_back_and_is_cached(osrm_on, monkeypatch):
    import requests
    calls = []

    def boom(url, **kw):
        calls.append(url)
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(routing.requests, "get", boom)
    assert routing.route(31.1, 29.9, 31.2, 29.9) is None
    assert routing.route(31.1, 29.9, 31.2, 29.9) is None
    assert len(calls) == 1  # failure remembered, not retried every rerun


def test_route_bad_payload_returns_none(osrm_on, monkeypatch):
    monkeypatch.setattr(routing.requests, "get", lambda *a, **k: _Resp({"code": "NoRoute", "routes": []}))
    assert routing.route(31.1, 29.9, 31.2, 29.9) is None


def test_map_renders_with_osrm_routes(osrm_on, monkeypatch):
    monkeypatch.setattr(routing.requests, "get", lambda *a, **k: _Resp(OSRM_OK))
    at = _click(_app(), "Run assessment")
    assert not at.exception
    assert any("OSRM road routes" in c.value for c in at.caption)
