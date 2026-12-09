from html import escape

import streamlit as st

import api_client

STATUS_TEXT = {"pending_approval": "Waiting for operator approval", "approved": "Approved", "rejected": "Rejected"}


def render(areas, resources, plan):
    if not plan:
        st.info("No plan for this scenario yet. Press **Run assessment** at the top.")
        return
    area = {a["area_id"]: a["name_en"] for a in areas}
    res = {r["resource_id"]: r for r in resources}
    tasks = {t["task_id"]: t for t in plan.get("tasks_considered", [])}
    status = plan.get("approval_status", "pending_approval")
    ok = plan.get("verification_passed", False)

    st.markdown(f"**Verification:** {'✅ passed' if ok else '❌ failed'}")
    for e in plan.get("verification_errors", []):
        st.error(str(e))
    st.markdown(f"**Plan status:** {STATUS_TEXT.get(status, status)}")
    st.caption(plan.get("summary", ""))
    if status == "rejected":
        st.info("This plan was rejected. No units were reserved and the map no longer shows its routes. "
                "Press **Run assessment** to generate a new plan.")

    st.subheader("Rejected actions (not dispatched)" if status == "rejected" else "Proposed actions")
    for a in plan.get("assignments", []):
        t = tasks.get(a["task_id"], {})
        r = res.get(a["resource_id"], {})
        with st.container(border=True):
            st.markdown(f"**{r.get('name', a['resource_id'])} → {area.get(a['area_id'], a['area_id'])}**")
            st.markdown(f"{t.get('origin_type', '').replace('_', ' ').capitalize()}, {t.get('severity', '')}, "
                        f"priority {t.get('priority_score', 0):.0f} &nbsp;|&nbsp; {a['distance_km']} km, ETA {a['estimated_eta_minutes']:.0f} min "
                        f"({a['routing_method'].replace('_', ' ')})")
            st.markdown(f"<span class='muted'>{escape(a['rationale'])}</span>", unsafe_allow_html=True)
    if not plan.get("assignments"):
        st.info("No actions in this plan.")
    for u in plan.get("unassigned_tasks", []):
        if isinstance(u, dict):
            t = tasks.get(u.get("task_id"), u)
            st.warning(f"Unassigned: {area.get(t.get('area_id'), t.get('area_id', ''))} ({t.get('task_id', '')}). "
                       f"{u.get('reason', 'No compatible resource is free.')}")
        else:
            st.warning(f"Unassigned: {u}")

    def decide(decision):
        try:
            st.session_state.run["planning_result"] = api_client.decide(plan["plan_id"], decision)
            st.session_state.notice = None
        except Exception as e:
            st.session_state.notice = f"Decision failed: {e}"

    c1, c2, _ = st.columns([1, 1, 3])
    can = ok and status == "pending_approval"
    c1.button("Approve plan", type="primary", disabled=not can, on_click=decide, args=("approved",))
    c2.button("Reject plan", disabled=status != "pending_approval", on_click=decide, args=("rejected",))
    st.caption("Simulated plan. Approving marks the mock units as assigned. It does not dispatch real equipment.")
