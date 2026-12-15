import io
import sys
import zipfile

import pytest
from conftest import needs_cc

from m2c.analysis.simulink import SimulinkError, inventory
from m2c.toolchain import sandbox
from m2c.toolchain.compiler import compile_sources, source_gate


# ---------------------------------------------------------------- source gate
@pytest.mark.parametrize("code", [
    '#include <stdio.h>\nint f(void){return 0;}',
    '#include "../../etc/passwd"\n',
    'int f(void){ return system("x"); }',
    'int f(void){ return (system)("x"); }',
    'extern int system(const char*); int (*p)(const char*) = system;',
    'int f(void){ return sys\\\ntem("x"); }',
    '#define S(a,b) a##b\nint f(void){ return S(sys,tem)("x"); }',
    '??=include <stdio.h>\n',
    '#pragma comment(lib, "ws2_32")\n',
    '#define H <stdio.h>\n#include H\n',
    'void f(void){ __asm__("nop"); }',
    'void *f(void){ return malloc(4); }',
])
def test_gate_rejects(code):
    assert source_gate({"a.c": code}), code


def test_gate_accepts_plain_math():
    code = '#include <math.h>\n#include "a.h"\n/* system( in a comment */\nconst char *s = "fopen(";\n' \
           'double f(double x){ return sqrt(x); }\n'
    assert source_gate({"a.c": code, "a.h": "double f(double x);\n"}) == []


@needs_cc
def test_compile_refuses_gated_code():
    r = compile_sources({"a.c": '#include <stdio.h>\nint main(void){puts("x");return 0;}'})
    assert not r.ok and r.gate_violations


# ---------------------------------------------------------------- sandbox
def test_sandbox_wall_timeout():
    with sandbox.scratch_dir() as d:
        r = sandbox.run([sys.executable, "-c", "import time; time.sleep(30)"], cwd=d, timeout=1.5,
                        cpu_seconds=None, max_processes=None)
    assert r.timed_out and not r.ok and r.wall_seconds < 10


def _build(code: str, d: str) -> str:
    r = compile_sources({"t.c": code}, keep_dir=d)
    assert r.ok, r.stderr
    import os
    return os.path.join(d, r.output_name)


@needs_cc
def test_sandbox_cpu_limit_on_generated_program():
    with sandbox.scratch_dir() as d:
        exe = _build("int main(void){ volatile unsigned long n = 0; for (;;) n++; return 0; }", d)
        r = sandbox.run([exe], cwd=d, timeout=30, cpu_seconds=1.0)
    assert not r.ok and not r.timed_out, r
    assert r.limit_hit == "CPU time limit"
    assert r.wall_seconds < 15


@needs_cc
def test_sandbox_memory_limit_on_generated_program():
    # 600 MB of zero-initialised data: the image cannot be committed under a 256 MB limit
    code = "static volatile char big[600u * 1024u * 1024u];\n" \
           "int main(void){ unsigned long i; for (i = 0; i < sizeof big; i += 4096) big[i] = 1; return big[4096]; }"
    with sandbox.scratch_dir() as d:
        exe = _build(code, d)
        r = sandbox.run([exe], cwd=d, timeout=30, memory_mb=256)
    assert not r.ok, r


@needs_cc
def test_sandbox_process_limit_blocks_children():
    # max_processes=1 means the program itself is the only process allowed in the job
    with sandbox.scratch_dir() as d:
        r = sandbox.run([sys._base_executable, "-c",
                         "import subprocess, sys; subprocess.run([sys.executable, '-c', 'print(1)'])"],
                        cwd=d, timeout=30, max_processes=1)
    assert not r.ok or "1" not in r.stdout


def test_sandbox_minimal_environment():
    env = sandbox.minimal_env()
    assert not any(k.upper().startswith(("ANTHROPIC", "AWS", "DATABASE")) for k in env)


def test_scratch_dir_is_removed():
    with sandbox.scratch_dir() as d:
        import os
        open(os.path.join(d, "x.txt"), "w").write("x")
    import os
    assert not os.path.exists(d)


# ---------------------------------------------------------------- uploads
def test_upload_validation():
    from app.services import validate_upload
    from app.services import UserError
    kind, text, _ = validate_upload("f.m", b"function y = f(x)\r\ny = x;\r\nend\r\n")
    assert kind == "matlab" and "\r" not in text
    # directory components are discarded, never used as a path
    from app.services import NAME_RE
    assert NAME_RE.match("../../evil.m") is None
    for name, data in [("evil.m.exe", b"x"), ("f.exe", b"x"), ("1bad.m", b"x"), ("f.m", b"a\x00b"),
                       ("f.m", b"x" * (256 * 1024 + 1)), ("m.slx", b"not a zip")]:
        with pytest.raises(UserError):
            validate_upload(name, data)


# ---------------------------------------------------------------- simulink archive limits
def _slx(parts: dict, compress=zipfile.ZIP_DEFLATED) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", compress) as z:
        for n, t in parts.items():
            z.writestr(n, t)
    return b.getvalue()


def test_slx_inventory():
    xml = '<System><Block BlockType="Gain" Name="G" SID="1"><P Name="SampleTime">0.01</P></Block>' \
          '<Block BlockType="Inport" Name="In" SID="2"/><Line/></System>'
    inv = inventory(_slx({"simulink/blockdiagram.xml": xml}))
    assert inv["blocks"] == 2 and inv["sample_times"] == ["0.01"] and inv["experimental"]


def test_slx_rejects_entities():
    xml = '<?xml version="1.0"?>' + "<!-- " + "x" * 5000 + " -->" + \
          '<!DOCTYPE l [<!ENTITY a "aaaa">]><System>&a;</System>'
    with pytest.raises(SimulinkError):
        inventory(_slx({"simulink/blockdiagram.xml": xml}))


def test_slx_rejects_zip_bomb():
    with pytest.raises(SimulinkError):
        inventory(_slx({"simulink/blockdiagram.xml": "<System>" + " " * (20 * 1024 * 1024) + "</System>"}))
