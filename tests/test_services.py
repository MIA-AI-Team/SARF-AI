"""Phase 4 acceptance tests: weather_service (Open-Meteo + fallback + scenarios) & map_service."""

from __future__ import annotations

import httpx
import pytest

from backend.app.config import Settings
from backend.app.schemas import AreaId, WeatherProvider, WeatherSourceType
from backend.app.services.map_service import MapService, haversine_distance_km, normalize_arabic_and_latin
from backend.app.services.weather_service import WeatherService


# ---------------------------------------------------------------------------
# WeatherService tests (100% offline via MockTransport & scenarios)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_weather_service_named_scenarios() -> None:
    svc = WeatherService()
    default_resp = await svc.get_all_areas_weather(scenario="default")
    by_area = {a.area_id: a for a in default_resp.areas}

    assert default_resp.scenario_name == "default"
    assert by_area[AreaId.SMOUHA].source_type == WeatherSourceType.DEMO_OVERRIDE
    assert by_area[AreaId.SMOUHA].max_precipitation_mm_3h == 5.0
    assert by_area[AreaId.SPORTING].max_precipitation_mm_3h == 10.0
    assert by_area[AreaId.RAML].max_precipitation_mm_3h == 2.0

    clear_snap = await svc.get_area_weather(AreaId.SMOUHA, scenario="clear_sky")
    assert clear_snap.max_precipitation_mm_3h < 1.0


@pytest.mark.asyncio
async def test_weather_service_open_meteo_mock_live_parse() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "utc_offset_seconds": 7200,
                "hourly": {
                    "time": ["2026-12-08T16:00", "2026-12-08T17:00", "2026-12-08T18:00"],
                    "precipitation": [1.5, 6.2, 3.0],
                    "precipitation_probability": [50, 85, 70],
                },
            },
        )

    svc = WeatherService(async_transport=httpx.MockTransport(handler))
    snap = await svc.get_area_weather(AreaId.SMOUHA)
    assert snap.provider == WeatherProvider.OPEN_METEO
    assert snap.source_type == WeatherSourceType.FORECAST
    assert snap.max_precipitation_mm_3h == 6.2
    assert snap.hourly_precipitation_mm == [1.5, 6.2, 3.0]
    assert snap.fallback_reason is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure_mode",
    ["connect_error", "timeout", "http_503", "bad_json"],
)
async def test_weather_service_automatic_offline_fallback(failure_mode: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if failure_mode == "connect_error":
            raise httpx.ConnectError("No internet connection")
        if failure_mode == "timeout":
            raise httpx.ReadTimeout("Open-Meteo timed out")
        if failure_mode == "http_503":
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(200, json={"unexpected": True})

    svc = WeatherService(async_transport=httpx.MockTransport(handler))
    snap = await svc.get_area_weather(AreaId.SMOUHA)
    assert snap.provider == WeatherProvider.MOCK_FALLBACK
    assert snap.source_type == WeatherSourceType.FORECAST
    assert snap.max_precipitation_mm_3h == 5.0
    assert snap.fallback_reason is not None and "open_meteo_unavailable" in snap.fallback_reason


def test_weather_service_force_offline_sync() -> None:
    svc = WeatherService()
    resp = svc.get_all_areas_weather_sync(force_offline=True)
    assert len(resp.areas) == 3
    assert all(a.provider == WeatherProvider.MOCK_FALLBACK for a in resp.areas)
    assert all(a.fallback_reason == "offline_mode_requested" for a in resp.areas)


@pytest.mark.live
@pytest.mark.asyncio
async def test_weather_service_live_open_meteo_smoke() -> None:
    """Real network smoke test against Open-Meteo (skipped when running `-m 'not live'`)."""
    svc = WeatherService()
    snap = await svc.get_area_weather(AreaId.SMOUHA)
    assert snap.provider == WeatherProvider.OPEN_METEO
    assert len(snap.hourly_precipitation_mm) == 3
    assert snap.max_precipitation_mm_3h >= 0.0


# ---------------------------------------------------------------------------
# MapService tests (Arabic normalization, aliases, Haversine, OSRM fallback)
# ---------------------------------------------------------------------------
def test_arabic_normalization_and_alias_matching() -> None:
    assert normalize_arabic_and_latin("مستشفى أطفال الرمل!") == "مستشفي اطفال الرمل"
    svc = MapService()

    cases = [
        ("الميه غرقت ميدان فكتور عمانويل في سموحه", AreaId.SMOUHA),
        ("تجمع مياه عند نادي سبورتينج", AreaId.SPORTING),
        ("الطريق واقف قدام مستشفي اطفال الرمل", AreaId.RAML),
        ("Flooding near Victor Emmanuel Square", AreaId.SMOUHA),
        ("smouha", AreaId.SMOUHA),
    ]
    for text, expected_area in cases:
        res = svc.match_location(text)
        assert res.matched is True
        assert res.area_id == expected_area
        assert res.confidence >= 0.85

    unmatched = svc.match_location("ميه في مكان غير معروف خالص")
    assert unmatched.matched is False
    assert unmatched.area_id is None
    assert unmatched.match_method == "unmatched"


def test_haversine_distance_and_osrm_fallback() -> None:
    svc = MapService(settings=Settings(osrm_enabled=False))
    smouha = svc.get_area(AreaId.SMOUHA)
    sporting = svc.get_area(AreaId.SPORTING)
    raml = svc.get_area(AreaId.RAML)

    d_sm_sp = haversine_distance_km(smouha.latitude, smouha.longitude, sporting.latitude, sporting.longitude)
    d_sp_ra = haversine_distance_km(sporting.latitude, sporting.longitude, raml.latitude, raml.longitude)
    assert 0.5 < d_sm_sp < 2.0
    assert 1.5 < d_sp_ra < 3.5

    route = svc.estimate_route_sync(smouha.latitude, smouha.longitude, sporting.latitude, sporting.longitude)
    assert route.routing_method == "haversine_fallback"
    assert route.driving_distance_km >= route.straight_line_km
    assert route.estimated_eta_minutes > 0.0

    # When OSRM is enabled but unreachable, automatically falls back to Haversine
    def fail_osrm(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("OSRM offline")

    svc_osrm = MapService(
        settings=Settings(osrm_enabled=True),
        transport=httpx.MockTransport(fail_osrm),
    )
    fallback_route = svc_osrm.estimate_route_sync(
        smouha.latitude, smouha.longitude, sporting.latitude, sporting.longitude
    )
    assert fallback_route.routing_method == "haversine_fallback"
