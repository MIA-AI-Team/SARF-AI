"""Root pytest configuration: keep offline suite hermetic when `.env` has live credentials."""

from __future__ import annotations

import pytest

from backend.app.config import get_settings
from backend.app.services import llm_service


@pytest.fixture(autouse=True)
def _isolate_external_apis_for_offline_tests(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ensure non-`live` tests never hit external Gemini or OSRM APIs via `.env`."""
    if request.node.get_closest_marker("live") is not None:
        return
    llm_service._MODEL_COOLDOWN_UNTIL.clear()
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "osrm_enabled", False)
