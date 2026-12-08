"""Infrastructure-aware flood risk engine (deterministic, no LLM, no LangGraph).

Formula agreed by the team (see the SARF AI build plan, section 5):

    R = 0.55 * S_r + 0.45 * (100 - Q_i)

    S_r = rainfall score (0..100) from the max hourly precipitation over 3 h
    Q_i = infrastructure (drainage) quality score (0..100, higher = better)

Severity bands:  0-34 Low | 35-64 Moderate | 65-100 Critical
Extra rule:      rainfall < 1 mm/h  ->  weather-based risk is forced to Low.

NOTE: this estimates flood *susceptibility* (predicted risk). It never claims
that a street is actually flooded - that comes from citizen reports / vision.

Public entry point used by the backend (auto-discovered in api/deps.py):
    evaluate_city_risk(weather_snapshots, infrastructure_profiles)

Exposure (critical facilities) - for the PLANNING step:
    The risk score R above stays exactly as agreed. Exposure answers a different
    question: "if this area floods, how bad is the impact?" (e.g. a hospital).
    `area_task_priority(prediction, infrastructure)` returns R + exposure bonus,
    ready to be used as ResponseTask.priority_score by the planning agent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Union

from ..schemas import (
    AreaId,
    AreaWeatherSnapshot,
    InfrastructureProfile,
    RiskPrediction,
    RiskSeverity,
    SituationStatus,
    WeatherRiskAgentOutput,
)

# ---------------------------------------------------------------------------
# Calibration constants (proposed demo values, NOT official Alexandria thresholds)
# ---------------------------------------------------------------------------
RAINFALL_WEIGHT = 0.55
INFRASTRUCTURE_WEIGHT = 0.45

NO_RAIN_THRESHOLD_MM_H = 1.0

# (upper bound in mm/h - exclusive, score, label). Checked in order.
RAINFALL_BANDS: tuple[tuple[float, float, str], ...] = (
    (1.0, 0.0, "no significant rain"),
    (3.0, 20.0, "light"),
    (7.0, 45.0, "moderate"),
    (15.0, 75.0, "heavy"),
    (float("inf"), 100.0, "very heavy"),
)

MODERATE_MIN_SCORE = 35.0
CRITICAL_MIN_SCORE = 65.0

# Exposure bonuses (added to task PRIORITY only, never to R or severity)
LIFE_CRITICAL_BONUS = 10.0  # hospitals, ambulance, schools...
MOBILITY_BONUS = 5.0  # stations, tram, underpasses... (access routes)
MAX_EXPOSURE_BONUS = 15.0

LIFE_CRITICAL_KEYWORDS: tuple[str, ...] = (
    "hospital", "clinic", "ambulance", "emergency", "school", "nursing",
    "مستشفى", "مستشفي", "اسعاف", "إسعاف", "طوارئ", "مدرسة",
)
MOBILITY_KEYWORDS: tuple[str, ...] = (
    "station", "tram", "metro", "underpass", "tunnel", "bridge",
    "محطة", "ترام", "نفق", "كوبري",
)


# ---------------------------------------------------------------------------
# Small pure building blocks (easy to unit-test)
# ---------------------------------------------------------------------------
def rainfall_score(max_precipitation_mm_h: float) -> float:
    """Convert max hourly rainfall (mm/h) into S_r (0..100)."""
    if max_precipitation_mm_h < 0:
        raise ValueError("Rainfall cannot be negative.")
    for upper, score, _label in RAINFALL_BANDS:
        if max_precipitation_mm_h < upper:
            return score
    return 100.0  # unreachable, kept for safety


def rainfall_label(max_precipitation_mm_h: float) -> str:
    for upper, _score, label in RAINFALL_BANDS:
        if max_precipitation_mm_h < upper:
            return label
    return "very heavy"


def classify_severity(risk_score: float) -> RiskSeverity:
    if risk_score >= CRITICAL_MIN_SCORE:
        return RiskSeverity.CRITICAL
    if risk_score >= MODERATE_MIN_SCORE:
        return RiskSeverity.MODERATE
    return RiskSeverity.LOW


@dataclass(frozen=True)
class RiskResult:
    """Plain result of the formula, independent of any schema/API."""

    rainfall_score: float
    rainfall_contribution: float  # 0.55 * S_r
    infrastructure_contribution: float  # 0.45 * (100 - Q_i)
    risk_score: float
    severity: RiskSeverity
    low_rainfall_override_applied: bool


def calculate_risk(max_precipitation_mm_h: float, infrastructure_quality: float) -> RiskResult:
    """Core formula: R = 0.55*S_r + 0.45*(100 - Q_i), plus the low-rain rule."""
    if not 0.0 <= infrastructure_quality <= 100.0:
        raise ValueError("Infrastructure quality must be between 0 and 100.")

    s_r = rainfall_score(max_precipitation_mm_h)
    rain_part = RAINFALL_WEIGHT * s_r
    infra_part = INFRASTRUCTURE_WEIGHT * (100.0 - infrastructure_quality)
    risk = round(rain_part + infra_part, 2)

    low_override = max_precipitation_mm_h < NO_RAIN_THRESHOLD_MM_H
    severity = RiskSeverity.LOW if low_override else classify_severity(risk)

    return RiskResult(
        rainfall_score=s_r,
        rainfall_contribution=round(rain_part, 2),
        infrastructure_contribution=round(infra_part, 2),
        risk_score=risk,
        severity=severity,
        low_rainfall_override_applied=low_override,
    )


# ---------------------------------------------------------------------------
# Schema-level functions (what the agent / API use)
# ---------------------------------------------------------------------------
def _build_explanation(
    snapshot: AreaWeatherSnapshot, infra: InfrastructureProfile, result: RiskResult
) -> str:
    mm = snapshot.max_precipitation_mm_3h
    base = (
        f"Max rainfall {mm:.1f} mm/h ({rainfall_label(mm)}, S_r={result.rainfall_score:.0f}) "
        f"contributes {result.rainfall_contribution:.2f}; drainage quality "
        f"Q_i={infra.quality_score:.0f} ({infra.drainage_capacity_class.value}) contributes "
        f"{result.infrastructure_contribution:.2f}. R={result.risk_score:.2f} -> "
        f"{result.severity.value}."
    )
    if result.low_rainfall_override_applied:
        base += " Rainfall below 1 mm/h, so weather-based risk is forced to Low."
    elif result.infrastructure_contribution > result.rainfall_contribution:
        base += " Infrastructure weakness is the main driver of this risk."
    else:
        base += " Rainfall intensity is the main driver of this risk."
    exposure = assess_exposure(infra)
    if exposure.bonus > 0:
        base += f" Exposure for planning priority: {exposure.reason}."
    if infra.is_mock:
        base += " (Infrastructure values are simulated demo data.)"
    return base


def assess_area_risk(
    snapshot: AreaWeatherSnapshot, infrastructure: InfrastructureProfile
) -> RiskPrediction:
    """Risk for one area, returned as the shared RiskPrediction schema."""
    if AreaId(snapshot.area_id) != AreaId(infrastructure.area_id):
        raise ValueError(
            f"Area mismatch: weather={snapshot.area_id} infrastructure={infrastructure.area_id}"
        )

    result = calculate_risk(snapshot.max_precipitation_mm_3h, infrastructure.quality_score)
    exposure = assess_exposure(infrastructure)
    applied_bonus = 0.0 if result.low_rainfall_override_applied else exposure.bonus
    priority = round(min(100.0, result.risk_score + applied_bonus), 2)

    return RiskPrediction(
        area_id=snapshot.area_id,
        status=SituationStatus.PREDICTED_RISK,
        max_precipitation_mm_3h=snapshot.max_precipitation_mm_3h,
        rainfall_score=result.rainfall_score,
        infrastructure_quality_score=infrastructure.quality_score,
        risk_score=result.risk_score,
        severity=result.severity,
        low_rainfall_override_applied=result.low_rainfall_override_applied,
        exposure_bonus=applied_bonus,
        recommended_priority_score=priority,
        weather_source_type=snapshot.source_type,
        explanation=_build_explanation(snapshot, infrastructure, result),
    )


# ---------------------------------------------------------------------------
# Exposure: critical facilities raise task PRIORITY (planning), not risk R
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ExposureAssessment:
    bonus: float
    life_critical_facilities: tuple[str, ...]
    mobility_facilities: tuple[str, ...]
    reason: str


def _matches(text: str, keywords: tuple[str, ...]) -> bool:
    low = text.lower()
    return any(k in low for k in keywords)


def assess_exposure(infrastructure: InfrastructureProfile) -> ExposureAssessment:
    """Score what is at stake in an area based on its critical facilities."""
    facilities = infrastructure.critical_facilities or []
    life = tuple(f for f in facilities if _matches(f, LIFE_CRITICAL_KEYWORDS))
    mobility = tuple(
        f for f in facilities if f not in life and _matches(f, MOBILITY_KEYWORDS)
    )

    bonus = (LIFE_CRITICAL_BONUS if life else 0.0) + (MOBILITY_BONUS if mobility else 0.0)
    bonus = min(bonus, MAX_EXPOSURE_BONUS)

    parts = []
    if life:
        parts.append(f"life-critical facility ({', '.join(life)}) +{LIFE_CRITICAL_BONUS:.0f}")
    if mobility:
        parts.append(f"access route ({', '.join(mobility)}) +{MOBILITY_BONUS:.0f}")
    reason = "; ".join(parts) if parts else "no life-critical or access facilities listed"

    return ExposureAssessment(
        bonus=bonus,
        life_critical_facilities=life,
        mobility_facilities=mobility,
        reason=reason,
    )


def area_task_priority(
    prediction: RiskPrediction, infrastructure: InfrastructureProfile
) -> float:
    """Priority (0..100) for a preventive area task: R + exposure bonus.

    Intended for ResponseTask.priority_score in the planning step.
    Low-rain areas (override applied) get no bonus: no weather trigger, no task boost.
    """
    if AreaId(prediction.area_id) != AreaId(infrastructure.area_id):
        raise ValueError("Area mismatch between prediction and infrastructure profile.")
    if prediction.low_rainfall_override_applied:
        return round(prediction.risk_score, 2)
    bonus = assess_exposure(infrastructure).bonus
    return round(min(100.0, prediction.risk_score + bonus), 2)


AreaKey = Union[AreaId, str]


def evaluate_city_risk(
    weather_snapshots: Mapping[AreaKey, AreaWeatherSnapshot],
    infrastructure_profiles: Mapping[AreaKey, InfrastructureProfile],
) -> WeatherRiskAgentOutput:
    """Risk for all areas. Accepts keys as AreaId or plain strings ("smouha").

    The API passes AreaId keys; the LangGraph state uses string keys - both work.
    Areas without an infrastructure profile are skipped (never guessed).
    """
    infra_by_id = {AreaId(k): v for k, v in infrastructure_profiles.items()}

    predictions: list[RiskPrediction] = []
    for key, snapshot in weather_snapshots.items():
        area_id = AreaId(key)
        infra = infra_by_id.get(area_id)
        if infra is None:
            continue
        predictions.append(assess_area_risk(snapshot, infra))

    predictions.sort(key=lambda p: p.risk_score, reverse=True)
    highest = predictions[0].area_id if predictions else None
    return WeatherRiskAgentOutput(predictions=predictions, highest_risk_area=highest)
