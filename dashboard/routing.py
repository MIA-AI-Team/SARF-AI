"""Optional OSRM road routes for the map. Display only: the plan's distances and ETAs come from the backend.

Env (same names as the backend's .env, see .env.example):
  OSRM_ENABLED          true/false, default false. When false the map always draws straight lines.
  OSRM_BASE_URL         default https://router.project-osrm.org (public demo server, fair-use only)
  OSRM_TIMEOUT_SECONDS  default 2.5
Any failure (offline, timeout, bad response) returns None and the map falls back to a straight line.
Failures are remembered for 30 s so a dead network does not slow every rerun; successes are cached for the session.
"""
import os
import time

import requests

import env  # noqa: F401  (loads .env into os.environ)

_cache = {}  # key -> (expires_at | None, result)


def enabled():
    return env.flag("OSRM_ENABLED", False)


def _base():
    return (os.getenv("OSRM_BASE_URL") or "https://router.project-osrm.org").rstrip("/")


def _timeout():
    try:
        return float(os.getenv("OSRM_TIMEOUT_SECONDS", "2.5"))
    except ValueError:
        return 2.5


def route(lat1, lon1, lat2, lon2):
    """Returns {"points": [[lat, lon], ...], "km": float, "minutes": float} or None."""
    if not enabled():
        return None
    key = tuple(round(v, 5) for v in (lat1, lon1, lat2, lon2))
    hit = _cache.get(key)
    if hit and (hit[0] is None or hit[0] > time.time()):
        return hit[1]
    result = None
    try:
        r = requests.get(f"{_base()}/route/v1/driving/{lon1},{lat1};{lon2},{lat2}",
                         params={"overview": "full", "geometries": "geojson"}, timeout=_timeout())
        r.raise_for_status()
        data = r.json()
        rt = data["routes"][0]
        pts = [[lat, lon] for lon, lat in rt["geometry"]["coordinates"]]
        if data.get("code") == "Ok" and len(pts) >= 2:
            result = {"points": pts, "km": round(rt["distance"] / 1000, 2), "minutes": round(rt["duration"] / 60, 1)}
    except (requests.RequestException, KeyError, IndexError, ValueError, TypeError):
        result = None
    _cache[key] = (None if result else time.time() + 30, result)
    return result
