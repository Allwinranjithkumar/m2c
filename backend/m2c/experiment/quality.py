"""Quality checks on generated C beyond the conversion's own compile, and a description of the machine.

- strict compile: the conversion compiles with -Wall -Wextra -pedantic; this adds warnings that catch
  implicit conversions, shadowing, float equality, double promotion and similar portability issues.
- static analysis: clang's analyzer (--analyze), which looks for uninitialised reads, null dereferences,
  dead stores and out-of-bounds accesses along paths. Reported only if the bundled compiler supports it.
Both go through the source gate and run in the sandbox like every other compile.
"""
from __future__ import annotations

import ctypes
import os
import platform
import re
import sys

from ..toolchain import compiler, sandbox

STRICT_FLAGS = ["-Wconversion", "-Wsign-conversion", "-Wshadow", "-Wdouble-promotion", "-Wfloat-equal",
                "-Wcast-qual", "-Wundef", "-Wstrict-prototypes", "-Wmissing-prototypes", "-Wvla",
                "-Wnull-dereference", "-Wcomma"]


def strict_compile(files: dict, std: str = "c99") -> dict:
    out = []
    for name in sorted(f for f in files if f.endswith(".c")):
        sub = {k: v for k, v in files.items() if k.endswith(".h")}
        sub[name] = files[name]
        cr = compiler.compile_sources(sub, mode="obj", std=std, opt="-O2", extra_flags=STRICT_FLAGS)
        out.append({"file": name, "ok": cr.ok, "warnings": cr.warnings, "errors": cr.errors,
                    "gate_violations": cr.gate_violations})
    return {"flags": ["-Wall", "-Wextra", "-pedantic"] + STRICT_FLAGS, "files": out,
            "warnings": sum(len(f["warnings"]) for f in out), "ok": all(f["ok"] for f in out)}


def static_analysis(files: dict, std: str = "c99") -> dict:
    info = compiler.compiler_info()
    if not info["available"]:
        return {"available": False, "note": "no C compiler"}
    violations = compiler.source_gate(files)
    if violations:
        return {"available": True, "ran": False, "note": "source gate rejected the code"}
    findings, notes = [], []
    canary = "m2c_canary.c"  # a planted uninitialised read: proves the analyzer runs and reports
    with sandbox.scratch_dir("m2c_sa_") as d:
        for name, text in {**files, canary: "int m2c_canary(void)\n{\n    int x;\n    return x;\n}\n"}.items():
            with open(os.path.join(d, name), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        canary_hit = False
        for name in [canary] + sorted(f for f in files if f.endswith(".c")):
            cmd = info["command"] + [f"-std={std}", "--analyze", "-Xanalyzer", "-analyzer-output=text", name]
            r = sandbox.run(cmd, cwd=d, timeout=180, cpu_seconds=180, memory_mb=2048, max_processes=None,
                            env=sandbox.minimal_env(inherit=True))
            text = ((r.stderr or "") + (r.stdout or "")).replace("\r", "")
            if r.returncode != 0 and "unknown argument" in text:
                return {"available": True, "ran": False, "note": "the bundled compiler does not support --analyze"}
            hits = [{"file": os.path.basename(m.group(1)), "line": int(m.group(2)), "message": m.group(4),
                     "checker": m.group(5)}
                    for m in re.finditer(r"^(.*?):(\d+):(\d+): warning: (.*?)(?: \[([\w.-]+)\])?$", text, re.M)
                    if "-Wunused-command-line-argument" not in m.group(0)]
            if name == canary:
                canary_hit = any(h["checker"] and "uninitialized" in h["checker"] for h in hits)
                continue
            findings += hits
            # zig cc reports a failed object-cache rename after --analyze (no object is produced); that
            # message is not an analysis result
            errs = [l for l in text.splitlines() if ": error:" in l and "failed to rename" not in l]
            notes.append({"file": name, "returncode": r.returncode, "errors": errs[:5]})
    return {"available": True, "ran": canary_hit, "tool": f"{info['version']} --analyze",
            "canary_detected": canary_hit, "findings": findings, "files": notes,
            "note": "" if canary_hit else "the analyzer did not report the planted defect, so its silence on the "
                                          "generated code is not evidence"}


def machine() -> dict:
    cpu = platform.processor()
    if os.name == "nt":
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            cpu = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    ram = None
    if os.name == "nt":
        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        ms = MS()
        ms.dwLength = ctypes.sizeof(MS)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            ram = int(ms.ullTotalPhys)
    else:
        try:
            ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        except (ValueError, OSError):
            pass
    cc = compiler.compiler_info()
    return {"os": platform.platform(), "machine": platform.machine(), "cpu": cpu, "logical_cpus": os.cpu_count(),
            "ram_bytes": ram, "python": sys.version.split()[0], "compiler": cc.get("version"),
            "compiler_kind": cc.get("kind")}
