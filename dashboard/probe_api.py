"""Run with Hana's server up:  python probe_api.py
Writes probe_output.json with real responses. Send me that file (or paste it)."""
import json

import api_client as c

SAMPLE = "في مياه كتير في شارع سموحة والعربيات مش عارفة تعدي"
out = {}


def run(name, fn, *a):
    try:
        out[name] = fn(*a)
        print("ok  ", name)
    except Exception as e:
        out[name] = {"ERROR": str(e)}
        print("FAIL", name, "->", e)


run("health", c.health)
run("areas", c.areas)
run("weather_scenarios", c.scenarios)
run("weather_default", c.weather, "default")
run("operations_resources", c.resources)
run("post_report", c.submit_report, SAMPLE)
run("get_reports", c.reports)
run("assess_default", c.assess, "default")
run("plans_latest", c.latest_plan)

plan = out.get("plans_latest")
plan_id = plan.get("plan_id") if isinstance(plan, dict) else None
if plan_id:
    run("decision_approved", c.decide, plan_id, "approved")
    run("resources_after_approval", c.resources)
run("reset", c.reset)

with open("probe_output.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)
print("\nSaved probe_output.json")
