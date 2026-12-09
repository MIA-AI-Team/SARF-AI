import streamlit as st

NAMES = {"weather_risk_agent": "Weather & Risk Agent", "citizen_report_agent": "Citizen Report Agent",
         "vision_agent": "Vision Agent", "planning_agent": "Planning Agent", "verify_plan": "Plan Verifier", "verification_layer": "Plan Verifier"}


def render(run, health):
    modes = (health or {}).get("integration_modes", {})
    if modes:
        st.markdown("**Backend modules**")
        for k, v in modes.items():
            st.markdown(f"{'🟢' if v == 'live_module' else '🟡'} {k.replace('_', ' ')}: "
                        f"{'live' if v == 'live_module' else 'placeholder stub'}")
    st.markdown("**Latest assessment run**")
    if not run:
        st.info("No run for this scenario yet. Press **Run assessment**.")
        return
    for log in run.get("agent_logs", []):
        label = NAMES.get(log["agent_name"], log["agent_name"])
        stage = log["stage"].replace("_", " ")
        st.markdown(f"**{label}** ({stage})")
        st.caption(log["message"])
    if not any(log["agent_name"] in {"citizen_report_agent", "vision_agent"} for log in run.get("agent_logs", [])):
        st.caption("Reports and photos are processed at intake. Planning can reuse saved evidence.")
    for e in run.get("errors", []):
        st.error(str(e))
    if run.get("used_stub_components"):
        st.caption("Stub components in this run: " + ", ".join(run["used_stub_components"]))
