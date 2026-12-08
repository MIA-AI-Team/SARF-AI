"""Map service: pilot area registry, Arabic/English location matching, distances, routing.

No external geocoding: locations are resolved via a curated alias dictionary
(`data/mock/areas.json`). Routing optionally uses OSRM and always falls back
to a deterministic Haversine straight-line estimate.
"""

from __future__ import annotations

import logging
import math
import re
from typing import Literal, Optional

import httpx
from pydantic import BaseModel, Field

from ..config import Settings, get_settings
from ..schemas import AreaId, InfrastructureProfile, LocationMatchResult, PilotArea
from . import data_loader

logger = logging.getLogger(__name__)

EARTH_RADIUS_KM = 6371.0088
# Urban detour factor applied to straight-line distance when OSRM is unavailable.
URBAN_DETOUR_FACTOR = 1.3
# Max distance for coordinate-only matching to a pilot area.
NEAREST_AREA_MAX_KM = 2.0

_AR_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
_AR_TATWEEL = "\u0640"
_AR_CHAR_MAP = str.maketrans(
    {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ة": "ه",
        "ى": "ي",
        "ؤ": "و",
        "ئ": "ي",
    }
)
_NON_WORD = re.compile(r"[^\w\s]", flags=re.UNICODE)
_WS = re.compile(r"\s+")
_LATIN = re.compile(r"[a-z]")


class AreaNotFoundError(KeyError):
    pass


class RouteEstimate(BaseModel):
    straight_line_km: float = Field(..., ge=0.0)
    driving_distance_km: float = Field(..., ge=0.0)
    estimated_eta_minutes: float = Field(..., ge=0.0)
    routing_method: Literal["osrm", "haversine_fallback"]


def normalize_arabic_and_latin(text: str) -> str:
    """Normalise Arabic letter variants, strip diacritics/punctuation, lowercase Latin."""
    if not text:
        return ""
    t = text.replace(_AR_TATWEEL, "")
    t = _AR_DIACRITICS.sub("", t)
    t = t.translate(_AR_CHAR_MAP)
    t = t.replace("'", "").replace("\u2019", "")  # children's -> childrens
    t = _NON_WORD.sub(" ", t.lower())
    return _WS.sub(" ", t).strip()


def haversine_distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def _alias_in_text(alias: str, text: str) -> bool:
    if _LATIN.search(alias):
        # Latin aliases need word boundaries ("raml" must not match "caramel").
        return re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", text) is not None
    # Arabic aliases: substring match tolerates attached prefixes (و / ب / في / عند).
    return alias in text


class MapService:
    def __init__(self, settings: Optional[Settings] = None, transport: Optional[httpx.BaseTransport] = None,
                 async_transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self.settings = settings or get_settings()
        self._transport = transport
        self._async_transport = async_transport
        self._areas = data_loader.load_areas()
        self._infra = data_loader.load_infrastructure()
        # (normalized_alias, area_id, original_alias), longest first for specificity.
        index: list[tuple[str, AreaId, str]] = []
        for area in self._areas.values():
            for alias in [*area.aliases_ar, *area.aliases_en, area.name_en, area.name_ar]:
                norm = normalize_arabic_and_latin(alias)
                if norm:
                    index.append((norm, area.area_id, alias))
        self._alias_index = sorted(set(index), key=lambda x: len(x[0]), reverse=True)

    # ---------------------------------------------------------------- registry
    def list_areas(self) -> list[PilotArea]:
        return list(self._areas.values())

    def get_area(self, area_id: AreaId | str) -> PilotArea:
        try:
            return self._areas[AreaId(area_id)]
        except (ValueError, KeyError) as exc:
            raise AreaNotFoundError(f"Unknown area '{area_id}'") from exc

    def get_infrastructure(self, area_id: AreaId | str) -> InfrastructureProfile:
        try:
            return self._infra[AreaId(area_id)]
        except (ValueError, KeyError) as exc:
            raise AreaNotFoundError(f"No infrastructure profile for '{area_id}'") from exc

    def nearest_area(self, latitude: float, longitude: float) -> tuple[PilotArea, float]:
        return min(
            ((a, haversine_distance_km(latitude, longitude, a.latitude, a.longitude)) for a in self._areas.values()),
            key=lambda x: x[1],
        )

    # ---------------------------------------------------------------- matching
    def match_location(
        self,
        text: str,
        hint_area_id: Optional[AreaId | str] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
    ) -> LocationMatchResult:
        normalized = normalize_arabic_and_latin(text or "")
        hint = AreaId(hint_area_id) if hint_area_id else None

        # 1. Exact area id typed by the user ("smouha").
        for area_id in self._areas:
            if normalized == area_id.value:
                return LocationMatchResult(matched=True, area_id=area_id, matched_alias=area_id.value,
                                           match_method="exact_id", confidence=1.0, normalized_query=normalized)

        # 2. Dictionary alias match (longest alias wins).
        hits: list[tuple[str, AreaId, str]] = [h for h in self._alias_index if _alias_in_text(h[0], normalized)]
        if hits:
            best_norm, best_area, best_alias = hits[0]
            competing = {h[1] for h in hits if h[1] != best_area and len(h[0]) >= len(best_norm) * 0.8}
            confidence = 0.95 if " " in best_norm or len(best_norm) >= 8 else 0.85
            if competing:
                confidence = 0.6
                if hint in competing:
                    best_area, confidence = hint, 0.7
                elif latitude is not None and longitude is not None:
                    near, _ = self.nearest_area(latitude, longitude)
                    if near.area_id in competing | {best_area}:
                        best_area = near.area_id
                        confidence = 0.7
            if hint == best_area:
                confidence = min(1.0, confidence + 0.05)
            return LocationMatchResult(matched=True, area_id=best_area, matched_alias=best_alias,
                                       match_method="dictionary_alias", confidence=round(confidence, 2),
                                       normalized_query=normalized)

        # 3. Reporter-selected area hint.
        if hint is not None:
            return LocationMatchResult(matched=True, area_id=hint, matched_alias=None, match_method="exact_id",
                                       confidence=0.75, normalized_query=normalized)

        # 4. GPS coordinates close to a pilot area.
        if latitude is not None and longitude is not None:
            near, dist = self.nearest_area(latitude, longitude)
            if dist <= NEAREST_AREA_MAX_KM:
                conf = round(max(0.4, 0.8 - 0.2 * dist), 2)
                return LocationMatchResult(matched=True, area_id=near.area_id, matched_alias=None,
                                           match_method="nearest_coordinates", confidence=conf,
                                           normalized_query=normalized)

        return LocationMatchResult(matched=False, match_method="unmatched", confidence=0.0,
                                   normalized_query=normalized)

    # ----------------------------------------------------------------- routing
    def _fallback_route(self, straight_km: float, avg_speed_kmh: float) -> RouteEstimate:
        driving = straight_km * URBAN_DETOUR_FACTOR
        return RouteEstimate(
            straight_line_km=round(straight_km, 3),
            driving_distance_km=round(driving, 3),
            estimated_eta_minutes=round(driving / avg_speed_kmh * 60.0, 1),
            routing_method="haversine_fallback",
        )

    def _osrm_url(self, o_lat: float, o_lon: float, d_lat: float, d_lon: float) -> str:
        base = self.settings.osrm_base_url.rstrip("/")
        return f"{base}/route/v1/driving/{o_lon},{o_lat};{d_lon},{d_lat}"

    def _parse_osrm(self, payload: dict, straight_km: float) -> RouteEstimate:
        if payload.get("code") != "Ok" or not payload.get("routes"):
            raise ValueError(f"OSRM returned code={payload.get('code')}")
        route = payload["routes"][0]
        return RouteEstimate(
            straight_line_km=round(straight_km, 3),
            driving_distance_km=round(float(route["distance"]) / 1000.0, 3),
            estimated_eta_minutes=round(float(route["duration"]) / 60.0, 1),
            routing_method="osrm",
        )

    def estimate_route_sync(self, origin_lat: float, origin_lon: float, dest_lat: float, dest_lon: float,
                            avg_speed_kmh: float = 30.0, use_osrm: Optional[bool] = None) -> RouteEstimate:
        straight = haversine_distance_km(origin_lat, origin_lon, dest_lat, dest_lon)
        if not (self.settings.osrm_enabled if use_osrm is None else use_osrm):
            return self._fallback_route(straight, avg_speed_kmh)
        try:
            with httpx.Client(timeout=self.settings.osrm_timeout_seconds, transport=self._transport) as c:
                resp = c.get(self._osrm_url(origin_lat, origin_lon, dest_lat, dest_lon), params={"overview": "false"})
                resp.raise_for_status()
                return self._parse_osrm(resp.json(), straight)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            logger.info("OSRM unavailable, using Haversine fallback: %s", exc)
            return self._fallback_route(straight, avg_speed_kmh)

    async def estimate_route(self, origin_lat: float, origin_lon: float, dest_lat: float, dest_lon: float,
                             avg_speed_kmh: float = 30.0, use_osrm: Optional[bool] = None) -> RouteEstimate:
        straight = haversine_distance_km(origin_lat, origin_lon, dest_lat, dest_lon)
        if not (self.settings.osrm_enabled if use_osrm is None else use_osrm):
            return self._fallback_route(straight, avg_speed_kmh)
        try:
            async with httpx.AsyncClient(timeout=self.settings.osrm_timeout_seconds,
                                         transport=self._async_transport) as c:
                resp = await c.get(self._osrm_url(origin_lat, origin_lon, dest_lat, dest_lon),
                                   params={"overview": "false"})
                resp.raise_for_status()
                return self._parse_osrm(resp.json(), straight)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            logger.info("OSRM unavailable, using Haversine fallback: %s", exc)
            return self._fallback_route(straight, avg_speed_kmh)


_map_service: Optional[MapService] = None


def get_map_service() -> MapService:
    global _map_service
    if _map_service is None:
        _map_service = MapService()
    return _map_service


def reset_map_service() -> None:
    global _map_service
    _map_service = None
