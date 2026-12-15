"""Reference execution of the original MATLAB code (MATLAB, or GNU Octave as a labelled substitute).

One MATLAB process runs every case: MATLAB start-up takes tens of seconds, so per-case
processes would make validation impractical. Each call is wrapped in try/catch, so a case that
errors is reported as rejected without stopping the run.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from functools import lru_cache

from . import harness
from ..toolchain import sandbox

RUNNER = "m2c_ref_main"


def _matlab_path() -> str | None:
    p = os.environ.get("M2C_MATLAB") or shutil.which("matlab")
    if p:
        return p
    for root in (r"C:\Program Files\MATLAB", "/usr/local/MATLAB", "/Applications"):
        if os.path.isdir(root):
            for d in sorted(os.listdir(root), reverse=True):
                cand = os.path.join(root, d, "bin", "matlab.exe" if os.name == "nt" else "matlab")
                if os.path.exists(cand):
                    return cand
    return None


@lru_cache(maxsize=1)
def matlab_info() -> dict:
    p = _matlab_path()
    info = {"available": False, "path": p, "version": None, "note": ""}
    if not p:
        info["note"] = "MATLAB was not found. Set M2C_MATLAB to the matlab executable."
        return info
    # version from the install folder name (starting MATLAB only to print its version costs ~40 s)
    parts = os.path.normpath(p).split(os.sep)
    rel = next((x for x in parts if x.startswith("R20")), None)
    info.update(available=True, version=rel or "unknown",
                note="Licence is checked when the first reference run starts.")
    return info


@lru_cache(maxsize=1)
def octave_info() -> dict:
    p = os.environ.get("M2C_OCTAVE") or shutil.which("octave-cli") or shutil.which("octave")
    if not p:
        return {"available": False, "path": None, "version": None,
                "note": "GNU Octave was not found. Octave can serve as a reference for compatible code; its results "
                        "are labelled 'Octave reference' and never reported as MATLAB-validated."}
    try:
        r = subprocess.run([p, "--version"], capture_output=True, text=True, timeout=60)
        ver = r.stdout.split("\n")[0]
    except (OSError, subprocess.SubprocessError):
        ver = "unknown"
    return {"available": True, "path": p, "version": ver,
            "note": "Octave does not enforce arguments-block validators; invalid-input cases are skipped."}


def mlit(vals: list[float], rows: int, cols: int, cls: str) -> str:
    body = " ".join(harness.fmt(v) for v in vals)
    expr = f"reshape([{body}], {rows}, {cols})" if rows * cols > 1 else (body or "[]")
    if cls == "double":
        return expr
    return f"{cls}({expr})"


def runner_script(entry: str, params: list, outputs: list, cases: list[dict], octave: bool = False) -> str:
    outs = [f"o{j + 1}" for j in range(len(outputs))]
    lhs = f"[{', '.join(outs)}] = " if outs else ""
    lines = [f"% m2c reference runner: calls {entry} once per case and records outputs",
             "fid = fopen('ref_out.txt', 'w');"]
    for c in cases:
        if octave and c["expect"] == "reject":
            continue
        args = []
        for i, (pname, t) in enumerate(params):
            lines.append(f"in{i + 1} = {mlit(c['inputs'][pname], t['rows'], t['cols'], t['class'])};")
            args.append(f"in{i + 1}")
        lines.append("try")
        lines.append(f"    {lhs}{entry}({', '.join(args)});")
        lines.append(f"    fprintf(fid, 'CASE %d OK\\n', {c['id']});")
        for j, o in enumerate(outs):
            lines.append(f"    m2c_write(fid, {j + 1}, {o});")
        lines.append("catch err")
        lines.append(f"    fprintf(fid, 'CASE %d REJECTED %s\\n', {c['id']}, strrep(err.identifier, ' ', '_'));")
        lines.append("end")
    lines.append("fclose(fid);")
    lines.append("")
    lines.append("function m2c_write(fid, j, v)")
    lines.append("if ~isreal(v)")
    lines.append("    fprintf(fid, 'OUT %d COMPLEX\\n', j);")
    lines.append("    return;")
    lines.append("end")
    lines.append("fprintf(fid, 'OUT %d %s %d %d', j, class(v), size(v, 1), size(v, 2));")
    lines.append("fprintf(fid, ' %.17g', double(v(:)));")
    lines.append("fprintf(fid, '\\n');")
    lines.append("end")
    return "\n".join(lines) + "\n"


def cache_key(sources: dict, entry: str, cases: list, engine: str) -> str:
    h = hashlib.sha256()
    h.update(engine.encode())
    h.update(entry.encode())
    for k in sorted(sources):
        h.update(k.encode())
        h.update(sources[k].encode())
    h.update(json.dumps([{"id": c["id"], "inputs": c["inputs"], "expect": c["expect"]} for c in cases],
                        sort_keys=True).encode())
    return h.hexdigest()


def run_reference(sources: dict[str, str], entry: str, params: list, outputs: list, cases: list[dict],
                  engine: str = "matlab", timeout: float = 900, log=None) -> dict:
    """Returns {available, engine, version, results: {id: ...}, seconds, log, error}."""
    info = matlab_info() if engine == "matlab" else octave_info()
    if not info["available"]:
        return {"available": False, "engine": engine, "version": None, "results": {}, "error": info["note"]}
    with sandbox.scratch_dir("m2c_ref_") as d:
        for name, text in sources.items():
            with open(os.path.join(d, os.path.basename(name)), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        with open(os.path.join(d, RUNNER + ".m"), "w", encoding="utf-8", newline="\n") as f:
            f.write(runner_script(entry, params, outputs, cases, octave=engine == "octave"))
        if engine == "matlab":
            argv = [info["path"], "-nojvm", "-nosplash", "-sd", d, "-batch", RUNNER]
        else:
            argv = [info["path"], "--no-gui", "--no-window-system", "--quiet", "--eval",
                    f"cd('{d}'); {RUNNER}"]
        if log:
            log(f"starting {engine} reference run ({len(cases)} cases)")
        r = sandbox.run(argv, cwd=d, timeout=timeout, cpu_seconds=None, memory_mb=8192, max_processes=None,
                        env=sandbox.minimal_env(inherit=True))
        out_path = os.path.join(d, "ref_out.txt")
        text = ""
        if os.path.exists(out_path):
            with open(out_path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        res = harness.parse_output(text)
        err = None
        if r.timed_out:
            err = f"{engine} did not finish within {timeout:.0f} s"
        elif r.returncode != 0 and not res:
            err = f"{engine} exited with code {r.returncode}: {(r.stderr or r.stdout).strip()[-1500:]}"
        return {"available": True, "engine": engine, "version": info["version"], "results": res,
                "seconds": r.wall_seconds, "error": err, "stdout": r.stdout[-4000:], "stderr": r.stderr[-4000:]}
