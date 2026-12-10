"""Typed application settings loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "SARF AI Backend"
    app_env: str = "development"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:8501", "http://127.0.0.1:8501"]
    )
    data_dir: Path = PROJECT_ROOT / "data"

    # Weather
    open_meteo_base_url: str = "https://api.open-meteo.com/v1/forecast"
    open_meteo_timeout_seconds: float = 4.0
    weather_default_mode: Literal["live", "scenario", "offline"] = "live"
    default_demo_scenario: str = "default"
    forecast_hours: int = 3
    timezone: str = "Africa/Cairo"

    # Routing
    osrm_enabled: bool = False
    osrm_base_url: str = "https://router.project-osrm.org"
    osrm_timeout_seconds: float = 2.5

    # Gemini (consumed by gemini_key_manager.py & llm_service.py)
    # Supports single GEMINI_API_KEY, comma/JSON list GEMINI_API_KEYS,
    # and numbered/named Railway env vars (GEMINI_API_KEY_1, GEMINI_API_KEY_2, ...).
    gemini_api_key: str = ""
    gemini_api_keys: str = ""
    gemini_read_env_key_pool: bool = True
    gemini_model: str = "gemini-3.8-flash"
    gemini_fallback_models: list[str] = Field(
        default_factory=lambda: [
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
        ]
    )
    gemini_timeout_seconds: float = 60.0
    gemini_retry_backoff_seconds: float = 1.5
    gemini_thinking_level: str | None = "LOW"

    @property
    def mock_dir(self) -> Path:
        return self.data_dir / "mock"

    @property
    def samples_dir(self) -> Path:
        return self.data_dir / "samples"


@lru_cache
def get_settings() -> Settings:
    return Settings()
