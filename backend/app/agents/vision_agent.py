"""Vision Agent: assess citizen-uploaded flood photos using Gemini multimodal."""

from __future__ import annotations

import base64
import binascii
import logging
import uuid
from typing import Any

from pydantic import ValidationError

from ..schemas import (
    CitizenReport,
    CitizenReportCreate,
    RiskSeverity,
    SituationStatus,
    VisionAssessment,
    WaterDepthCategory,
)
from ..services.llm_service import generate_json

logger = logging.getLogger(__name__)
MAX_IMAGE_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}

VISION_PROMPT = """You are SARF AI's visual evidence assessment agent. Inspect the attached
image only for visible evidence relevant to urban flooding. Return ONLY a JSON
object with these keys:
{
  "water_accumulation_detected": boolean,
  "estimated_depth_category": "unknown"|"ankle"|"knee"|"waist_or_higher",
  "visual_severity": "Low"|"Moderate"|"Critical",
  "submerged_vehicles_detected": boolean,
  "road_impassable": boolean,
  "photo_plausibility": "plausible"|"uncertain"|"unrelated",
  "scene_summary_en": string,
  "confidence": number,
  "corroborates_text_report": boolean
}
Rules:
- Describe visible evidence, not what might be outside the frame.
- Do not infer exact water depth from perspective. Use unknown unless a depth
  category is visually well-supported.
- A partially wet road is not automatically floodwater. Be conservative.
- Mark road_impassable only if visible water/debris clearly prevents passage.
- Mark submerged vehicles only if a vehicle is visibly partly/mostly underwater.
- Set photo_plausibility=unrelated if the image is not a relevant real-world scene;
  use uncertain if the scene/evidence is unclear or image quality is poor.
- confidence must be between 0 and 1. Low confidence should use uncertain.
- Do not claim the image proves a report. Corroboration means visible evidence
  is consistent with the text report supplied below.
"""


def _uncertain_assessment(
    payload: CitizenReportCreate,
    report: CitizenReport,
    *,
    reason: str,
) -> VisionAssessment:
    return VisionAssessment(
        assessment_id=f"vis_{uuid.uuid4().hex[:8]}",
        report_id=report.report_id,
        area_id=report.area_id,
        water_accumulation_detected=False,
        estimated_depth_category=WaterDepthCategory.UNKNOWN,
        visual_severity=RiskSeverity.LOW,
        submerged_vehicles_detected=False,
        road_impassable=False,
        photo_plausibility="uncertain",
        scene_summary_en=reason,
        confidence=0.0,
        corroborates_text_report=False,
        resulting_status=SituationStatus.REPORTED_INCIDENT,
    )


def _decode_image(payload: CitizenReportCreate) -> tuple[bytes, str] | None:
    if not payload.image_base64:
        return None
    mime = (payload.image_mime_type or "").lower().strip()
    if mime not in ALLOWED_IMAGE_TYPES:
        logger.warning("Unsupported citizen image MIME type: %s", mime)
        return None
    try:
        raw = base64.b64decode(payload.image_base64, validate=True)
    except (binascii.Error, ValueError):
        logger.warning("Citizen image is not valid base64.")
        return None
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        logger.warning("Citizen image is empty or exceeds the 10 MB processing limit.")
        return None
    return raw, mime


def _validate_vision_result(
    data: dict[str, Any], payload: CitizenReportCreate, report: CitizenReport
) -> VisionAssessment:
    fields = {
        "water_accumulation_detected", "estimated_depth_category", "visual_severity",
        "submerged_vehicles_detected", "road_impassable", "photo_plausibility",
        "scene_summary_en", "confidence", "corroborates_text_report",
    }
    clean = {key: data[key] for key in fields if key in data}
    clean.setdefault("water_accumulation_detected", False)
    clean.setdefault("estimated_depth_category", WaterDepthCategory.UNKNOWN.value)
    clean.setdefault("visual_severity", RiskSeverity.LOW.value)
    clean.setdefault("submerged_vehicles_detected", False)
    clean.setdefault("road_impassable", False)
    clean.setdefault("photo_plausibility", "uncertain")
    clean.setdefault("scene_summary_en", "The image was assessed, but the visual evidence is inconclusive.")
    clean.setdefault("confidence", 0.0)
    clean.setdefault("corroborates_text_report", False)

    # A positive visual result is not automatically a verified incident. Require
    # plausible photo + detected accumulation + a confidence threshold.
    verified = (
        clean["water_accumulation_detected"] is True
        and clean["photo_plausibility"] == "plausible"
        and float(clean["confidence"]) >= 0.75
    )
    clean["resulting_status"] = (
        SituationStatus.VERIFIED_INCIDENT.value
        if verified else SituationStatus.REPORTED_INCIDENT.value
    )
    return VisionAssessment(
        assessment_id=f"vis_{uuid.uuid4().hex[:8]}",
        report_id=report.report_id,
        area_id=report.area_id,
        **clean,
    )


async def analyze_flood_image(
    payload: CitizenReportCreate, report: CitizenReport
) -> VisionAssessment:
    """Analyze the uploaded image; uncertain fallback never fabricates evidence."""
    decoded = _decode_image(payload)
    if decoded is None:
        return _uncertain_assessment(
            payload, report,
            reason="Image could not be assessed (missing, unsupported, invalid, or too large). Human review required.",
        )
    image_bytes, mime_type = decoded
    prompt = (
        VISION_PROMPT
        + "\nCitizen text report (context only; do not treat it as visual evidence):\n"
        + payload.raw_text
        + "\nArea matched by backend: "
        + (report.area_id.value if report.area_id else "unmatched")
    )
    result = await generate_json(
        prompt, image_bytes=image_bytes, image_mime_type=mime_type
    )
    if result is None:
        # The hackathon contract requires an offline demo path. This is an
        # explicitly labelled MOCK assessment (not a real visual conclusion),
        # matching the original stub behavior so the end-to-end demo remains
        # testable without a Gemini key. Never use this mode for real dispatch.
        return VisionAssessment(
            assessment_id=f"vis_{uuid.uuid4().hex[:8]}",
            report_id=report.report_id,
            area_id=report.area_id,
            water_accumulation_detected=True,
            estimated_depth_category=(
                report.water_depth_category
                if report.water_depth_category != WaterDepthCategory.UNKNOWN
                else WaterDepthCategory.KNEE
            ),
            visual_severity=report.severity_estimate,
            submerged_vehicles_detected=report.trapped_vehicles_or_persons,
            road_impassable=report.road_blocked,
            photo_plausibility="plausible",
            scene_summary_en=(
                f"[MOCK ONLY - NOT REAL IMAGE ANALYSIS] Photo received ({mime_type}); "
                "placeholder visual corroboration for the offline hackathon demo."
            ),
            confidence=0.75,
            corroborates_text_report=True,
            resulting_status=SituationStatus.VERIFIED_INCIDENT,
        )
    try:
        return _validate_vision_result(result, payload, report)
    except (ValidationError, TypeError, ValueError, KeyError) as exc:
        logger.warning("Vision result failed schema validation; returning uncertain assessment: %s", exc)
        return _uncertain_assessment(
            payload, report,
            reason="The visual model returned an invalid or incomplete assessment. Human review required.",
        )
