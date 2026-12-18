"""Error metrics between the MATLAB reference and C outputs, computed from stored validation records.

For each compared output element: abs_err = |ref - c|, rel_err = abs_err / max(|ref|, eps). Per case and over
all compared elements: MAE = mean(abs_err), RMSE = sqrt(mean(abs_err^2)), max absolute and max relative error.
Elements where either side is NaN or Inf are not used in the sums; they are counted and must match exactly
(NaN with NaN, Inf with Inf of the same sign) according to the validation rules, which decide PASS/FAIL.
Nothing here changes a validation verdict: status comes from the validation record.
"""
from __future__ import annotations

import math

EPS = 2.220446049250313e-16


def _finite(x) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)


def _num(x):
    if x is None:
        return None
    if isinstance(x, str):
        return {"nan": float("nan"), "inf": float("inf"), "-inf": float("-inf")}.get(x.lower(), None)
    return float(x)


def element_errors(ref: list, c: list, eps: float = EPS) -> dict:
    abs_e, rel_e, nonfinite, mismatch = [], [], 0, 0
    for r, v in zip(ref, c):
        r, v = _num(r), _num(v)
        if r is None or v is None:
            mismatch += 1
            continue
        if not (_finite(r) and _finite(v)):
            nonfinite += 1
            same = (math.isnan(r) and math.isnan(v)) or (r == v)
            mismatch += 0 if same else 1
            continue
        a = abs(r - v)
        abs_e.append(a)
        rel_e.append(a / max(abs(r), eps))
    n = len(abs_e)
    return {"n": n, "nonfinite": nonfinite, "nonfinite_mismatch": mismatch,
            "mae": sum(abs_e) / n if n else None,
            "rmse": math.sqrt(sum(a * a for a in abs_e) / n) if n else None,
            "max_abs": max(abs_e) if n else None,
            "max_rel": max(rel_e) if n else None,
            "_abs": abs_e}


def case_metrics(case: dict, c_outputs: list | None = None) -> dict:
    """case: a validation-record case. c_outputs: [{"name", "c"}] of another C variant (optimized), else the
    case's own C outputs are used."""
    outs = case.get("outputs") or []
    rows = []
    all_abs, all_rel = [], []
    tot = {"n": 0, "nonfinite": 0, "nonfinite_mismatch": 0}
    dims_ok = True
    for k, o in enumerate(outs):
        ref = o.get("ref")
        c = (c_outputs[k].get("c") if c_outputs and k < len(c_outputs) else o.get("c"))
        if ref is None or c is None:
            continue
        if len(ref) != len(c):
            dims_ok = False
        e = element_errors(ref, c)
        for kk in tot:
            tot[kk] += e[kk]
        all_abs += e.pop("_abs")
        if e["max_rel"] is not None:
            all_rel.append(e["max_rel"])
        rows.append({"output": o.get("name"), "class": o.get("class"), "ref_numel": len(ref), "c_numel": len(c), **e})
    n = len(all_abs)
    return {"id": case.get("id"), "category": case.get("category"), "description": case.get("description"),
            "status": case.get("status"), "classification": case.get("classification"),
            "dims_match": dims_ok, "outputs": rows, **tot,
            "mae": sum(all_abs) / n if n else None,
            "rmse": math.sqrt(sum(a * a for a in all_abs) / n) if n else None,
            "max_abs": max(all_abs) if n else None,
            "max_rel": max(all_rel) if all_rel else None,
            "_abs": all_abs}


def summarise(cases: list[dict]) -> dict:
    """Aggregate over all compared elements of all cases (cases with no reference are left out)."""
    all_abs = [a for c in cases for a in c.get("_abs", [])]
    n = len(all_abs)
    worst = max((c for c in cases if c.get("max_abs") is not None), key=lambda c: c["max_abs"], default=None)
    worst_rel = max((c for c in cases if c.get("max_rel") is not None), key=lambda c: c["max_rel"], default=None)
    return {"cases": len(cases),
            "cases_compared": sum(1 for c in cases if c.get("n") or c.get("nonfinite")),
            "elements_compared": n,
            "nonfinite_elements": sum(c.get("nonfinite", 0) for c in cases),
            "nonfinite_mismatches": sum(c.get("nonfinite_mismatch", 0) for c in cases),
            "dims_mismatch_cases": [c["id"] for c in cases if not c.get("dims_match", True)],
            "mae": sum(all_abs) / n if n else None,
            "rmse": math.sqrt(sum(a * a for a in all_abs) / n) if n else None,
            "max_abs": worst["max_abs"] if worst else None, "max_abs_case": worst["id"] if worst else None,
            "max_rel": worst_rel["max_rel"] if worst_rel else None,
            "max_rel_case": worst_rel["id"] if worst_rel else None}


def by_category(cases: list[dict]) -> list[dict]:
    out = []
    for cat in sorted({c.get("category") or "-" for c in cases}):
        sub = [c for c in cases if (c.get("category") or "-") == cat]
        s = summarise(sub)
        s["category"] = cat
        s["passed"] = sum(1 for c in sub if c.get("status") == "pass")
        out.append(s)
    return out


def magnitudes(case: dict) -> dict:
    """Largest |input| and largest |MATLAB output| of a validation-record case (finite values only)."""
    def mx(vs):
        f = [abs(_num(v)) for v in vs or [] if _num(v) is not None and math.isfinite(_num(v))]
        return max(f) if f else None
    ins = [mx(v) for v in (case.get("inputs") or {}).values()]
    outs = [mx(o.get("ref")) for o in case.get("outputs") or []]
    ins, outs = [x for x in ins if x is not None], [x for x in outs if x is not None]
    return {"max_abs_input": max(ins) if ins else None, "max_abs_ref_output": max(outs) if outs else None}


def strip(cases: list[dict]) -> list[dict]:
    return [{k: v for k, v in c.items() if k != "_abs"} for c in cases]
