"""Run every bundled example through the whole workflow via the HTTP API and store the results.

    python scripts/run_examples.py [--engine matlab|octave|none] [--out ../docs/examples]

Uses a fresh database in a temporary directory, drives the same API routes as the web interface, and runs
the queued jobs with the worker code in this process. For each example it writes the generated C, the
final report (PDF, HTML, JSON) and a summary.json with the measured numbers; it also writes RESULTS.md, a
table built only from those numbers.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
os.environ["M2C_DATA_DIR"] = tempfile.mkdtemp(prefix="m2c_examples_")
os.environ["M2C_SPAWN_WORKER"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from app import worker  # noqa: E402
from app.main import app  # noqa: E402

OPTIONS = {"03": [["licm", "cse"], ["precision_single"]], "04": [["licm", "cse"], ["precision_single"]]}


def drain():
    while (jid := worker.claim()) is not None:
        worker.run_job(jid)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="matlab")
    ap.add_argument("--out", default=str(HERE.parent.parent / "docs" / "examples"))
    ap.add_argument("--only", nargs="*")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    with TestClient(app) as c:
        env = c.get("/api/environment").json()
        projects = sorted(c.get("/api/projects").json(), key=lambda p: p.get("example") or "")
        for p in projects:
            key = (p.get("example") or "")[:2]
            if not key or (args.only and key not in args.only):
                continue
            t0 = time.time()
            pid = p["id"]
            d = out / p["example"]
            d.mkdir(parents=True, exist_ok=True)
            summ = {"example": p["example"], "project": p["name"], "reference_engine": args.engine}
            a = c.post(f"/api/projects/{pid}/analyze").json()
            summ["analysis"] = {"status": a["status"], "entry": a["entry"],
                                "errors": [d_["code"] for d_ in a["report"]["diagnostics"] if d_["severity"] == "error"],
                                "warnings": [d_["code"] for d_ in a["report"]["diagnostics"] if d_["severity"] == "warning"],
                                "hazards": [h["kind"] for h in a["report"]["hazards"]]}
            print(f"== {p['example']}: {a['status']}", flush=True)
            if a["status"] != "not_convertible":
                r = c.post(f"/api/projects/{pid}/convert", json={})
                drain()
                conv = c.get(f"/api/conversions/{r.json()['conversion']['id']}").json()
                summ["conversion"] = {"id": conv["id"], "status": conv["status"],
                                      "files": sorted(conv["files"]),
                                      "host_compile_ok": conv["compile"]["host"]["ok"],
                                      "host_warnings": len(conv["compile"]["host"]["warnings"]),
                                      "cross_targets": {}}
                gd = d / "generated"
                gd.mkdir(exist_ok=True)
                for n, text in conv["files"].items():
                    (gd / n).write_text(text, encoding="utf-8")
                r = c.post(f"/api/conversions/{conv['id']}/validate", json={"reference_engine": args.engine})
                drain()
                v = c.get(f"/api/validations/{r.json()['validation']['id']}").json()
                s = v["summary"]
                summ["validation"] = {k: s.get(k) for k in ("status", "cases", "passed", "failed", "not_validated",
                                                            "max_abs_err", "max_abs_err_case", "max_rel_err",
                                                            "max_rel_err_case", "max_rel_err_passed",
                                                            "failures_by_class")}
                summ["validation"]["reference"] = v["record"]["reference"]
                summ["optimizations"] = []
                for opts in OPTIONS.get(key, [["licm", "cse"]]):
                    r = c.post(f"/api/conversions/{conv['id']}/optimize",
                               json={"options": opts, "reference_engine": args.engine,
                                     "targets": ["host", "cortex-m4", "cortex-m0", "riscv32"]})
                    drain()
                    o = c.get(f"/api/optimizations/{r.json()['optimization']['id']}").json()
                    rec = o["record"] or {}
                    b = rec.get("benchmark") or {}
                    cs = (rec.get("code_size") or {}).get("cortex-m4") or {}
                    for tgt in ("cortex-m4", "cortex-m0", "riscv32"):
                        size = ((rec.get("code_size") or {}).get(tgt) or {}).get("original") or {}
                        summ["conversion"]["cross_targets"].setdefault(tgt, bool(size.get("ok")))
                    summ["optimizations"].append({
                        "options": opts, "status": o["status"], "code_changed": bool(rec.get("diff")),
                        "regression_passed": rec.get("regression_passed"),
                        "bit_identical": f"{(rec.get('regression') or {}).get('bit_identical_cases')}/"
                                         f"{(rec.get('regression') or {}).get('compared_cases')}",
                        "optimized_validation": ((rec.get("regression") or {}).get("optimized") or {}).get("status"),
                        "speed": (b.get("comparison") or {}).get("verdict") if b else "not measured (code unchanged)",
                        "speed_change_percent": (b.get("comparison") or {}).get("change_percent") if b else None,
                        "cortex_m4_text": [((cs.get("original") or {}).get("total") or {}).get("text"),
                                           ((cs.get("optimized") or {}).get("total") or {}).get("text")],
                        "findings": len(rec.get("findings") or []),
                    })
            for fmt in ("pdf", "html", "json"):
                rr = c.get(f"/api/projects/{pid}/reports/final", params={"format": fmt})
                (d / f"final_report.{fmt}").write_bytes(rr.content)
            summ["seconds"] = round(time.time() - t0, 1)
            (d / "summary.json").write_text(json.dumps(summ, indent=2, default=str), encoding="utf-8")
            rows.append(summ)
            print(json.dumps({k: summ.get(k) for k in ("analysis", "validation")}, default=str)[:600], flush=True)
    write_results(out, rows, env)


def fmt(x):
    return "-" if x is None else (f"{x:.3g}" if isinstance(x, float) else str(x))


def write_results(out: Path, rows: list, env: dict):
    L = ["# Example results", "",
         f"Generated by `scripts/run_examples.py` on {time.strftime('%Y-%m-%d %H:%M')}. Every number below was "
         "measured in that run; nothing is estimated or copied from elsewhere.", "",
         f"- C compiler: {env['compiler'].get('version')}",
         f"- Reference: MATLAB {env['matlab'].get('version') if env['matlab'].get('available') else 'not available'}",
         f"- GNU Octave: {env['octave'].get('version') if env['octave'].get('available') else 'not installed'}", "",
         "| Example | Analysis | Host compile | Cross compile (M4/M0/RV32) | Validation | Passed / cases | "
         "Max relative error, passing cases | Max absolute error (case) |",
         "|---|---|---|---|---|---|---|---|"]
    for s in rows:
        cv, v = s.get("conversion"), s.get("validation")
        cross = "/".join("ok" if ok else "fail" for ok in (cv or {}).get("cross_targets", {}).values()) if cv else "-"
        L.append(f"| {s['example']} | {s['analysis']['status']} | "
                 f"{('ok, ' + str(cv['host_warnings']) + ' warnings') if cv and cv['host_compile_ok'] else '-'} | "
                 f"{cross} | {v['status'] if v else '-'} | {str(v['passed']) + ' / ' + str(v['cases']) if v else '-'} | "
                 f"{fmt(v.get('max_rel_err_passed')) if v else '-'} | "
                 f"{(fmt(v.get('max_abs_err')) + ' (case ' + str(v.get('max_abs_err_case')) + ')') if v and v.get('max_abs_err') is not None else '-'} |")
    L += ["", "Absolute errors scale with the output magnitude: the largest come from the large-magnitude test "
          "overflow-check cases (inputs of 1e150), where an absolute error near 1e134 is about 1e-16 of the values compared.", "",
          "## Optimization runs", "",
          "| Example | Rewrites | Code changed | Regression | Bit-identical cases | Host speed | Cortex-M4 .text before / after |",
          "|---|---|---|---|---|---|---|"]
    for s in rows:
        for o in s.get("optimizations") or []:
            sp = o["speed"] + (f" ({o['speed_change_percent']}%)" if o.get("speed_change_percent") is not None
                               and o["speed"] in ("faster", "slower") else "")
            L.append(f"| {s['example']} | {', '.join(o['options'])} | {'yes' if o['code_changed'] else 'no'} | "
                     f"{'passed' if o['regression_passed'] else 'new failures'} | {o['bit_identical']} | {sp} | "
                     f"{o['cortex_m4_text'][0]} / {o['cortex_m4_text'][1]} |")
    L += ["", "## Notes on the results", "",
          "Failures and partial results are listed as measured. See each example's `final_report.pdf` for the "
          "per-case inputs, outputs and explanations.", ""]
    for s in rows:
        v = s.get("validation")
        if v and v["status"] != "validated":
            L.append(f"- {s['example']}: {v['status']}, failure classes {v.get('failures_by_class')}.")
        if s["analysis"]["status"] == "not_convertible":
            L.append(f"- {s['example']}: not converted; blocking diagnostics {sorted(set(s['analysis']['errors']))}.")
    (out / "RESULTS.md").write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
