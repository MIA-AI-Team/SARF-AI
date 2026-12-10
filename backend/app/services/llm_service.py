"""Shared asynchronous Gemini client for structured text and photo assessments."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from typing import Any

import httpx

from ..config import get_settings

logger = logging.getLogger(__name__)

# Per-model cooldown cache (model_name -> monotonic timestamp when eligible again)
# so daily-quota-exhausted models (HTTP 429) fail over immediately on subsequent calls.
_MODEL_COOLDOWN_UNTIL: dict[str, float] = {}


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


def _candidate_models(primary: str, fallbacks: list[str]) -> list[str]:
    ordered: list[str] = []
    for m in [primary, *(fallbacks or [])]:
        m = (m or "").strip()
        if m and m not in ordered:
            ordered.append(m)
    now = time.monotonic()
    available = [m for m in ordered if _MODEL_COOLDOWN_UNTIL.get(m, 0.0) <= now]
    # If all models are in cooldown, still try them in order in case quota reset.
    return available or ordered


def _parse_retry_cooldown_seconds(response: httpx.Response) -> float:
    """Inspect a 429 body to distinguish long/daily quota exhaustion from brief RPM throttling."""
    try:
        body = response.json()
        err = body.get("error") or {}
        msg = str(err.get("message") or "")
        if "PerDay" in msg or "requests per day" in msg.lower():
            return 600.0
        for detail in err.get("details") or []:
            retry_delay = detail.get("retryDelay")
            if isinstance(retry_delay, str) and retry_delay.endswith("s"):
                secs = float(retry_delay[:-1])
                return min(secs, 600.0)
    except Exception:
        pass
    return 0.0


async def _call_single_model(
    client: httpx.AsyncClient,
    model: str,
    headers: dict[str, str],
    parts: list[dict[str, Any]],
    thinking_level: str | None,
) -> dict[str, Any] | None:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    base_gen_config: dict[str, Any] = {
        "temperature": 0.1,
        "responseMimeType": "application/json",
    }
    gen_config = dict(base_gen_config)
    if thinking_level:
        gen_config["thinkingConfig"] = {"thinkingLevel": thinking_level}

    current_payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": gen_config,
    }

    for attempt in range(2):
        response = await client.post(url, headers=headers, json=current_payload)
        if response.status_code == 400 and "thinkingConfig" in current_payload["generationConfig"]:
            current_payload = {**current_payload, "generationConfig": base_gen_config}
            response = await client.post(url, headers=headers, json=current_payload)

        if response.status_code == 429:
            cooldown = _parse_retry_cooldown_seconds(response)
            if cooldown >= 15.0:
                _MODEL_COOLDOWN_UNTIL[model] = time.monotonic() + cooldown
                logger.info(
                    "Gemini model '%s' hit quota limit (cooldown %.0fs); failing over to next model.",
                    model,
                    cooldown,
                )
                return None
            if attempt == 0:
                await asyncio.sleep(1.5)
                continue
            _MODEL_COOLDOWN_UNTIL[model] = time.monotonic() + 30.0
            return None

        if response.status_code == 503 and attempt == 0:
            await asyncio.sleep(1.5)
            continue

        if response.status_code in {404, 503}:
            logger.info("Gemini model '%s' returned HTTP %s; trying next model.", model, response.status_code)
            return None

        response.raise_for_status()
        return response.json()
    return None


async def generate_json(
    prompt: str,
    *,
    image_bytes: bytes | None = None,
    image_mime_type: str | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any] | None:
    settings = get_settings()
    if not settings.gemini_api_key or (image_bytes is not None and not image_mime_type):
        return None

    effective_timeout = timeout_seconds if timeout_seconds is not None else settings.gemini_timeout_seconds
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if image_bytes is not None:
        parts.append({
            "inlineData": {
                "mimeType": image_mime_type,
                "data": base64.b64encode(image_bytes).decode("ascii"),
            }
        })
    headers = {"x-goog-api-key": settings.gemini_api_key}
    models_to_try = _candidate_models(settings.gemini_model, settings.gemini_fallback_models)

    last_error: str = "no models succeeded"
    async with httpx.AsyncClient(timeout=effective_timeout) as client:
        for model in models_to_try:
            try:
                result = await asyncio.wait_for(
                    _call_single_model(
                        client,
                        model,
                        headers,
                        parts,
                        settings.gemini_thinking_level,
                    ),
                    timeout=effective_timeout + 5.0,
                )
                if result is None:
                    continue
                parsed = json.loads(_strip_json_fence(_extract_json_text(result)))
                if isinstance(parsed, dict):
                    return parsed
            except (asyncio.TimeoutError, httpx.HTTPError, AttributeError, TypeError, ValueError) as exc:
                last_error = f"{model} -> {type(exc).__name__}: {exc}"
                logger.info("Gemini model '%s' failed (%s); trying next fallback if available.", model, last_error)
                continue

    logger.warning("Gemini request unavailable (%s). Using the offline fallback.", last_error)
    return None
