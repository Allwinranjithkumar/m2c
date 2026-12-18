"""Measurements on compiled code: execution time, section sizes, stack frames.

Timing: the harness calls the entry point in a loop sized to take at least ~10% of the budget,
then repeats the timed loop 9 times; the minimum per-call time and the spread are reported.
Section sizes come from the object file (COFF or ELF) of the generated modules only (not libm).
Stack frames are read from the compiler's assembly output: the prologue's stack adjustment plus
saved registers; this excludes callee frames of library functions such as sin().
"""
from __future__ import annotations

import os
import re
import statistics

from ..toolchain import binsize, compiler, sandbox
from ..validation import harness
from ..validation.engine import build_harness


def benchmark(gen, case: dict, budget_ms: int = 200, opt: str = "-O2", std: str = "c99") -> dict:
    with sandbox.scratch_dir("m2c_bench_") as d:
        cr = build_harness(gen.files, gen.harness_info, gen.header_name, opt=opt, std=std, bounds_check=False,
                           keep_dir=d)
        if not cr.ok:
            return {"ok": False, "error": "harness compilation failed", "compile": cr.to_json()}
        with open(os.path.join(d, "cases.txt"), "w") as f:
            f.write(harness.cases_file([case], [p for p, _ in gen.harness_info["params"]]))
        exe = os.path.join(d, cr.output_name)
        exe_bytes = os.path.getsize(exe) if os.path.exists(exe) else None
        r = sandbox.run([exe, "cases.txt", "bench", str(budget_ms)], cwd=d,
                        timeout=60, cpu_seconds=60, memory_mb=256, max_processes=1)
    if not r.ok:
        return {"ok": False, "error": f"benchmark run failed ({r.limit_hit or r.returncode})", "stdout": r.stdout}
    reps = [float(m) for m in re.findall(r"BENCH_REP ([\d.]+)", r.stdout)]
    iters = int(re.search(r"BENCH_ITERS (\d+)", r.stdout).group(1))
    return {"ok": True, "opt_level": opt, "iterations_per_rep": iters, "reps_ns": reps,
            "best_ns": min(reps), "median_ns": statistics.median(reps),
            "stdev_ns": statistics.pstdev(reps), "case_id": case["id"],
            # whole benchmark process (harness + generated code), as reported by the sandbox
            "peak_memory_bytes": r.peak_memory_bytes, "harness_exe_bytes": exe_bytes}


def object_sizes(files: dict, target: str = "host", opt: str = "-Os", std: str = "c99") -> dict:
    """Compile each generated .c to an object and sum section sizes."""
    total = {"text": 0, "rodata": 0, "data": 0, "bss": 0}
    per_file = []
    for name in sorted(f for f in files if f.endswith(".c") and f != "m2c_harness.c"):
        sub = {k: v for k, v in files.items() if k.endswith(".h")}
        sub[name] = files[name]
        cr = compiler.compile_sources(sub, mode="obj", opt=opt, target=target, std=std)
        if not cr.ok:
            return {"ok": False, "target": target, "error": cr.errors[:3]}
        s = binsize.section_sizes(cr.output)
        per_file.append({"file": name, **{k: s[k] for k in total}, "format": s["format"]})
        for k in total:
            total[k] += s[k]
    return {"ok": True, "target": target, "opt_level": opt, "total": total, "files": per_file}


FRAME_PATTERNS = {
    "host": [(r"subq\s+\$(\d+),\s*%rsp", 1), (r"movl\s+\$(\d+),\s*%eax\s*\n\s*callq\s+__chkstk", 1)],
    "cortex-m4": [(r"sub(?:w|\.w)?\s+sp,\s*(?:sp,\s*)?#(\d+)", 1)],
    "cortex-m0": [(r"sub(?:w|\.w|s)?\s+sp,\s*(?:sp,\s*)?#(\d+)", 1)],
    "riscv32": [(r"addi\s+sp,\s*sp,\s*-(\d+)", 1)],
}


def stack_frames(files: dict, target: str = "host", opt: str = "-O2", std: str = "c99") -> dict:
    """Per-function stack frame from assembly (prologue adjustment + saved registers)."""
    out = []
    for name in sorted(f for f in files if f.endswith(".c")):
        sub = {k: v for k, v in files.items() if k.endswith(".h")}
        sub[name] = files[name]
        cr = compiler.compile_sources(sub, mode="asm", opt=opt, target=target, std=std)
        if not cr.ok:
            return {"ok": False, "error": cr.errors[:3]}
        asm = cr.output.decode("utf-8", "replace")
        # split into functions at global/local labels that start a function body
        chunks = re.split(r"\n(?=[A-Za-z_][\w.]*:\s*(?:#|@|;|//|\n))", asm)
        for ch in chunks:
            m = re.match(r"([A-Za-z_][\w.]*):", ch)
            if not m or m.group(1).startswith((".L", "L", "$")):
                continue
            fname = m.group(1)
            if not re.search(r"\b(ret|retq|bx\s+lr|pop\s*\{[^}]*pc\}|jr\s+ra|ret\b)", ch):
                continue
            adj = 0
            for pat, _ in FRAME_PATTERNS.get(target, []):
                mm = re.search(pat, ch)
                if mm:
                    adj = max(adj, int(mm.group(1)))
            if target == "host":
                pushes = len(re.findall(r"\bpushq\b", ch[:2000])) * 8 + 8  # + return address
            elif target.startswith("cortex"):
                head = ch[:4000]
                pushes = sum((pm.group(1).count(",") + 1) * 4
                             for pm in re.finditer(r"\bpush(?:\.w)?\s*\{([^}]*)\}", head))
                vm = re.search(r"vpush\s*\{([^}]*)\}", head)
                if vm:
                    regs = vm.group(1)
                    rng = re.match(r"d(\d+)\s*-\s*d(\d+)", regs.strip())
                    pushes += (int(rng.group(2)) - int(rng.group(1)) + 1) * 8 if rng else (regs.count(",") + 1) * 8
            else:
                pushes = 0
            soft = re.findall(r"\b(?:bl|call|callq|jal)\s+(__aeabi_d\w+|__(?:add|sub|mul|div)df3|__\w+df\w*)", ch)
            out.append({"function": fname, "file": name, "frame_bytes": adj + pushes, "adjust": adj,
                        "saved": pushes, "softfloat_double_calls": len(soft)})
    return {"ok": True, "target": target, "opt_level": opt, "functions": out,
            "method": "prologue stack adjustment plus saved registers from compiler assembly"}
