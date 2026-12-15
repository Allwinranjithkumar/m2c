"""Engineering report builder.

Every report is a plain dict with a fixed envelope (kind, title, generated_at, tool versions,
configuration) and a list of sections made of typed blocks. The HTML and PDF renderers only lay out
those blocks, so the three formats always carry the same content. Nothing here computes a result:
every number comes from a stored analysis, conversion, validation or optimization record, and a
missing record is reported as missing.
"""
from __future__ import annotations

import datetime as _dt
import platform
import sys

from .. import __version__

KINDS = {
    "analysis": "MATLAB Analysis Report",
    "conversion": "Code Conversion Report",
    "validation": "Validation Report",
    "optimization": "Optimization Report",
    "limitations": "Assumptions and Limitations Report",
    "unsupported": "Unsupported Constructs Report",
    "traceability": "MATLAB to C Traceability Report",
    "final": "Final Engineering Report",
}

VALIDATION_STATUS_TEXT = {
    "not_compiled": "Not compiled: the generated C did not build with the validation harness.",
    "compiled": "Compiled only: the C code built but was not executed.",
    "executed_not_validated": "Executed, not validated: the C program ran on every case but no reference "
                              "outputs were available to compare against.",
    "validated": "Numerically validated: every case was compared against the reference and passed.",
    "partially_validated": "Partially validated: some cases passed the comparison and some failed or "
                           "could not be compared.",
    "not_validated": "Not validated: no case passed the comparison against the reference.",
}

GLOBAL_LIMITATIONS = [
    ("Language subset", "Only the documented fixed-size MATLAB subset is converted: non-complex double, single, "
     "integer and logical scalars, vectors and matrices whose sizes are known at conversion time. Cell arrays, "
     "structs, strings, classes, complex numbers, dynamic growth, recursion, global/persistent variables and "
     "dynamic evaluation are rejected with a diagnostic, never approximated."),
    ("Entry-point types", "Input sizes and classes come from the entry function's arguments block. Without "
     "one, conversion stops, because C needs fixed types."),
    ("Reference validation", "Numerical validation means the generated C was compiled, executed in the sandbox "
     "and compared case by case against outputs computed by MATLAB from the original source. When MATLAB is "
     "not available, results are labelled 'executed, not validated'. GNU Octave, when used, is a different "
     "implementation and its outputs are labelled as Octave results, not MATLAB results."),
    ("Tolerances", "Floating-point outputs are compared with absolute and relative tolerances; integer and "
     "logical outputs must match exactly. A pass means agreement within the tolerance shown, not bit identity."),
    ("Linear solves", "mldivide (A\\b) is generated as Gaussian elimination with partial pivoting. MATLAB "
     "selects LU, Cholesky or LDL depending on matrix structure. Well-conditioned systems agree to rounding "
     "error; singular or nearly singular systems can produce different Inf/NaN patterns or values."),
    ("Transcendental functions", "sin, cos, exp, log, sqrt, pow and similar calls use the target C library. "
     "Results can differ from MATLAB in the last bits; the validation tolerance covers this."),
    ("Cross targets", "Builds for Cortex-M4, Cortex-M0 and RV32 are compile-only checks (object code, size "
     "and stack estimates). Nothing is executed on those architectures and there is no hardware-in-the-loop "
     "testing."),
    ("Timing", "Execution times are measured on the analysis server (x86-64) with repeated runs. They show a "
     "relative change between two variants on that host, not the timing on an embedded target."),
    ("Stack estimates", "Stack figures are the frame size of each function, read from the compiler's "
     "assembly. They are not summed along call chains and exclude interrupt usage and C library internals; "
     "the code generator's own per-function estimate of local array storage is reported separately."),
    ("Sandbox", "Generated code is compiled and run in a separate process with a job object (Windows) or "
     "resource limits (POSIX): CPU time, memory, process count and a wall-clock timeout. On Windows the job "
     "object does not block network access; the generated C cannot open sockets because the source gate "
     "rejects any header other than math.h, stdint.h, stdbool.h, stddef.h, float.h and limits.h and any "
     "use of operating-system functions. A process started through a broker (for example an app execution "
     "alias) is not held by the job object; generated C cannot start processes. For stronger isolation run "
     "the worker on a separate host or in a container without network."),
    ("Access control", "The service has no user accounts or authentication. Run it on a trusted network or "
     "behind an authenticating reverse proxy."),
    ("AI assistance", "AI output is advisory text only. It never changes generated code, and any code it "
     "suggests must go through conversion, compilation and validation like any other MATLAB change."),
]


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def environment(compiler: dict | None = None, matlab: dict | None = None, octave: dict | None = None) -> dict:
    return {"m2c": __version__, "python": sys.version.split()[0], "platform": platform.platform(),
            "c_compiler": (compiler or {}).get("version") or "unavailable",
            "matlab": (matlab or {}).get("version") or "unavailable",
            "octave": (octave or {}).get("version") or "unavailable"}


# ------------------------------------------------------------------ block helpers
def P(text):
    return {"type": "p", "text": text}


def KV(rows):
    return {"type": "kv", "rows": [[str(k), _s(v)] for k, v in rows]}


def T(columns, rows, caption=""):
    return {"type": "table", "columns": columns, "rows": [[_s(c) for c in r] for r in rows], "caption": caption}


def CODE(text, lang="c", caption=""):
    return {"type": "code", "lang": lang, "text": text, "caption": caption}


def NOTE(text, level="info"):
    return {"type": "note", "level": level, "text": text}


def _s(v):
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.3g}" if v != 0 else "0"
    if isinstance(v, (list, tuple)):
        return ", ".join(_s(x) for x in v)
    return str(v)


def S(title, blocks):
    return {"title": title, "blocks": [b for b in blocks if b]}


# ------------------------------------------------------------------ sections
def sec_analysis(a: dict | None) -> list:
    if not a:
        return [S("MATLAB analysis", [NOTE("No analysis has been run for this project.", "warning")])]
    feas = a.get("feasibility", {})
    out = [S("Summary", [
        KV([("Entry function", a.get("entry")), ("Feasibility", feas.get("status", "").replace("_", " ")),
            ("Errors", feas.get("errors")), ("Warnings", feas.get("warnings")),
            ("Numerical hazards", feas.get("hazards")),
            ("MATLAB execution allowed for reference runs", "yes" if a.get("security", {}).get(
                "matlab_execution_allowed") else "no")]),
        P(feas.get("summary", "")),
        P(a.get("summary", "")) if a.get("summary") else None,
    ])]
    files = a.get("files", [])
    if files:
        out.append(S("Source files", [T(["File", "Lines", "Functions", "Calls"],
                                        [[f.get("name"), f.get("lines"), ", ".join(x["name"] for x in f.get("functions", [])),
                                          ", ".join(sorted({c for x in f.get("functions", [])
                                                            for c in x.get("calls", [])})[:12])]
                                         for f in files])]))
    fns = a.get("functions", {})
    if isinstance(fns, dict):
        fns = [{"name": k, **v} for k, v in fns.items()]
    if fns:
        rows = []
        for f in fns:
            ins = "; ".join(f"{p['name']}: {p.get('class')} {p.get('rows')}x{p.get('cols')}"
                            for p in f.get("inputs", []))
            outs = "; ".join(f"{p['name']}: {p.get('class')} {p.get('rows')}x{p.get('cols')}"
                             for p in f.get("outputs", []))
            rows.append([f.get("name"), f.get("file"), ins or "-", outs or "-", len(f.get("loops", [])),
                         _complexity(f.get("complexity"))])
        out.append(S("Functions, inputs and outputs", [T(["Function", "File", "Inputs", "Outputs", "Loops",
                                                          "Complexity"], rows)]))
    g = a.get("dependency_graph", {})
    if g.get("edges"):
        out.append(S("Dependency graph", [T(["Caller", "Callee", "Kind"],
                                            [[e.get("from"), e.get("to"), e.get("kind", "call")]
                                             for e in g["edges"]])]))
    if a.get("builtins"):
        out.append(S("MATLAB functions used", [T(["Function", "Uses", "Support", "C equivalent", "Note"],
                                                 [[b["name"], b["count"], b["support"], b.get("c_equivalent"),
                                                   b.get("note")] for b in a["builtins"]])]))
    diags = a.get("diagnostics", [])
    out.append(S("Diagnostics", [
        T(["Severity", "Code", "Location", "Message", "Suggested change"],
          [[d["severity"], d["code"], f"{d.get('file')}:{d.get('line')}", d["message"], d.get("suggestion")]
           for d in diags]) if diags else P("No diagnostics.")]))
    hz = a.get("hazards", [])
    out.append(S("Numerical hazards", [
        T(["Kind", "Location", "Description"],
          [[h["kind"], f"{h.get('file')}:{h.get('line')}", h["message"]] for h in hz]) if hz else
        P("No numerical hazards were detected by the static checks.")]))
    return out


def _complexity(c):
    if not isinstance(c, dict):
        return c
    if c.get("has_data_dependent_loops"):
        return "data-dependent loop count"
    n = c.get("explicit_loop_iterations")
    return f"{n} loop iterations" if n is not None else "-"


def sec_conversion(c: dict | None) -> list:
    if not c:
        return [S("Code conversion", [NOTE("No conversion has been run for this project.", "warning")])]
    cfg = c.get("config", {})
    comp = c.get("compile", {}) or {}
    host = comp.get("host") or {}
    out = [S("Generation settings", [KV([(k.replace("_", " "), v) for k, v in cfg.items()])]),
           S("Generated files", [T(["File", "Lines", "Bytes"],
                                   [[n, t.count("\n") + 1, len(t.encode())] for n, t in
                                    sorted((c.get("files") or {}).items())])]),
           S("Entry point", [CODE(c.get("entry_signature", ""), "c")])]
    blocks = [KV([("Host compile", "ok" if host.get("ok") else ("failed" if host else "not run")),
                  ("Compiler", host.get("compiler")), ("Command", " ".join(map(str, host.get("command") or []))),
                  ("Warnings", len(host.get("warnings", []) or [])),
                  ("Errors", len(host.get("errors", []) or []))])]
    for tgt, r in (comp.get("targets") or {}).items():
        blocks.append(KV([(f"{tgt} compile-only check", "ok" if r.get("ok") else "failed"),
                          (f"{tgt} command", " ".join(map(str, r.get("command") or [])))]))
    diag = (host.get("warnings") or []) + (host.get("errors") or [])
    if diag:
        blocks.append(T(["Level", "Location", "Message"],
                        [[d.get("level"), f"{d.get('file')}:{d.get('line')}", d.get("message")] for d in diag]))
    out.append(S("Compilation", blocks))
    mem = c.get("memory") or {}
    if mem:
        out.append(S("Memory", [KV([("Dynamic allocation", "none (all arrays have fixed size)"),
                                    ("Static ROM tables (bytes)", mem.get("rom_bytes")),
                                    ("Static RAM (bytes)", mem.get("static_bytes")),
                                    ("Worst-case stack estimate, declared locals (bytes)",
                                     mem.get("worst_case_stack_bytes_estimate")),
                                    ("Stack budget (bytes)", mem.get("stack_budget_bytes")),
                                    ("Within budget", "yes" if mem.get("within_budget") else "no")]),
                                P(mem.get("note", ""))]))
    dec = c.get("decisions") or []
    if dec:
        out.append(S("Conversion decisions", [T(["Location", "Kind", "Decision"],
                                                [[f"{d['file']}:{d['line']}", d["kind"], d["text"]]
                                                 for d in dec])]))
    return out


def sec_validation(v: dict | None) -> list:
    if not v:
        return [S("Validation", [NOTE("No validation run is stored for this conversion. The generated code is "
                                      "not validated.", "warning")])]
    s = v.get("summary", {})
    ref = v.get("reference", {})
    tol = v.get("tolerance", {})
    status = s.get("status", "")
    level = "info" if status == "validated" else "warning"
    out = [S("Result", [
        NOTE(VALIDATION_STATUS_TEXT.get(status, status), level),
        KV([("Status", status.replace("_", " ")), ("Cases", s.get("cases")), ("Passed", s.get("passed")),
            ("Failed", s.get("failed")), ("Not compared", s.get("not_validated")),
            ("Max absolute error (case)", f"{s.get('max_abs_err')} (case {s.get('max_abs_err_case')})"
             if s.get("max_abs_err") is not None else None),
            ("Max relative error (case)", f"{s.get('max_rel_err')} (case {s.get('max_rel_err_case')})"
             if s.get("max_rel_err") is not None else None),
            ("Max relative error among passing cases", s.get("max_rel_err_passed")),
            ("Reference engine", ref.get("engine")), ("Reference version", ref.get("version")),
            ("Reference available", "yes" if ref.get("available") else "no"),
            ("Reference results reused from cache", "yes" if ref.get("cached") else "no"),
            ("Tolerance", f"abs {tol.get('abs_tol')}, rel {tol.get('rel_tol')} ({tol.get('rel_mode')})"),
            ("Duration (s)", v.get("seconds"))]),
        NOTE("Reference outputs were computed by GNU Octave, which is not MATLAB. Agreement with Octave does "
             "not prove agreement with MATLAB.", "warning") if ref.get("engine") == "octave" else None,
        NOTE(f"Reference problem: {ref.get('error')}", "warning") if ref.get("error") else None,
    ])]
    fbc = s.get("failures_by_class") or {}
    if fbc:
        out.append(S("Failures by classification", [T(["Classification", "Cases"], sorted(fbc.items()))]))
    single = (v.get("harness") or {}).get("real_type") == "float"
    ftol = (f"abs {tol.get('single_abs_tol')} / rel {tol.get('single_rel_tol')}" if single else
            f"abs {tol.get('abs_tol')} / rel {tol.get('rel_tol')}")
    rows = []
    for c in v.get("cases", []):
        ins = "; ".join(f"{k}={_short(x)}" for k, x in (c.get("inputs") or {}).items())
        mo = "; ".join(f"{o['name']}={_short(o.get('ref'))}" for o in c.get("outputs", []))
        co = "; ".join(f"{o['name']}={_short(o.get('c'))}" for o in c.get("outputs", []))
        rows.append([c["id"], c.get("category"), ins, mo or "-", co or "-", c.get("max_abs_err"),
                     c.get("max_rel_err"),
                     _tol_text(c, ftol), c["status"], c.get("classification"),
                     c.get("explanation")])
    out.append(S("Test cases", [T(["Case", "Category", "Inputs", "MATLAB output", "C output", "Abs err",
                                   "Rel err", "Tolerance", "Result", "Class", "Explanation"], rows)]))
    return out


def _tol_text(c, fallback):
    parts = []
    for o in c.get("outputs", []):
        t = o.get("tolerance")
        if not t:
            continue
        parts.append("exact" if t.get("abs") == 0 and t.get("rel") == 0 else f"abs {t['abs']:g}, rel {t['rel']:g}")
    parts = sorted(set(parts))
    return "; ".join(parts) if parts else fallback


def _short(x, n=6):
    if x is None:
        return "-"
    if isinstance(x, list):
        flat = x
        if len(flat) > n:
            return "[" + ", ".join(_short(e) for e in flat[:n]) + f", ... ({len(flat)} values)]"
        return "[" + ", ".join(_short(e) for e in flat) + "]"
    if isinstance(x, float):
        return f"{x:.6g}"
    return str(x)


def sec_optimization(o: dict | None) -> list:
    if not o:
        return [S("Optimization", [NOTE("No optimization run is stored for this conversion.", "warning")])]
    out = [S("Run", [KV([("Options", ", ".join(o.get("options") or []) or "analysis only"),
                         ("Status", o.get("status")), ("Duration (s)", o.get("seconds"))]),
                     NOTE(f"Optimization failed: {o.get('error')}", "warning") if o.get("error") else None])]
    fs = o.get("findings") or []
    out.append(S("Findings", [T(["Id", "Category", "Severity", "Location", "Finding", "Recommendation"],
                                [[f["id"], f["category"], f["severity"],
                                  f"{f.get('function')}:{f.get('line')}" if f.get("line") else f.get("function"),
                                  f"{f['title']}. {f['detail']}", f["recommendation"]] for f in fs])
                              if fs else P("No findings.")]))
    if o.get("transform_log"):
        out.append(S("Applied transformations", [T(["Pass", "Location", "Change"],
                                                   [[t.get("pass"), f"{t.get('function', '')}:{t.get('line', '')}",
                                                     t.get("expression") or t.get("text")]
                                                    for t in o["transform_log"]])]))
    reg = o.get("regression")
    if reg:
        ro, rn = reg["original"], reg["optimized"]
        out.append(S("Regression", [
            T(["Variant", "Status", "Passed", "Failed", "Not compared", "Max abs err"],
              [["original", ro["status"], ro["passed"], ro["failed"], ro["not_validated"], ro.get("max_abs_err")],
               ["optimized", rn["status"], rn["passed"], rn["failed"], rn["not_validated"], rn.get("max_abs_err")]]),
            KV([("Cases with bit-identical outputs", f"{reg.get('bit_identical_cases')} of {reg.get('compared_cases')}"),
                ("Cases that newly fail after optimization", ", ".join(map(str, reg.get("new_failures") or []))
                 or "none"),
                ("Regression passed", "yes" if o.get("regression_passed") else "no")]),
        ]))
    b = o.get("benchmark")
    if not b and o.get("options") and not o.get("diff"):
        out.append(S("Execution time", [P("The selected rewrites did not change the code, so no timing "
                                           "comparison was made.")]))
    if b:
        cmpd = b.get("comparison", {})
        out.append(S("Execution time", [
            KV([("Host", b.get("host")), ("Original, best of runs (ns/call)", b["original"].get("best_ns")),
                ("Optimized, best of runs (ns/call)", b["optimized"].get("best_ns")),
                ("Change of the median per-round ratio (%)", cmpd.get("change_percent")),
                ("Round-to-round spread of one variant (%)", cmpd.get("noise_percent")),
                ("Interleaved rounds", cmpd.get("rounds")),
                ("Verdict", cmpd.get("verdict"))]),
            P("A change is reported only when every round points the same way and the change is larger than "
              "both the spread between rounds of the same code and 3 %."),
            P(b.get("note", ""))]))
    sizes = o.get("code_size") or {}
    if sizes:
        rows = []
        for tgt, v in sizes.items():
            a = (v.get("original") or {}).get("total") or {}
            z = (v.get("optimized") or {}).get("total") or {}
            rows.append([tgt, a.get("text"), z.get("text"), a.get("rodata"), z.get("rodata"), a.get("data"),
                         z.get("data"), a.get("bss"), z.get("bss")])
        out.append(S("Code size (bytes, -Os object files)", [T(["Target", ".text before", ".text after",
                                                                 ".rodata before", ".rodata after", ".data before",
                                                                 ".data after", ".bss before", ".bss after"], rows)]))
    st = o.get("stack") or {}
    if st:
        rows = []
        for tgt, v in st.items():
            a = {f["function"]: f["frame_bytes"] for f in (v.get("original") or {}).get("functions") or []}
            z = {f["function"]: f["frame_bytes"] for f in (v.get("optimized") or {}).get("functions") or []}
            for n in sorted(set(a) | set(z)):
                rows.append([tgt, n, a.get(n), z.get(n)])
        out.append(S("Stack frames (bytes, from compiler assembly)", [T(["Target", "Function", "Before",
                                                                          "After"], rows)]))
    return out


def sec_limitations(ctx: dict) -> list:
    blocks = [T(["Topic", "Limitation"], GLOBAL_LIMITATIONS)]
    env = ctx.get("environment", {})
    specific = []
    if env.get("matlab") == "unavailable":
        specific.append("MATLAB is not available on this server, so no MATLAB reference validation can run.")
    v = ctx.get("validation")
    if v and v.get("summary", {}).get("status") != "validated":
        specific.append(f"The latest validation status is '{v['summary']['status'].replace('_', ' ')}'.")
    a = ctx.get("analysis") or {}
    if a.get("hazards"):
        specific.append(f"{len(a['hazards'])} numerical hazard(s) were found; see the analysis report.")
    c = ctx.get("conversion") or {}
    for d in c.get("decisions") or []:
        if d["kind"] in ("assumption", "semantics", "precision"):
            specific.append(f"{d['file']}:{d['line']}: {d['text']}")
    out = [S("General limitations", blocks)]
    out.append(S("Project-specific assumptions", [T(["Item"], [[x] for x in specific]) if specific else
                                                   P("No project-specific assumptions were recorded.")]))
    return out


def sec_unsupported(a: dict | None) -> list:
    if not a:
        return [S("Unsupported constructs", [NOTE("No analysis has been run for this project.", "warning")])]
    errs = [d for d in a.get("diagnostics", []) if d["severity"] == "error"]
    dyn = a.get("dynamic_memory", [])
    unsupported_builtins = [b for b in a.get("builtins", []) if b["support"] != "supported"]
    out = [S("Blocking constructs", [
        T(["Code", "Location", "Construct", "Suggested change"],
          [[d["code"], f"{d.get('file')}:{d.get('line')}", d["message"], d.get("suggestion")] for d in errs])
        if errs else P("No construct blocks conversion.")])]
    out.append(S("Dynamic memory and variable-size data", [
        T(["Code", "Location", "Message"], [[d["code"], f"{d.get('file')}:{d.get('line')}", d["message"]]
                                           for d in dyn]) if dyn else P("None found.")]))
    out.append(S("MATLAB functions outside the subset", [
        T(["Function", "Uses", "Status", "Note"], [[b["name"], b["count"], b["support"], b.get("note")]
                                                   for b in unsupported_builtins])
        if unsupported_builtins else P("All MATLAB functions used are in the supported subset.")]))
    sec = (a.get("security") or {}).get("forbidden_calls") or []
    if sec:
        out.append(S("Calls refused for security reasons", [
            T(["Location", "Call"], [[f"{x.get('file')}:{x.get('line')}", x.get("name") or x.get("message")]
                                     for x in sec]),
            NOTE("Files containing these calls are never executed by the reference runner.", "warning")]))
    return out


def sec_traceability(c: dict | None, sources: dict | None) -> list:
    if not c:
        return [S("Traceability", [NOTE("No conversion has been run for this project.", "warning")])]
    out = [S("Function mapping", [T(["MATLAB function", "MATLAB file:lines", "C function", "C file:lines",
                                     "Linkage"],
                                    [[m["matlab_function"], f"{m['matlab_file']}:{m['matlab_lines'][0]}-"
                                                            f"{m['matlab_lines'][1]}", m["c_function"],
                                      f"{m['c_file']}:{m['c_lines'][0]}-{m['c_lines'][1]}", m["linkage"]]
                                     for m in c.get("functions") or []])])]
    files = c.get("files") or {}
    src_lines = {n: t.split("\n") for n, t in (sources or {}).items()}
    rows = []
    for t in c.get("trace") or []:
        ml = src_lines.get(t["m_file"], [])
        mtext = ml[t["m_line"] - 1].strip() if 0 < t["m_line"] <= len(ml) else ""
        cl = files.get(t["c_file"], "").split("\n")
        ctext = cl[t["c_line"] - 1].strip() if 0 < t["c_line"] <= len(cl) else ""
        if not ctext or ctext.startswith("/*"):
            continue
        rows.append([f"{t['m_file']}:{t['m_line']}", mtext, f"{t['c_file']}:{t['c_line']}", ctext])
    out.append(S("Line mapping", [T(["MATLAB line", "MATLAB source", "C line", "C code"], rows,
                                    caption=f"{len(rows)} C lines traced to MATLAB source lines")]))
    return out


# ------------------------------------------------------------------ builder
def build(kind: str, ctx: dict) -> dict:
    """ctx keys: project{id,name,description}, analysis, conversion, validation, optimization, sources,
    environment."""
    if kind not in KINDS:
        raise ValueError(f"unknown report kind {kind!r}")
    proj = ctx.get("project", {})
    a, c, v, o = ctx.get("analysis"), ctx.get("conversion"), ctx.get("validation"), ctx.get("optimization")
    if kind == "analysis":
        sections = sec_analysis(a)
    elif kind == "conversion":
        sections = sec_conversion(c)
    elif kind == "validation":
        sections = sec_validation(v)
    elif kind == "optimization":
        sections = sec_optimization(o)
    elif kind == "limitations":
        sections = sec_limitations(ctx)
    elif kind == "unsupported":
        sections = sec_unsupported(a)
    elif kind == "traceability":
        sections = sec_traceability(c, ctx.get("sources"))
    else:
        overview = [KV([("Project", proj.get("name")), ("Entry function", (a or {}).get("entry")),
                        ("Feasibility", ((a or {}).get("feasibility") or {}).get("status")),
                        ("Conversion", "generated" if c else "not run"),
                        ("Validation status", ((v or {}).get("summary") or {}).get("status", "not run")),
                        ("Optimization", (o or {}).get("status", "not run"))])]
        sections = [S("Overview", overview)]
        for title, secs in (("Analysis", sec_analysis(a)), ("Conversion", sec_conversion(c)),
                            ("Validation", sec_validation(v)), ("Optimization", sec_optimization(o)),
                            ("Unsupported constructs", sec_unsupported(a)),
                            ("Traceability", sec_traceability(c, ctx.get("sources"))),
                            ("Assumptions and limitations", sec_limitations(ctx))):
            for s in secs:
                sections.append(S(f"{title}: {s['title']}", s["blocks"]))
    return {
        "kind": kind,
        "title": KINDS[kind],
        "project": {"id": proj.get("id"), "name": proj.get("name"), "description": proj.get("description")},
        "generated_at": now_iso(),
        "environment": ctx.get("environment", {}),
        "configuration": (c or {}).get("config"),
        "record_ids": ctx.get("record_ids", {}),
        "sections": sections,
    }
