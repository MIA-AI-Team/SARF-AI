from html import escape

import streamlit as st

import api_client
import data_source as ds
from components import agent_activity, map_view, report_input, response_plan, risk_cards

st.set_page_config(page_title="SARF AI", page_icon="🌊", layout="wide")

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Arabic:wght@400;600;700&display=swap');
html, body, [class*="css"], .stMarkdown, button, textarea, input { font-family: 'IBM Plex Sans Arabic', sans-serif !important; }
.stApp { background: #EEF2F4; color: #14262E; }
.card { background:#fff; border-radius:6px; padding:16px 18px; box-shadow:0 1px 3px rgba(20,38,46,.12); height:100%; }
.card-title { font-weight:700; font-size:1.05rem; }
.card-ar { color:#4A5E66; margin-bottom:6px; }
.sev { font-size:1.7rem; font-weight:700; margin:4px 0 10px; }
.score { font-size:1rem; font-weight:400; color:#4A5E66; }
.split { display:flex; height:10px; border-radius:5px; overflow:hidden; background:#DDE4E7; }
.split span { display:block; }
.split-legend { display:flex; gap:14px; font-size:.8rem; margin:6px 0 10px; color:#4A5E66; }
.split-legend i { display:inline-block; width:9px; height:9px; border-radius:2px; margin-right:5px; }
.facts { font-size:.85rem; color:#4A5E66; }
.muted { color:#4A5E66; font-size:.85rem; }
[data-testid="stMetric"] { background:#fff; border-radius:6px; padding:12px 16px; box-shadow:0 1px 3px rgba(20,38,46,.12); }
[data-testid="stMetricLabel"], [data-testid="stMetricLabel"] * { color:#4A5E66 !important; }
[data-testid="stMetricValue"], [data-testid="stMetricValue"] * { color:#14262E !important; font-weight:700; }
.stApp, .stApp p, .stApp label, .stApp li, .stApp h1, .stApp h2, .stApp h3 { color:#14262E; }
[data-testid="stSidebar"] { background:#fff; }
html, :root { color-scheme: light; }
[data-testid="stHeader"] { background:#EEF2F4; }
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] * { color:#4A5E66 !important; }
button[data-baseweb="tab"] p { color:#4A5E66 !important; font-weight:600; }
button[data-baseweb="tab"][aria-selected="true"] p { color:#0F6C7A !important; }
[data-baseweb="tab-highlight"] { background-color:#0F6C7A !important; }
button[kind="primary"] { background:#0F6C7A !important; border-color:#0F6C7A !important; color:#fff !important; }
button[kind="primary"] p { color:#fff !important; }
.stat { background:#fff; border-radius:6px; padding:12px 16px; box-shadow:0 1px 3px rgba(20,38,46,.12); }
.stat-l { color:#4A5E66; font-size:.85rem; }
.stat-v { color:#14262E; font-size:1.7rem; font-weight:700; line-height:1.3; }
[data-testid="stMarkdownContainer"]:has(> .stat, > .card) { margin-bottom: 0; }
.banner { background:#FFF4D6; border-left:4px solid #B7791F; padding:8px 12px; border-radius:4px; font-size:.9rem; margin-bottom:12px; }
</style>""", unsafe_allow_html=True)

for key, default in (("run", None), ("run_key", "__none__"), ("notice", None), ("draft", ""), ("sample_i", 0), ("photo_version", 0)):
    st.session_state.setdefault(key, default)


@st.cache_data(ttl=60)
def cached_areas(scenario, backend):
    return ds.load_areas(scenario)


# ---- sidebar: rainfall input ----
st.sidebar.header("Rainfall input")
mode = st.sidebar.radio("Source", ["Demo scenario", "Live forecast"],
                        help="Demo scenarios reliably show the system reacting. The live forecast is often dry.")
using_mock = api_client.using_mock()
backend = "mock" if using_mock else api_client.BASE
if st.session_state.get("backend") != backend:
    st.session_state.run, st.session_state.run_key, st.session_state.notice = None, "__none__", None
    st.session_state.backend = backend
try:
    health = api_client.health()
    scenario = st.sidebar.selectbox("Scenario", ds.load_scenarios()) if mode == "Demo scenario" else None
    areas = cached_areas(scenario, backend)
    resources = ds.load_resources()
except (api_client.ApiError, KeyError, ValueError, TypeError) as exc:
    st.title("SARF AI")
    st.error(f"Could not load operations data: {exc}")
    st.stop()
st.session_state.cur_scenario = scenario


def run_assessment():
    try:
        st.session_state.run = api_client.assess(st.session_state.cur_scenario)
        st.session_state.run_key = st.session_state.cur_scenario
        st.session_state.notice = None
    except Exception as e:
        st.session_state.notice = f"Assessment failed: {e}"


def reset_demo():
    try:
        api_client.reset()
        st.session_state.run, st.session_state.run_key, st.session_state.notice = None, "__none__", None
        st.session_state.draft = ""
        st.session_state.photo_version += 1
    except Exception as e:
        st.session_state.notice = f"Reset failed: {e}"


ts = next((a.get("forecast_timestamp") for a in areas if a.get("forecast_timestamp")), None)
st.sidebar.caption(f"Rainfall = max hourly precipitation over the next 3 hours. Source: {areas[0].get('rain_source', 'n/a')}"
                   + (f", forecast from {ts[:16].replace('T', ' ')}" if ts else ""))
for a in areas:
    if a.get("fallback_reason"):
        st.sidebar.warning("Offline fallback in use: " + a["fallback_reason"])
        break
st.sidebar.button("Reset demo", on_click=reset_demo, help="Clears reports and plans and frees all units.")
st.sidebar.caption("Area data: built-in simulation" if using_mock else "Area data: backend API")

# ---- derived state ----
run = st.session_state.run if st.session_state.run_key == scenario else None
plan = run["planning_result"] if run else None
risks = {a["area_id"]: ds.calc_risk(a["rain_mm_h"], a["infra_quality"]) for a in areas}
risks.update(ds.risks_from_run(run))
try:
    reports = api_client.reports()
except Exception:
    reports = []

# ---- header ----
st.title("SARF AI")
st.caption("Flood assessment and emergency resource planning, eastern Alexandria pilot")
st.markdown("<div class='banner'>Infrastructure, resources and demo rainfall are simulated, not official municipal "
            "measurements. Risk is flood susceptibility, not a confirmed flood.</div>", unsafe_allow_html=True)
if using_mock:
    st.info("Built-in simulation is active. Reports, forecasts and plans on this dashboard are demo data.")
if st.session_state.notice:
    st.warning(st.session_state.notice)
if run and run.get("used_stub_components"):
    st.caption("Placeholder modules in use: " + ", ".join(run["used_stub_components"]) + ". They will be replaced as teammates' code lands.")

def stat(col, label, value):
    col.markdown(f"<div class='stat'><div class='stat-l'>{label}</div><div class='stat-v'>{value}</div></div>",
                 unsafe_allow_html=True)


plan_label = {"pending_approval": "Awaiting approval", "approved": "Approved", "rejected": "Rejected"}
m1, m2, m3, m4 = st.columns([1, 1, 1.3, 1])
stat(m1, "Critical areas", sum(r["severity"] == "Critical" for r in risks.values()))
stat(m2, "Citizen reports", len(reports))
stat(m3, "Plan", plan_label.get(plan.get("approval_status"), plan.get("approval_status")) if plan else "Not run")
m4.button("Run assessment", type="primary", on_click=run_assessment, use_container_width=True)

risk_cards.render(areas, risks)


def callout(areas, risks):
    """Shown when the riskiest area is not the one with the most rain: infrastructure changed the outcome."""
    rainy = max(areas, key=lambda a: a["rain_mm_h"])
    top = max(areas, key=lambda a: risks[a["area_id"]]["score"])
    rt, rr = risks[top["area_id"]], risks[rainy["area_id"]]
    if top["area_id"] == rainy["area_id"] or top["rain_mm_h"] >= rainy["rain_mm_h"] or rt["score"] <= rr["score"] or rt["severity"] == "Low":
        return None
    return (f"<b>{escape(top['name_en'])}</b> is {rt['severity']} ({rt['score']:.0f}) with {top['rain_mm_h']:.1f} mm/h, "
            f"while <b>{escape(rainy['name_en'])}</b> gets more rain ({rainy['rain_mm_h']:.1f} mm/h) but is {rr['severity']} "
            f"({rr['score']:.0f}). Drainage quality {top['infra_quality']:.0f}/100 vs {rainy['infra_quality']:.0f}/100: "
            f"rainfall alone does not decide severity.")


note = callout(areas, risks)
if note:
    st.markdown(f"<div class='banner' style='background:#E3F1F3;border-left-color:#0F6C7A'>{note}</div>", unsafe_allow_html=True)
st.write("")

t_map, t_reports, t_plan, t_agents = st.tabs(["Map", "Citizen reports", "Response plan", "Agent activity"])
with t_map:
    map_view.render(areas, risks, resources, plan, reports)
with t_reports:
    report_input.render(areas, run_assessment)
with t_plan:
    response_plan.render(areas, resources, plan)
with t_agents:
    agent_activity.render(run, health)