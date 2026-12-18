"""Optimization run: build an optimized variant, regression-test both variants against the same
reference, and measure time, code size and stack for both. Improvements are reported only when
the measured difference exceeds the run-to-run noise."""
from __future__ import annotations

import difflib
import statistics
import time

from ..analysis import semantic
from ..codegen.config import CodegenConfig
from ..codegen.emitter import generate
from ..validation.engine import validate
from . import findings as F
from . import measure
from . import transforms as T

AST_PASSES = {"licm", "cse"}
EMIT_PASSES = {"strength_reduce", "recip_div"}
OPTIONS = {
    "licm": "Hoist loop-invariant expressions out of loops (exact: same operations, evaluated once).",
    "cse": "Reuse repeated pure subexpressions within a statement block (exact).",
    "strength_reduce": "Replace small integer powers with multiplications (can change the last bit).",
    "recip_div": "Replace division by a constant with multiplication by its reciprocal (can change the last bit).",
    "precision_single": "Generate float instead of double (changes results; needs looser tolerances).",
    "static_arrays": "Place local arrays in static storage (less stack, function becomes non-reentrant).",
}


def build_variant(report: dict, sources: dict, base_cfg: CodegenConfig, options: list[str]):
    """Return (GeneratedCode, cfg, transform_log)."""
    cfg = CodegenConfig.from_dict(base_cfg.to_dict())
    cfg.optimizations = sorted(set(options) & EMIT_PASSES)
    if "precision_single" in options:
        cfg.real_type = "float"
    if "static_arrays" in options:
        cfg.local_arrays = "static"
    log = []
    prog = report["_program"]
    ast_passes = [p for p in options if p in AST_PASSES]
    if ast_passes:
        files, log = T.apply(prog.files, ast_passes)
        prog2 = semantic.analyze(files, prog.entry, getattr(prog, "input_overrides", None))
        if not prog2.ok:
            errs = "; ".join(d.message for d in prog2.diags if d.severity == "error")
            raise RuntimeError(f"transformed program failed analysis: {errs}")
        prog = prog2
    gen = generate(prog, cfg, sources)
    return gen, cfg, log


def significant(a: dict, b: dict) -> dict:
    """Compare interleaved benchmark rounds of the original (a) and optimized (b) variants.

    Each variant is measured in several rounds, alternating a, b, a, b, ... so that drift of the machine
    (frequency scaling, other load) affects both. A change is reported only when
      * every round shows the same direction,
      * the median per-round ratio differs from 1 by more than the round-to-round spread of either
        variant on its own (the A/A noise), and
      * the change is larger than 3 %.
    """
    if not (a.get("ok") and b.get("ok")):
        return {"significant": False, "reason": "benchmark missing", "verdict": "not measured",
                "change_percent": None, "noise_ns": None}
    ra, rb = a.get("round_best_ns") or [a["best_ns"]], b.get("round_best_ns") or [b["best_ns"]]
    ratios = [y / x for x, y in zip(ra, rb) if x > 0]
    if not ratios:
        return {"significant": False, "verdict": "not measured", "change_percent": None, "noise_ns": None}
    med = statistics.median(ratios)

    def rel_spread(v):
        return (max(v) - min(v)) / min(v) if len(v) > 1 and min(v) > 0 else 0.0

    noise_rel = max(rel_spread(ra), rel_spread(rb))
    same_dir = all(r < 1 for r in ratios) or all(r > 1 for r in ratios)
    pct = 100.0 * (med - 1.0)
    sig = len(ratios) >= 3 and same_dir and abs(med - 1.0) > noise_rel and abs(pct) > 3.0
    return {"significant": sig, "change_percent": round(pct, 2), "noise_ns": round(noise_rel * min(ra), 3),
            "noise_percent": round(100 * noise_rel, 2), "rounds": len(ratios),
            "round_ratios": [round(r, 4) for r in ratios],
            "verdict": ("faster" if med < 1 else "slower") if sig else "no measurable difference"}


def interleaved_benchmark(base_gen, opt_gen, case, opt: str, rounds: int = 5) -> tuple[dict, dict]:
    runs_a, runs_b = [], []
    for _ in range(rounds):
        runs_a.append(measure.benchmark(base_gen, case, opt=opt))
        runs_b.append(measure.benchmark(opt_gen, case, opt=opt))

    def merge(runs):
        ok = [r for r in runs if r.get("ok")]
        if len(ok) != len(runs):
            bad = next(r for r in runs if not r.get("ok"))
            return bad
        reps = [x for r in ok for x in r["reps_ns"]]
        return {"ok": True, "opt_level": ok[0]["opt_level"], "iterations_per_rep": ok[0]["iterations_per_rep"],
                "reps_ns": reps, "round_best_ns": [r["best_ns"] for r in ok], "best_ns": min(reps),
                "median_ns": statistics.median(reps), "stdev_ns": statistics.pstdev(reps),
                "case_id": ok[0]["case_id"], "rounds": len(ok),
                "peak_memory_bytes": max((r.get("peak_memory_bytes") or 0) for r in ok) or None,
                "harness_exe_bytes": ok[0].get("harness_exe_bytes")}

    return merge(runs_a), merge(runs_b)


def run(report: dict, sources: dict, base_cfg: CodegenConfig, base_gen, options: list[str], cases: list,
        reference_engine: str, tolerance: dict | None, reference_cache: dict | None, targets: list[str],
        bench_opt: str = "-O2", log=None) -> dict:
    t0 = time.time()
    rec = {"options": options, "log": []}

    def L(m):
        rec["log"].append({"t": round(time.time() - t0, 2), "msg": m})
        if log:
            log(m)

    L("static analysis of the converted program")
    rec["findings"] = F.analyse(report["_program"], base_gen, base_cfg)
    if not options:
        L("no transformations selected: findings only")
        rec["status"] = "analysis_only"
        return rec
    L(f"building optimized variant: {', '.join(options)}")
    try:
        opt_gen, opt_cfg, tlog = build_variant(report, sources, base_cfg, options)
    except Exception as e:  # noqa: BLE001 - reported to the user
        rec["status"] = "failed"
        rec["error"] = str(e)
        return rec
    rec["transform_log"] = tlog
    rec["optimized_config"] = opt_cfg.to_dict()
    rec["optimized_files"] = opt_gen.files
    rec["diff"] = {}
    for name in sorted(set(base_gen.files) | set(opt_gen.files)):
        a = base_gen.files.get(name, "").splitlines()
        b = opt_gen.files.get(name, "").splitlines()
        if a != b:
            rec["diff"][name] = "\n".join(difflib.unified_diff(a, b, f"original/{name}", f"optimized/{name}",
                                                               lineterm="", n=2))
    if not rec["diff"]:
        L("the selected transformations did not change the generated code")
    # regression on both variants (reference reused from cache)
    L("regression: validating the original variant")
    v_orig = validate(base_gen, sources, cases, reference_engine, tolerance, reference_cache)
    cache = reference_cache
    if v_orig.get("reference", {}).get("key"):
        cache = {"key": v_orig["reference"]["key"], "data": {**v_orig["reference"],
                                                              "results": v_orig["reference_results"]}}
    L("regression: validating the optimized variant")
    v_opt = validate(opt_gen, sources, cases, reference_engine, tolerance, cache)
    rec["regression"] = {"original": v_orig["summary"], "optimized": v_opt["summary"],
                         "original_cases": [{k: c[k] for k in ("id", "status", "classification", "max_abs_err",
                                                               "max_rel_err") if k in c} for c in v_orig["cases"]],
                         "optimized_cases": [{**{k: c[k] for k in ("id", "status", "classification", "max_abs_err",
                                                                  "max_rel_err") if k in c},
                                              # the optimized variant's outputs, kept for error metrics (MAE, RMSE)
                                              "outputs": [{"name": o.get("name"), "c": o.get("c")}
                                                          for o in c.get("outputs", [])]}
                                             for c in v_opt["cases"]]}
    rec["reference_cache"] = cache
    # bit-identity between variants (independent of the reference)
    from ..validation.engine import build_harness  # noqa: F401  (documented dependency)
    def norm(vals):
        return [None if v is None else [("nan" if x != x else x) for x in v] for v in vals]

    same = []
    for a, b in zip(v_orig["cases"], v_opt["cases"]):
        av = norm([o.get("c") for o in a.get("outputs", [])])
        bv = norm([o.get("c") for o in b.get("outputs", [])])
        same.append(av == bv and a.get("c_status") == b.get("c_status"))
    rec["regression"]["bit_identical_cases"] = sum(same)
    rec["regression"]["compared_cases"] = len(same)
    # benchmarks
    bench_case = next((c for c in cases if c["category"] == "nominal"), cases[0] if cases else None)
    if bench_case is not None and not rec["diff"]:
        L("benchmark skipped: the optimized code is identical to the original")
        rec["benchmark"] = None
    elif bench_case is not None:
        L(f"benchmarking both variants on case {bench_case['id']} ({bench_opt}), 5 interleaved rounds")
        b1, b2 = interleaved_benchmark(base_gen, opt_gen, bench_case, bench_opt)
        rec["benchmark"] = {"original": b1, "optimized": b2, "comparison": significant(b1, b2),
                            "host": "this server (x86-64)", "note": "Times are per call of the entry point on "
                            "the build server, not on the embedded target."}
    L("measuring code size and stack frames")
    sizes = {}
    stacks = {}
    for tgt in targets:
        sizes[tgt] = {"original": measure.object_sizes(base_gen.files, tgt),
                      "optimized": measure.object_sizes(opt_gen.files, tgt)}
        stacks[tgt] = {"original": measure.stack_frames(base_gen.files, tgt),
                       "optimized": measure.stack_frames(opt_gen.files, tgt)}
    rec["code_size"] = sizes
    rec["stack"] = stacks
    rec["memory"] = {"original": base_gen.memory, "optimized": opt_gen.memory}
    rec["status"] = "completed"
    before = {c["id"]: c["status"] for c in v_orig["cases"]}
    new_fail = [c["id"] for c in v_opt["cases"] if c["status"] == "fail" and before.get(c["id"]) != "fail"]
    rec["regression"]["new_failures"] = new_fail
    rec["regression_passed"] = not new_fail and v_opt["summary"]["executed"]
    rec["seconds"] = round(time.time() - t0, 2)
    L("optimization run finished")
    return rec
