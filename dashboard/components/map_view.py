import streamlit as st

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
    for a in areas:
        r = risks[a["area_id"]]
        tip = f"{a['name_en']}: {r['severity']} ({r['score']:.0f}) | {a['rain_mm_h']:.1f} mm/h | drainage {a['drainage']}"
        folium.CircleMarker([a["lat"], a["lon"]], radius=16, color=COLORS[r["severity"]], fill=True,
                            fill_opacity=0.45, tooltip=tip).add_to(m)
        if a["area_id"] in reported:
            folium.Marker([a["lat"], a["lon"]], tooltip="Citizen report received (unverified)",
                          icon=folium.Icon(color="orange", icon="exclamation-sign")).add_to(m)
    # A rejected plan is not going to happen, so it must not draw routes on the map.
    live_plan = plan if (plan or {}).get("approval_status") in ("pending_approval", "approved") else None
    assigned = {x["resource_id"]: x for x in (live_plan or {}).get("assignments", [])}
    by_area = {a["area_id"]: a for a in areas}
    for res in resources:
        folium.Marker([res["lat"], res["lon"]], tooltip=f"{res['name']} ({res['status']}, simulated)",
                      icon=folium.Icon(color="blue" if "pump" in res["type"] else "darkblue",
                                       icon="tint" if "pump" in res["type"] else "road")).add_to(m)
        if res["resource_id"] in assigned:
            dest = by_area[assigned[res["resource_id"]]["area_id"]]
            folium.PolyLine([[res["lat"], res["lon"]], [dest["lat"], dest["lon"]]], color="#0F6C7A",
                            weight=3, dash_array="8", tooltip="Approved assignment (straight line)" if plan.get("approval_status") == "approved" else "Proposed assignment, pending approval (straight line)").add_to(m)
    st_folium(m, height=460, use_container_width=True, returned_objects=[])
    st.caption("Area markers are approximate, not surveyed flood points. Routes are straight-line estimates until OSRM is connected.")
