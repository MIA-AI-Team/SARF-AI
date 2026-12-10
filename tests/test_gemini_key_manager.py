"""Unit & integration tests for the shared GeminiKeyManager and multi-key LLM service."""

from __future__ import annotations

import base64
import logging
from pathlib import Path

import httpx
import pytest

from backend.app.agents import citizen_report_agent, vision_agent
from backend.app.config import Settings, get_settings
from backend.app.schemas import (
    AreaId,
    CitizenReportCreate,
    LocationMatchResult,
    SituationStatus,
)
from backend.app.services import llm_service
from backend.app.services.gemini_key_manager import (
    collect_gemini_keys,
    get_gemini_key_manager,
    mask_api_key,
    parse_key_list,
    reset_gemini_key_manager,
)


def _ok_gemini_response(url: str, payload_text: str = '{"ok": true}') -> httpx.Response:
    return httpx.Response(
        200,
        json={"candidates": [{"content": {"parts": [{"text": payload_text}]}}]},
        request=httpx.Request("POST", url),
    )


def test_collect_keys_from_railway_env_formats_and_deduplicates(tmp_path: Path) -> None:
    """Reads GEMINI_API_KEYS, GEMINI_API_KEY, numbered GEMINI_API_KEY_N, and named vars in order."""
    assert parse_key_list('["k_json_1", "k_json_2", "k_json_1"]') == ["k_json_1", "k_json_2"]
    assert parse_key_list("k_csv_1, 'k_csv_2' ; \"k_csv_3\"\nk_csv_4") == [
        "k_csv_1",
        "k_csv_2",
        "k_csv_3",
        "k_csv_4",
    ]

    fake_dotenv = tmp_path / ".env"
    fake_dotenv.write_text("GEMINI_API_KEY_2=dotenv_key_2\nGEMINI_API_KEY_EXTRA=dotenv_extra\n", encoding="utf-8")

    railway_env = {
        "GEMINI_API_KEYS": "pool_a, pool_b",
        "GEMINI_API_KEY": "primary_key",
        "GEMINI_API_KEY_10": "num_10",
        "GEMINI_API_KEY_2": "railway_override_2",  # overrides .env
        "GEMINI_API_KEY_1": "num_1",
        "GEMINI_API_KEY_HANA": "named_hana",
        "GEMINI_API_KEY_BACKUP": "pool_a",  # duplicate -> deduplicated
        "GEMINI_MODEL": "gemini-3.8-flash",  # non-key var -> ignored
        "UNRELATED_VAR": "ignored",
    }
    cfg = Settings(
        _env_file=None,
        gemini_api_key="primary_key",
        gemini_api_keys="pool_a, pool_b",
        gemini_read_env_key_pool=True,
    )
    keys = collect_gemini_keys(cfg, environ=railway_env, dotenv_path=fake_dotenv)
    assert keys == [
        "pool_a",
        "pool_b",
        "primary_key",
        "num_1",
        "railway_override_2",
        "num_10",
        "dotenv_extra",
        "named_hana",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bad_status", "bad_body"),
    [
        (401, {"error": {"message": "Request had invalid authentication credentials"}}),
        (403, {"error": {"message": "PERMISSION_DENIED: The caller does not have permission"}}),
        (400, {"error": {"message": "API key not valid. Please pass a valid API key. [API_KEY_INVALID]"}}),
    ],
)
async def test_rotates_to_next_key_on_auth_or_invalid_key_and_quarantines_bad_key(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    bad_status: int,
    bad_body: dict,
) -> None:
    reset_gemini_key_manager()
    settings = get_settings()
    secret_bad = "AIzaSyBAD_SECRET_KEY_1111"
    secret_good = "AIzaSyGOOD_SECRET_KEY_2222"
    monkeypatch.setattr(settings, "gemini_api_keys", f"{secret_bad},{secret_good}")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.8-flash")
    monkeypatch.setattr(settings, "gemini_fallback_models", [])
    monkeypatch.setattr(settings, "gemini_retry_backoff_seconds", 0.0)

    seen_keys: list[str] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url: str, *, headers=None, json=None):
            key = headers["x-goog-api-key"]
            seen_keys.append(key)
            if key == secret_bad:
                return httpx.Response(bad_status, json=bad_body, request=httpx.Request("POST", url))
            return _ok_gemini_response(url, '{"source": "second_key"}')

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeClient)
    with caplog.at_level(logging.INFO):
        res1 = await llm_service.generate_json("test prompt")
        # Second call should start directly on the sticky healthy key without retrying the quarantined key
        res2 = await llm_service.generate_json("test prompt 2")

    assert res1 == {"source": "second_key"}
    assert res2 == {"source": "second_key"}
    assert seen_keys == [secret_bad, secret_good, secret_good]
    # Raw API keys must never leak into logs
    assert secret_bad not in caplog.text
    assert secret_good not in caplog.text
    assert mask_api_key(secret_bad, 1) in caplog.text


@pytest.mark.asyncio
async def test_rotates_keys_on_rate_limits_and_recovers_from_temporary_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Key 1 hits 429, Key 2 hits 503, Key 3 times out -> backoff retry recovers on Key 2."""
    reset_gemini_key_manager()
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_keys", "key_quota_429,key_temp_503,key_timeout")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.8-flash")
    monkeypatch.setattr(settings, "gemini_fallback_models", [])
    monkeypatch.setattr(settings, "gemini_retry_backoff_seconds", 0.01)

    attempts_by_key: dict[str, int] = {}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url: str, *, headers=None, json=None):
            key = headers["x-goog-api-key"]
            attempts_by_key[key] = attempts_by_key.get(key, 0) + 1
            req = httpx.Request("POST", url)
            if key == "key_quota_429":
                return httpx.Response(
                    429,
                    json={"error": {"message": "Generate content requests per day limit exceeded"}},
                    request=req,
                )
            if key == "key_temp_503":
                if attempts_by_key[key] == 1:
                    return httpx.Response(503, text="Service Unavailable", request=req)
                return _ok_gemini_response(url, '{"recovered": true}')
            raise httpx.ReadTimeout("Upstream read timed out", request=req)

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeClient)
    result = await llm_service.generate_json("test temporary failure recovery")

    assert result == {"recovered": True}
    assert attempts_by_key["key_quota_429"] == 1  # Daily quota -> not retried in pass 2
    assert attempts_by_key["key_timeout"] == 1
    assert attempts_by_key["key_temp_503"] == 2  # Failed pass 1 (503), succeeded on pass 2 retry


@pytest.mark.asyncio
async def test_non_key_400_payload_error_does_not_burn_remaining_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A genuine payload 400 (e.g. corrupt image bytes) aborts rotation instead of spamming every key."""
    reset_gemini_key_manager()
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_keys", "valid_key_1,valid_key_2,valid_key_3")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.8-flash")
    monkeypatch.setattr(settings, "gemini_fallback_models", ["gemini-3.5-flash"])
    monkeypatch.setattr(settings, "gemini_thinking_level", None)

    seen_keys: list[str] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url: str, *, headers=None, json=None):
            seen_keys.append(headers["x-goog-api-key"])
            return httpx.Response(
                400,
                json={"error": {"message": "Unable to process input image"}},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeClient)
    result = await llm_service.generate_json(
        "inspect photo",
        image_bytes=b"bad-bytes",
        image_mime_type="image/jpeg",
    )
    assert result is None
    assert seen_keys == ["valid_key_1"]
    assert get_gemini_key_manager().is_key_available("valid_key_1", "gemini-3.8-flash")


@pytest.mark.asyncio
async def test_all_keys_fail_triggers_existing_offline_fallbacks_in_report_and_vision_agents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When every configured Railway key fails across all models, agents use existing offline fallbacks."""
    reset_gemini_key_manager()
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_read_env_key_pool", True)
    monkeypatch.setenv("GEMINI_API_KEY_1", "dead_key_1")
    monkeypatch.setenv("GEMINI_API_KEY_2", "dead_key_2")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.8-flash")
    monkeypatch.setattr(settings, "gemini_fallback_models", ["gemini-3.5-flash-lite"])
    monkeypatch.setattr(settings, "gemini_retry_backoff_seconds", 0.0)

    tried_pairs: list[tuple[str, str]] = []

    class AllFailingClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url: str, *, headers=None, json=None):
            model = url.split("/models/")[1].split(":")[0]
            tried_pairs.append((model, headers["x-goog-api-key"]))
            return httpx.Response(
                429,
                json={"error": {"message": "Generate content requests per day limit exceeded"}},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", AllFailingClient)

    loc = LocationMatchResult(
        matched=True,
        area_id=AreaId.SMOUHA,
        matched_alias="سموحة",
        match_method="dictionary_alias",
        confidence=0.95,
        normalized_query="مياه في سموحه والشارع مقفول",
    )
    payload = CitizenReportCreate(
        raw_text="في مياه في سموحة والشارع مقفول",
        image_base64=base64.b64encode(b"valid-jpeg-placeholder").decode("ascii"),
        image_mime_type="image/jpeg",
    )

    report = await citizen_report_agent.analyze_citizen_report(payload, loc)
    vision = await vision_agent.analyze_flood_image(payload, report)

    # Both keys were tried across both models before gracefully falling back
    assert ("gemini-3.8-flash", "dead_key_1") in tried_pairs
    assert ("gemini-3.8-flash", "dead_key_2") in tried_pairs
    assert ("gemini-3.5-flash-lite", "dead_key_1") in tried_pairs
    assert ("gemini-3.5-flash-lite", "dead_key_2") in tried_pairs

    # Existing offline report fallback contract preserved
    assert report.area_id == AreaId.SMOUHA
    assert report.road_blocked is True
    assert report.needs_human_review is True
    assert report.extraction_confidence == 0.45
    assert "Details require operator review" in report.summary_en

    # Existing offline vision fallback contract preserved
    assert vision.water_accumulation_detected is False
    assert vision.photo_plausibility == "uncertain"
    assert vision.confidence == 0.0
    assert vision.resulting_status == SituationStatus.REPORTED_INCIDENT
    assert "Photo analysis is unavailable" in vision.scene_summary_en
