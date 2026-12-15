import re

import pytest
from conftest import CONVERTIBLE, example_sources, needs_cc

from m2c.analysis.analyzer import analyze_project
from m2c.codegen.config import CodegenConfig
from m2c.codegen.emitter import generate
from m2c.toolchain.compiler import compile_sources


def gen(sources, **cfg):
    rep = analyze_project(sources)
    assert rep["_program"] is not None and rep["_program"].ok
    return generate(rep["_program"], CodegenConfig.from_dict(cfg), sources)


def compile_all(g, **kw):
    res = []
    for name in g.files:
        if name.endswith(".c"):
            other = {k: v for k, v in g.files.items() if k.endswith(".h") or k == name}
            res.append(compile_sources(other, mode="obj", **kw))
    return res


@needs_cc
@pytest.mark.parametrize("key", CONVERTIBLE)
@pytest.mark.parametrize("real_type", ["double", "float"])
def test_examples_compile_without_warnings(key, real_type):
    g = gen(example_sources(key), real_type=real_type)
    for r in compile_all(g):
        assert r.ok, r.stderr
        assert r.warnings == [], r.stderr


@needs_cc
@pytest.mark.parametrize("target", ["cortex-m4", "cortex-m0", "riscv32"])
def test_cross_targets_compile(target):
    g = gen(example_sources("04"), target_arch=target)
    for r in compile_all(g, target=target):
        assert r.ok, r.stderr


def test_no_dynamic_memory_or_io_in_generated_code():
    for key in CONVERTIBLE:
        g = gen(example_sources(key))
        for name, text in g.files.items():
            code = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
            assert not re.search(r"\b(malloc|calloc|realloc|free|printf|fopen)\s*\(", code), (key, name)
            for inc in re.findall(r'#include\s*[<"]([^>"]+)', code):
                assert inc in {"math.h", "stdint.h", "stdbool.h", "stddef.h", "float.h", "limits.h"} or inc in g.files


def test_trace_points_to_matlab_lines():
    src = example_sources("04")
    g = gen(src)
    assert g.trace, "trace map is empty"
    mfile = next(iter(src))
    nlines = len(src[mfile].splitlines())
    for t in g.trace:
        assert t["m_file"] == mfile and 1 <= t["m_line"] <= nlines
        assert t["c_file"] in g.files


def test_static_arrays_option_changes_storage():
    a = gen(example_sources("03"), local_arrays="stack")
    b = gen(example_sources("03"), local_arrays="static")
    ca = "".join(v for k, v in a.files.items() if k.endswith(".c"))
    cb = "".join(v for k, v in b.files.items() if k.endswith(".c"))
    assert cb.count("static ") > ca.count("static ")


def test_function_prefix():
    g = gen(example_sources("01"), function_prefix="dsp_")
    assert g.entry_c_name.startswith("dsp_")
    assert "dsp_" in g.files[g.header_name]


def test_invalid_config_rejected():
    with pytest.raises(Exception):
        CodegenConfig.from_dict({"real_type": "long double"}).validate()


def test_integer_saturation_helpers_emitted():
    g = gen(example_sources("07"))
    text = "".join(g.files.values())
    assert "int16" in text and ("sat" in text.lower())


def test_loop_counter_indices_use_integer_arithmetic():
    for real in ("double", "float"):
        g = gen(example_sources("04"), real_type=real)
        code = "\n".join(ln for ln in g.files["fir_filter.c"].splitlines() if "/*" not in ln)
        assert "MC_IDX(-k + n + 1, 128" in code, code
        assert "if ((-k + n + 1) >= 1)" in code
        assert f"(({real})n)" not in code and f"(({real})k)" not in code
