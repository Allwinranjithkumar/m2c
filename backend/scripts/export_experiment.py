"""Export every deliverable of one experiment from the running platform into a folder.

    python scripts/export_experiment.py <experiment_id> <out_dir> [http://127.0.0.1:8000]

Everything written comes from stored platform records (experiment, conversion, validation, optimization, jobs)
and the latest report version; nothing is recomputed here.
"""
import csv
import json
import os
import sys
import urllib.request

EID, OUT = int(sys.argv[1]), sys.argv[2]
BASE = (sys.argv[3] if len(sys.argv) > 3 else "http://127.0.0.1:8000").rstrip("/") + "/api"


def get(path, raw=False):
    with urllib.request.urlopen(BASE + path, timeout=300) as r:
        b = r.read()
    return b if raw else json.loads(b)


def put(rel, data):
    p = os.path.join(OUT, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb" if isinstance(data, bytes) else "w", **({} if isinstance(data, bytes) else {"encoding": "utf-8", "newline": "\n"})) as f:
        f.write(data)


e = get(f"/experiments/{EID}")
rec = e["record"]
p = rec["project"]
si = p.get("source_info") or {}
conv = get(f"/conversions/{rec['conversion']['id']}")
val = get(f"/validations/{rec['validation']['id']}")
opt = get(f"/optimizations/{rec['optimization']['id']}") if rec.get("optimization") else None

# 1-2. original MATLAB source and licence (as imported; the converted program's files)
for name in rec["analysis"]["security"]["program_files"]:
    put(f"original_matlab/{name}", conv["sources"][name])
lic = None
try:  # the licence text is kept server-side (not in API responses); read it from the local platform database
    import sqlite3
    db = os.path.join(os.path.dirname(__file__), "..", "data", "m2c.db")
    if os.path.exists(db):
        row = sqlite3.connect(db).execute("select source_info from projects where id=?", (p["id"],)).fetchone()
        lic = json.loads(row[0]).get("license_text") if row and row[0] else None
except Exception:  # noqa: BLE001
    lic = None
if lic:
    put("original_matlab/LICENSE", lic)
put("original_matlab/SOURCE.md", f"# Source\n\n- Repository: {si.get('url')}\n- Commit: {si.get('commit')}\n"
    f"- Licence: {si.get('license_spdx')} ({si.get('license_file')})\n- Imported: {si.get('imported_at')}\n\n"
    "Only the files of the converted program are copied here; the full repository is at the URL above.\n")

# 3. generated C
for name, text in conv["files"].items():
    put(f"generated_c/{name}", text)
if opt and opt["record"].get("optimized_files"):
    for name, text in opt["record"]["optimized_files"].items():
        put(f"optimized_c/{name}", text)
    put("optimized_c/diff.patch", "\n".join((opt["record"].get("diff") or {}).values()))

# 4. logs
host = conv["compile"]["host"]
put("logs/compile_host.txt", f"$ {' '.join(host['command'])}\n{host.get('stderr') or '(no compiler output)'}\n"
    f"ok={host['ok']} warnings={len(host['warnings'])} errors={len(host['errors'])} compiler={host['compiler']}\n")
put("logs/strict_compile.json", json.dumps(rec["quality"]["strict_compile"], indent=1))
put("logs/static_analysis.json", json.dumps(rec["quality"]["static_analysis"], indent=1))
for kind, run in (("conversion", conv), ("validation", val), ("optimization", opt), ("experiment", e)):
    if run and run.get("job_id"):
        j = get(f"/jobs/{run['job_id']}")
        put(f"logs/{kind}_job.txt", "\n".join(f"[{x['t']:8.2f} s] {x['msg']}" for x in j["log"]) + "\n")
put("logs/validation_harness_build.txt", json.dumps(val["record"]["harness"], indent=1))

# 5-7. MATLAB reference outputs, C outputs, validation results
with open(os.path.join(OUT, "validation_cases.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["case", "category", "description", "status", "classification", "output_index", "matlab", "c",
                "abs_error"])
    for c in val["record"]["cases"]:
        for o in c.get("outputs") or []:
            for i, (r, v) in enumerate(zip(o.get("ref") or [], o.get("c") or []), 1):
                try:
                    ae = abs(float(r) - float(v))
                except (TypeError, ValueError):
                    ae = ""
                w.writerow([c["id"], c["category"], c["description"], c["status"], c["classification"], i, r, v, ae])
put("matlab_reference_outputs.json", json.dumps({c["id"]: [o.get("ref") for o in c.get("outputs") or []]
                                                  for c in val["record"]["cases"]}, indent=0))
put("c_outputs.json", json.dumps({c["id"]: [o.get("c") for o in c.get("outputs") or []]
                                  for c in val["record"]["cases"]}, indent=0))
put("original_run.json", json.dumps(rec["original_run"], indent=1))

# 8-9. benchmark and optimization results
put("benchmarks.json", json.dumps(rec["benchmarks"], indent=1))
if rec.get("optimization"):
    put("optimization.json", json.dumps({k: v for k, v in rec["optimization"].items() if k != "cases"}, indent=1))

# 10-12. report in every format (latest version)
r = e["reports"][0]
for fmt, ext in (("pdf", "pdf"), ("docx", "docx"), ("json", "json"), ("csv-tests", "csv"), ("csv-benchmarks", "csv"),
                 ("html", "html")):
    suffix = {"csv-tests": "_tests", "csv-benchmarks": "_benchmarks"}.get(fmt, "")
    put(f"report/engineering_report{suffix}.{ext}", get(f"/experiment-reports/{r['id']}/{fmt}", raw=True))
put("report/VERSION.txt", f"experiment {EID}, report version {r['version']} ({r['created_at']}), record sha256 "
    f"{r['record_sha256']}\n")
print("exported to", OUT)

# summary written from the record (no hand-copied numbers)
v, vm, b = rec["validation"], rec["validation"]["metrics"], rec["benchmarks"]
vs = v["summary"]
rs = next((m for m in v.get("metrics_by_category") or [] if m["category"] == "real_signal"), {})
o = rec.get("optimization") or {}
reg = o.get("regression") or {}
ocmp = (o.get("stored_benchmark") or {}).get("comparison") or {}


def t(ns):
    return "not measured" if ns is None else f"{ns / 1000:.3f} us"


st = {k: (b.get(k) or {}).get("per_call_ns") or {} for k in ("matlab", "c", "c_opt")}
lines = [
    f"# Experiment {EID}: {e['title']}", "",
    f"Generated by `scripts/export_experiment.py` from experiment record #{EID} and report version {r['version']}.", "",
    "| Item | Result |", "|---|---|",
    f"| Project | {si.get('url')} at `{si.get('commit')}` ({si.get('license_spdx')}) |",
    f"| Converted function | `{p['entry']}` from {', '.join(rec['analysis']['security']['program_files'])}, unmodified |",
    f"| Original run (MATLAB {rec['original_run'].get('release')}) | `{rec['original_run'].get('driver')}` printed "
    f"`{(rec['original_run'].get('output') or '').strip()}`; median {rec['original_run']['timed_runs_stats'].get('median', 0):.4f} s over "
    f"{rec['original_run']['timed_runs_stats'].get('n')} warm runs |",
    f"| Compilation | host {'ok' if rec['conversion']['compile']['host']['ok'] else 'failed'}, "
    f"{len(rec['conversion']['compile']['host']['warnings'])} warnings; {rec['quality']['strict_compile']['warnings']} with strict flags; "
    f"static analyzer findings {len(rec['quality']['static_analysis'].get('findings') or [])} (canary detected: {rec['quality']['static_analysis'].get('canary_detected')}) |",
    f"| Validation | {vs['status']}: {vs['passed']}/{vs['cases']} cases; {vm['elements_compared']} finite + {vm['nonfinite_elements']} non-finite values; "
    f"MAE {vm['mae']}, RMSE {vm['rmse']}, max abs {vm['max_abs']}, max rel {vm['max_rel']} |",
    f"| Real-signal windows | {rs.get('passed')}/{rs.get('cases')} passed, max abs error {rs.get('max_abs')} |",
    f"| Time per call, median (min) | MATLAB {t(st['matlab'].get('median'))} ({t(st['matlab'].get('min'))}); generated C "
    f"{t(st['c'].get('median'))} ({t(st['c'].get('min'))}); optimized C {t(st['c_opt'].get('median'))} ({t(st['c_opt'].get('min'))}) |",
    f"| MATLAB time / C time, per round (interleaved) | " + "; ".join(
        f"{name} {x['median']:.2f}x (range {x['min_round']:.2f}-{x['max_round']:.2f}, C faster in {x['rounds_favouring']} of {x['rounds']})"
        for name, x in (("generated C", b.get("speedup_matlab_over_c")), ("optimized C", b.get("speedup_matlab_over_c_opt"))) if x) + " |",
    f"| Optimization ({', '.join(o.get('options') or [])}) | regression {'passed' if o.get('regression_passed') else 'failed'}; "
    f"{reg.get('bit_identical_cases')}/{reg.get('compared_cases')} bit-identical; "
    + (f"{b['optimization_improvement_percent']['median']:.1f} % less time than generated C in the interleaved rounds "
       f"(faster in {b['optimization_improvement_percent']['rounds_favouring']} of {b['optimization_improvement_percent']['rounds']}); "
       if b.get("optimization_improvement_percent") else "") + f"C-only rule: optimization run "
    f"{ocmp.get('verdict')} ({ocmp.get('change_percent')} %), experiment re-measurement {(b.get('c_vs_opt') or {}).get('verdict')} "
    f"({(b.get('c_vs_opt') or {}).get('change_percent')} %) |",
    "", "All timings are on the build host (x86-64); nothing was run on an embedded target.", "",
    "## Files", "",
    "- `report/`: engineering report (PDF, DOCX, JSON, CSV tests, CSV benchmarks, HTML)",
    "- `original_matlab/`: the converted MATLAB file(s), licence and source details",
    "- `generated_c/`, `optimized_c/`: C produced by the platform, and the optimization diff",
    "- `logs/`: compiler output, strict compile, static analysis, job logs",
    "- `matlab_reference_outputs.json`, `c_outputs.json`, `validation_cases.csv`: outputs and per-value comparison",
    "- `original_run.json`, `benchmarks.json`, `optimization.json`: measurements",
    "", "## Platform issues found and fixed during the experiment", "",
] + [f"{i}. {x}" for i, x in enumerate(rec.get("platform_fixes") or [], 1)]
put("SUMMARY.md", "\n".join(lines) + "\n")
print("summary written")
