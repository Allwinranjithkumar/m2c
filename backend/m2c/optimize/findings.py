"""Static optimization and deployment-risk findings for a converted program."""
from __future__ import annotations

from ..analysis.semantic import Program
from ..matlab import ast as A
from . import transforms as T

TRANSCENDENTAL = {"sin", "cos", "tan", "asin", "acos", "atan", "atan2", "exp", "log", "log2", "log10", "sqrt",
                  "hypot", "power", "sinh", "cosh", "tanh"}


def _redundant_zero_fill(fn: A.Function) -> list:
    out = []
    body = fn.body
    for i, s in enumerate(body[:-1]):
        if not (isinstance(s, A.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], A.Id)
                and isinstance(s.value, A.Index) and s.value.kind == "builtin"
                and s.value.base.name in ("zeros", "ones")):
            continue
        var = s.targets[0].name
        nxt = body[i + 1]
        if not (isinstance(nxt, A.For) and isinstance(nxt.iter, A.Range)):
            continue
        it = nxt.iter
        n = s.value.ty.numel if s.value.ty is not None else None
        if it.start.const != 1 or it.stop.const != n or (it.step is not None and it.step.const != 1):
            continue
        first = None
        for st in nxt.body:
            reads = any(isinstance(x, A.Id) and x.name == var for x in A.walk(
                st.value if isinstance(st, A.Assign) else st))
            if isinstance(st, A.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], A.Index) \
                    and isinstance(st.targets[0].base, A.Id) and st.targets[0].base.name == var \
                    and len(st.targets[0].args) == 1 and isinstance(st.targets[0].args[0], A.Id) \
                    and st.targets[0].args[0].name == nxt.var and not reads:
                first = st
                break
            if reads or any(isinstance(x, A.Id) and x.name == var for x in A.walk(st)):
                break
        if first is not None:
            out.append({"line": s.line, "var": var, "loop_line": nxt.line})
    return out


def analyse(prog: Program, gen, cfg) -> list[dict]:
    """Return findings: {id, category, severity, title, detail, recommendation, line, function, transform}."""
    f = []

    def add(category, severity, title, detail, recommendation, function="", line=0, transform=None, data=None):
        f.append({"id": f"F{len(f) + 1}", "category": category, "severity": severity, "title": title,
                  "detail": detail, "recommendation": recommendation, "function": function, "line": line,
                  "transform": transform, "data": data or {}})

    # loop-invariant and repeated expressions (dry run of the transforms)
    parsed = [sf for sf in prog.files]
    _, licm_log = T.apply(parsed, ["licm"])
    _, cse_log = T.apply(parsed, ["cse"])
    for e in licm_log:
        add("redundant computation", "medium", "Loop-invariant expression",
            f"'{e['expression']}' inside the loop at line {e['loop_line']} does not change between iterations.",
            "Compute it once before the loop (transform 'licm'). Optimising C compilers often do this already at "
            "-O2; the benchmark shows whether it matters for this build.", e["function"], e["line"], "licm")
    for e in cse_log:
        add("repeated expression", "low", "Repeated subexpression",
            f"'{e['expression']}' is evaluated {e['occurrences']} times in the statement at line {e['line']}.",
            "Compute it once into a temporary (transform 'cse').", e["function"], e["line"], "cse")
    for fi in prog.functions.values():
        for z in _redundant_zero_fill(fi.ast):
            add("unnecessary loop", "low", "Initialisation overwritten",
                f"'{z['var']}' is filled with zeros at line {z['line']} and every element is then assigned by the "
                f"loop at line {z['loop_line']} before being read.",
                "The preallocation is still required by MATLAB semantics, but in C the fill loop can be removed by "
                "hand if the loop always runs to completion.", fi.name, z["line"])
        # integer power
        for n in A.walk(fi.ast.body):
            if isinstance(n, A.Bin) and n.op in ("^", ".^") and n.right.const in (2.0, 3.0, -1.0):
                add("computational cost", "low", "pow() with a small integer exponent",
                    f"x^{n.right.const:g} at line {n.line} is generated as a pow() call.",
                    "Replace with multiplication (transform 'strength_reduce'); the result is identical because "
                    "both are correctly rounded.", fi.name, n.line, "strength_reduce")
            if isinstance(n, A.Bin) and n.op in ("/", "./") and n.right.const not in (None, 0) \
                    and n.right.ty is not None and n.right.ty.is_scalar and n.ty is not None and n.ty.is_float:
                c = n.right.const
                exact = c != 0 and (abs(c) == 2.0 ** round(__import__("math").log2(abs(c))))
                add("computational cost", "info", "Division by a constant",
                    f"Division by {c:g} at line {n.line}.",
                    "Multiply by the reciprocal (transform 'recip_div'). "
                    + ("Exact here because the divisor is a power of two." if exact else
                       "Not bit-identical: the reciprocal is rounded, so results can differ by about one ulp; "
                       "validation measures the difference."), fi.name, n.line, "recip_div")
    # memory
    mem = gen.memory
    budget = cfg.stack_budget_bytes
    worst = mem["worst_case_stack_bytes_estimate"]
    add("memory", "high" if worst > budget else "info", "Stack usage (declared locals)",
        f"Worst-case call path declares {worst} bytes of local data (budget {budget} bytes).",
        "Within budget." if worst <= budget else
        "Use static allocation for large arrays (local_arrays = static) or reduce array sizes; static storage "
        "makes the functions non-reentrant.", data={"bytes": worst, "budget": budget})
    for pf in mem["per_function"]:
        big = [a for a in pf["local_arrays"] if a["bytes"] >= 512 and a["kind"] != "const"]
        for a in big:
            add("memory", "medium" if a["bytes"] >= budget / 4 else "low", "Large local array",
                f"{a['name']} in {pf['function']} occupies {a['bytes']} bytes ({a['kind']}).",
                "Consider static allocation, a smaller type (single precision), or reusing a buffer.",
                pf["function"], data=a)
        if pf["temp_bytes"]:
            add("unnecessary copying", "low", "Temporary arrays",
                f"{pf['function']} uses {pf['temp_bytes']} bytes of temporaries created for non-element-wise "
                "operations or to protect against aliasing (e.g. y = y(end:-1:1)).",
                "Writing the operation as an explicit loop in MATLAB can remove the temporary.", pf["function"])
    for d in gen.decisions:
        if d["kind"] == "copy":
            add("unnecessary copying", "medium", "Input array copied", d["text"],
                "Assign the modified values to a new variable instead of overwriting the input, so no copy of the "
                "input is needed.", d["function"], d["line"])
    add("memory", "info", "Dynamic memory", "The generated code contains no heap allocation (malloc/free are "
        "rejected by the source gate).", "None needed.")
    # precision and deployment risks
    used = set().union(*[fi.builtins_used for fi in prog.functions.values()])
    trans = sorted(used & TRANSCENDENTAL)
    uses_double = any(v.ty is not None and v.ty.cls == "double" for fi in prog.functions.values()
                      for v in fi.vars.values())
    if uses_double and cfg.real_type == "double":
        add("deployment risk", "medium", "Double precision arithmetic",
            "MATLAB double maps to C double. MCUs with a single-precision FPU (Cortex-M4F, M33) or no FPU "
            "(Cortex-M0) emulate double arithmetic in software, which is typically several times slower and "
            "larger.",
            "Generate a single-precision variant (real_type = float) and check its error against the MATLAB "
            "reference with the validation suite before adopting it.", transform="precision_single")
    if trans:
        add("deployment risk", "info", "Math library functions",
            "The code calls " + ", ".join(trans) + " from <math.h>. Each pulls library code into the image and "
            "their accuracy depends on the target C library (MATLAB uses its own implementations).",
            "Check the target libm accuracy; validation on the host measures the difference against MATLAB.")
    for fi in prog.functions.values():
        for h in fi.hazards:
            sev = {"division": "medium", "domain": "medium", "singular": "high", "index": "medium",
                   "saturation": "low"}.get(h["kind"], "low")
            add("precision / robustness", sev, f"{h['kind'].capitalize()} hazard", h["message"],
                {"division": "Guard the divisor or document the valid input range with an arguments-block "
                             "validator (mustBeNonzero, mustBePositive).",
                 "domain": "Restrict the input range with validators or clamp the argument.",
                 "singular": "Check conditioning, or regularise the system before solving.",
                 "index": "Keep bounds checks enabled during validation; prove the range or clamp the index.",
                 "saturation": "Confirm that saturation is the intended behaviour; it is reproduced exactly."
                 }.get(h["kind"], ""), h["function"], h["line"])
        loops = fi.loops
        for l in loops:
            if l["trip"] is not None and l["trip"] > 32767 and cfg.index_type == "int16_t":
                add("deployment risk", "high", "Loop counter overflow",
                    f"Loop at line {l['line']} runs {l['trip']} times but the index type is int16_t.",
                    "Use int32_t indices.", fi.name, l["line"])
    if cfg.local_arrays == "static":
        add("deployment risk", "info", "Non-reentrant functions",
            "Local arrays are static, so the functions must not be called from interrupts and threads at the "
            "same time.", "Use stack allocation where reentrancy is needed.")
    return f
