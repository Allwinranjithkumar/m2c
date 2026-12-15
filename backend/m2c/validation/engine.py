"""Validation orchestration: build the harness, execute C in the sandbox, run the reference,
compare, and summarise with separate compiled / executed / validated statuses."""
from __future__ import annotations

import os
import time

from ..toolchain import compiler, sandbox
from . import harness
from .compare import Tolerance, compare_case


def build_harness(gen_files: dict, info: dict, header: str, opt: str = "-O2", std: str = "c99",
                  bounds_check: bool = True, keep_dir: str | None = None):
    files = dict(gen_files)
    files["m2c_harness.c"] = harness.harness_source(info, header)
    defines = ["M2C_BOUNDS_CHECK"] if bounds_check else []
    return compiler.compile_sources(files, mode="exe", std=std, opt=opt, defines=defines,
                                    trusted={"m2c_harness.c"}, output_name="harness", keep_dir=keep_dir)


def run_c_cases(exe_dir: str, exe: str, cases: list, params: list, timeout: float = 20.0, log=None) -> tuple:
    """Run all cases in one process; if it dies, re-run the remaining cases one by one to attribute
    the failure. Returns (results by id, run records)."""
    path = os.path.join(exe_dir, "cases.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(harness.cases_file(cases, [p for p, _ in params]))
    r = sandbox.run([os.path.join(exe_dir, exe), "cases.txt"], cwd=exe_dir, timeout=timeout, cpu_seconds=timeout,
                    memory_mb=256, max_processes=1)
    runs = [r.to_json()]
    results = harness.parse_output(r.stdout)
    missing = [i for i, c in enumerate(cases) if c["id"] not in results]
    if missing:
        if log:
            log(f"C harness stopped early ({r.limit_hit or 'exit code ' + str(r.returncode)}); re-running "
                f"{len(missing)} case(s) individually")
        for i in missing:
            rr = sandbox.run([os.path.join(exe_dir, exe), "cases.txt", "only", str(i)], cwd=exe_dir,
                             timeout=min(timeout, 10), cpu_seconds=10, memory_mb=256, max_processes=1)
            runs.append({k: v for k, v in rr.to_json().items() if k in ("returncode", "limit_hit", "timed_out")})
            parsed = harness.parse_output(rr.stdout)
            cid = cases[i]["id"]
            if cid in parsed:
                results[cid] = parsed[cid]
            else:
                msg = next((l for l in rr.stdout.splitlines() if l.startswith("RUNTIME_ERROR")), None)
                results[cid] = {"status": "runtime_error", "outputs": [],
                                "message": msg or f"program terminated: {rr.limit_hit or 'exit code ' + str(rr.returncode)}"}
    return results, runs


def summarise(case_results: list, reference: dict, compiled: bool, executed: bool) -> dict:
    n = len(case_results)
    passed = sum(1 for c in case_results if c["status"] == "pass")
    failed = sum(1 for c in case_results if c["status"] == "fail")
    unval = sum(1 for c in case_results if c["status"] == "not_validated")
    if not compiled:
        status = "not_compiled"
    elif not executed:
        status = "compiled"
    elif not reference.get("available") or reference.get("error") and not reference.get("results"):
        status = "executed_not_validated"
    elif failed == 0 and unval == 0 and n > 0:
        status = "validated"
    elif passed > 0:
        status = "partially_validated"
    else:
        status = "not_validated"
    by_class = {}
    for c in case_results:
        if c["status"] == "fail":
            by_class[c["classification"]] = by_class.get(c["classification"], 0) + 1
    errs = [(c["max_abs_err"], c["id"]) for c in case_results if c.get("max_abs_err") is not None]
    rels = [(c["max_rel_err"], c["id"]) for c in case_results if c.get("max_rel_err") is not None]
    rels_pass = [(c["max_rel_err"], c["id"]) for c in case_results
                 if c.get("max_rel_err") is not None and c["status"] == "pass"]
    worst_abs, worst_rel = max(errs) if errs else (None, None), max(rels) if rels else (None, None)
    return {"status": status, "compiled": compiled, "executed": executed,
            "reference_available": bool(reference.get("available") and reference.get("results")),
            "reference_engine": reference.get("engine"), "cases": n, "passed": passed, "failed": failed,
            "not_validated": unval, "failures_by_class": by_class,
            "max_abs_err": worst_abs[0], "max_abs_err_case": worst_abs[1],
            "max_rel_err": worst_rel[0], "max_rel_err_case": worst_rel[1],
            # the accuracy of the cases that passed, separate from the outliers among failures
            "max_rel_err_passed": max(rels_pass)[0] if rels_pass else None}


def validate(gen, sources: dict, cases: list, reference_engine: str = "matlab", tolerance: dict | None = None,
             reference_cache: dict | None = None, log=None, std: str = "c99") -> dict:
    """gen: GeneratedCode. reference_cache: previously stored reference results for the same key."""
    from . import reference as R
    t0 = time.time()
    info = gen.harness_info
    tol = Tolerance.from_dict(tolerance)
    params, outputs = info["params"], info["outputs"]
    record = {"started": t0, "tolerance": tol.__dict__, "harness": {}, "c_runs": [], "reference": {},
              "cases": [], "log": []}

    def L(msg):
        record["log"].append({"t": round(time.time() - t0, 2), "msg": msg})
        if log:
            log(msg)

    with sandbox.scratch_dir("m2c_val_") as d:
        L("compiling generated C with the validation harness (bounds checks on)")
        cr = build_harness(gen.files, info, gen.header_name, keep_dir=d, std=std)
        record["harness"] = cr.to_json()
        if not cr.ok:
            L("harness compilation failed")
            record["summary"] = summarise([], {}, False, False)
            return record
        L(f"running {len(cases)} case(s) in the sandbox")
        c_results, runs = run_c_cases(d, cr.output_name, cases, params, log=L)
        record["c_runs"] = runs
    executed = bool(c_results)
    # reference
    ref = {"available": False, "engine": reference_engine, "results": {}}
    if reference_engine in ("matlab", "octave"):
        key = R.cache_key(sources, info["entry"], cases, reference_engine)
        if reference_cache and reference_cache.get("key") == key:
            ref = dict(reference_cache["data"])
            ref["cached"] = True
            L(f"using cached {reference_engine} reference results")
        else:
            ref = R.run_reference(sources, info["entry"], params, outputs, cases, engine=reference_engine, log=L)
            ref["key"] = key
            if ref.get("error"):
                L(f"reference run problem: {ref['error']}")
            else:
                L(f"{reference_engine} reference finished in {ref.get('seconds', 0):.1f} s")
    else:
        L("no reference engine selected: C outputs are recorded but not validated")
    record["reference"] = {k: v for k, v in ref.items() if k != "results"}
    ref["results"] = {int(k): v for k, v in (ref.get("results") or {}).items()}
    record["reference_results"] = ref["results"]
    c_is_float = info["real_type"] == "float"
    results = []
    for c in cases:
        r = ref.get("results", {}).get(c["id"]) if ref.get("available") else None
        if r is None and ref.get("available") and reference_engine == "octave" and c["expect"] == "reject":
            r = None
        results.append(compare_case(c, r, c_results.get(c["id"]), outputs, tol, c_is_float))
    record["cases"] = results
    record["summary"] = summarise(results, ref, True, executed)
    record["seconds"] = round(time.time() - t0, 2)
    L(f"validation finished: {record['summary']['status']} ({record['summary']['passed']}/"
      f"{record['summary']['cases']} passed)")
    return record
