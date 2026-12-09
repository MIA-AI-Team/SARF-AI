"""Shared asynchronous Gemini client for structured text and photo assessments."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from typing import Any

import httpx

from ..config import get_settings

logger = logging.getLogger(__name__)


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


async def generate_json(
    prompt: str,
    *,
    image_bytes: bytes | None = None,
    image_mime_type: str | None = None,
    timeout_seconds: float = 20.0,
) -> dict[str, Any] | None:
    settings = get_settings()
    if not settings.gemini_api_key or (image_bytes is not None and not image_mime_type):
        return None

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if image_bytes is not None:
        parts.append({"inlineData": {
            "mimeType": image_mime_type,
            "data": base64.b64encode(image_bytes).decode("ascii"),
        }})
    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    headers = {"x-goog-api-key": settings.gemini_api_key}

    async def request() -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.post(url, headers=headers, json=payload)
            if response.status_code in {429, 503}:
                await asyncio.sleep(1.5)
                response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()

    try:
        result = await asyncio.wait_for(request(), timeout=timeout_seconds)
        parsed = json.loads(_strip_json_fence(_extract_json_text(result)))
        return parsed if isinstance(parsed, dict) else None
    except (asyncio.TimeoutError, httpx.HTTPError, AttributeError, TypeError, ValueError) as exc:
        logger.warning("Gemini request unavailable (%s). Using the offline fallback.", type(exc).__name__)
        return None
