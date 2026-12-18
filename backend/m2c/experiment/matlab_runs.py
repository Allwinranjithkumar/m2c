"""MATLAB measurements for an engineering experiment, in one MATLAB session (start-up costs ~40 s).

1. Original run: the project's own driver script, unmodified, run `warmup + reps` times. It is called from
   a local function, so a `clear` in the script only clears that function's workspace and not the timer;
   `evalc` captures everything it prints (including warnings).
2. Entry timing: the entry function on one test case's inputs, after warm-up calls, timed in repetitions of
   K calls each (K chosen so one repetition lasts at least ~20 ms), giving a time per call per repetition.
   This mirrors the C harness benchmark, which also times a loop of calls per repetition.

Runs under the same sandbox as reference runs (temporary directory, wall-clock timeout, minimal environment).
The caller decides whether the sources may be executed (security scan).
"""
from __future__ import annotations

import json
import os

from ..toolchain import sandbox
from ..validation import harness
from ..validation import reference as R
from ..validation.engine import build_harness

RUNNER = "m2c_experiment_main"


def _mstr(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def runner(script: str | None, script_reps: int, entry: str | None, params: list, case: dict | None,
           entry_reps: int, c_programs: list | None = None, rounds: int = 21) -> str:
    L = [f"function {RUNNER}()",
         "fid = fopen('experiment_out.txt', 'w');",
         "fprintf(fid, 'MATLAB %s\\n', version);"]
    if script:
        L += [f"% original driver script: {script}",
              f"for rep = 0:{script_reps}",
              "    lastwarn('');",
              "    t0 = tic;",
              "    try",
              "        txt = evalc('m2c_call_script();');",
              "        ok = 1; msg = '';",
              "    catch err",
              "        txt = ''; ok = 0; msg = err.message;",
              "    end",
              "    el = toc(t0);",
              "    [w, ~] = lastwarn();",
              "    fprintf(fid, 'SCRIPT_REP %d %d %.9f\\n', rep, ok, el);",
              "    if rep == 0",
              "        m2c_put(fid, 'SCRIPT_OUTPUT', txt);",
              "        m2c_put(fid, 'SCRIPT_ERROR', msg);",
              "        m2c_put(fid, 'SCRIPT_WARNING', w);",
              "    end",
              "end"]
    if entry and case is not None:
        args = []
        for i, (pname, t) in enumerate(params):
            L.append(f"in{i + 1} = {R.mlit(case['inputs'][pname], t['rows'], t['cols'], t['class'])};")
            args.append(f"in{i + 1}")
        call = f"{entry}({', '.join(args)})"
        L += [f"f = @() {call};",
              "for w = 1:50, y = f(); end %#ok<NASGU>",
              "k = 1;",
              "while true",
              "    t0 = tic; for j = 1:k, y = f(); end %#ok<NASGU>",
              "    if toc(t0) >= 0.02 || k >= 2^24, break; end",
              "    k = k * 2;",
              "end",
              "fprintf(fid, 'ENTRY_ITERS %d\\n', k);",
              f"for rep = 1:{entry_reps}",
              "    t0 = tic; for j = 1:k, y = f(); end %#ok<NASGU>",
              "    fprintf(fid, 'ENTRY_REP %.6f\\n', toc(t0) / k * 1e9);",
              "end",
              "fprintf(fid, 'ENTRY_TIMEIT %.6f\\n', timeit(f) * 1e9);"]
        if c_programs:
            # Interleaved rounds in this one session: MATLAB (timeit) and each C benchmark program, order rotated
            # every round, so all implementations see the same machine conditions. One value per implementation
            # per round: timeit's result for MATLAB, the median of the program's repetitions for C.
            L.append("progs = {" + "; ".join(f"{_mstr(n)}, {_mstr(e)}, {_mstr(c)}" for n, e, c in c_programs) + "};")
            L += ["names = [{'matlab'}, progs(:, 1)'];",
                  f"for r = 1:{rounds}",
                  "    for kk = 1:numel(names)",
                  "        w = names{mod(kk + r - 2, numel(names)) + 1};",
                  "        if strcmp(w, 'matlab')",
                  "            fprintf(fid, 'ROUND %d matlab %.6f 0\\n', r, timeit(f) * 1e9);",
                  "        else",
                  "            i = find(strcmp(progs(:, 1), w));",
                  "            [st, txt] = system(['\"' progs{i, 2} '\" \"' progs{i, 3} '\" bench 200']);",
                  "            tok = regexp(txt, 'BENCH_REP ([0-9.]+)', 'tokens');",
                  "            v = cellfun(@(t) str2double(t{1}), tok);",
                  "            if isempty(v), v = NaN; end",
                  "            fprintf(fid, 'ROUND %d %s %.6f %d\\n', r, w, median(v), st);",
                  "        end",
                  "    end",
                  "end"]
    L += ["fclose(fid);", "end", ""]
    if script:
        L += ["function m2c_call_script()", f"{script};", "end", ""]
    L += [
          "function m2c_put(fid, tag, txt)",
          "u = unicode2native(char(txt), 'UTF-8');",
          "fprintf(fid, '%s %s\\n', tag, sprintf('%02x', u));",
          "end"]
    return "\n".join(L) + "\n"


def parse(text: str) -> dict:
    out = {"matlab_version": None, "script_reps": [], "script_output": None, "script_error": None,
           "script_warning": None, "entry_iters": None, "entry_reps_ns": [], "entry_timeit_ns": None}
    for line in text.splitlines():
        tag, _, rest = line.partition(" ")
        if tag == "MATLAB":
            out["matlab_version"] = rest.strip()
        elif tag == "SCRIPT_REP":
            rep, ok, el = rest.split()
            out["script_reps"].append({"rep": int(rep), "ok": ok == "1", "seconds": float(el)})
        elif tag in ("SCRIPT_OUTPUT", "SCRIPT_ERROR", "SCRIPT_WARNING"):
            val = bytes.fromhex(rest.strip()).decode("utf-8", "replace").strip("\x00") if rest.strip() else ""
            out[tag.lower()] = val
        elif tag == "ENTRY_ITERS":
            out["entry_iters"] = int(rest)
        elif tag == "ENTRY_REP":
            out["entry_reps_ns"].append(float(rest))
        elif tag == "ENTRY_TIMEIT":
            out["entry_timeit_ns"] = float(rest)
        elif tag == "ROUND":
            r, impl, ns, st = rest.split()
            out.setdefault("rounds", []).append({"round": int(r), "impl": impl, "ns": float(ns), "status": int(st)})
    return out


def run(sources: dict[str, str], script: str | None, entry: str | None, params: list, case: dict | None,
        script_reps: int = 5, entry_reps: int = 30, timeout: float = 1800, log=None,
        c_programs: list | None = None, rounds: int = 21, std: str = "c99") -> dict:
    """c_programs: [(name, GeneratedCode)] timed against MATLAB in interleaved rounds in the same session."""
    info = R.matlab_info()
    if not info["available"]:
        return {"available": False, "error": info["note"]}
    if script and script + ".m" not in {os.path.basename(k) for k in sources}:
        return {"available": True, "error": f"{script}.m is not among the project files"}
    with sandbox.scratch_dir("m2c_exp_") as d:
        for name, text in sources.items():
            with open(os.path.join(d, os.path.basename(name)), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        progs, build_errors = [], {}
        for name, gen in c_programs or []:
            # the same benchmark harness the platform uses elsewhere (-O2, index checks off), built here so
            # MATLAB can start it between its own timings
            sub = os.path.join(d, "c_" + name)
            cr = build_harness(gen.files, gen.harness_info, gen.header_name, opt="-O2", std=std, bounds_check=False,
                               keep_dir=sub)
            if not cr.ok:
                build_errors[name] = cr.errors[:3]
                continue
            with open(os.path.join(sub, "cases.txt"), "w") as f:
                f.write(harness.cases_file([case], [p for p, _ in gen.harness_info["params"]]))
            progs.append((name, os.path.join(sub, cr.output_name), os.path.join(sub, "cases.txt")))
        with open(os.path.join(d, RUNNER + ".m"), "w", encoding="utf-8", newline="\n") as f:
            f.write(runner(script, script_reps, entry, params, case, entry_reps, progs, rounds))
        if log:
            log("starting MATLAB for the original run and entry-function timing")
        argv = [info["path"], "-nojvm", "-nosplash", "-sd", d, "-batch", RUNNER]
        r = sandbox.run(argv, cwd=d, timeout=timeout, cpu_seconds=None, memory_mb=8192, max_processes=None,
                        env=sandbox.minimal_env(inherit=True))
        text = ""
        p = os.path.join(d, "experiment_out.txt")
        if os.path.exists(p):
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read()
    res = parse(text)
    res["c_build_errors"] = build_errors if c_programs else {}
    res.update(available=True, version=info["version"], wall_seconds=r.wall_seconds,
               peak_memory_bytes=r.peak_memory_bytes, 
               error=None if r.returncode == 0 else
               (f"MATLAB did not finish within {timeout:.0f} s" if r.timed_out else
                f"MATLAB exited with code {r.returncode}: {(r.stderr or r.stdout).strip()[-1500:]}"),
               stdout_tail=r.stdout[-2000:])
    return res


def to_json(x) -> str:
    return json.dumps(x)
