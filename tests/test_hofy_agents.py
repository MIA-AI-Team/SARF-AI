"""Offline acceptance tests for Hofy's Citizen Report and Vision agents."""

from __future__ import annotations

import base64

import pytest

from backend.app.agents import citizen_report_agent, vision_agent
from backend.app.schemas import (
    AreaId,
    CitizenReportCreate,
    LocationMatchResult,
    RiskSeverity,
    SituationStatus,
    VisionAssessment,
    WaterDepthCategory,
)


@pytest.fixture
def smouha_match() -> LocationMatchResult:
    return LocationMatchResult(
        matched=True,
        area_id=AreaId.SMOUHA,
        matched_alias="سموحة",
        match_method="dictionary_alias",
        confidence=0.95,
        normalized_query="مياه في سموحه",
    )


@pytest.mark.asyncio
async def test_report_agent_offline_arabic_report(monkeypatch, smouha_match):
    async def no_gemini(*args, **kwargs):
        return None

    monkeypatch.setattr(citizen_report_agent, "generate_json", no_gemini)
    payload = CitizenReportCreate(raw_text="في مياه كتير في شارع فوزي معاذ في سموحة والشارع مقفول")
    report = await citizen_report_agent.analyze_citizen_report(payload, smouha_match)

    assert report.area_id == AreaId.SMOUHA
    assert report.status == SituationStatus.REPORTED_INCIDENT
    assert report.road_blocked is True
    assert report.has_photo is False
    assert report.needs_human_review is True  # offline extraction is explicitly low-confidence
    assert report.extraction_confidence < 0.7


@pytest.mark.asyncio
async def test_report_agent_uses_gemini_fields_but_not_model_area(monkeypatch, smouha_match):
    async def fake_gemini(prompt, **kwargs):
        return {
            "extracted_location_text": "Raml",
            "severity_estimate": "Critical",
            "urgency_score": 0.9,
            "water_depth_category": "knee",
            "road_blocked": True,
            "trapped_vehicles_or_persons": False,
            "near_critical_facility": False,
            "summary_en": "Floodwater blocks a road.",
            "keywords_ar": ["مياه"],
            "extraction_confidence": 0.91,
            "needs_human_review": False,
        }

    monkeypatch.setattr(citizen_report_agent, "generate_json", fake_gemini)
    payload = CitizenReportCreate(raw_text="في مياه في سموحة والشارع مقفول")
    report = await citizen_report_agent.analyze_citizen_report(payload, smouha_match)

    assert report.area_id == AreaId.SMOUHA  # authoritative map-service match wins
    assert report.severity_estimate == RiskSeverity.CRITICAL
    assert report.water_depth_category == WaterDepthCategory.KNEE
    assert report.needs_human_review is False


@pytest.mark.asyncio
async def test_vision_agent_offline_returns_uncertain_evidence(monkeypatch, smouha_match):
    async def no_gemini(*args, **kwargs):
        return None

    monkeypatch.setattr(vision_agent, "generate_json", no_gemini)
    raw_image = b"fake-image-bytes"
    payload = CitizenReportCreate(
        raw_text="في مياه في سموحة",
        image_base64=base64.b64encode(raw_image).decode("ascii"),
        image_mime_type="image/jpeg",
    )
    report = await citizen_report_agent.analyze_citizen_report(payload, smouha_match)
    assessment = await vision_agent.analyze_flood_image(payload, report)

    assert isinstance(assessment, VisionAssessment)
    assert assessment.water_accumulation_detected is False
    assert assessment.photo_plausibility == "uncertain"
    assert assessment.confidence == 0
    assert assessment.resulting_status == SituationStatus.REPORTED_INCIDENT
    assert assessment.report_id == report.report_id
    assert assessment.area_id == report.area_id


@pytest.mark.asyncio
async def test_vision_agent_requires_confidence_for_verification(monkeypatch, smouha_match):
    async def fake_gemini(prompt, **kwargs):
        return {
            "water_accumulation_detected": True,
            "estimated_depth_category": "ankle",
            "visual_severity": "Moderate",
            "submerged_vehicles_detected": False,
            "road_impassable": False,
            "photo_plausibility": "plausible",
            "scene_summary_en": "Visible standing water on a street.",
            "confidence": 0.72,
            "corroborates_text_report": True,
        }

    monkeypatch.setattr(vision_agent, "generate_json", fake_gemini)
    payload = CitizenReportCreate(
        raw_text="في مياه في سموحة",
        image_base64=base64.b64encode(b"image").decode("ascii"),
        image_mime_type="image/jpeg",
    )
    report = await citizen_report_agent.analyze_citizen_report(
        CitizenReportCreate(raw_text=payload.raw_text), smouha_match
    )
    assessment = await vision_agent.analyze_flood_image(payload, report)

    assert assessment.water_accumulation_detected is True
    assert assessment.resulting_status == SituationStatus.REPORTED_INCIDENT


@pytest.mark.asyncio
async def test_vision_agent_marks_high_confidence_plausible_image_verified(monkeypatch, smouha_match):
    async def fake_gemini(prompt, **kwargs):
        return {
            "water_accumulation_detected": True,
            "estimated_depth_category": "ankle",
            "visual_severity": "Moderate",
            "submerged_vehicles_detected": False,
            "road_impassable": False,
            "photo_plausibility": "plausible",
            "scene_summary_en": "Visible floodwater covers part of the street.",
            "confidence": 0.88,
            "corroborates_text_report": True,
        }

    monkeypatch.setattr(vision_agent, "generate_json", fake_gemini)
    payload = CitizenReportCreate(
        raw_text="في مياه في سموحة",
        image_base64=base64.b64encode(b"image").decode("ascii"),
        image_mime_type="image/jpeg",
    )
    report = await citizen_report_agent.analyze_citizen_report(
        CitizenReportCreate(raw_text=payload.raw_text), smouha_match
    )
    assessment = await vision_agent.analyze_flood_image(payload, report)

    assert assessment.resulting_status == SituationStatus.VERIFIED_INCIDENT


@pytest.mark.asyncio
async def test_vision_agent_rejects_invalid_mime_type(smouha_match):
    payload = CitizenReportCreate(
        raw_text="في مياه في سموحة",
        image_base64=base64.b64encode(b"not-an-image").decode("ascii"),
        image_mime_type="image/svg+xml",
    )
    report = await citizen_report_agent.analyze_citizen_report(
        CitizenReportCreate(raw_text=payload.raw_text), smouha_match
    )
    assessment = await vision_agent.analyze_flood_image(payload, report)
    assert assessment.photo_plausibility == "uncertain"
    assert assessment.confidence == 0.0


@pytest.mark.asyncio
async def test_llm_service_fails_over_on_daily_429_and_unsupported_thinking_config(monkeypatch):
    import httpx
    from backend.app.config import get_settings
    from backend.app.services import llm_service

    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.8-flash")
    monkeypatch.setattr(settings, "gemini_fallback_models", ["gemini-legacy-flash"])
    monkeypatch.setattr(settings, "gemini_thinking_level", "LOW")

    calls: list[tuple[str, bool]] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url: str, *, headers=None, json=None):
            has_thinking = "thinkingConfig" in json["generationConfig"]
            calls.append((url, has_thinking))
            req = httpx.Request("POST", url)
            if "gemini-3.8-flash" in url:
                return httpx.Response(
                    429,
                    json={"error": {"message": "Generate content requests per day limit exceeded"}},
                    request=req,
                )
            if has_thinking:
                return httpx.Response(400, json={"error": {"message": "Unknown field thinkingConfig"}}, request=req)
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]},
                request=req,
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeAsyncClient)
    result = await llm_service.generate_json("Return JSON")
    assert result == {"ok": True}
    assert len(calls) == 3
    assert not llm_service.get_gemini_key_manager().is_key_available("test-key", "gemini-3.8-flash")
