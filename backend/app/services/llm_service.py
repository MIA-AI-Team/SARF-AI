"""Shared asynchronous Gemini client with multi-key rotation, model failover, and offline fallback."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from typing import Any

import httpx

from ..config import get_settings
from .gemini_key_manager import (
    TRANSIENT_HTTP_STATUSES,
    GeminiKeyManager,
    get_gemini_key_manager,
    is_invalid_api_key_response,
    mask_api_key,
    parse_rate_limit_cooldown_seconds,
    reset_gemini_key_manager,
)

logger = logging.getLogger(__name__)

__all__ = ["generate_json", "get_gemini_key_manager", "reset_gemini_key_manager"]


def _extract_json_text(result: dict[str, Any]) -> str:
    for candidate in result.get("candidates") or []:
        for part in (candidate.get("content") or {}).get("parts") or []:
            text = part.get("text")
            if isinstance(text, str) and text.strip() and not part.get("thought"):
                return text.strip()
    raise ValueError("Gemini returned no structured text")


def _strip_json_fence(text: str) -> str:
    if text.startswith("```"):
        return "\n".join(line for line in text.splitlines() if not line.strip().startswith("```")).strip()
    return text


def _ordered_models(primary: str, fallbacks: list[str]) -> list[str]:
    ordered: list[str] = []
    for m in [primary, *(fallbacks or [])]:
        clean = (m or "").strip()
        if clean and clean not in ordered:
            ordered.append(clean)
    return ordered


class _AttemptOutcome:
    """Internal result of a single `(model, api_key)` HTTP attempt."""

    __slots__ = ("abort_all", "abort_model", "data", "error_summary", "recoverable_transient")

    def __init__(
        self,
        *,
        data: dict[str, Any] | None = None,
        recoverable_transient: bool = False,
        abort_model: bool = False,
        abort_all: bool = False,
        error_summary: str = "",
    ) -> None:
        self.data = data
        self.recoverable_transient = recoverable_transient
        self.abort_model = abort_model
        self.abort_all = abort_all
        self.error_summary = error_summary


async def _attempt_key_on_model(
    client: httpx.AsyncClient,
    *,
    key_manager: GeminiKeyManager,
    all_keys: list[str],
    slot: int,
    api_key: str,
    model: str,
    parts: list[dict[str, Any]],
    thinking_level: str | None,
    timeout_seconds: float,
) -> _AttemptOutcome:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {"x-goog-api-key": api_key}
    base_gen_config: dict[str, Any] = {
        "temperature": 0.1,
        "responseMimeType": "application/json",
    }
    gen_config = dict(base_gen_config)
    if thinking_level:
        gen_config["thinkingConfig"] = {"thinkingLevel": thinking_level}

    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": gen_config,
    }
    key_label = mask_api_key(api_key, slot)

    try:
        response = await asyncio.wait_for(
            client.post(url, headers=headers, json=payload),
            timeout=timeout_seconds + 2.0,
        )
        # If the target model rejects `thinkingConfig` with HTTP 400 (and it's not an invalid-key 400),
        # retry immediately on the same key without `thinkingConfig`.
        if (
            response.status_code == 400
            and "thinkingConfig" in payload["generationConfig"]
            and not is_invalid_api_key_response(response)
        ):
            fallback_payload = {**payload, "generationConfig": base_gen_config}
            response = await asyncio.wait_for(
                client.post(url, headers=headers, json=fallback_payload),
                timeout=timeout_seconds + 2.0,
            )
    except (asyncio.TimeoutError, httpx.TimeoutException, httpx.TransportError) as exc:
        reason = f"{type(exc).__name__}"
        key_manager.mark_transient_failure(api_key, model, all_keys, slot=slot, reason=reason)
        return _AttemptOutcome(
            recoverable_transient=True,
            error_summary=f"{model}/{key_label} -> {reason}",
        )

    status = response.status_code

    # 1. Invalid, revoked, expired, or unauthorized API key -> quarantine key & try next key
    if is_invalid_api_key_response(response):
        reason = f"HTTP {status} invalid/unauthorized key"
        key_manager.mark_invalid_key(api_key, all_keys, slot=slot, reason=reason)
        return _AttemptOutcome(error_summary=f"{model}/{key_label} -> {reason}")

    # 2. Rate limit / quota exhaustion (HTTP 429) -> cooldown (key, model) & rotate to next key
    if status == 429:
        cooldown, is_daily = parse_rate_limit_cooldown_seconds(response)
        key_manager.mark_rate_limited(
            api_key,
            model,
            all_keys,
            slot=slot,
            cooldown_seconds=cooldown,
            is_daily=is_daily,
        )
        return _AttemptOutcome(
            recoverable_transient=not is_daily,
            error_summary=f"{model}/{key_label} -> HTTP 429 ({'daily' if is_daily else 'rate_limit'})",
        )

    # 3. Model not found / deprecated (HTTP 404) -> skip remaining keys for this model, try fallback model
    if status == 404:
        logger.info("Gemini model '%s' returned HTTP 404; failing over to next model.", model)
        return _AttemptOutcome(
            abort_model=True,
            error_summary=f"{model} -> HTTP 404 model unavailable",
        )

    # 4. Temporary server errors (408, 500, 502, 503, 504, or other 5xx) -> rotate key / retry
    if status in TRANSIENT_HTTP_STATUSES or status >= 500:
        reason = f"HTTP {status}"
        key_manager.mark_transient_failure(api_key, model, all_keys, slot=slot, reason=reason)
        return _AttemptOutcome(
            recoverable_transient=True,
            error_summary=f"{model}/{key_label} -> {reason}",
        )

    # 5. Non-key 4xx client error (e.g. invalid image bytes) -> stop rotating keys and use offline fallback
    if status >= 400:
        return _AttemptOutcome(
            abort_all=True,
            error_summary=f"{model}/{key_label} -> non-retriable HTTP {status}",
        )

    # 6. HTTP 200 OK -> extract and parse structured JSON
    try:
        raw_body = response.json()
        parsed = json.loads(_strip_json_fence(_extract_json_text(raw_body)))
        if not isinstance(parsed, dict):
            raise ValueError("Gemini JSON root is not an object")
    except (AttributeError, TypeError, ValueError) as exc:
        reason = f"Malformed JSON output ({type(exc).__name__})"
        key_manager.mark_transient_failure(api_key, model, all_keys, slot=slot, reason=reason)
        return _AttemptOutcome(
            recoverable_transient=True,
            error_summary=f"{model}/{key_label} -> {reason}",
        )

    key_manager.mark_success(api_key, all_keys, model=model)
    return _AttemptOutcome(data=parsed)


async def generate_json(
    prompt: str,
    *,
    image_bytes: bytes | None = None,
    image_mime_type: str | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any] | None:
    """Generate structured JSON via the shared Gemini key pool, returning `None` for offline fallback."""
    settings = get_settings()
    if image_bytes is not None and not image_mime_type:
        return None

    key_manager = get_gemini_key_manager()
    all_keys = key_manager.get_keys(settings)
    if not all_keys:
        return None

    effective_timeout = timeout_seconds if timeout_seconds is not None else settings.gemini_timeout_seconds
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if image_bytes is not None:
        parts.append(
            {
                "inlineData": {
                    "mimeType": image_mime_type,
                    "data": base64.b64encode(image_bytes).decode("ascii"),
                }
            }
        )

    models_to_try = _ordered_models(settings.gemini_model, settings.gemini_fallback_models)
    last_error = "no healthy Gemini keys available"

    async with httpx.AsyncClient(timeout=effective_timeout) as client:
        for model in models_to_try:
            candidates = key_manager.candidate_keys_for_model(
                model,
                all_keys,
                include_short_cooled_down=False,
            )
            saw_recoverable_transient = False
            abort_all = False
            abort_model = False

            # Pass 1: rotate immediately across all currently healthy keys
            for slot, api_key in candidates:
                outcome = await _attempt_key_on_model(
                    client,
                    key_manager=key_manager,
                    all_keys=all_keys,
                    slot=slot,
                    api_key=api_key,
                    model=model,
                    parts=parts,
                    thinking_level=settings.gemini_thinking_level,
                    timeout_seconds=effective_timeout,
                )
                if outcome.data is not None:
                    return outcome.data
                if outcome.error_summary:
                    last_error = outcome.error_summary
                if outcome.recoverable_transient:
                    saw_recoverable_transient = True
                if outcome.abort_all:
                    abort_all = True
                    break
                if outcome.abort_model:
                    abort_model = True
                    break

            if abort_all:
                break
            if abort_model:
                continue

            # Pass 2: if all keys hit short rate-limits or temporary 5xx/network glitches,
            # back off briefly and retry the best recoverable key before moving on.
            if saw_recoverable_transient or not candidates:
                retry_candidates = key_manager.candidate_keys_for_model(
                    model,
                    all_keys,
                    include_short_cooled_down=True,
                )
                if retry_candidates:
                    if saw_recoverable_transient and settings.gemini_retry_backoff_seconds > 0:
                        await asyncio.sleep(settings.gemini_retry_backoff_seconds)
                    slot, api_key = retry_candidates[0]
                    outcome = await _attempt_key_on_model(
                        client,
                        key_manager=key_manager,
                        all_keys=all_keys,
                        slot=slot,
                        api_key=api_key,
                        model=model,
                        parts=parts,
                        thinking_level=settings.gemini_thinking_level,
                        timeout_seconds=effective_timeout,
                    )
                    if outcome.data is not None:
                        return outcome.data
                    if outcome.error_summary:
                        last_error = outcome.error_summary
                    if outcome.abort_all:
                        break

    logger.warning("Gemini request unavailable (%s). Using the offline fallback.", last_error)
    return None
