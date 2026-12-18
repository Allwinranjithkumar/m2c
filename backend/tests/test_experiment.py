"""Engineering experiments, GitHub import and project entry-input types, through the API with the worker drained
inline. The MATLAB stage is switched off here (it is covered by the MATLAB-marked tests and the experiment script)."""
import io
import json
import zipfile

import pytest
from conftest import needs_cc
from fastapi.testclient import TestClient

from app import github_import as GH
from app import worker
from app.main import app

GOERTZEL = """function magnitud = goertzel(frecuencias,fs,x)
    N = length(x);
    ycuadrado(length(frecuencias)) = 0;
    for i = 1:length(frecuencias)
        k = round(N*frecuencias(i)/fs);
        wo = 2*pi*k/N;
        M2 = 0;
        M1 = 0;
        for n = 1:N
            S = x(n) + 2*cos(wo)*M1 - M2;
            M2 = M1;
            M1 = S;
        end
        ycuadrado(i) = M1*M1 + M2*M2 - 2*cos(wo)*M1*M2;
    end
    magnitud(length(frecuencias)) = 0;
    for j = 1:length(frecuencias)
        magnitud(j) = sqrt(ycuadrado(j));
    end
end
"""
DRIVER = "clear\nclc\nx = zeros(16, 1);\ndisp(goertzel([697 770], 8000, x));\n"
INPUTS = {"frecuencias": {"class": "double", "rows": 1, "cols": 2}, "fs": {"class": "double", "rows": 1, "cols": 1},
          "x": {"class": "double", "rows": 16, "cols": 1}}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def drain():
    while (jid := worker.claim()) is not None:
        worker.run_job(jid)


def fake_archive(files: dict, commit="0123456789abcdef0123456789abcdef01234567") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(f"repo-{commit[:7]}/{name}", text)
        z.comment = commit.encode()
    return buf.getvalue()


def test_github_url_rules():
    assert GH.parse_url("https://github.com/owner/repo") == ("owner", "repo")
    assert GH.parse_url("https://github.com/owner/repo.git") == ("owner", "repo")
    for bad in ("http://github.com/o/r", "https://gitlab.com/o/r", "https://github.com/o", "file:///etc/passwd",
                "https://github.com/o/r/../../x"):
        with pytest.raises(GH.ImportError_):
            GH.parse_url(bad)
    with pytest.raises(GH.ImportError_):
        GH.fetch("o", "r", "../x")


def test_archive_reading_and_licence():
    a = GH.read_archive(fake_archive({"f.m": "function y = f(x)\ny = x;\nend\n", "LICENSE": "MIT License\n\n"
                                      "Permission is hereby granted, free of charge, to any person", "a/../b.m": "x"}))
    assert a["commit"] == "0123456789abcdef0123456789abcdef01234567"
    assert list(a["files"]) == ["f.m"]
    assert GH.spdx_guess(a["license"][1]) == "MIT"


@needs_cc
def test_import_entry_inputs_experiment_and_report(client, monkeypatch):
    arch = fake_archive({"goertzel.m": GOERTZEL, "main.m": DRIVER, "LICENSE": "MIT License\nPermission is hereby "
                         "granted, free of charge, to any person"})
    monkeypatch.setattr(GH, "fetch", lambda owner, repo, ref: arch)
    r = client.post("/api/projects/import/github", json={"url": "https://github.com/someone/dtmf", "ref": "main"})
    assert r.status_code == 201, r.text
    p = r.json()
    pid = p["id"]
    assert p["source_info"]["commit"] == "0123456789abcdef0123456789abcdef01234567"
    assert p["source_info"]["license_spdx"] == "MIT"
    assert "license_text" not in p["source_info"]

    # without input types the entry cannot be converted; the driver script does not block anything by itself
    client.patch(f"/api/projects/{pid}", json={"entry": "goertzel"})
    a = client.post(f"/api/projects/{pid}/analyze").json()
    codes = {d["code"] for d in a["report"]["diagnostics"]}
    assert "E_ENTRY_TYPES" in codes and "E_SCRIPT" not in codes
    bad = client.patch(f"/api/projects/{pid}", json={"entry_inputs": {"x": {"class": "quad", "rows": 1, "cols": 1}}})
    assert bad.status_code == 422
    p = client.patch(f"/api/projects/{pid}", json={"entry_inputs": INPUTS}).json()
    assert p["entry_inputs"]["x"]["rows"] == 16
    a = client.get(f"/api/projects/{pid}/analysis").json()
    assert a["status"] != "not_convertible", a["report"]["diagnostics"]
    assert a["report"]["security"]["program_files"] == ["goertzel.m"]
    assert a["report"]["security"]["matlab_execution_allowed"] is True

    r = client.post(f"/api/projects/{pid}/convert", json={})
    assert r.status_code == 202
    drain()
    cid = r.json()["conversion"]["id"]
    c = client.get(f"/api/conversions/{cid}").json()
    assert c["status"] == "generated" and c["compile"]["host"]["ok"]
    assert "frecuencias[2]" in c["files"]["goertzel.c"]

    sid = client.post(f"/api/projects/{pid}/suites", json={"seed": 1, "n_nominal": 2}).json()["id"]
    ok = client.post(f"/api/suites/{sid}/cases", json={"inputs": {"frecuencias": [697, 1209], "fs": 8000,
                                                                   "x": [float(i % 5) for i in range(16)]},
                                                        "category": "real_signal", "description": "window"})
    assert ok.status_code == 201
    case_no = ok.json()["case_no"]
    vid = client.post(f"/api/conversions/{cid}/validate", json={"suite_id": sid, "reference_engine": "none"}).json()["validation"]["id"]
    oid = client.post(f"/api/conversions/{cid}/optimize", json={"options": ["licm", "cse"], "suite_id": sid,
                                                                "reference_engine": "none", "targets": ["host"]}).json()["optimization"]["id"]
    drain()
    o = client.get(f"/api/optimizations/{oid}").json()
    assert o["status"] != "failed", o["record"].get("error")  # entry input types reach the optimizer

    r = client.post(f"/api/projects/{pid}/experiments", json={
        "title": "test experiment", "conversion_id": cid, "validation_id": vid, "optimization_id": oid,
        "driver_script": "main", "bench_case_id": case_no, "use_matlab": False, "c_rounds": 1})
    assert r.status_code == 202, r.text
    drain()
    eid = r.json()["experiment"]["id"]
    e = client.get(f"/api/experiments/{eid}").json()
    assert e["status"] == "completed"
    rec = e["record"]
    assert rec["original_run"]["available"] is False
    assert rec["benchmarks"]["c"]["per_call_ns"]["n"] > 0
    assert rec["benchmarks"]["matlab"]["per_call_ns"] == {}
    assert rec["quality"]["strict_compile"]["ok"] and rec["quality"]["dynamic_allocation"] is False
    assert rec["project"]["source_info"]["commit"].startswith("0123456")

    rep = client.post(f"/api/experiments/{eid}/reports", json={"note": "t"})
    assert rep.status_code == 201, rep.text
    rid = rep.json()["id"]
    titles = [s["title"] for s in rep.json()["sections"]]
    assert titles[0] == "1. Executive Summary" and any("Numerical Validation" in t for t in titles)
    pdf = client.get(f"/api/experiment-reports/{rid}/pdf")
    assert pdf.content[:5] == b"%PDF-"
    docx = client.get(f"/api/experiment-reports/{rid}/docx", params={"download": True})
    assert "attachment" in docx.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(docx.content)) as z:
        assert "word/document.xml" in z.namelist()
        assert b"Numerical Validation" in z.read("word/document.xml")
    js = client.get(f"/api/experiment-reports/{rid}/json").json()
    assert js["experiment_id"] == eid and js["record"]["validation"]["id"] == vid
    csv_t = client.get(f"/api/experiment-reports/{rid}/csv-tests").text
    assert csv_t.splitlines()[0].startswith("variant,case,category")
    html = client.get(f"/api/experiment-reports/{rid}/html")
    assert "default-src 'none'" in html.headers["content-security-policy"] and "<script" not in html.text
    # versions are kept
    client.post(f"/api/experiments/{eid}/reports", json={})
    assert [r["version"] for r in client.get(f"/api/experiments/{eid}").json()["reports"]] == [2, 1]
    assert client.get(f"/api/experiment-reports/{rid}/exe").status_code == 404


def test_report_json_is_strict_json():
    from m2c.experiment.report import record_json
    txt = record_json({"a": float("nan"), "b": [float("inf"), -float("inf"), 1.5]}, 1)
    assert "NaN\"" in txt and json.loads(txt)["record"]["b"] == ["Inf", "-Inf", 1.5]
