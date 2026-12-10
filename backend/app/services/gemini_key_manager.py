"""Shared Gemini API key pool manager with automatic key rotation, cooldowns, and retry logic.

Reads all configured Gemini keys from Railway / OS environment variables (and `.env`):
  - `GEMINI_API_KEYS`: comma/semicolon/newline-separated string or JSON list (`["k1","k2"]`)
  - `GEMINI_API_KEY`: primary key (also accepts comma-separated keys)
  - `GEMINI_API_KEY_1`, `GEMINI_API_KEY_2`, ...: numbered keys (sorted numerically)
  - `GEMINI_API_KEY_<NAME>`: named teammate/backup keys (sorted alphabetically)

Rotation & resilience behavior:
  - Rotates immediately to the next healthy key on eligible errors:
      * Auth / invalid-key errors (`401`, `403`, `400` with `API_KEY_INVALID` / key error)
      * Rate limits & quota exhaustion (`429 RESOURCE_EXHAUSTED`, daily or per-minute)
      * Temporary upstream / network failures (`408`, `500`, `502`, `503`, `504`, timeouts, transport errors)
  - Applies scoped cooldowns (key-wide for invalid/unauthorized keys; per `(key, model)` for
    model-specific rate limits and transient errors) and advances the active key cursor so
    subsequent requests start on a working key.
  - Performs bounded backoff retry when all keys experience short rate-limit or temporary errors.
  - Never logs raw API keys (only masked slot identifiers).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, Mapping

import httpx

from ..config import PROJECT_ROOT, Settings, get_settings

logger = logging.getLogger(__name__)

_NUMBERED_KEY_RE = re.compile(r"^GEMINI_API_KEY_(\d+)$")
_NAMED_KEY_PREFIX = "GEMINI_API_KEY_"
_SPLIT_KEYS_RE = re.compile(r"[,;\r\n]+")

TRANSIENT_HTTP_STATUSES = frozenset({408, 500, 502, 503, 504})
AUTH_KEY_HTTP_STATUSES = frozenset({401, 403})

INVALID_KEY_MARKERS = (
    "api_key_invalid",
    "api key not valid",
    "api key expired",
    "api_key_expired",
    "api_key_service_blocked",
    "keyinvalid",
    "unauthenticated",
    "permission_denied",
)


def mask_api_key(key: str, slot_index: int | None = None) -> str:
    """Return a log-safe identifier that never exposes the secret key."""
    prefix = f"key#{slot_index}" if slot_index is not None else "key"
    clean = (key or "").strip()
    if len(clean) <= 8:
        return f"{prefix}(len={len(clean)})"
    return f"{prefix}(...{clean[-4:]})"


def parse_key_list(raw: str | None) -> list[str]:
    """Parse a raw env value (JSON array or comma/semicolon/newline-delimited) into clean keys."""
    if not raw:
        return []
    text = raw.strip()
    if not text:
        return []

    items: list[str] = []
    if text.startswith("[") and text.endswith("]"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                items = [str(x) for x in parsed if x is not None]
        except json.JSONDecodeError:
            items = _SPLIT_KEYS_RE.split(text.strip("[]"))
    else:
        items = _SPLIT_KEYS_RE.split(text)

    cleaned: list[str] = []
    for item in items:
        token = item.strip().strip("'\"")
        if token and token not in cleaned:
            cleaned.append(token)
    return cleaned


def _read_dotenv_extra_key_vars(dotenv_path: Path) -> dict[str, str]:
    """Read `GEMINI_API_KEY*` entries from `.env` that Pydantic `extra='ignore'` does not store."""
    if not dotenv_path.is_file():
        return {}
    found: dict[str, str] = {}
    try:
        for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export ") :].strip()
            name, _, val = line.partition("=")
            name = name.strip()
            if name.startswith(_NAMED_KEY_PREFIX):
                clean_val = val.split(" #", 1)[0].strip().strip("'\"")
                if clean_val:
                    found[name] = clean_val
    except OSError:
        return {}
    return found


def collect_gemini_keys(
    settings: Settings | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    dotenv_path: Path | None = None,
) -> list[str]:
    """Collect and deduplicate all Gemini API keys from settings, Railway env vars, and `.env`."""
    cfg = settings or get_settings()
    env_map: Mapping[str, str] = os.environ if environ is None else environ

    merged_vars: dict[str, str] = {}
    if cfg.gemini_read_env_key_pool:
        env_file = dotenv_path if dotenv_path is not None else (PROJECT_ROOT / ".env")
        merged_vars.update(_read_dotenv_extra_key_vars(env_file))
        for k, v in env_map.items():
            if k.startswith(_NAMED_KEY_PREFIX) or (
                environ is not None and k in {"GEMINI_API_KEY", "GEMINI_API_KEYS"}
            ):
                merged_vars[k] = v

    ordered_keys: list[str] = []

    def _extend(raw_val: str | None) -> None:
        for key in parse_key_list(raw_val):
            if key not in ordered_keys:
                ordered_keys.append(key)

    # 1. Explicit multi-key pool (`GEMINI_API_KEYS`)
    _extend(cfg.gemini_api_keys or merged_vars.get("GEMINI_API_KEYS"))

    # 2. Primary `GEMINI_API_KEY`
    _extend(cfg.gemini_api_key or merged_vars.get("GEMINI_API_KEY"))

    # 3. Numbered & named Railway variables (`GEMINI_API_KEY_1`, `GEMINI_API_KEY_2`, `GEMINI_API_KEY_BACKUP`, ...)
    if cfg.gemini_read_env_key_pool:
        numbered: list[tuple[int, str, str]] = []
        named: list[tuple[str, str]] = []
        for var_name, var_val in merged_vars.items():
            if var_name in {"GEMINI_API_KEY", "GEMINI_API_KEYS"}:
                continue
            if not var_name.startswith(_NAMED_KEY_PREFIX):
                continue
            m = _NUMBERED_KEY_RE.match(var_name)
            if m:
                numbered.append((int(m.group(1)), var_name, var_val))
            else:
                named.append((var_name, var_val))

        for _, _, val in sorted(numbered, key=lambda item: (item[0], item[1])):
            _extend(val)
        for _, val in sorted(named, key=lambda item: item[0]):
            _extend(val)

    return ordered_keys


def is_invalid_api_key_response(response: httpx.Response) -> bool:
    """Detect whether an HTTP response indicates a bad, expired, or unauthorized API key."""
    if response.status_code in AUTH_KEY_HTTP_STATUSES:
        return True
    if response.status_code != 400:
        return False
    body_lower = (response.text or "").lower()
    return any(marker in body_lower for marker in INVALID_KEY_MARKERS)


def parse_rate_limit_cooldown_seconds(response: httpx.Response) -> tuple[float, bool]:
    """Return `(cooldown_seconds, is_daily_or_long_quota)` from a 429 response body."""
    try:
        body: dict[str, Any] = response.json()
        err = body.get("error") or {}
        msg = str(err.get("message") or "")
        msg_lower = msg.lower()
        is_daily = "perday" in msg_lower or "requests per day" in msg_lower

        parsed_delay = 0.0
        for detail in err.get("details") or []:
            if not isinstance(detail, dict):
                continue
            for violation in detail.get("violations") or []:
                if isinstance(violation, dict) and "perday" in str(violation.get("quotaId") or "").lower():
                    is_daily = True
            retry_delay = detail.get("retryDelay")
            if isinstance(retry_delay, str) and retry_delay.endswith("s"):
                try:
                    parsed_delay = float(retry_delay[:-1])
                except ValueError:
                    pass

        if is_daily:
            return (min(max(parsed_delay, 600.0), 3600.0), True)
        if parsed_delay > 0:
            return (min(parsed_delay, 600.0), parsed_delay >= 15.0)
    except Exception:
        pass
    return (15.0, False)


class GeminiKeyManager:
    """Stateful key pool tracking active cursor, auth failures, rate-limit cooldowns, and retries."""

    INVALID_KEY_COOLDOWN_SECONDS = 1800.0
    TRANSIENT_COOLDOWN_SECONDS = 10.0

    def __init__(self) -> None:
        self._active_index: int = 0
        self._key_cooldown_until: dict[str, float] = {}
        self._key_invalid_until: dict[str, float] = {}
        self._key_model_cooldown_until: dict[tuple[str, str], float] = {}

    def reset(self) -> None:
        """Clear all cooldown state and reset the rotation pointer."""
        self._active_index = 0
        self._key_cooldown_until.clear()
        self._key_invalid_until.clear()
        self._key_model_cooldown_until.clear()

    def get_keys(
        self,
        settings: Settings | None = None,
        *,
        environ: Mapping[str, str] | None = None,
        dotenv_path: Path | None = None,
    ) -> list[str]:
        return collect_gemini_keys(settings, environ=environ, dotenv_path=dotenv_path)

    def is_key_permanently_unhealthy(self, key: str, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        return self._key_invalid_until.get(key, 0.0) > ts

    def is_key_available(self, key: str, model: str | None = None, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        if self._key_invalid_until.get(key, 0.0) > ts:
            return False
        if self._key_cooldown_until.get(key, 0.0) > ts:
            return False
        if model is not None and self._key_model_cooldown_until.get((key, model), 0.0) > ts:
            return False
        return True

    def candidate_keys_for_model(
        self,
        model: str,
        keys: list[str],
        *,
        include_short_cooled_down: bool = False,
    ) -> list[tuple[int, str]]:
        """Return `(1-based_slot, api_key)` rotated from `_active_index`, healthy keys first."""
        if not keys:
            return []
        n = len(keys)
        start = self._active_index % n
        rotated = [((start + offset) % n, keys[(start + offset) % n]) for offset in range(n)]

        now = time.monotonic()
        healthy: list[tuple[int, str]] = []
        fallback_recoverable: list[tuple[float, int, str]] = []

        for idx, key in rotated:
            slot = idx + 1
            if self.is_key_permanently_unhealthy(key, now=now):
                continue
            if self.is_key_available(key, model, now=now):
                healthy.append((slot, key))
            elif include_short_cooled_down:
                until = max(
                    self._key_cooldown_until.get(key, 0.0),
                    self._key_model_cooldown_until.get((key, model), 0.0),
                )
                # Only consider keys whose cooldown is brief (not daily 10-60 min quota exhaustion)
                if until - now <= 30.0:
                    fallback_recoverable.append((until, slot, key))

        if healthy:
            return healthy
        if include_short_cooled_down and fallback_recoverable:
            fallback_recoverable.sort(key=lambda item: item[0])
            return [(slot, key) for _, slot, key in fallback_recoverable]
        return []

    def mark_success(self, key: str, keys: list[str], model: str | None = None) -> None:
        """Keep sticky cursor on the working key and clear any stale transient cooldown."""
        self._key_cooldown_until.pop(key, None)
        if model is not None:
            self._key_model_cooldown_until.pop((key, model), None)
        if key in keys:
            self._active_index = keys.index(key)

    def _advance_cursor_past(self, failed_key: str, keys: list[str]) -> None:
        if not keys:
            return
        if failed_key in keys:
            self._active_index = (keys.index(failed_key) + 1) % len(keys)
        else:
            self._active_index = (self._active_index + 1) % len(keys)

    def mark_invalid_key(self, key: str, keys: list[str], *, slot: int, reason: str) -> None:
        until = time.monotonic() + self.INVALID_KEY_COOLDOWN_SECONDS
        self._key_invalid_until[key] = until
        self._key_cooldown_until[key] = until
        self._advance_cursor_past(key, keys)
        logger.warning(
            "Gemini %s rejected (%s); Quarantining key for %.0fs and rotating to next key.",
            mask_api_key(key, slot),
            reason,
            self.INVALID_KEY_COOLDOWN_SECONDS,
        )

    def mark_rate_limited(
        self,
        key: str,
        model: str,
        keys: list[str],
        *,
        slot: int,
        cooldown_seconds: float,
        is_daily: bool,
    ) -> None:
        effective = max(cooldown_seconds, 600.0 if is_daily else 15.0)
        self._key_model_cooldown_until[(key, model)] = time.monotonic() + effective
        self._advance_cursor_past(key, keys)
        kind = "daily/long quota" if is_daily else "rate limit"
        logger.info(
            "Gemini %s hit %s on model '%s' (cooldown %.0fs); rotating to next key.",
            mask_api_key(key, slot),
            kind,
            model,
            effective,
        )

    def mark_transient_failure(
        self,
        key: str,
        model: str,
        keys: list[str],
        *,
        slot: int,
        reason: str,
    ) -> None:
        self._key_model_cooldown_until[(key, model)] = time.monotonic() + self.TRANSIENT_COOLDOWN_SECONDS
        self._advance_cursor_past(key, keys)
        logger.info(
            "Gemini %s encountered temporary error on model '%s' (%s); rotating/retrying.",
            mask_api_key(key, slot),
            model,
            reason,
        )


_SHARED_KEY_MANAGER = GeminiKeyManager()


def get_gemini_key_manager() -> GeminiKeyManager:
    """Return the process-wide shared GeminiKeyManager singleton."""
    return _SHARED_KEY_MANAGER


def reset_gemini_key_manager() -> None:
    """Reset the shared GeminiKeyManager state (used in test fixtures)."""
    _SHARED_KEY_MANAGER.reset()
