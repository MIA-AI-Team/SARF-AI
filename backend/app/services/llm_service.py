from __future__ import annotations
import asyncio, base64, json, logging
from typing import Any, Optional
import httpx
from ..config import get_settings

logger = logging.getLogger(__name__)

def _extract_json_text(d):
    for c in d.get("candidates") or []:
        for p in (c.get("content") or {}).get("parts") or []:
            if isinstance(p.get("text"), str) and p["text"].strip():
                return p["text"].strip()
    raise ValueError("No text")

def _strip_json_fence(t):
    t = t.strip()
    if t.startswith("```"):
        lines = [l for l in t.splitlines() if not l.strip().startswith("```")]
        t = chr(10).join(lines).strip()
    return t

async def generate_json(prompt: str, *, image_bytes: Optional[bytes] = None, image_mime_type: Optional[str] = None, timeout_seconds: float = 45.0) -> Optional[dict[str, Any]]:
    s = get_settings()
    if not s.gemini_api_key:
        return None
    if image_bytes is not None and not image_mime_type:
        return None
    url = "https" + f"://generativelanguage.googleapis.com/v1beta/models/{s.gemini_model}:generateContent"
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if image_bytes is not None:
        parts.append({"inline_data": {"mime_type": image_mime_type, "data": base64.b64encode(image_bytes).decode("ascii")}})
    payload = {"contents": [{"role": "user", "parts": parts}], "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}}
    headers = {"x-goog-api-key": s.gemini_api_key}
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            for i in range(3):
                r = await client.post(url, headers=headers, json=payload)
                if r.status_code in {429, 503} and i < 2:
                    await asyncio.sleep(1.5 * (i + 1))
                    continue
                r.raise_for_status()
                data = r.json()
                break
        parsed = json.loads(_strip_json_fence(_extract_json_text(data)))
        return parsed if isinstance(parsed, dict) else None
    except Exception as exc:
        logger.warning("Gemini request failed; agent fallback will be used: %r", exc)
        return None
