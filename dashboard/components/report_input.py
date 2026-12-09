import base64

import streamlit as st

import api_client

SAMPLES = ["في مياه كتير في شارع سموحة والعربيات مش عارفة تعدي، الطريق شبه مقطوع",
           "المية وصلت لركبة قدام سور نادي سبورتنج",
           "مياه الأمطار متجمعة قدام مستشفى اطفال الرمل والعربيات مش قادرة توصل"]


def render(areas, on_sent):
    names = {a["area_id"]: a["name_en"] for a in areas}
    aliases = {a["area_id"]: (a.get("aliases_ar") or [a["name_ar"]])[0] for a in areas}
    st.markdown("Write the report in Egyptian Arabic. Add a photo if you have one.")

    def use_sample():
        st.session_state.draft = SAMPLES[st.session_state.sample_i % len(SAMPLES)]
        st.session_state.sample_i += 1

    def send(text, area_choice, image):
        full = text if area_choice == "Detect from text" else f"{text} {aliases[area_choice]}"
        b64 = base64.b64encode(image.getvalue()).decode() if image else None
        try:
            api_client.submit_report(full, b64, image.type if image else None)
            st.session_state.draft = ""
            st.session_state.notice = None
            on_sent()
        except Exception as e:
            st.session_state.notice = f"Report failed: {e}"

    st.button("Use a sample report", on_click=use_sample)
    text = st.text_area("Report (Arabic)", key="draft", height=110, placeholder="اكتب البلاغ هنا...").strip()
    c1, c2 = st.columns(2)
    choice = c1.selectbox("Location (only if SARF can't detect it)", ["Detect from text"] + list(names),
                          format_func=lambda x: x if x == "Detect from text" else names[x])
    image = c2.file_uploader("Photo (optional)", type=["jpg", "jpeg", "png"])
    if image:
        c2.image(image, width=160)
    st.button("Send report", type="primary", disabled=not text, on_click=send, args=(text, choice, image))

    st.subheader("Reports received")
    try:
        items = api_client.reports()
    except Exception as e:
        st.error(f"Could not load reports: {e}")
        return
    if not items:
        st.info("No reports yet. Send one above; the extracted details appear here and the plan updates.")
    for it in reversed(items):
        r, loc = it["report"], it.get("location_match") or {}
        with st.container(border=True):
            st.markdown(f"<div dir='rtl' class='card-ar'>{r['raw_text']}</div>", unsafe_allow_html=True)
            where = names.get(r.get("area_id")) or "Location not detected. Choose one manually and resend."
            st.markdown(f"**Area:** {where} ({loc.get('confidence', 0):.0%} match) &nbsp; **Severity:** {r['severity_estimate']} "
                        f"&nbsp; **Road blocked:** {'yes' if r['road_blocked'] else 'no'} &nbsp; **Water depth:** {r['water_depth_category']}")
            st.markdown(f"<span class='muted'>{r['summary_en']}</span>", unsafe_allow_html=True)
            if r.get("needs_human_review"):
                st.warning("Flagged for human review.")
            if it.get("vision_assessment"):
                _vision_card(it["vision_assessment"])
            st.caption(f"Status: {r['status'].replace('_', ' ')}"
                       + (" | produced by a stub module" if it.get("used_stub") else ""))


def _pick(d, *keys):
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return None


def _vision_card(v):
    """Field names are tolerant: the first matching alias wins; anything unrecognised stays in the raw JSON expander."""
    water = _pick(v, "water_visible", "water_detected", "water_present", "water_accumulation_detected", "flooding_visible")
    conf = _pick(v, "confidence", "confidence_score")
    sev = _pick(v, "severity_estimate", "severity", "water_severity")
    depth = _pick(v, "water_depth_category", "depth_category")
    evidence = _pick(v, "evidence", "evidence_text", "explanation", "rationale", "summary_en")
    review = bool(_pick(v, "needs_human_review", "uncertain"))
    with st.container(border=True):
        st.markdown("**Photo assessment**")
        c1, c2, c3 = st.columns(3)
        c1.metric("Water visible", "Unknown" if water is None else ("Yes" if water else "No"))
        c2.metric("Confidence", f"{float(conf):.0%}" if isinstance(conf, (int, float)) else "n/a")
        c3.metric("Severity", str(sev or depth or "n/a").replace("_", " ").capitalize())
        if isinstance(conf, (int, float)):
            st.progress(min(max(float(conf), 0.0), 1.0))
        if evidence:
            st.markdown(f"<span class='muted'>{evidence}</span>", unsafe_allow_html=True)
        if review:
            st.warning("Photo assessment is uncertain. Needs human review.")
        st.caption("AI estimate from the photo. Not a verified incident.")
        with st.expander("Raw model output"):
            st.json(v)