import streamlit as st

import routing

COLORS = {"Critical": "#B3261E", "Moderate": "#B7791F", "Low": "#2E7D5B"}


def render(areas, risks, resources, plan, reports):
    try:
        import folium
        from streamlit_folium import st_folium
    except ImportError:
        st.warning("Install folium and streamlit-folium for the full map. Showing a basic map instead.")
        st.map([{"lat": a["lat"], "lon": a["lon"]} for a in areas])
        return

    m = folium.Map(location=[31.2150, 29.9390], zoom_start=15, tiles="OpenStreetMap")
    reported = {it["report"].get("area_id") for it in reports}
    corroborated = {
        it["report"].get("area_id") for it in reports
        if (it.get("vision_assessment") or {}).get("resulting_status") == "verified_incident"
    }
    for a in areas:
        r = risks[a["area_id"]]
        tip = f"{a['name_en']}: {r['severity']} ({r['score']:.0f}) | {a['rain_mm_h']:.1f} mm/h | drainage {a['drainage']}"
        folium.CircleMarker([a["lat"], a["lon"]], radius=16, color=COLORS[r["severity"]], fill=True,
                            fill_opacity=0.45, tooltip=tip).add_to(m)
        if a["area_id"] in reported:
            label = "Photo-corroborated incident" if a["area_id"] in corroborated else "Citizen report (unverified)"
            folium.Marker([a["lat"], a["lon"]], tooltip=label,
                          icon=folium.Icon(color="orange", icon="exclamation-sign")).add_to(m)
    live_plan = plan if (
        plan and plan.get("verification_passed")
        and plan.get("approval_status") in ("pending_approval", "approved")
    ) else None
    assigned = {x["resource_id"]: x for x in (live_plan or {}).get("assignments", [])}
    by_area = {a["area_id"]: a for a in areas}
    road_routes = straight_routes = 0
    for res in resources:
        folium.Marker([res["lat"], res["lon"]], tooltip=f"{res['name']} ({res['status']}, simulated)",
                      icon=folium.Icon(color="blue" if "pump" in res["type"] else "darkblue",
                                       icon="tint" if "pump" in res["type"] else "road")).add_to(m)
        if res["resource_id"] in assigned:
            dest = by_area[assigned[res["resource_id"]]["area_id"]]
            state = "Approved" if plan.get("approval_status") == "approved" else "Proposed, pending approval"
            road = routing.route(res["lat"], res["lon"], dest["lat"], dest["lon"])
            if road:
                road_routes += 1
                folium.PolyLine(road["points"], color="#0F6C7A", weight=4,
                                tooltip=f"{state} | road route {road['km']} km, ~{road['minutes']:.0f} min (OSRM)").add_to(m)
            else:
                folium.PolyLine([[res["lat"], res["lon"]], [dest["lat"], dest["lon"]]], color="#0F6C7A", weight=3,
                                dash_array="8", tooltip=f"{state} | straight line").add_to(m)
                straight_routes += 1
    st_folium(m, height=460, use_container_width=True, returned_objects=[])
    note = "Area markers are approximate, not surveyed flood points."
    if road_routes and straight_routes:
        note += " Solid lines are OSRM road routes; dashed lines are straight-line fallbacks."
    elif road_routes:
        note += " Solid lines are OSRM road routes (map only; plan ETAs come from the backend)."
    elif straight_routes:
        note += " Dashed lines are straight-line estimates (OSRM off or unreachable)."
    st.caption(note)