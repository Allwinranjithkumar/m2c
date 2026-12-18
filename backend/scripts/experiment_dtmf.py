"""Reproduce the DTMF / Goertzel engineering experiment through the m2c HTTP API.

    python scripts/experiment_dtmf.py [http://127.0.0.1:8000]

Every step uses the platform's own endpoints; nothing here converts, compiles, runs or compares code itself.
The script only prepares the real-signal test cases: it reads the recorded signals from the imported
TEST_*.m files (through the API) and slices them into 102-sample windows exactly as main.m does
(start 1, step N/2 = 51, while the window end is before the signal end), keeping every 25th window.
"""
import json
import re
import sys
import time
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/") + "/api"
REPO, COMMIT = "https://github.com/inogii/dtmf", "c331cfd5f6b4632899d3d753e7ae7f9c8e4d1289"
N, STEP, EVERY = 102, 51, 25
F_LOW = [697, 770, 852, 941]
F_HIGH = [1209, 1336, 1477, 1633]
# exactly as main.m builds them: [f.*0.985, f, f.*1.015]
FREQ_LOW = [f * 0.985 for f in F_LOW] + F_LOW + [f * 1.015 for f in F_LOW]
FREQ_HIGH = [f * 0.985 for f in F_HIGH] + F_HIGH + [f * 1.015 for f in F_HIGH]

PLATFORM_FIXES = [
    "Analysis rejected the MATLAB idiom `v(n) = 0` on a variable that does not exist yet (goertzel.m lines 6 and "
    "32: E_NOT_PREALLOCATED). MATLAB creates a zero-filled 1-by-n array there; when n is a compile-time constant "
    "the platform now generates the same fixed-size array and the assignment (m2c/analysis/semantic.py).",
    "Driver and data scripts (main.m, TEST_*.m) made the project not convertible (E_SCRIPT errors) although the "
    "entry function never reaches them. They are now reported as information; scripts are never converted.",
    "`clear` in main.m was classed as a forbidden call, which disabled MATLAB reference runs for the whole "
    "project. `clear` stays inside MATLAB, so it is now classed as unsupported; forbidden calls outside the "
    "program reached from the entry are warnings, and reference runs receive only the files of that program.",
    "Entry input types could only come from an arguments block, so third-party code had to be edited. "
    "Projects now store entry input types (class and fixed size per input), used by analysis, conversion, "
    "test generation and validation; goertzel.m was converted unmodified.",
    "Projects can be imported from a GitHub repository at a pinned commit; the commit SHA is read from the "
    "downloaded archive and the licence file is recorded with the project.",
    "The optimization record kept only error summaries for the optimized variant, so MAE and RMSE could not be "
    "computed for it; its case outputs are now stored.",
    "Run 1 of this experiment showed the bundled clang fusing multiply-adds into FMA instructions (its default "
    "-ffp-contract=on with the host CPU's FMA), so the C rounded differently from the statements it was generated "
    "from and from MATLAB, and results depended on the machine. All compiles now use -ffp-contract=off.",
    "Run 1 also showed the optimizer re-analysing the rewritten program without the project's entry input types, "
    "so every optimization of code without an arguments block failed; the input types now travel with the "
    "analysed program.",
    "An independent check found the MATLAB-versus-C speed-up unreliable: the experiment timed MATLAB first and "
    "C afterwards, and this machine's speed drifts between moments by more than the gap. MATLAB and both C "
    "variants are now timed in alternating rounds inside one MATLAB session, and ratios are taken per round.",
    "The static-analysis check read zig's object-cache error after `--analyze` as a failure and missed findings "
    "because of Windows line endings; it now plants a known defect (canary) to prove the analyzer reports.",
]


def call(method, path, body=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path}: HTTP {e.code} {e.read().decode()[:500]}")


def wait(job_id, what):
    t0 = time.time()
    while True:
        j = call("GET", f"/jobs/{job_id}")
        if j["status"] in ("succeeded", "failed", "cancelled"):
            print(f"  {what}: {j['status']} ({time.time() - t0:.0f} s)" + (f" {j.get('error')}" if j.get("error") else ""))
            if j["status"] != "succeeded":
                raise SystemExit(1)
            return j
        time.sleep(2)


def windows(signal):
    out, start, end = [], 1, N
    while end < len(signal):
        out.append((start, signal[start - 1:end]))
        start, end = start + STEP, end + STEP
    return out


def main():
    print("1. import", REPO, "at", COMMIT[:12])
    p = call("POST", "/projects/import/github", {"url": REPO, "ref": COMMIT, "name": "DTMF decoder (inogii/dtmf)"})
    pid = p["id"]
    print(f"  project {pid}: {p['file_count']} files, licence {p['source_info']['license_spdx']}, "
          f"commit {p['source_info']['commit']}")
    print("2. entry function goertzel with the input types main.m uses")
    call("PATCH", f"/projects/{pid}", {"entry": "goertzel", "entry_inputs": {
        "frecuencias": {"class": "double", "rows": 1, "cols": 12},
        "fs": {"class": "double", "rows": 1, "cols": 1},
        "x": {"class": "double", "rows": N, "cols": 1}}})
    a = call("GET", f"/projects/{pid}/analysis")
    print(f"  analysis: {a['status']}")
    print("3. convert")
    r = call("POST", f"/projects/{pid}/convert", {"config": {}})
    wait(r["job"]["id"], "conversion")
    cid = r["conversion"]["id"]
    print("4. test suite: generated cases + real-signal windows")
    suite = call("POST", f"/projects/{pid}/suites", {"name": "Generated cases and real DTMF windows"})
    files = {f["name"]: f["id"] for f in call("GET", f"/projects/{pid}")["files"]}
    added = 0
    for name in sorted(n for n in files if n.startswith("TEST_")):
        text = call("GET", f"/files/{files[name]}")["content"]
        sig = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", text.split("=", 1)[1])]
        for k, (start, x) in enumerate(windows(sig)):
            if k % EVERY:
                continue
            for band, fr in (("low", FREQ_LOW), ("high", FREQ_HIGH)):
                call("POST", f"/suites/{suite['id']}/cases", {
                    "inputs": {"frecuencias": fr, "fs": [8000.0], "x": x},
                    "description": f"real window: {name} samples {start}-{start + N - 1}, {band}-band frequencies",
                    "expect": "compare", "category": "real_signal"})
                added += 1
    print(f"  {added} real-signal cases added")
    suite = call("GET", f"/suites/{suite['id']}")
    bench = next(c for c in suite["cases"] if c.get("category") == "real_signal")
    print("5. validate against MATLAB")
    r = call("POST", f"/conversions/{cid}/validate", {"suite_id": suite["id"], "reference_engine": "matlab"})
    wait(r["job"]["id"], "validation")
    vid = r["validation"]["id"]
    print("6. optimize (licm, cse) with MATLAB regression")
    r = call("POST", f"/conversions/{cid}/optimize", {"options": ["licm", "cse"], "suite_id": suite["id"],
                                                      "reference_engine": "matlab",
                                                      "targets": ["host", "cortex-m4", "cortex-m0", "riscv32"]})
    wait(r["job"]["id"], "optimization")
    oid = r["optimization"]["id"]
    print("7. experiment: original run, benchmarks, metrics, quality checks")
    r = call("POST", f"/projects/{pid}/experiments", {
        "title": "DTMF decoder (inogii/dtmf): goertzel.m converted to embedded C",
        "conversion_id": cid, "validation_id": vid, "optimization_id": oid, "driver_script": "main",
        "bench_case_id": bench["case_no"], "platform_fixes": PLATFORM_FIXES,
        "script_reps": 10, "c_rounds": 11, "interleaved_rounds": 21})
    wait(r["job"]["id"], "experiment")
    eid = r["experiment"]["id"]
    print("8. report")
    rep = call("POST", f"/experiments/{eid}/reports", {"note": "first report"}, timeout=600)
    print(f"  experiment {eid}, report id {rep['id']} v{rep['version']}")
    print(json.dumps({"project": pid, "conversion": cid, "suite": suite["id"], "validation": vid,
                      "optimization": oid, "experiment": eid, "report": rep["id"]}))


if __name__ == "__main__":
    main()
