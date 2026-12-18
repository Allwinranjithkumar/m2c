"""MATLAB Analysis Report: structure, I/O, types, dependencies, constructs, hazards, feasibility.

Everything in the report is derived from the parsed sources and the semantic analysis;
the algorithm summary is rule-based (the optional AI explanation is produced separately).
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter

from ..matlab import ast as A
from ..matlab.lexer import LexError
from ..matlab.parser import ParseError, parse_source
from . import builtins as B
from .semantic import Diag, Program, analyze

MAX_FILE_BYTES = 256 * 1024


def parse_files(sources: dict[str, str]):
    parsed, diags = [], []
    for name, text in sources.items():
        if len(text.encode("utf-8")) > MAX_FILE_BYTES:
            diags.append(Diag("error", "E_FILE_SIZE", f"{name} exceeds {MAX_FILE_BYTES // 1024} KiB", name))
            continue
        try:
            parsed.append(parse_source(text, name))
        except (ParseError, LexError) as e:
            diags.append(Diag("error", "E_PARSE", e.msg, name, "", e.line, e.col,
                              "Check the syntax in MATLAB; constructs outside the supported subset can also "
                              "cause this error."))
    return parsed, diags


def doc_comment(text: str, line: int) -> str:
    lines = text.split("\n")
    out = []
    for l in lines[line:line + 30]:
        s = l.strip()
        if s.startswith("%"):
            out.append(s.lstrip("%").strip())
        elif s == "" and not out:
            continue
        else:
            break
    return "\n".join(out).strip()


def security_scan(parsed: list[A.SourceFile]) -> list[dict]:
    """Syntactic scan of all files (called or not) for functions that reach outside the process."""
    findings = []
    for sf in parsed:
        bodies = [(f.name, f.body, f) for f in sf.functions]
        if sf.script_body:
            bodies.append(("<script>", sf.script_body, None))
        for fname, body, fn in bodies:
            assigned = {t.name for n in A.walk(body) if isinstance(n, A.Assign) for t in n.targets
                        if isinstance(t, A.Id)}
            assigned |= set(fn.params if fn else [])
            for n in A.walk(body):
                name = None
                if isinstance(n, A.Index) and isinstance(n.base, A.Id):
                    name = n.base.name
                elif isinstance(n, A.Id):
                    name = n.name
                elif isinstance(n, A.FuncHandle):
                    name = n.name
                elif isinstance(n, A.Unsupported) and n.kind == "shell":
                    findings.append({"file": sf.name, "function": fname, "line": n.line, "name": "!",
                                     "reason": "shell escape"})
                    continue
                elif isinstance(n, A.Unsupported) and n.kind == "command":
                    word = n.detail.split()[0]
                    if word in B.FORBIDDEN:
                        name = word
                elif isinstance(n, A.Field) and isinstance(n.base, A.Id) and n.base.name in ("py", "NET", "java"):
                    findings.append({"file": sf.name, "function": fname, "line": n.line,
                                     "name": f"{n.base.name}.{n.name}", "reason": "external language bridge"})
                    continue
                if name and name in B.FORBIDDEN and name not in assigned:
                    findings.append({"file": sf.name, "function": fname, "line": n.line, "name": name,
                                     "reason": B.lookup(name).note})
    # Index(base=Id) is visited as both the call and its base identifier: keep one per location
    seen, out = set(), []
    for f in findings:
        k = (f["file"], f["function"], f["line"], f["name"])
        if k not in seen:
            seen.add(k)
            out.append(f)
    return out


def syntactic_calls(fn: A.Function, known_functions: set[str]) -> tuple[set, Counter]:
    assigned = {t.name for n in A.walk(fn.body) if isinstance(n, A.Assign) for t in n.targets if isinstance(t, A.Id)}
    assigned |= set(fn.params) | {n.var for n in A.walk(fn.body) if isinstance(n, A.For)}
    calls, builtins_used = set(), Counter()
    for n in A.walk(fn.body):
        name = None
        if isinstance(n, A.Index) and isinstance(n.base, A.Id):
            name = n.base.name
        elif isinstance(n, A.Id):
            name = n.name
        if not name or name in assigned:
            continue
        if name in known_functions:
            calls.add(name)
        elif B.lookup(name) is not None:
            builtins_used[name] += 1
    return calls, builtins_used


def explain(prog: Program, entry: str) -> str:
    """Rule-based algorithm summary from the analysed program."""
    if entry not in prog.functions:
        return "The entry-point function could not be analysed, so no summary is available."
    fi = prog.functions[entry]
    fn = fi.ast
    parts = []
    ins = ", ".join(f"{p} ({t})" for p, t in zip(fn.params, fi.param_types)) or "no inputs"
    outs = ", ".join(f"{o} ({t})" for o, t in zip(fn.outputs, fi.out_types) if t) or "no outputs"
    parts.append(f"{fn.name} takes {ins} and returns {outs}.")
    loops = fi.loops
    if loops:
        depth = max(l["depth"] for l in loops)
        fixed = [l for l in loops if l["trip"] is not None]
        txt = f"It contains {len(loops)} loop{'s' if len(loops) > 1 else ''}"
        if depth > 1:
            txt += f", nested up to {depth} deep"
        if fixed and len(fixed) == len(loops):
            txt += "; all loop trip counts are fixed at generation time"
        elif any(l["trip"] is None for l in loops):
            txt += "; some trip counts depend on input values"
        parts.append(txt + ".")
    else:
        parts.append("It has no explicit loops; array operations are expanded into loops in C.")
    used = sorted(set().union(*[f.builtins_used for f in prog.functions.values()]))
    if used:
        parts.append("MATLAB functions used: " + ", ".join(used) + ".")
    subs = [f for f in prog.functions if f != entry]
    if subs:
        parts.append("It calls " + ", ".join(subs) + ".")
    ints = sorted({v.ty.cls for f in prog.functions.values() for v in f.vars.values()
                   if v.ty is not None and v.ty.is_int})
    if ints:
        parts.append("Integer classes in use (" + ", ".join(ints) + ") follow MATLAB saturation and rounding "
                     "rules, which the generated C reproduces.")
    haz = Counter(h["kind"] for f in prog.functions.values() for h in f.hazards)
    if haz:
        parts.append("Points needing attention: " + ", ".join(f"{n} {k}" for k, n in sorted(haz.items())) + ".")
    return " ".join(parts)


def complexity(fi) -> dict:
    """Estimate of inner-loop iterations from fixed trip counts (explicit loops only)."""
    loops = sorted(fi.loops, key=lambda l: l["line"])
    total = 0
    unknown = False
    stack = []
    for l in loops:
        while stack and stack[-1]["depth"] >= l["depth"]:
            stack.pop()
        stack.append(l)
        if l["trip"] is None:
            unknown = True
            continue
        prod = 1
        for s in stack:
            prod *= s["trip"] or 1
        total += prod
    return {"explicit_loop_iterations": None if unknown else total, "has_data_dependent_loops": unknown}


def analyze_project(sources: dict[str, str], entry: str | None = None, input_overrides: dict | None = None) -> dict:
    parsed, diags = parse_files(sources)
    file_reports = []
    known = {f.name for sf in parsed for f in sf.functions}
    graph_nodes, graph_edges = [], []
    builtin_usage = Counter()
    for sf in parsed:
        funcs = []
        for f in sf.functions:
            calls, bu = syntactic_calls(f, known)
            builtin_usage.update(bu)
            for c in sorted(calls):
                graph_edges.append({"from": f.name, "to": c})
            graph_nodes.append({"id": f.name, "file": sf.name, "primary": f.is_primary,
                                "has_arguments_block": bool(f.arguments)})
            funcs.append({
                "name": f.name, "params": f.params, "outputs": f.outputs, "lines": [f.line, f.end_line],
                "primary": f.is_primary, "doc": doc_comment(sf.text, f.line),
                "arguments": [{"name": a.name, "dims": a.dims, "class": a.cls,
                               "validators": [v[0] for v in a.validators], "line": a.line} for a in f.arguments],
                "builtins": dict(bu), "calls": sorted(calls),
            })
        file_reports.append({"name": sf.name, "lines": sf.text.count("\n") + 1, "is_script": sf.is_script,
                             "codegen_pragma": sf.codegen_pragma, "functions": funcs,
                             "sha256": hashlib.sha256(sf.text.encode()).hexdigest()})
    candidates = [n["id"] for n in graph_nodes if n["primary"]]
    called = {e["to"] for e in graph_edges}
    if entry is None:
        roots = [c for c in candidates if c not in called]
        with_args = [c for c in roots if any(n["id"] == c and n["has_arguments_block"] for n in graph_nodes)]
        entry = (with_args or roots or candidates or [None])[0]
    sec = security_scan(parsed)
    prog = None
    if entry and not any(d.code == "E_PARSE" for d in diags):
        prog = analyze(parsed, entry, input_overrides)
        diags += prog.diags
    elif entry is None:
        diags.append(Diag("error", "E_NO_ENTRY", "no function file found to use as the entry point"))
    # Files that make up the program reached from the entry function. Only these are converted, and only
    # these are copied into the MATLAB reference run, so a forbidden call elsewhere (a driver script calling
    # `clear`, say) neither blocks conversion nor reaches MATLAB. Without a program, every file counts.
    all_files = [sf.name for sf in parsed]
    program_files = sorted({fi.file for fi in prog.functions.values()}) if prog is not None and prog.functions \
        else all_files
    sec_in = [x for x in sec if x["file"] in program_files]
    already = {(d.file, d.line) for d in diags if d.code == "E_FORBIDDEN"}
    for s in sec:
        if (s["file"], s["line"]) in already:
            continue
        if s["file"] in program_files:
            diags.append(Diag("error", "E_FORBIDDEN", f"'{s['name']}' reaches outside the process ({s['reason']})",
                              s["file"], s["function"], s["line"], 0,
                              "Remove it. Files using it are not converted and are never executed by the reference "
                              "runner."))
        else:
            diags.append(Diag("warning", "W_FORBIDDEN_OUTSIDE",
                              f"'{s['name']}' reaches outside the process ({s['reason']}); {s['file']} is not part "
                              "of the program reached from the entry function, so it is not converted and is "
                              "never copied into a MATLAB reference run", s["file"], s["function"], s["line"], 0,
                              "No change needed for conversion."))
    # dedupe identical diagnostics
    seen, uniq = set(), []
    for d in diags:
        key = (d.severity, d.code, d.message, d.file, d.line)
        if key not in seen:
            seen.add(key)
            uniq.append(d)
    diags = uniq
    errors = [d for d in diags if d.severity == "error"]
    warnings = [d for d in diags if d.severity == "warning"]
    functions = {}
    hazards = []
    loops = []
    if prog is not None:
        for name, fi in prog.functions.items():
            functions[name] = {
                "file": fi.file, "is_entry": fi.is_entry, "analyzed": fi.analyzed, "ok": fi.ok,
                "inputs": [{"name": p, **(t.to_json() if t else {})} for p, t in zip(fi.ast.params, fi.param_types)],
                "outputs": [{"name": o, **(t.to_json() if t else {})} for o, t in zip(fi.ast.outputs, fi.out_types)],
                "variables": [{"name": v.name, "kind": v.kind, "class": v.ty.cls if v.ty else None,
                               "rows": v.ty.rows if v.ty else None, "cols": v.ty.cols if v.ty else None,
                               "constant": v.const if v.const is not None else
                               ("table" if v.const_array is not None else None),
                               "bytes": (v.ty.numel * {"double": 8, "single": 4, "logical": 1, "int8": 1,
                                                       "uint8": 1, "int16": 2, "uint16": 2, "int32": 4,
                                                       "uint32": 4}.get(v.ty.cls, 8)) if v.ty else None,
                               "first_line": v.first_line}
                              for v in fi.vars.values()],
                "loops": fi.loops, "complexity": complexity(fi), "builtins": sorted(fi.builtins_used),
                "removed_calls": fi.removed_calls, "callees": sorted(fi.callees),
                "validators": {a.name: [{"name": v[0], "args": [getattr(x, "value", None) if isinstance(x, A.Num) else
                                                               (-x.operand.value if isinstance(x, A.Un) and
                                                                isinstance(x.operand, A.Num) else None)
                                                               for x in v[1][1:]]} for v in a.validators]
                               for a in fi.ast.arguments},
            }
            hazards += fi.hazards
            loops += [dict(l, function=name) for l in fi.loops]
    dynamic = [d.to_json() for d in diags if d.code in ("E_NOT_PREALLOCATED", "E_DYNAMIC_SIZE", "E_SIZE_CHANGE",
                                                       "E_VARIABLE_SIZE", "E_LOGICAL_INDEX", "E_EMPTY")]
    dynamic += [d.to_json() for d in diags if d.code == "E_UNSUPPORTED_BUILTIN" and
                any(w in d.message for w in ("find", "sort", "unique", "ismember", "cellfun", "arrayfun"))]
    if errors:
        status = "not_convertible"
    elif warnings or hazards:
        status = "convertible_with_warnings"
    else:
        status = "convertible"
    builtin_table = []
    for name, count in sorted(builtin_usage.items()):
        b = B.lookup(name)
        builtin_table.append({"name": name, "count": count, "support": b.support, "category": b.category,
                              "c_equivalent": b.c_equivalent, "note": b.note})
    return {
        "entry": entry,
        "entry_candidates": candidates,
        "files": file_reports,
        "dependency_graph": {"nodes": graph_nodes, "edges": graph_edges},
        "functions": functions,
        "builtins": builtin_table,
        "diagnostics": [d.to_json() for d in diags],
        "hazards": hazards,
        "dynamic_memory": dynamic,
        "security": {"forbidden_calls": sec, "forbidden_in_program": sec_in, "program_files": program_files,
                     "matlab_execution_allowed": not sec_in and not any(d.code == "E_PARSE" for d in diags)},
        "feasibility": {"status": status, "errors": len(errors), "warnings": len(warnings),
                        "hazards": len(hazards),
                        "summary": feasibility_text(status, errors, warnings, hazards)},
        "summary": explain(prog, entry) if prog is not None and entry in prog.functions else "",
        "_program": prog,
        "_parsed": parsed,
    }


def feasibility_text(status, errors, warnings, hazards) -> str:
    if status == "not_convertible":
        codes = Counter(e.code for e in errors)
        return (f"Conversion is blocked by {len(errors)} error(s) "
                f"({', '.join(f'{c} x{n}' for c, n in codes.most_common())}). Each error lists a suggested change.")
    if status == "convertible_with_warnings":
        return (f"The code is inside the supported subset. {len(warnings)} warning(s) and {len(hazards)} numerical "
                "hazard(s) should be reviewed; hazards are targeted by generated test cases.")
    return "The code is inside the supported subset with no warnings."


def public(report: dict) -> dict:
    return {k: v for k, v in report.items() if not k.startswith("_")}
