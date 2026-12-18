from conftest import CONVERTIBLE, example_sources

from m2c.analysis.analyzer import analyze_project, public


def analyze(src: str, **kw):
    return analyze_project({"f.m": src}, **kw)


def codes(rep):
    return [d["code"] for d in rep["diagnostics"]]


def test_examples_feasibility():
    for key in CONVERTIBLE:
        rep = analyze_project(example_sources(key))
        assert rep["feasibility"]["status"] in ("convertible", "convertible_with_warnings"), key
    rep = analyze_project(example_sources("08"))
    assert rep["feasibility"]["status"] == "not_convertible"
    assert "E_ENTRY_TYPES" in codes(rep) and "E_FORBIDDEN" in codes(rep)


def test_overrides_report_every_blocking_construct():
    rep = analyze_project(example_sources("08"), input_overrides={
        "x": {"class": "double", "rows": 1, "cols": 100}, "threshold": {"class": "double", "rows": 1, "cols": 1}})
    c = set(codes(rep))
    assert {"E_EMPTY", "E_UNSUPPORTED_BUILTIN", "E_CELL", "E_FORBIDDEN"} <= c


def test_types_and_sizes_inferred():
    rep = analyze("""function [s, m] = f(x)
arguments
    x (3,4) double
end
s = sum(x);
m = x' * x;
end
""")
    fn = rep["functions"]["f"]
    outs = {o["name"]: o for o in fn["outputs"]}
    assert (outs["s"]["rows"], outs["s"]["cols"]) == (1, 4)
    assert (outs["m"]["rows"], outs["m"]["cols"]) == (4, 4)


def test_dimension_mismatch_is_an_error():
    rep = analyze("""function y = f(a, b)
arguments
    a (1,3) double
    b (1,4) double
end
y = a + b;
end
""")
    assert rep["feasibility"]["status"] == "not_convertible"
    assert any(d["severity"] == "error" and d["line"] == 6 for d in rep["diagnostics"])


def test_growing_array_rejected():
    rep = analyze("""function y = f(n)
arguments
    n (1,1) double
end
y = zeros(1, 3);
y(end+1) = n;
end
""")
    assert rep["feasibility"]["status"] == "not_convertible"


def test_data_dependent_size_rejected():
    rep = analyze("""function y = f(n)
arguments
    n (1,1) double
end
y = zeros(1, n);
end
""")
    assert rep["feasibility"]["status"] == "not_convertible"


def test_integer_saturation_hazard():
    rep = analyze("""function y = f(a)
arguments
    a (1,4) int16
end
y = a * int16(3);
end
""")
    assert any(h["kind"] == "saturation" for h in rep["hazards"])


def test_division_hazard():
    rep = analyze("""function y = f(a, b)
arguments
    a (1,1) double
    b (1,1) double
end
y = a / b;
end
""")
    assert any(h["kind"] in ("division", "divide_by_zero", "singular") for h in rep["hazards"])


def test_security_scan_flags_system_calls():
    rep = analyze("""function y = f(a)
arguments
    a (1,1) double
end
system('del x');
y = a;
end
""")
    assert "E_FORBIDDEN" in codes(rep)
    assert rep["security"]["matlab_execution_allowed"] is False
    assert [c["name"] for c in rep["security"]["forbidden_calls"]] == ["system"]


def test_security_scan_includes_uncalled_functions():
    rep = analyze_project({"f.m": """function y = f(a)
arguments
    a (1,1) double
end
y = a;
end
function helper()
eval('1');
end
"""})
    assert rep["security"]["matlab_execution_allowed"] is False


def test_public_report_is_serialisable():
    import json
    rep = public(analyze_project(example_sources("03")))
    json.dumps(rep)
    assert not any(k.startswith("_") for k in rep)


def test_entry_without_types_is_not_called_unreachable():
    c = codes(analyze("function y = f(x)\ny = x + 1;\nend\n"))
    assert "E_ENTRY_TYPES" in c
    assert "I_UNREACHABLE" not in c


def test_preallocation_idiom_with_constant_size():
    src = ("function y = f(x)\n"
           "y(4) = 0;\n"
           "for k = 1:4\n    y(k) = x(k) * 2;\nend\nend\n")
    rep = analyze(src, input_overrides={"x": {"class": "double", "rows": 1, "cols": 4}})
    assert rep["feasibility"]["status"] != "not_convertible", codes(rep)
    assert "I_PREALLOC_IDIOM" in codes(rep)
    out = rep["functions"]["f"]["outputs"][0]
    assert (out["rows"], out["cols"]) == (1, 4)


def test_preallocation_idiom_not_applied_to_data_dependent_size():
    src = "function y = f(x, n)\ny(n) = 0;\nend\n"
    rep = analyze(src, input_overrides={"x": {"rows": 1, "cols": 4}, "n": {"rows": 1, "cols": 1}})
    assert "E_NOT_PREALLOCATED" in codes(rep)


def test_scripts_and_outside_forbidden_calls_do_not_block():
    srcs = {"f.m": "function y = f(x)\narguments\n    x (1,1) double\nend\ny = 2 * x;\nend\n",
            "driver.m": "clear\nsystem('dir');\ndisp(f(2));\n"}
    rep = analyze_project(srcs, "f")
    c = codes(rep)
    assert rep["feasibility"]["status"] != "not_convertible", c
    assert "I_SCRIPT" in c and "W_FORBIDDEN_OUTSIDE" in c and "E_FORBIDDEN" not in c
    assert rep["security"]["program_files"] == ["f.m"]
    assert rep["security"]["matlab_execution_allowed"] is True
    # 'clear' alone is not a forbidden call
    assert all(x["name"] != "clear" for x in rep["security"]["forbidden_calls"])


def test_forbidden_call_inside_program_still_blocks():
    srcs = {"f.m": "function y = f(x)\narguments\n    x (1,1) double\nend\ny = g(x);\nend\n",
            "g.m": "function y = g(x)\nsystem('dir');\ny = x;\nend\n"}
    rep = analyze_project(srcs, "f")
    assert "E_FORBIDDEN" in codes(rep)
    assert rep["security"]["matlab_execution_allowed"] is False
