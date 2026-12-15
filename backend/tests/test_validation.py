import math

import pytest
from conftest import CONVERTIBLE, example_sources, needs_cc, needs_matlab

from m2c.analysis.analyzer import analyze_project
from m2c.codegen.config import CodegenConfig
from m2c.codegen.emitter import generate
from m2c.toolchain import sandbox
from m2c.validation import reference as R
from m2c.validation.compare import compare_values
from m2c.validation.engine import build_harness, run_c_cases, validate
from m2c.validation.testgen import generate_suite


def prepare(key, **cfg):
    src = example_sources(key)
    rep = analyze_project(src)
    g = generate(rep["_program"], CodegenConfig.from_dict(cfg), src)
    suite = generate_suite(rep, seed=7, n_nominal=4)
    return src, rep, g, suite


# ------------------------------------------------------------------ comparison rules
def test_compare_tolerance_rules():
    assert compare_values([1.0], [1.0 + 1e-13], "double", 1e-12, 1e-9)["failures"] == []
    assert compare_values([1.0], [1.001], "double", 1e-12, 1e-9)["failures"]
    assert compare_values([float("nan")], [float("nan")], "double", 0, 0)["failures"] == []
    assert compare_values([float("nan")], [0.0], "double", 1, 1)["failures"][0]["kind"] == "NAN_MISMATCH"
    assert compare_values([math.inf], [-math.inf], "double", 1, 1)["failures"][0]["kind"] == "INF_MISMATCH"
    # integers must match exactly, whatever the tolerance
    assert compare_values([5.0], [6.0], "int16", 10, 10)["failures"][0]["kind"] == "EXACT_MISMATCH"
    # relative to the largest magnitude of the output
    assert compare_values([1000.0, 1e-9], [1000.0, 2e-9], "double", 1e-12, 1e-9, "max")["failures"] == []
    assert compare_values([1000.0, 1e-9], [1000.0, 2e-9], "double", 1e-12, 1e-9, "element")["failures"]


# ------------------------------------------------------------------ test generation
def test_suite_is_deterministic_and_covers_categories():
    _, rep, _, s1 = prepare("05")
    s2 = generate_suite(rep, seed=7, n_nominal=4)
    import json
    assert json.dumps(s1["cases"]) == json.dumps(s2["cases"])  # NaN-safe equality
    cats = {c["category"] for c in s1["cases"]}
    assert "nominal" in cats and any(c.startswith("boundary") for c in cats), cats
    assert any(c["expect"] == "reject" for c in s1["cases"]), "validators should produce reject cases"


# ------------------------------------------------------------------ execution without a reference
@needs_cc
@pytest.mark.parametrize("key", CONVERTIBLE)
def test_examples_execute_without_reference(key):
    src, _, g, suite = prepare(key)
    rec = validate(g, src, suite["cases"], reference_engine="none")
    s = rec["summary"]
    assert rec["harness"]["ok"]
    # without a reference nothing may be reported as validated
    assert s["status"] == "executed_not_validated"
    assert s["passed"] == 0 and s["failed"] == 0
    assert s["not_validated"] == len(suite["cases"])


# ------------------------------------------------------------------ mutation test
def strip_comments(text):
    import re
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def _c_outputs(g, cases):
    info = g.harness_info
    with sandbox.scratch_dir() as d:
        cr = build_harness(g.files, info, g.header_name, keep_dir=d)
        assert cr.ok, cr.stderr
        res, _ = run_c_cases(d, cr.output_name, cases, info["params"])
    return res


@needs_cc
@pytest.mark.parametrize("key,old,new", [
    ("04", "acc = acc + ", "acc = acc - "),       # FIR accumulation sign
    ("01", "sqrt(", "fabs("),                    # wrong library call
    ("05", "integ = integ - (", "integ = integ + ("),  # anti-windup sign in the PID controller
])
def test_tampered_c_is_detected(key, old, new):
    """Use the unmodified C outputs as the reference, then validate a mutated copy: the comparison must
    report failures. This checks that validation can fail, independent of MATLAB."""
    src, _, g, suite = prepare(key)
    cases = suite["cases"]
    ref_results = _c_outputs(g, cases)
    cfile = next(n for n in g.files if n.endswith(".c") and old in strip_comments(g.files[n]))
    lines = g.files[cfile].split("\n")
    k = next(i for i, ln in enumerate(lines) if old in ln and "/*" not in ln)
    lines[k] = lines[k].replace(old, new, 1)
    g.files[cfile] = "\n".join(lines)
    key_ = R.cache_key(src, g.harness_info["entry"], cases, "matlab")
    cache = {"key": key_, "data": {"available": True, "engine": "matlab", "version": "unmutated C outputs",
                                   "results": ref_results}}
    rec = validate(g, src, cases, reference_engine="matlab", reference_cache=cache)
    assert rec["summary"]["failed"] > 0, rec["summary"]
    assert rec["summary"]["status"] != "validated"


@needs_cc
def test_unmodified_c_matches_itself():
    src, _, g, suite = prepare("04")
    cases = suite["cases"]
    ref_results = _c_outputs(g, cases)
    cache = {"key": R.cache_key(src, g.harness_info["entry"], cases, "matlab"),
             "data": {"available": True, "engine": "matlab", "version": "self", "results": ref_results}}
    rec = validate(g, src, cases, reference_engine="matlab", reference_cache=cache)
    assert rec["summary"]["status"] == "validated"


@needs_cc
def test_harness_bounds_check_catches_overflow():
    src, _, g, suite = prepare("04")
    cfile = next(n for n in g.files if n.endswith(".c") and "MC_IDX" in g.files[n])
    # make an index run one past the end: n <= 128 instead of n < 129 style loops
    text = g.files[cfile]
    import re
    m = re.search(r"for \((\w+) = 1; \1 <= (\d+); \1\+\+\)", text)
    assert m, "expected a counted loop"
    g.files[cfile] = text.replace(m.group(0), f"for ({m.group(1)} = 1; {m.group(1)} <= {int(m.group(2)) + 1}; "
                                              f"{m.group(1)}++)", 1)
    rec = validate(g, src, suite["cases"], reference_engine="none")
    assert any(c["classification"] == "C_RUNTIME_ERROR" or c["status"] == "fail" for c in rec["cases"])


# ------------------------------------------------------------------ MATLAB differential (slow)
@pytest.mark.matlab
@needs_cc
@needs_matlab
@pytest.mark.parametrize("key,expect_all", [("01", True), ("02", True), ("04", True), ("05", True), ("07", True),
                                             ("03", False), ("06", False)])
def test_matlab_differential(key, expect_all):
    src, _, g, suite = prepare(key)
    rec = validate(g, src, suite["cases"], reference_engine="matlab")
    s = rec["summary"]
    assert rec["reference"]["available"], rec["reference"]
    if expect_all:
        assert s["status"] == "validated", s
    else:
        # 03: noise-floor differences; 06: singular systems solved differently by mldivide. Both are
        # documented limitations; most cases must still pass.
        assert s["passed"] >= s["cases"] * 0.6, s


# ------------------------------------------------------------------ benchmark significance
def test_benchmark_significance_rule():
    from m2c.optimize.engine import significant

    def b(rounds):
        return {"ok": True, "best_ns": min(rounds), "round_best_ns": rounds}

    # consistent 20 % improvement with 2 % spread: significant
    assert significant(b([100, 101, 102, 100, 101]), b([80, 81, 80, 82, 81]))["verdict"] == "faster"
    # 9 % difference but rounds disagree on direction: not significant
    assert significant(b([100, 90, 100, 92, 100]), b([91, 100, 90, 99, 91]))["significant"] is False
    # 2 % consistent difference: below the 3 % floor
    assert significant(b([100, 100, 100]), b([98, 98, 98]))["significant"] is False
    # difference smaller than A/A spread
    assert significant(b([100, 120, 110]), b([95, 112, 104]))["significant"] is False
    # identical code measured twice must not be reported as a change (A/A test on the host)
    assert significant(b([100, 100]), b([90, 90]))["significant"] is False  # fewer than 3 rounds


@needs_cc
def test_identical_code_is_not_benchmarked():
    from m2c.optimize import engine as OE
    src, rep, g, suite = prepare("04")
    rec = OE.run(rep, src, CodegenConfig(), g, ["licm"], suite["cases"][:3], "none", None, None, ["host"])
    if not rec["diff"]:
        assert rec["benchmark"] is None
