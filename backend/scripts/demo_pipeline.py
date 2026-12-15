"""Run the full pipeline (convert, test suite, validation, optimization) on every bundled example that does
not have results yet, through the HTTP API of a running m2c server. Used to prepare the data that
demo_snapshot.py records for the hosted read-only demo.

    python scripts/demo_pipeline.py [http://127.0.0.1:8000]
"""
import json
import sys
import time
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/") + "/api"


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"null")


def wait(job_id, what):
    t0 = time.time()
    while True:
        j = call("GET", f"/jobs/{job_id}")
        if j["status"] in ("succeeded", "failed", "cancelled"):
            print(f"    {what}: {j['status']} ({time.time() - t0:.0f} s)")
            return j
        time.sleep(1.5)


for p in call("GET", "/projects"):
    pid = p["id"]
    if (p.get("analysis") or {}).get("status") == "not_convertible":
        print(f"{p['name']}: not convertible, skipped")
        continue
    if p.get("validation") and p.get("optimization"):
        print(f"{p['name']}: already has results")
        continue
    print(p["name"])
    r = call("POST", f"/projects/{pid}/convert", {"config": {}})
    wait(r["job"]["id"], "conversion")
    conv = call("GET", f"/conversions/{r['conversion']['id']}")
    if conv["status"] != "generated":
        print("    conversion did not generate code; stopping here for this project")
        continue
    if not call("GET", f"/projects/{pid}/suites"):
        call("POST", f"/projects/{pid}/suites", {})
    r = call("POST", f"/conversions/{conv['id']}/validate", {"reference_engine": "matlab"})
    wait(r["job"]["id"], "validation")
    r = call("POST", f"/conversions/{conv['id']}/optimize",
             {"options": ["licm", "cse"], "reference_engine": "matlab",
              "targets": ["host", "cortex-m4", "cortex-m0", "riscv32"]})
    wait(r["job"]["id"], "optimization")
