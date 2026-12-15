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
