"""Root pytest configuration: keep offline suite hermetic when `.env` has live credentials."""

from __future__ import annotations

import pytest

from backend.app.config import get_settings
from backend.app.services.gemini_key_manager import reset_gemini_key_manager


@pytest.fixture(autouse=True)
def _isolate_external_apis_for_offline_tests(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ensure non-`live` tests never hit external Gemini or OSRM APIs via `.env` or shell env."""
    reset_gemini_key_manager()
    if request.node.get_closest_marker("live") is not None:
        return
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "gemini_api_keys", "")
    monkeypatch.setattr(settings, "gemini_read_env_key_pool", False)
    monkeypatch.setattr(settings, "osrm_enabled", False)
