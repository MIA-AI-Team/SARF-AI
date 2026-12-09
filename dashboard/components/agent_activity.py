import streamlit as st

NAMES = {"weather_risk_agent": "Weather & Risk Agent", "citizen_report_agent": "Citizen Report Agent",
         "vision_agent": "Vision Agent", "planning_agent": "Planning Agent", "verify_plan": "Plan Verifier"}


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
        st.markdown(f"🟢 **{NAMES.get(log['agent_name'], log['agent_name'])}** ({log['stage'].replace('_', ' ')})  \n"
                    f"<span class='muted'>{log['message']}</span>", unsafe_allow_html=True)
    for name in ("citizen_report_agent", "vision_agent"):
        if not any(l["agent_name"] == name for l in run.get("agent_logs", [])):
            st.markdown(f"⚪ **{NAMES[name]}**: not part of this run  \n"
                        "<span class='muted'>Reports are processed when they are submitted.</span>", unsafe_allow_html=True)
    for e in run.get("errors", []):
        st.error(str(e))
    if run.get("used_stub_components"):
        st.caption("Stub components in this run: " + ", ".join(run["used_stub_components"]))
