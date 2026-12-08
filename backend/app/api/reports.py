"""Citizen report intake endpoints (`/reports`): JSON + base64 primary & multipart upload."""

from __future__ import annotations

import base64
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status

from ..schemas import AreaId, CitizenReportCreate, SituationStatus
from ..services.map_service import MapService
from ..services.state_store import DemoSessionStore, ReportRecord
from .deps import (
    ReportIntelligenceProtocol,
    get_map_service_dep,
    get_report_processor,
    get_session_store_dep,
)

router = APIRouter(prefix="/reports", tags=["reports"])

MAX_IMAGE_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


async def _process_and_store_report(
    payload: CitizenReportCreate,
    map_service: MapService,
    processor: ReportIntelligenceProtocol,
    store: DemoSessionStore,
) -> ReportRecord:
    location_match = map_service.match_location(
        text=payload.raw_text,
        hint_area_id=payload.reporter_hint_area_id,
        latitude=payload.latitude,
        longitude=payload.longitude,
    )
    report, vision = await processor.analyze_report(payload, location_match)
    stubs: list[str] = []
    if processor.is_stub:
        stubs.append("citizen_report_agent")
        if vision is not None:
            stubs.append("vision_agent")
    record = ReportRecord(
        report=report,
        vision_assessment=vision,
        location_match=location_match,
        used_stub=processor.is_stub,
        stub_components=stubs,
    )
    return store.add_report(record)


@router.post("", response_model=ReportRecord, status_code=status.HTTP_201_CREATED)
async def submit_citizen_report(
    payload: CitizenReportCreate,
    map_service: MapService = Depends(get_map_service_dep),
    processor: ReportIntelligenceProtocol = Depends(get_report_processor),
    store: DemoSessionStore = Depends(get_session_store_dep),
) -> ReportRecord:
    """Primary JSON contract for Egyptian Arabic citizen reports (+ optional base64 photo)."""
    return await _process_and_store_report(payload, map_service, processor, store)


@router.post("/upload", response_model=ReportRecord, status_code=status.HTTP_201_CREATED)
async def upload_citizen_report(
    raw_text: str = Form(..., min_length=3, max_length=2000),
    reporter_hint_area_id: Optional[AreaId] = Form(default=None),
    latitude: Optional[float] = Form(default=None),
    longitude: Optional[float] = Form(default=None),
    image: Optional[UploadFile] = File(default=None),
    map_service: MapService = Depends(get_map_service_dep),
    processor: ReportIntelligenceProtocol = Depends(get_report_processor),
    store: DemoSessionStore = Depends(get_session_store_dep),
) -> ReportRecord:
    """Convenience multipart/form-data wrapper that converts uploads to `CitizenReportCreate`."""
    image_base64: Optional[str] = None
    image_mime_type: Optional[str] = None
    image_filename: Optional[str] = None

    if image is not None:
        content_type = image.content_type or ""
        if not content_type.startswith("image/"):
            raise HTTPException(
                status_code=422,
                detail=f"Uploaded file must have an image/* MIME type (got '{content_type or 'unknown'}').",
            )
        raw_bytes = await image.read()
        if not raw_bytes:
            raise HTTPException(
                status_code=422,
                detail="Uploaded image file is empty.",
            )
        if len(raw_bytes) > MAX_IMAGE_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Uploaded image exceeds the 10 MB limit.",
            )
        image_base64 = base64.b64encode(raw_bytes).decode("ascii")
        image_mime_type = content_type
        image_filename = image.filename

    try:
        payload = CitizenReportCreate(
            raw_text=raw_text,
            reporter_hint_area_id=reporter_hint_area_id,
            latitude=latitude,
            longitude=longitude,
            image_base64=image_base64,
            image_mime_type=image_mime_type,
            image_filename=image_filename,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return await _process_and_store_report(payload, map_service, processor, store)


@router.get("", response_model=list[ReportRecord])
def list_citizen_reports(
    area_id: Optional[AreaId] = Query(default=None),
    situation_status: Optional[SituationStatus] = Query(default=None, alias="status"),
    store: DemoSessionStore = Depends(get_session_store_dep),
) -> list[ReportRecord]:
    """List submitted citizen reports in the active demo session."""
    return store.list_reports(area_id=area_id, status=situation_status)


@router.get("/{report_id}", response_model=ReportRecord)
def get_citizen_report(
    report_id: str,
    store: DemoSessionStore = Depends(get_session_store_dep),
) -> ReportRecord:
    """Fetch a single citizen report and optional vision assessment by ID."""
    record = store.get_report(report_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Report '{report_id}' not found"
        )
    return record
