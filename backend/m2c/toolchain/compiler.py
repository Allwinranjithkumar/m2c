"""C compilation through the bundled Clang (zig cc) or a system GCC, with a source gate."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from functools import lru_cache

from . import sandbox

ALLOWED_HEADERS = {"math.h", "stdint.h", "stdbool.h", "stddef.h", "float.h", "limits.h"}
DENIED_IDENTIFIERS = [
    "system", "popen", "_popen", "execl", "execle", "execlp", "execv", "execve", "execvp", "fork", "vfork",
    "socket", "connect", "bind", "listen", "accept", "send", "recv", "fopen", "freopen", "fdopen", "open",
    "creat", "remove", "unlink", "rename", "mkdir", "rmdir", "chdir", "getenv", "putenv", "setenv",
    "CreateProcess", "CreateProcessA", "CreateProcessW", "ShellExecute", "ShellExecuteA", "ShellExecuteW",
    "WinExec", "LoadLibrary", "LoadLibraryA", "LoadLibraryW", "GetProcAddress", "VirtualAlloc", "VirtualProtect",
    "dlopen", "dlsym", "mmap", "mprotect", "asm", "__asm__", "__asm", "_asm", "syscall", "ptrace", "kill",
    "signal", "raise", "longjmp", "setjmp", "malloc", "calloc", "realloc", "free", "alloca",
]

TARGETS = {
    "host": [],
    # compile-only cross targets: musl supplies the C library headers; objects are real target code
    "cortex-m4": ["-target", "thumb-linux-musleabihf", "-mcpu=cortex_m4"],
    "cortex-m0": ["-target", "thumb-linux-musleabi", "-mcpu=cortex_m0"],
    "riscv32": ["-target", "riscv32-linux-musl", "-mcpu=generic_rv32+m+f"],
}


@dataclass
class CompileResult:
    ok: bool
    command: list
    stdout: str
    stderr: str
    warnings: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    gate_violations: list = field(default_factory=list)
    output: bytes | None = None
    output_name: str = ""
    seconds: float = 0.0
    compiler: str = ""

    def to_json(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "output"}
        d["stderr"] = d["stderr"][-20000:]
        return d


TRIGRAPHS = {"??=": "#", "??/": "\\", "??'": "^", "??(": "[", "??)": "]", "??!": "|", "??<": "{", "??>": "}",
             "??-": "~"}


def source_gate(files: dict[str, str]) -> list[dict]:
    """Reject sources that include headers outside the allow-list, mention denied functions (called or
    not, so function pointers and declarations are caught too) or use preprocessor features that can
    hide either: token pasting, trigraphs, line splices inside identifiers."""
    violations = []
    local = set(files)
    deny = re.compile(r"\b(" + "|".join(re.escape(d) for d in DENIED_IDENTIFIERS) + r")\b")
    for name, text in files.items():
        if any(t in text for t in TRIGRAPHS):
            violations.append({"file": name, "line": 0, "reason": "trigraph sequences are not allowed"})
            text = "".join(TRIGRAPHS.get(text[i:i + 3], c) for i, c in enumerate(text))
        # join spliced lines first so that "sys\<newline>tem" is seen as one identifier
        spliced = re.sub(r"\\\r?\n", "", text)
        code = re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group(0)), spliced, flags=re.S)
        code = re.sub(r"//[^\n]*", "", code)
        with_strings = code.split("\n")
        code = re.sub(r'"(?:\\.|[^"\\])*"', '""', code)
        code = re.sub(r"'(?:\\.|[^'\\])*'", "' '", code)
        for i, line in enumerate(code.split("\n"), start=1):
            m = re.match(r'\s*#\s*include\s*[<"]([^>"]+)[>"]', with_strings[i - 1])
            if m:
                hdr = m.group(1)
                if hdr not in ALLOWED_HEADERS and hdr not in local:
                    violations.append({"file": name, "line": i, "reason": f"header <{hdr}> is not allowed"})
            elif re.match(r"\s*#\s*include", line):
                violations.append({"file": name, "line": i, "reason": "computed #include is not allowed"})
            elif re.match(r"\s*#\s*(pragma|import|include_next|line)\b", line):
                violations.append({"file": name, "line": i, "reason": "preprocessor directive not allowed"})
            if "##" in line:
                violations.append({"file": name, "line": i, "reason": "token pasting (##) is not allowed"})
            for m in deny.finditer(line):
                violations.append({"file": name, "line": i, "reason": f"use of '{m.group(1)}' is not allowed"})
    return violations


@lru_cache(maxsize=1)
def compiler_info() -> dict:
    info = {"available": False, "kind": None, "version": None, "command": None}
    # Call the bundled zig binary directly rather than through "python -m ziglang": on Windows a venv's
    # python.exe is a launcher, and a process it re-launches through an app execution alias is not
    # placed in the sandbox job object, so the CPU and memory limits would not apply to the compiler.
    try:
        import ziglang
        zig = os.path.join(os.path.dirname(ziglang.__file__), "zig.exe" if os.name == "nt" else "zig")
        if os.path.isfile(zig):
            r = subprocess.run([zig, "cc", "--version"], capture_output=True, text=True, timeout=60)
            if r.returncode == 0:
                info.update(available=True, kind="clang (zig cc)", version=r.stdout.split("\n")[0].strip(),
                            command=[zig, "cc"])
                return info
    except (ImportError, OSError, subprocess.SubprocessError):
        pass
    for cc in ("gcc", "clang", "cc"):
        path = shutil.which(cc)
        if path:
            r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30)
            info.update(available=True, kind=cc, version=r.stdout.split("\n")[0].strip(), command=[path])
            return info
    return info


def parse_diagnostics(stderr: str) -> tuple[list, list]:
    warnings, errors = [], []
    for m in re.finditer(r"^(.*?):(\d+):(\d+): (warning|error): (.*)$", stderr, re.M):
        item = {"file": os.path.basename(m.group(1)), "line": int(m.group(2)), "col": int(m.group(3)),
                "message": m.group(5)}
        (warnings if m.group(4) == "warning" else errors).append(item)
    return warnings, errors


def compile_sources(files: dict[str, str], mode: str = "exe", std: str = "c99", opt: str = "-O2",
                    defines: list[str] | None = None, trusted: set[str] | None = None,
                    target: str = "host", extra_flags: list[str] | None = None, output_name: str = "prog",
                    keep_dir: str | None = None) -> CompileResult:
    """mode: exe | obj (single object per .c, first returned) | asm (assembly of the first .c)."""
    info = compiler_info()
    if not info["available"]:
        return CompileResult(False, [], "", "no C compiler available", errors=[{"message": "no C compiler"}])
    gated = {k: v for k, v in files.items() if not (trusted and k in trusted)}
    violations = source_gate(gated)
    if violations:
        return CompileResult(False, [], "", "", gate_violations=violations,
                             errors=[{"message": "source gate rejected the code"}])
    # -ffp-contract=off: every operation rounds as written, as MATLAB does for scalar code. Without it clang
    # fuses a*b + c into FMA instructions where the CPU has them, which changes results (and makes them depend
    # on the machine) in cancellation-prone expressions.
    flags = [f"-std={std}", "-Wall", "-Wextra", "-pedantic", opt, "-fno-common", "-ffp-contract=off"]
    flags += TARGETS.get(target, [])
    for d in defines or []:
        flags.append(f"-D{d}")
    flags += extra_flags or []

    def work(d):
        for name, text in files.items():
            with open(os.path.join(d, name), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        cfiles = [n for n in files if n.endswith(".c")]
        if mode == "exe":
            out = output_name + (".exe" if os.name == "nt" and target == "host" else "")
            cmd = info["command"] + flags + ["-o", out] + cfiles + (["-lm"] if os.name != "nt" else [])
        elif mode == "obj":
            out = cfiles[0][:-2] + ".o"
            cmd = info["command"] + flags + ["-c", cfiles[0], "-o", out]
        elif mode == "asm":
            out = cfiles[0][:-2] + ".s"
            cmd = info["command"] + flags + ["-S", cfiles[0], "-o", out]
        else:
            raise ValueError(mode)
        r = sandbox.run(cmd, cwd=d, timeout=120, cpu_seconds=120, memory_mb=2048, max_processes=None,
                        env=sandbox.minimal_env(inherit=True))
        warnings, errors = parse_diagnostics(r.stderr)
        data = None
        p = os.path.join(d, out)
        ok = r.returncode == 0 and os.path.exists(p)
        if ok:
            with open(p, "rb") as f:
                data = f.read()
        if not ok and not errors:
            errors = [{"message": (r.stderr or r.stdout or "compiler failed").strip()[-2000:]}]
        return CompileResult(ok, [os.path.basename(c) if i == 0 else c for i, c in enumerate(cmd)], r.stdout,
                             r.stderr, warnings, errors, [], data, out, r.wall_seconds, info["version"])

    if keep_dir:
        os.makedirs(keep_dir, exist_ok=True)
        return work(keep_dir)
    with sandbox.scratch_dir("m2c_cc_") as d:
        return work(d)
