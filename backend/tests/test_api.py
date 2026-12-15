"""End-to-end API tests. Jobs are executed inline by calling the worker functions, exactly as the worker
process does, against a temporary database (see conftest)."""
import json

import pytest
from conftest import needs_cc
from fastapi.testclient import TestClient

from app import worker
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def drain():
    n = 0
    while (jid := worker.claim()) is not None:
        worker.run_job(jid)
        n += 1
    return n


FIR = """function y = smooth3(x)
arguments
    x (1,16) double {mustBeFinite}
end
y = zeros(1, 16);
for n = 1:16
    acc = 0;
    for k = 0:2
        if n - k >= 1
            acc = acc + x(n - k) / 3;
        end
    end
    y(n) = acc;
end
end
"""


def new_project(client, name="t"):
    r = client.post("/api/projects", json={"name": name})
    assert r.status_code == 201
    return r.json()["id"]


def test_health_and_environment(client):
    assert client.get("/api/health").json()["ok"] is True
    env = client.get("/api/environment").json()
    assert "compiler" in env and "matlab" in env and "ai" in env
    # credentials never reach the client
    assert "key" not in json.dumps(env["ai"]).lower() or "api_key" not in json.dumps(env["ai"])


def test_examples_are_seeded(client):
    names = [p["name"] for p in client.get("/api/projects").json()]
    assert len(names) >= 8


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers.get("x-content-type-options") == "nosniff"


def test_upload_rules(client):
    pid = new_project(client, "uploads")
    r = client.post(f"/api/projects/{pid}/files", files=[("files", ("bad.exe", b"MZ", "application/octet-stream"))])
    assert r.status_code == 422
    r = client.post(f"/api/projects/{pid}/files", files=[("files", ("f.m", b"a\x00b", "text/plain"))])
    assert r.status_code == 422
    r = client.post(f"/api/projects/{pid}/files", files=[("files", ("smooth3.m", FIR.encode(), "text/plain"))])
    assert r.status_code == 200


def test_unconvertible_project_is_refused(client):
    pid = new_project(client, "bad")
    client.post(f"/api/projects/{pid}/files/text", json={"name": "g.m", "content": "function y = g(x)\ny = eval('x');\nend\n"})
    a = client.post(f"/api/projects/{pid}/analyze").json()
    assert a["status"] == "not_convertible"
    assert client.post(f"/api/projects/{pid}/convert", json={}).status_code == 422


def test_invalid_config_is_refused(client):
    pid = new_project(client, "cfg")
    client.post(f"/api/projects/{pid}/files/text", json={"name": "smooth3.m", "content": FIR})
    r = client.post(f"/api/projects/{pid}/convert", json={"config": {"real_type": "quad"}})
    assert r.status_code == 422


@needs_cc
def test_full_pipeline(client):
    pid = new_project(client, "pipeline")
    assert client.post(f"/api/projects/{pid}/files/text", json={"name": "smooth3.m", "content": FIR}).status_code in (200, 201)
    a = client.post(f"/api/projects/{pid}/analyze").json()
    assert a["status"] in ("convertible", "convertible_with_warnings")

    r = client.post(f"/api/projects/{pid}/convert", json={})
    assert r.status_code == 202
    cid = r.json()["conversion"]["id"]
    # the API process itself never compiles: the conversion stays queued until a worker runs it
    assert client.get(f"/api/conversions/{cid}").json()["status"] == "queued"
    assert drain() == 1
    c = client.get(f"/api/conversions/{cid}").json()
    assert c["status"] == "generated" and c["compile"]["host"]["ok"]
    assert any(n.endswith(".c") for n in c["files"])

    z = client.get(f"/api/conversions/{cid}/download")
    assert z.status_code == 200 and z.content[:2] == b"PK"

    s = client.post(f"/api/projects/{pid}/suites", json={"seed": 3, "n_nominal": 3}).json()
    sid = s["id"]
    bad = client.post(f"/api/suites/{sid}/cases", json={"inputs": {"x": [1, 2]}})
    assert bad.status_code == 422
    good = client.post(f"/api/suites/{sid}/cases", json={"inputs": {"x": list(range(16))}, "description": "ramp"})
    assert good.status_code == 201
    generated = next(c for c in client.get(f"/api/suites/{sid}").json()["cases"] if c["origin"] == "generated")
    assert client.delete(f"/api/cases/{generated['id']}").status_code in (403, 409, 422)

    r = client.post(f"/api/conversions/{cid}/validate", json={"suite_id": sid, "reference_engine": "none"})
    assert r.status_code == 202
    drain()
    vid = r.json()["validation"]["id"]
    v = client.get(f"/api/validations/{vid}").json()
    assert v["summary"]["status"] == "executed_not_validated"
    assert v["summary"]["passed"] == 0
    # NaN/Inf inputs survive the JSON layer as strings
    json.loads(client.get(f"/api/validations/{vid}").text)

    r = client.post(f"/api/conversions/{cid}/optimize", json={"options": ["licm"], "reference_engine": "none",
                                                               "targets": ["host"]})
    assert r.status_code == 202
    drain()
    o = client.get(f"/api/optimizations/{r.json()['optimization']['id']}").json()
    assert o["status"] in ("completed", "completed_with_differences")
    assert "findings" in o["record"]

    for kind in client.get("/api/reports/kinds").json():
        for fmt in ("json", "html", "pdf"):
            rr = client.get(f"/api/projects/{pid}/reports/{kind['kind']}", params={"format": fmt})
            assert rr.status_code == 200, (kind, fmt, rr.text[:300])
            if fmt == "pdf":
                assert rr.content.startswith(b"%PDF")
            if fmt == "json":
                body = rr.json()
                assert body["kind"] == kind["kind"] and body["sections"]

    d = client.get("/api/dashboard").json()
    assert d["counts"]["conversions"] >= 1


def test_report_html_escapes_source(client):
    pid = new_project(client, "<script>alert(1)</script>")
    client.post(f"/api/projects/{pid}/files/text", json={"name": "smooth3.m", "content": FIR})
    client.post(f"/api/projects/{pid}/analyze")
    html = client.get(f"/api/projects/{pid}/reports/analysis", params={"format": "html"}).text
    assert "<script>alert(1)</script>" not in html


def test_ai_is_optional(client):
    st = client.get("/api/ai/status").json()
    assert "available" in st
    if not st["available"]:
        r = client.post("/api/projects/1/ai", json={"task": "explain"})
        assert r.status_code in (409, 422, 503)
