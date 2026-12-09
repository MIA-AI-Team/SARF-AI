"""Weather & Risk Agent node for the SARF AI LangGraph workflow.

Reads `weather_snapshots` and `infrastructure_profiles` from the shared state,
runs the deterministic `evaluate_city_risk` engine, and writes only to its own
output channel (`weather_result`) plus `agent_logs` (or `errors` on failure).
"""

from __future__ import annotations

from typing import Any

from ..core.risk_engine import evaluate_city_risk
from ..schemas import AgentLogEntry, SARFGraphState


def run_weather_risk_node(state: SARFGraphState) -> dict[str, Any]:
    """LangGraph node: evaluate flood susceptibility for all pilot areas."""
    weather_snapshots = state.get("weather_snapshots") or {}
    infrastructure_profiles = state.get("infrastructure_profiles") or {}

    try:
        output = evaluate_city_risk(weather_snapshots, infrastructure_profiles)
        highest = output.highest_risk_area.value if output.highest_risk_area else "none"
        summary = ", ".join(
            f"{p.area_id.value}={p.severity.value} ({p.risk_score:.1f})"
            for p in output.predictions
        )
        return {
            "weather_result": output,
            "agent_logs": [
                AgentLogEntry(
                    agent_name="weather_risk_agent",
                    stage="risk_evaluation",
                    message=(
                        f"Evaluated {len(output.predictions)} areas "
                        f"[{summary}]; highest_risk={highest}."
                    ),
                )
            ],
        }
    except Exception as exc:
        err = f"weather_risk_agent failed: {exc}"
        return {
            "weather_result": None,
            "errors": [err],
            "agent_logs": [
                AgentLogEntry(
                    agent_name="weather_risk_agent",
                    stage="risk_evaluation",
                    message=f"ERROR: {err}",
                )
            ],
        }
