"""Citizen Report Agent: Egyptian Arabic reports -> shared CitizenReport schema."""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any

from pydantic import ValidationError

from ..schemas import (
    AreaId,
    CitizenReport,
    CitizenReportCreate,
    LocationMatchResult,
    RiskSeverity,
    SituationStatus,
    WaterDepthCategory,
)
from ..services.llm_service import generate_json
from ..services.map_service import normalize_arabic_and_latin

logger = logging.getLogger(__name__)

REPORT_EXTRACTION_PROMPT = """You are the Citizen Report Agent for SARF AI, an Alexandria, Egypt urban-flood
monitoring demo. Extract facts explicitly stated in the citizen's Egyptian Arabic
or English report. Do not infer facts that are not stated. Return ONLY one JSON
object with these keys:
{
  "extracted_location_text": string|null,
  "severity_estimate": "Low"|"Moderate"|"Critical",
  "urgency_score": number,
  "water_depth_category": "unknown"|"ankle"|"knee"|"waist_or_higher",
  "road_blocked": boolean,
  "trapped_vehicles_or_persons": boolean,
  "near_critical_facility": boolean,
  "summary_en": string,
  "keywords_ar": [string],
  "extraction_confidence": number,
  "needs_human_review": boolean
}
Rules:
- A report is a citizen claim, never a verified incident or a weather prediction.
- Severity and urgency must reflect the report wording, not assumptions about the area.
- Mark road_blocked only when the report says the road/street is blocked, closed,
  impassable, or vehicles cannot pass.
- Mark trapped_vehicles_or_persons only when people or vehicles are explicitly
  described as trapped, stranded, stuck, or unable to leave.
- Mark near_critical_facility only when a hospital, ambulance station, emergency
  service, or other critical facility is explicitly mentioned.
- Use water depth "unknown" unless a depth is clearly described. Do not turn
  "a lot of water" into knee/waist depth.
- urgency_score and extraction_confidence must be between 0 and 1.
- summary_en must be a short factual English summary. Do not add facts.
- If the text is ambiguous or contradictory, lower confidence and set
  needs_human_review=true.
"""

_SEVERE_TERMS = (
    "غرق", "غرقان", "غرقانه", "الركبه", "ركبه", "لحد الركبه", "محاصر",
    "عالق", "عالقين", "عطلانه", "عربيات عطلانه", "مياه عاليه جدا",
)
_BLOCKED_TERMS = ("مقفول", "مقطوع", "واقف", "مسدود", "مغلق", "مش عارفين نعدي", "مش بنعرف نعدي")
_TRAPPED_TERMS = ("محاصر", "عالق", "عالقين", "عربيه عطلانه", "عربيات عطلانه", "مش قادر يطلع")
_FACILITY_TERMS = ("مستشفي", "مستشفى", "اسعاف", "اطفال", "طوارئ", "hospital", "ambulance")


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    return any(term in text for term in terms)


def _fallback_extract(
    payload: CitizenReportCreate, location_match: LocationMatchResult
) -> dict[str, Any]:
    """Conservative offline extraction; unknown details remain unknown."""
    text = normalize_arabic_and_latin(payload.raw_text)
    blocked = _contains_any(text, tuple(normalize_arabic_and_latin(x) for x in _BLOCKED_TERMS)) or "blocked" in text
    trapped = _contains_any(text, tuple(normalize_arabic_and_latin(x) for x in _TRAPPED_TERMS)) or any(
        word in text for word in ("trapped", "stranded", "stuck")
    )
    facility = _contains_any(text, tuple(normalize_arabic_and_latin(x) for x in _FACILITY_TERMS))

    depth = WaterDepthCategory.UNKNOWN
    if any(term in text for term in ("لحد الوسط", "فوق الوسط", "waist", "waist deep")):
        depth = WaterDepthCategory.WAIST_OR_HIGHER
    elif any(term in text for term in ("لحد الركبه", "للركبه", "الركبه", "knee deep")):
        depth = WaterDepthCategory.KNEE
    elif any(term in text for term in ("لحد الكاحل", "الكاحل", "ankle deep")):
        depth = WaterDepthCategory.ANKLE

    severe = trapped or depth in {WaterDepthCategory.KNEE, WaterDepthCategory.WAIST_OR_HIGHER}
    if severe:
        severity, urgency = RiskSeverity.CRITICAL, 0.85
    elif blocked or facility:
        severity, urgency = RiskSeverity.MODERATE, 0.65
    else:
        severity, urgency = RiskSeverity.MODERATE, 0.5

    keywords = [
        term for term in ("مياه", "مطر", "شارع", "غرق", "مقفول", "محاصر", "مستشفى", "اسعاف")
        if normalize_arabic_and_latin(term) in text
    ]
    return {
        "extracted_location_text": location_match.matched_alias,
        "severity_estimate": severity.value,
        "urgency_score": urgency,
        "water_depth_category": depth.value,
        "road_blocked": blocked,
        "trapped_vehicles_or_persons": trapped,
        "near_critical_facility": facility,
        "summary_en": "Citizen reported possible water accumulation. Details require operator review.",
        "keywords_ar": keywords,
        "extraction_confidence": 0.45,
        "needs_human_review": True,
    }


def _safe_model_data(
    data: dict[str, Any], payload: CitizenReportCreate, location_match: LocationMatchResult
) -> CitizenReport:
    """Validate Gemini fields and enforce trusted location/status from backend."""
    allowed = {
        "severity_estimate", "urgency_score", "water_depth_category", "road_blocked",
        "trapped_vehicles_or_persons", "near_critical_facility", "summary_en",
        "keywords_ar", "extraction_confidence", "needs_human_review",
    }
    clean = {key: data[key] for key in allowed if key in data}
    clean.setdefault("summary_en", "Citizen reported possible water accumulation.")
    clean.setdefault("severity_estimate", RiskSeverity.MODERATE.value)
    clean.setdefault("urgency_score", 0.5)
    clean.setdefault("water_depth_category", WaterDepthCategory.UNKNOWN.value)
    clean.setdefault("road_blocked", False)
    clean.setdefault("trapped_vehicles_or_persons", False)
    clean.setdefault("near_critical_facility", False)
    clean.setdefault("keywords_ar", [])
    clean.setdefault("extraction_confidence", 0.0)
    clean.setdefault("needs_human_review", True)

    # A model cannot override the deterministic pilot-area dictionary match.
    confidence = location_match.confidence if location_match.matched else 0.0
    return CitizenReport(
        report_id=f"rep_{uuid.uuid4().hex[:8]}",
        raw_text=payload.raw_text,
        area_id=location_match.area_id if location_match.matched else None,
        extracted_location_text=(
            location_match.matched_alias
            or data.get("extracted_location_text")
        ),
        location_match_confidence=confidence,
        status=SituationStatus.REPORTED_INCIDENT,
        has_photo=payload.has_photo,
        needs_human_review=(
            bool(clean["needs_human_review"])
            or not location_match.matched
            or location_match.confidence < 0.7
        ),
        **{k: v for k, v in clean.items() if k != "needs_human_review"},
    )


async def analyze_citizen_report(
    payload: CitizenReportCreate, location_match: LocationMatchResult
) -> CitizenReport:
    """Analyze a citizen report and return the shared Pydantic CitizenReport."""
    prompt = (
        REPORT_EXTRACTION_PROMPT
        + "\nPilot location match from the backend (do not change it): "
        + (location_match.area_id.value if location_match.area_id else "unmatched")
        + f"\nLocation-match confidence: {location_match.confidence:.2f}"
        + "\nCitizen report:\n"
        + payload.raw_text
    )
    extracted = await generate_json(prompt)
    if extracted is None:
        extracted = _fallback_extract(payload, location_match)
    try:
        return _safe_model_data(extracted, payload, location_match)
    except (ValidationError, TypeError, ValueError, KeyError) as exc:
        logger.warning("Citizen report extraction failed validation; using safe fallback: %s", exc)
        fallback = _fallback_extract(payload, location_match)
        return _safe_model_data(fallback, payload, location_match)
