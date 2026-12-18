"""Engineering experiments: measure one conversion of a project end to end and store every value.

The worker runs `run_experiment`. It reuses stored platform records (analysis, conversion, validation,
optimization) and adds what they do not hold: the original driver run and entry-function timing in MATLAB,
fresh C benchmarks of the generated and optimized variants on the same inputs, error metrics (MAE, RMSE,
max absolute and relative error), memory and size figures, and extra quality checks on the generated C.
Every number in the record is either copied from a stored record (with its id) or measured here.
"""
from __future__ import annotations

import statistics
import time

from sqlalchemy.orm import Session

from m2c import __version__ as M2C_VERSION
from m2c.analysis.analyzer import analyze_project
from m2c.codegen.config import CodegenConfig
from m2c.codegen.emitter import generate
from m2c.experiment import matlab_runs, quality
from m2c.experiment import metrics as MX
from m2c.optimize import engine as OPT
from m2c.optimize import measure

from . import services as SV
from .db import Analysis, Conversion, Experiment, OptimizationRun, Project, TestSuite, ValidationRun


def _stats(xs: list[float]) -> dict:
    if not xs:
        return {}
    return {"n": len(xs), "min": min(xs), "median": statistics.median(xs), "max": max(xs),
            "mean": statistics.fmean(xs), "stdev": statistics.pstdev(xs),
            "cv_percent": (statistics.pstdev(xs) / statistics.fmean(xs) * 100) if statistics.fmean(xs) else None}


def _short(vals, n=6):
    vals = vals or []
    return {"numel": len(vals), "head": vals[:n]}


def check_params(s: Session, p: dict) -> tuple[Conversion, ValidationRun, OptimizationRun | None]:
    conv = s.get(Conversion, int(p["conversion_id"]))
    if conv is None or conv.status not in ("generated",):
        raise SV.UserError("the experiment needs a conversion that generated and compiled code")
    val = s.get(ValidationRun, int(p["validation_id"]))
    if val is None or val.conversion_id != conv.id or not val.record:
        raise SV.UserError("the validation run must be a finished run of that conversion")
    opt = None
    if p.get("optimization_id"):
        opt = s.get(OptimizationRun, int(p["optimization_id"]))
        if opt is None or opt.conversion_id != conv.id or not opt.record:
            raise SV.UserError("the optimization run must be a finished run of that conversion")
    return conv, val, opt


def run_experiment(s: Session, exp: Experiment, L) -> dict:
    p = exp.params
    conv, val, opt = check_params(s, p)
    project = s.get(Project, exp.project_id)
    analysis = s.get(Analysis, conv.analysis_id)
    suite = s.get(TestSuite, val.suite_id)
    cases = SV.suite_cases(suite)
    bench_case = next((c for c in cases if c["id"] == int(p["bench_case_id"])), None)
    if bench_case is None:
        raise SV.UserError("the benchmark case is not in the validation run's test suite")
    rec: dict = {"m2c_version": M2C_VERSION, "started": time.time(), "params": p, "log": [],
                 "platform_fixes": p.get("platform_fixes") or []}

    # ---------------------------------------------------------------- provenance and environment
    scripts = {f["name"] for f in (analysis.report or {}).get("files", []) if f.get("is_script")}
    rec["project"] = {"id": project.id, "name": project.name, "description": project.description,
                      "entry": conv.config.get("entry"), "entry_inputs": conv.config.get("entry_inputs"),
                      "source_info": project.source_info,
                      "files": [{"name": f.name, "kind": f.kind, "bytes": f.size,
                                 "lines": f.content.count("\n") + 1 if f.kind == "matlab" else None,
                                 "sha256": f.sha256, "is_script": f.name in scripts} for f in project.files]}
    rec["environment"] = quality.machine()

    # ---------------------------------------------------------------- analysis and conversion (stored records)
    rep = analysis.report or {}
    fn = (rep.get("functions") or {}).get(conv.config.get("entry"), {})
    rec["analysis"] = {"id": analysis.id, "status": analysis.status, "summary": rep.get("summary"),
                       "feasibility": rep.get("feasibility"), "diagnostics": rep.get("diagnostics"),
                       "hazards": rep.get("hazards"), "builtins": rep.get("builtins"),
                       "dependency_graph": rep.get("dependency_graph"),
                       "security": {k: v for k, v in (rep.get("security") or {}).items()},
                       "entry_function": fn}
    rec["conversion"] = {"id": conv.id, "created_at": conv.created_at.isoformat(), "config": conv.config,
                         "files": {k: v for k, v in (conv.files or {}).items()},
                         "functions": conv.functions, "decisions": conv.decisions, "memory": conv.memory,
                         "compile": conv.compile, "harness_info": conv.harness_info, "trace_lines": len(conv.trace or []),
                         "sources": conv.sources}

    # ---------------------------------------------------------------- C variants (timed against MATLAB below)
    cfg = CodegenConfig.from_dict(conv.config)
    base_gen = SV.gen_from_conversion(conv)
    opt_gen, opt_rec = None, None
    if opt is not None and opt.options:
        arep = analyze_project(conv.sources, conv.config.get("entry"), conv.config.get("entry_inputs"))
        try:
            opt_gen, _, _ = OPT.build_variant(arep, conv.sources, cfg, opt.options)
        except Exception as e:  # noqa: BLE001
            L(f"optimized variant could not be rebuilt: {e}")
    # ---------------------------------------------------------------- MATLAB: original run and entry timing
    allowed, why, ref_srcs = SV.reference_sources(conv)
    sec_all = (rep.get("security") or {}).get("forbidden_calls") or []
    driver = (p.get("driver_script") or "").removesuffix(".m") or None
    params = conv.harness_info["params"]
    m = {"available": False, "error": "not run"}
    if not p.get("use_matlab", True):
        m = {"available": False, "error": "the MATLAB stage was switched off for this experiment"}
    elif not allowed:
        m = {"available": False, "error": why}
    else:
        run_srcs = ref_srcs
        if driver:
            if sec_all:
                L("original driver not run: the project has forbidden calls " +
                  ", ".join(sorted({x["name"] for x in sec_all})))
                driver = None
            else:
                run_srcs = SV.sources_of(project)  # a driver script may call any project file
        L("MATLAB: " + ("original driver '" + driver + "' and " if driver else "") + "entry-function timing")
        with SV.MATLAB_LOCK:
            progs = [("c_generated", base_gen)] + ([("c_optimized", opt_gen)] if opt_gen is not None else [])
            m = matlab_runs.run(run_srcs, driver, conv.harness_info["entry"], params, bench_case,
                                script_reps=int(p.get("script_reps", 5)), entry_reps=int(p.get("entry_reps", 30)),
                                log=L, c_programs=progs, rounds=int(p.get("interleaved_rounds", 21)),
                                std=conv.config.get("c_standard", "c99"))
    reps = [r for r in m.get("script_reps", []) if r["rep"] > 0 and r["ok"]]
    rec["original_run"] = {"driver": driver, "available": m.get("available", False), "error": m.get("error"),
                           "matlab_version": m.get("matlab_version"), "release": m.get("version"),
                           "first_run_seconds": next((r["seconds"] for r in m.get("script_reps", []) if r["rep"] == 0), None),
                           "runs": m.get("script_reps", []), "timed_runs_stats": _stats([r["seconds"] for r in reps]),
                           "output": m.get("script_output"), "error_message": m.get("script_error") or None,
                           "warning": m.get("script_warning") or None,
                           "matlab_process_peak_memory_bytes": m.get("peak_memory_bytes"),
                           "matlab_wall_seconds": m.get("wall_seconds")}
    rec["environment"]["matlab"] = m.get("matlab_version")

    # ---------------------------------------------------------------- validation and error metrics
    vrec = val.record
    vcases = [MX.case_metrics(c) for c in vrec.get("cases", [])]
    rec["validation"] = {"id": val.id, "status": val.status, "summary": vrec.get("summary"),
                         "tolerance": vrec.get("tolerance"), "reference": {k: v for k, v in (vrec.get("reference") or {}).items()
                                                                           if k in ("available", "engine", "version", "seconds", "cached", "error")},
                         "suite": vrec.get("suite"), "harness_compile": {k: (vrec.get("harness") or {}).get(k)
                                                                         for k in ("ok", "command", "warnings", "compiler")},
                         "metrics": MX.summarise(vcases), "metrics_by_category": MX.by_category(vcases),
                         "failed_cases": [{"id": c["id"], "category": c.get("category"), "description": c.get("description"),
                                           "classification": c.get("classification"), "explanation": c.get("explanation"),
                                           "max_abs_err": c.get("max_abs_err"), **MX.magnitudes(c)}
                                          for c in vrec.get("cases", []) if c.get("status") == "fail"],
                         "cases": MX.strip(vcases),
                         "case_io": [{"id": c["id"], "category": c.get("category"), "description": c.get("description"),
                                      "inputs": {k: _short(v) for k, v in (c.get("inputs") or {}).items()},
                                      "outputs": [{"name": o.get("name"), "ref": _short(o.get("ref")), "c": _short(o.get("c"))}
                                                  for o in c.get("outputs") or []]}
                                     for c in vrec.get("cases", [])],
                         "categories": {k: sum(1 for c in vcases if c["category"] == k)
                                        for k in sorted({c["category"] for c in vcases})}}

    # ---------------------------------------------------------------- C benchmarks (fresh, same inputs)
    rounds = int(p.get("c_rounds", 5))
    L(f"C-only benchmarks: {rounds} interleaved rounds on case {bench_case['id']} (-O2)")
    if opt_gen is not None:
        b_base, b_opt = OPT.interleaved_benchmark(base_gen, opt_gen, bench_case, "-O2", rounds=rounds)
        cmp = OPT.significant(b_base, b_opt) if b_base.get("ok") and b_opt.get("ok") else None
    else:
        runs = [measure.benchmark(base_gen, bench_case, opt="-O2") for _ in range(rounds)]
        ok = [r for r in runs if r.get("ok")]
        b_base = {"ok": bool(ok), "reps_ns": [x for r in ok for x in r["reps_ns"]], "rounds": len(ok),
                  "iterations_per_rep": ok[0]["iterations_per_rep"] if ok else None,
                  "peak_memory_bytes": max((r.get("peak_memory_bytes") or 0) for r in ok) if ok else None,
                  "harness_exe_bytes": ok[0].get("harness_exe_bytes") if ok else None}
        b_opt, cmp = None, None
    # MATLAB against C: interleaved rounds in one MATLAB session (same machine conditions for all three)
    series: dict = {}
    for row in m.get("rounds") or []:
        if row["status"] == 0 and row["ns"] == row["ns"]:  # NaN-free and the C program exited cleanly
            series.setdefault(row["impl"], {})[row["round"]] = row["ns"]
    ml, cg, co = series.get("matlab", {}), series.get("c_generated", {}), series.get("c_optimized", {})

    def ratios(a, b):
        common = sorted(set(a) & set(b))
        return [a[r] / b[r] for r in common]

    def ratio_summary(rs, faster_if_above=True):
        if not rs:
            return None
        return {"median": statistics.median(rs), "min_round": min(rs), "max_round": max(rs), "rounds": len(rs),
                "rounds_favouring": sum(1 for x in rs if (x > 1) == faster_if_above)}
    inter = {"rounds_requested": int(p.get("interleaved_rounds", 21)), "matlab_ns": ml, "c_generated_ns": cg,
             "c_optimized_ns": co, "c_build_errors": m.get("c_build_errors"),
             "matlab_over_c": ratio_summary(ratios(ml, cg)),
             "matlab_over_c_opt": ratio_summary(ratios(ml, co)),
             "c_opt_over_c": ratio_summary(ratios(co, cg), faster_if_above=False)}

    def block(series_ns, extra, fallback=None):
        """Per-call statistics from the interleaved rounds; without MATLAB rounds, from the C-only benchmark."""
        vals = list(series_ns.values())
        if not vals and fallback:
            return {"per_call_ns": _stats(fallback), "rounds_ns": [], "source": "c_only", **extra}
        return {"per_call_ns": _stats(vals), "rounds_ns": vals, "source": "interleaved" if vals else None, **extra}
    bench = {"case_id": bench_case["id"], "case_category": bench_case.get("category"),
             "case_description": bench_case.get("description"),
             "interleaved": inter,
             "matlab": block(ml, {"timeit_ns": m.get("entry_timeit_ns"),
                                  "sequential_reps_ns": m.get("entry_reps_ns") or [],
                                  "sequential_iterations_per_rep": m.get("entry_iters")}),
             "c": block(cg, {"peak_memory_bytes": b_base.get("peak_memory_bytes"),
                             "harness_exe_bytes": b_base.get("harness_exe_bytes"), "ok": b_base.get("ok"),
                             "error": b_base.get("error")}, b_base.get("reps_ns")),
             "c_opt": None if opt_gen is None else
             block(co, {"peak_memory_bytes": (b_opt or {}).get("peak_memory_bytes"),
                        "harness_exe_bytes": (b_opt or {}).get("harness_exe_bytes"), "ok": (b_opt or {}).get("ok"),
                        "error": (b_opt or {}).get("error")}, (b_opt or {}).get("reps_ns")),
             "c_only": {"rounds": rounds, "c": _stats(b_base.get("reps_ns", [])),
                        "c_opt": _stats((b_opt or {}).get("reps_ns", [])) if b_opt else None,
                        "iterations_per_rep": b_base.get("iterations_per_rep")},
             "c_vs_opt": cmp,
             "compiler_flags": f"-std={conv.config.get('c_standard', 'c99')} -O2 -ffp-contract=off (index checks off)",
             "methodology": (f"MATLAB and C were timed in {inter['rounds_requested']} interleaved rounds inside one "
                             "MATLAB session, with the order of the implementations rotated every round, so that "
                             "all of them ran under the same machine conditions. In each round MATLAB's time per "
                             "call is timeit's result (timeit does its own warm-up and repetition), and each C "
                             "program, compiled with -O2 into the platform's benchmark harness, runs a warm-up and "
                             "then timed repetitions of a calibrated number of calls; its round value is the median "
                             "repetition. Ratios are taken per round and summarised by their median and range. "
                             "Separately, the generated and optimized C were also compared in C-only interleaved "
                             "rounds by the platform's significance rule.")}
    sp_ = inter["matlab_over_c"]
    if sp_:
        bench["speedup_matlab_over_c"] = sp_
    if inter["matlab_over_c_opt"]:
        bench["speedup_matlab_over_c_opt"] = inter["matlab_over_c_opt"]
    if inter["c_opt_over_c"]:
        r = inter["c_opt_over_c"]
        bench["optimization_improvement_percent"] = {"median": (1 - r["median"]) * 100,
                                                     "min_round": (1 - r["max_round"]) * 100,
                                                     "max_round": (1 - r["min_round"]) * 100,
                                                     "rounds": r["rounds"], "rounds_favouring": r["rounds_favouring"]}
    rec["benchmarks"] = bench

    # ---------------------------------------------------------------- optimization (stored record + metrics)
    if opt is not None:
        orc = opt.record
        reg = orc.get("regression") or {}
        ocases = []
        by_id = {c["id"]: c for c in vrec.get("cases", [])}
        for oc in reg.get("optimized_cases", []):
            base = by_id.get(oc["id"])
            if base and oc.get("outputs"):
                mc = MX.case_metrics(base, oc["outputs"])
                mc["status"], mc["classification"] = oc.get("status"), oc.get("classification")
                ocases.append(mc)
        rec["optimization"] = {"id": opt.id, "options": opt.options, "status": opt.status,
                               "findings": orc.get("findings"), "transform_log": orc.get("transform_log"),
                               "diff": orc.get("diff"), "optimized_files": orc.get("optimized_files"),
                               "regression": {k: v for k, v in reg.items() if k not in ("original_cases", "optimized_cases")},
                               "regression_passed": orc.get("regression_passed"),
                               "metrics": MX.summarise(ocases) if ocases else None,
                               "metrics_by_category": MX.by_category(ocases) if ocases else None,
                               "cases": MX.strip(ocases),
                               "stored_benchmark": orc.get("benchmark"), "code_size": orc.get("code_size"),
                               "stack": orc.get("stack")}
    else:
        rec["optimization"] = None

    # ---------------------------------------------------------------- memory and size
    sizes = (opt.record or {}).get("code_size") if opt is not None else None
    if not sizes:
        sizes = {t: {"original": measure.object_sizes(conv.files, target=t)} for t in ("host", "cortex-m4")}
    rec["memory"] = {"object_sizes": sizes, "stack": (opt.record or {}).get("stack") if opt is not None else None,
                     "static_estimate": conv.memory,
                     "c_benchmark_process_peak_bytes": bench["c"]["peak_memory_bytes"],
                     "c_opt_benchmark_process_peak_bytes": (bench["c_opt"] or {}).get("peak_memory_bytes"),
                     "matlab_process_peak_bytes": m.get("peak_memory_bytes"),
                     "harness_exe_bytes": bench["c"]["harness_exe_bytes"]}

    # ---------------------------------------------------------------- quality checks on the generated C
    L("quality checks: strict warnings and clang static analyzer")
    files = conv.files or {}
    rec["quality"] = {"strict_compile": quality.strict_compile(files, conv.config.get("c_standard", "c99")),
                      "static_analysis": quality.static_analysis(files, conv.config.get("c_standard", "c99")),
                      "host_compile_warnings": len(((conv.compile or {}).get("host") or {}).get("warnings") or []),
                      "bounds_checked_run": {"harness_ok": (vrec.get("harness") or {}).get("ok"),
                                             "index_errors": sum(1 for c in vrec.get("cases", [])
                                                                 if "index" in str(c.get("explanation", "")).lower()
                                                                 and c.get("c_status") != "ok")},
                      "dynamic_allocation": any(w in "\n".join(files.values()) for w in ("malloc", "calloc", "realloc", "free(")),
                      "source_gate_violations": ((conv.compile or {}).get("host") or {}).get("gate_violations") or []}
    rec["seconds"] = round(time.time() - rec["started"], 1)
    return rec
