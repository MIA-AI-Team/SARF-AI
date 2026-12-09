from html import escape

import streamlit as st

COLORS = {"Critical": "#B3261E", "Moderate": "#B7791F", "Low": "#2E7D5B"}


def render(areas, risks):
    cols = st.columns(len(areas))
    for col, a in zip(cols, areas):
        r = risks[a["area_id"]]
        total = max(r["rain_part"] + r["infra_part"], 1)
        rain_w, infra_w = 100 * r["rain_part"] / total, 100 * r["infra_part"] / total
        color = COLORS[r["severity"]]
        priority_html = ""
        if r.get("priority") is not None and (r.get("exposure_bonus") or r["priority"] != r["score"]):
            facilities = r.get("facilities") or a.get("critical_facilities", [])
            why = ""
            if r.get("exposure_bonus"):
                evidence = f" ({escape(', '.join(facilities))})" if facilities else ""
                why = f" · +{r['exposure_bonus']:.0f} exposure{evidence}"
            priority_html = f'<div class="facts" title="Used by the planner to rank tasks. Separate from the risk score.">Response priority {r["priority"]:.0f}{why}</div>'
        col.markdown(f"""
<div class="card" style="border-top:5px solid {color}">
  <div class="card-title">{escape(a['name_en'])}</div>
  <div class="card-ar" dir="rtl">{escape(a['name_ar'])}</div>
  <div class="sev" style="color:{color}">{r['severity']} <span class="score">{r['score']:.0f}/100</span></div>
  <div class="split" title="Rain contribution vs drainage weakness contribution">
    <span style="width:{rain_w}%;background:#0F6C7A"></span><span style="width:{infra_w}%;background:#8A6F4D"></span>
  </div>
  <div class="split-legend"><span><i style="background:#0F6C7A"></i>Rainfall {r['rain_part']:.0f}</span>
  <span><i style="background:#8A6F4D"></i>Drainage weakness {r['infra_part']:.0f}</span></div>
  {priority_html}
  <div class="facts">Forecast {a['rain_mm_h']:.1f} mm/h &nbsp;|&nbsp; Drainage: {escape(a['drainage'])} ({a['infra_quality']}/100)</div>
</div>""", unsafe_allow_html=True)