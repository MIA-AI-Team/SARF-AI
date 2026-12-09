"""Tests for the deterministic risk engine (backend/app/core/risk_engine.py)."""

from __future__ import annotations

import pytest

from backend.app.api.deps import get_integration_modes, get_risk_evaluator
from backend.app.core.risk_engine import (
    MAX_EXPOSURE_BONUS,
    area_task_priority,
    assess_exposure,
    calculate_risk,
    classify_severity,
    evaluate_city_risk,
    rainfall_score,
)
from backend.app.schemas import AreaId, InfrastructureProfile, RiskSeverity
from backend.app.services.data_loader import load_infrastructure, scenario_snapshot

AREAS = (AreaId.SMOUHA, AreaId.SPORTING, AreaId.RAML)


def _scenario(name: str):
    return {a: scenario_snapshot(name, a) for a in AREAS}


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("mm", "expected"),
    [(0.0, 0), (0.99, 0), (1.0, 20), (2.9, 20), (3.0, 45), (6.9, 45),
     (7.0, 75), (14.9, 75), (15.0, 100), (80.0, 100)],
)
def test_rainfall_score_bands(mm: float, expected: float) -> None:
    assert rainfall_score(mm) == expected


def test_negative_rainfall_rejected() -> None:
    with pytest.raises(ValueError):
        rainfall_score(-1.0)


@pytest.mark.parametrize(
    ("score", "expected"),
    [(0, RiskSeverity.LOW), (34.99, RiskSeverity.LOW), (35, RiskSeverity.MODERATE),
     (64.99, RiskSeverity.MODERATE), (65, RiskSeverity.CRITICAL), (100, RiskSeverity.CRITICAL)],
)
def test_severity_thresholds(score: float, expected: RiskSeverity) -> None:
    assert classify_severity(score) == expected


def test_formula_matches_spec() -> None:
    r = calculate_risk(5.0, 10)  # S_r=45 -> 0.55*45 + 0.45*90
    assert r.risk_score == pytest.approx(65.25)
    assert r.rainfall_contribution + r.infrastructure_contribution == pytest.approx(r.risk_score)


def test_invalid_infrastructure_rejected() -> None:
    with pytest.raises(ValueError):
        calculate_risk(5.0, 120)


# ---------------------------------------------------------------------------
# The key claim: infrastructure is a real input, not decoration
# ---------------------------------------------------------------------------
def test_same_rain_worse_drainage_means_higher_risk() -> None:
    good = calculate_risk(5.0, infrastructure_quality=90)
    poor = calculate_risk(5.0, infrastructure_quality=10)
    assert poor.risk_score > good.risk_score
    assert poor.severity == RiskSeverity.CRITICAL
    assert good.severity == RiskSeverity.LOW


def test_less_rain_can_be_more_critical_with_poor_drainage() -> None:
    smouha_like = calculate_risk(5.0, 10)  # moderate rain, very poor drainage
    sporting_like = calculate_risk(10.0, 75)  # heavy rain, good drainage
    assert smouha_like.risk_score > sporting_like.risk_score


def test_low_rain_override_even_with_terrible_drainage() -> None:
    r = calculate_risk(0.5, infrastructure_quality=0)
    assert r.risk_score == pytest.approx(45.0)  # formula alone would say Moderate
    assert r.severity == RiskSeverity.LOW
    assert r.low_rainfall_override_applied is True


# ---------------------------------------------------------------------------
# Demo scenarios (protect the judge demo against accidental data changes)
# ---------------------------------------------------------------------------
def test_default_demo_scenario_outcomes() -> None:
    out = evaluate_city_risk(_scenario("default"), load_infrastructure())
    by_area = {p.area_id: p for p in out.predictions}

    assert by_area[AreaId.SMOUHA].risk_score == pytest.approx(65.25)
    assert by_area[AreaId.SMOUHA].severity == RiskSeverity.CRITICAL
    assert by_area[AreaId.SPORTING].risk_score == pytest.approx(52.50)
    assert by_area[AreaId.SPORTING].severity == RiskSeverity.MODERATE
    assert by_area[AreaId.RAML].risk_score == pytest.approx(31.25)
    assert by_area[AreaId.RAML].severity == RiskSeverity.LOW

    # Headline of the demo: Smouha gets LESS rain than Sporting but is MORE critical.
    assert by_area[AreaId.SMOUHA].max_precipitation_mm_3h < by_area[AreaId.SPORTING].max_precipitation_mm_3h
    assert out.highest_risk_area == AreaId.SMOUHA
    assert "Infrastructure weakness is the main driver" in by_area[AreaId.SMOUHA].explanation


def test_clear_sky_scenario_all_low() -> None:
    out = evaluate_city_risk(_scenario("clear_sky"), load_infrastructure())
    assert all(p.severity == RiskSeverity.LOW for p in out.predictions)
    assert all(p.low_rainfall_override_applied for p in out.predictions)


def test_severe_squall_scenario_all_critical() -> None:
    out = evaluate_city_risk(_scenario("severe_squall_contention"), load_infrastructure())
    assert all(p.severity == RiskSeverity.CRITICAL for p in out.predictions)


def test_accepts_string_keys_like_graph_state() -> None:
    snaps = {a.value: s for a, s in _scenario("default").items()}
    infra = {a.value: p for a, p in load_infrastructure().items()}
    out = evaluate_city_risk(snaps, infra)
    assert len(out.predictions) == 3


def test_missing_infrastructure_area_is_skipped_not_guessed() -> None:
    infra = load_infrastructure()
    infra.pop(AreaId.RAML)
    out = evaluate_city_risk(_scenario("default"), infra)
    assert {p.area_id for p in out.predictions} == {AreaId.SMOUHA, AreaId.SPORTING}


# ---------------------------------------------------------------------------
# Exposure (critical facilities) -> planning priority, NOT risk score
# ---------------------------------------------------------------------------
def test_exposure_from_mock_facilities() -> None:
    infra = load_infrastructure()
    assert assess_exposure(infra[AreaId.RAML]).bonus == 10  # Children's Hospital
    assert assess_exposure(infra[AreaId.SPORTING]).bonus == 5  # tram station
    assert assess_exposure(infra[AreaId.SMOUHA]).bonus == 0  # residential/commercial


def test_exposure_bonus_is_capped_and_supports_arabic() -> None:
    profile = InfrastructureProfile(
        area_id=AreaId.RAML,
        quality_score=50,
        drainage_capacity_class="fair",
        critical_facilities=["مستشفى الأطفال", "School", "محطة ترام"],
        data_source="test",
    )
    exp = assess_exposure(profile)
    assert exp.bonus == MAX_EXPOSURE_BONUS
    assert len(exp.life_critical_facilities) == 2


def test_exposure_never_changes_risk_score_or_severity() -> None:
    out = evaluate_city_risk(_scenario("default"), load_infrastructure())
    raml = next(p for p in out.predictions if p.area_id == AreaId.RAML)
    assert raml.risk_score == pytest.approx(31.25)
    assert raml.severity == RiskSeverity.LOW
    assert "Children's Hospital" in raml.explanation


def test_hospital_area_prioritised_in_severe_squall() -> None:
    infra = load_infrastructure()
    out = evaluate_city_risk(_scenario("severe_squall_contention"), infra)
    prio = {p.area_id: area_task_priority(p, infra[p.area_id]) for p in out.predictions}
    # Sporting R=66.25 (+5) vs Raml R=75.25 (+10): hospital access ranks clearly higher
    assert prio[AreaId.SMOUHA] == pytest.approx(95.5)
    assert prio[AreaId.RAML] == pytest.approx(85.25)
    assert prio[AreaId.SPORTING] == pytest.approx(71.25)
    assert all(v <= 100 for v in prio.values())
    # Also exposed directly on RiskPrediction so planning doesn't have to recompute it
    by_area = {p.area_id: p for p in out.predictions}
    assert by_area[AreaId.RAML].exposure_bonus == 10.0
    assert by_area[AreaId.RAML].recommended_priority_score == pytest.approx(85.25)


def test_no_exposure_bonus_without_rain() -> None:
    infra = load_infrastructure()
    out = evaluate_city_risk(_scenario("clear_sky"), infra)
    raml = next(p for p in out.predictions if p.area_id == AreaId.RAML)
    assert area_task_priority(raml, infra[AreaId.RAML]) == raml.risk_score
    assert raml.exposure_bonus == 0.0
    assert raml.recommended_priority_score == raml.risk_score


# ---------------------------------------------------------------------------
# Integration with Hana's backend: the real engine replaces the stub
# ---------------------------------------------------------------------------
def test_backend_uses_live_risk_engine() -> None:
    assert get_risk_evaluator().is_stub is False
    assert get_integration_modes()["risk_engine"] == "live_module"
