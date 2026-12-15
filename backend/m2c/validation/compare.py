"""Numerical comparison of reference and generated-C outputs, with failure classification."""
from __future__ import annotations

import math
from dataclasses import dataclass

EXACT_CLASSES = {"logical", "int8", "int16", "int32", "uint8", "uint16", "uint32"}


@dataclass
class Tolerance:
    abs_tol: float = 1e-12
    rel_tol: float = 1e-9
    single_abs_tol: float = 1e-5
    single_rel_tol: float = 1e-4
    rel_mode: str = "element"  # element: |c-ref| <= rtol*|ref| per element; max: <= rtol*max(|ref|) of the output

    @classmethod
    def from_dict(cls, d):
        d = d or {}
        out = cls(**{k: float(v) for k, v in d.items() if k in cls.__dataclass_fields__ and k != "rel_mode"})
        if d.get("rel_mode") in ("element", "max"):
            out.rel_mode = d["rel_mode"]
        return out

    def for_class(self, cls: str, c_is_float: bool) -> tuple[float, float]:
        if cls == "single" or c_is_float:
            return self.single_abs_tol, self.single_rel_tol
        return self.abs_tol, self.rel_tol


def compare_values(ref: list[float], got: list[float], cls: str, atol: float, rtol: float,
                   rel_mode: str = "element") -> dict:
    exact = cls in EXACT_CLASSES
    finite = [abs(a) for a in ref if math.isfinite(a)]
    scale = max(finite) if finite else 0.0
    worst_abs, worst_rel, worst_idx = 0.0, 0.0, None
    fails = []
    for i, (a, b) in enumerate(zip(ref, got)):
        if math.isnan(a) or math.isnan(b):
            if not (math.isnan(a) and math.isnan(b)):
                fails.append({"index": i + 1, "ref": a, "c": b, "kind": "NAN_MISMATCH"})
            continue
        if math.isinf(a) or math.isinf(b):
            if a != b:
                fails.append({"index": i + 1, "ref": a, "c": b, "kind": "INF_MISMATCH"})
            continue
        ad = abs(a - b)
        rd = ad / abs(a) if a != 0 else (0.0 if ad == 0 else math.inf)
        if ad > worst_abs or worst_idx is None:
            if ad >= worst_abs:
                worst_abs, worst_idx = ad, i + 1
        worst_rel = max(worst_rel, rd if math.isfinite(rd) else worst_rel)
        if exact:
            if a != b:
                fails.append({"index": i + 1, "ref": a, "c": b, "kind": "EXACT_MISMATCH", "abs_err": ad})
        elif ad > atol and ad > rtol * (abs(a) if rel_mode == "element" else scale):
            noise = scale > 0 and ad <= rtol * scale
            fails.append({"index": i + 1, "ref": a, "c": b, "abs_err": ad, "rel_err": rd,
                          "kind": "TOLERANCE_EXCEEDED_NOISE_FLOOR" if noise else "TOLERANCE_EXCEEDED"})
    return {"max_abs_err": worst_abs, "max_rel_err": worst_rel, "worst_index": worst_idx, "failures": fails,
            "exact": exact}


def compare_case(case: dict, ref: dict | None, c_res: dict | None, out_specs: list, tol: Tolerance,
                 c_is_float: bool) -> dict:
    """Return a per-case result with status pass | fail | not_validated and an explanation."""
    res = {"id": case["id"], "category": case["category"], "description": case["description"],
           "expect": case["expect"], "inputs": case["inputs"], "outputs": [], "status": None,
           "classification": None, "explanation": "", "ref_status": None, "c_status": None}
    if c_res is None:
        res.update(status="fail", classification="C_NO_OUTPUT",
                   explanation="The generated program produced no result for this case (crash or timeout).")
        return res
    res["c_status"] = c_res["status"]
    if c_res["status"] == "runtime_error":
        res.update(status="fail", classification="C_RUNTIME_ERROR", explanation=c_res.get("message", ""))
        return res
    if ref is None:
        res["status"] = "not_validated"
        res["classification"] = "NO_REFERENCE"
        res["explanation"] = "No reference output is available for this case; the C program executed only."
        res["outputs"] = [{"name": s[0], "class": s[1]["class"], "c": o["values"], "ref": None}
                          for s, o in zip(out_specs, c_res.get("outputs", []))]
        if case["expect"] == "reject" and c_res["status"] != "rejected":
            res["explanation"] += " Note: the generated validate function accepted an input the validators forbid."
        return res
    res["ref_status"] = ref["status"]
    ref_rej, c_rej = ref["status"] == "rejected", c_res["status"] == "rejected"
    if ref_rej or c_rej:
        if ref_rej and c_rej:
            res.update(status="pass", classification="BOTH_REJECTED",
                       explanation=f"MATLAB rejected the input ({ref.get('message') or 'error'}) and the generated "
                                   f"validate function rejected it too (argument {c_res.get('message')}).")
        elif ref_rej:
            res.update(status="fail", classification="ONLY_REFERENCE_REJECTED",
                       explanation=f"MATLAB raised an error ({ref.get('message') or 'unknown'}) but the generated C "
                                   "accepted the input. MATLAB run-time errors (other than argument validation) "
                                   "are not reproduced in C.")
        else:
            res.update(status="fail", classification="ONLY_C_REJECTED",
                       explanation="The generated validate function rejected an input that MATLAB accepted.")
        return res
    all_ok = True
    worst = None
    for k, spec in enumerate(out_specs):
        name, t = spec
        r = ref["outputs"][k] if k < len(ref["outputs"]) else None
        c = c_res["outputs"][k] if k < len(c_res["outputs"]) else None
        entry = {"name": name, "class": t["class"], "ref": r and r["values"], "c": c and c["values"]}
        if r is None or c is None:
            entry.update(status="fail", classification="MISSING_OUTPUT")
            all_ok = False
        elif r["class"] == "complex":
            entry.update(status="fail", classification="COMPLEX_RESULT",
                         explanation="MATLAB returned a complex value; the generated C works in real arithmetic "
                                     "(e.g. sqrt or log of a negative number). Restrict the input range or handle "
                                     "the case explicitly.")
            all_ok = False
        elif (r["rows"], r["cols"]) != (c["rows"], c["cols"]):
            entry.update(status="fail", classification="SHAPE_MISMATCH",
                         explanation=f"MATLAB output is {r['rows']}x{r['cols']}, C output is {c['rows']}x{c['cols']}")
            all_ok = False
        else:
            if r["class"] != t["class"]:
                entry["class_note"] = f"MATLAB returned class {r['class']}, C declares {t['class']}"
            atol, rtol = tol.for_class(t["class"], c_is_float)
            cmp = compare_values(r["values"], c["values"], t["class"], atol, rtol, tol.rel_mode)
            entry.update(max_abs_err=cmp["max_abs_err"], max_rel_err=cmp["max_rel_err"],
                         worst_index=cmp["worst_index"], tolerance={"abs": 0 if cmp["exact"] else atol,
                                                                     "rel": 0 if cmp["exact"] else rtol},
                         failures=cmp["failures"][:20], n_failures=len(cmp["failures"]),
                         status="pass" if not cmp["failures"] and r["class"] == t["class"] else "fail")
            if r["class"] != t["class"]:
                entry["classification"] = "CLASS_MISMATCH"
            elif cmp["failures"]:
                entry["classification"] = cmp["failures"][0]["kind"]
            if entry["status"] != "pass":
                all_ok = False
            if worst is None or cmp["max_abs_err"] > worst:
                worst = cmp["max_abs_err"]
        res["outputs"].append(entry)
    res["max_abs_err"] = worst
    res["max_rel_err"] = max([o.get("max_rel_err", 0) or 0 for o in res["outputs"]] or [0])
    if all_ok:
        res["status"] = "pass"
        res["classification"] = "MATCH"
        res["explanation"] = "All outputs match the reference within tolerance."
    else:
        bad = [o for o in res["outputs"] if o.get("status") != "pass"]
        res["status"] = "fail"
        res["classification"] = bad[0].get("classification", "MISMATCH")
        msgs = []
        for o in bad:
            if o.get("explanation"):
                msgs.append(f"{o['name']}: {o['explanation']}")
            elif o.get("failures"):
                f0 = o["failures"][0]
                msg = (f"{o['name']}({f0['index']}): MATLAB {f0['ref']!r}, C {f0['c']!r} "
                       f"({f0['kind']}; {o['n_failures']} element(s) differ)")
                if all(x["kind"] == "TOLERANCE_EXCEEDED_NOISE_FLOOR" for x in o["failures"]):
                    msg += (". The differing elements are below the rounding noise of the output's largest "
                            "element; they pass with rel_mode='max' (error relative to the output scale).")
                msgs.append(msg)
            elif o.get("class_note"):
                msgs.append(f"{o['name']}: {o['class_note']}")
            else:
                msgs.append(f"{o['name']}: {o.get('classification')}")
        if case["expect"] == "reject":
            msgs.append("Both implementations accepted an input that should violate a validator.")
        res["explanation"] = "; ".join(msgs)
    return res
