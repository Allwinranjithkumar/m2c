"""Automated test-case generation from entry-point argument specifications and hazards.

Every case is reproducible (seeded NumPy generator) and stored with its inputs, so the same
vectors can be replayed against MATLAB, Octave and every generated C variant.

Categories:
  nominal       random values inside the valid range
  boundary_min  / boundary_max   one input at the edge of its range, others nominal
  zero, negative, large, tiny    one input set to the special value, others nominal
  pattern_*     impulse, step, alternating and ramp vectors for array inputs
  hazard        values aimed at detected hazards (e.g. a divisor of zero)
  invalid       values that violate arguments-block validators; MATLAB must reject them and the
                generated <entry>_validate_inputs must reject them too
"""
from __future__ import annotations

import math

import numpy as np

from ..analysis.types import INT_RANGES

DEFAULT_RANGE = (-10.0, 10.0)


def input_specs(report: dict) -> list[dict]:
    entry = report["entry"]
    fn = report["functions"][entry]
    specs = []
    for inp in fn["inputs"]:
        lo, hi = None, None
        flags = set()
        excl_lo = excl_hi = False
        for v in fn["validators"].get(inp["name"], []):
            n, args = v["name"], v["args"]
            flags.add(n)
            if n == "mustBeInRange" and len(args) >= 2 and None not in args[:2]:
                lo, hi = args[0], args[1]
            elif n == "mustBePositive":
                lo, excl_lo = 0.0, True
            elif n == "mustBeNonnegative":
                lo = 0.0 if lo is None else max(lo, 0.0)
            elif n == "mustBeNegative":
                hi, excl_hi = 0.0, True
            elif n == "mustBeNonpositive":
                hi = 0.0
            elif n in ("mustBeGreaterThan", "mustBeGreaterThanOrEqual") and args and args[0] is not None:
                lo, excl_lo = args[0], n == "mustBeGreaterThan"
            elif n in ("mustBeLessThan", "mustBeLessThanOrEqual") and args and args[0] is not None:
                hi, excl_hi = args[0], n == "mustBeLessThan"
        cls = inp["class"]
        if cls in INT_RANGES:
            ilo, ihi = INT_RANGES[cls]
            lo = ilo if lo is None else max(lo, ilo)
            hi = ihi if hi is None else min(hi, ihi)
            flags.add("mustBeInteger")
        elif cls == "logical":
            lo, hi = 0, 1
        specs.append({"name": inp["name"], "class": cls, "rows": inp["rows"], "cols": inp["cols"],
                      "lo": lo, "hi": hi, "excl_lo": excl_lo, "excl_hi": excl_hi, "validators": sorted(flags),
                      "declared_range": lo is not None or hi is not None})
    return specs


class Generator:
    def __init__(self, specs: list[dict], seed: int = 12345, hazards: list | None = None,
                 n_nominal: int = 6):
        self.specs = specs
        self.rng = np.random.default_rng(seed)
        self.seed = seed
        self.hazards = hazards or []
        self.n_nominal = n_nominal
        self.cases: list[dict] = []
        self.notes: list[str] = []

    # ------------------------------------------------------------ value helpers
    def bounds(self, s):
        lo = s["lo"] if s["lo"] is not None else DEFAULT_RANGE[0]
        hi = s["hi"] if s["hi"] is not None else DEFAULT_RANGE[1]
        if s["lo"] is not None and s["hi"] is None:
            hi = lo + (DEFAULT_RANGE[1] - DEFAULT_RANGE[0])
        if s["hi"] is not None and s["lo"] is None:
            lo = hi - (DEFAULT_RANGE[1] - DEFAULT_RANGE[0])
        if s["excl_lo"]:
            lo = lo + max(1e-6, abs(lo) * 1e-6) if s["class"] not in INT_RANGES else lo + 1
        if s["excl_hi"]:
            hi = hi - max(1e-6, abs(hi) * 1e-6) if s["class"] not in INT_RANGES else hi - 1
        return float(lo), float(hi)

    def fix(self, s, arr):
        arr = np.asarray(arr, dtype=float).reshape(-1)
        if s["class"] in INT_RANGES or "mustBeInteger" in s["validators"]:
            arr = np.round(arr)
        if s["class"] == "logical":
            arr = (arr != 0).astype(float)
        return arr

    def nominal(self, s):
        lo, hi = self.bounds(s)
        n = s["rows"] * s["cols"]
        if s["class"] == "logical":
            return self.rng.integers(0, 2, n).astype(float)
        if s["class"] in INT_RANGES:
            # stay mostly inside +/-1000 so that nominal integer cases do not saturate everywhere
            nlo, nhi = max(lo, -1000.0), min(hi, 1000.0)
            if nlo > nhi:
                nlo, nhi = lo, hi
            return self.fix(s, self.rng.integers(int(nlo), int(nhi) + 1, n))
        return self.fix(s, self.rng.uniform(lo, hi, n))

    def valid(self, s, x) -> bool:
        x = np.asarray(x, dtype=float)
        lo, hi = s["lo"], s["hi"]
        v = s["validators"]
        if ("mustBeFinite" in v or "mustBeInteger" in v) and not np.all(np.isfinite(x)):
            return False
        if "mustBeNonNan" in v and np.any(np.isnan(x)):
            return False
        if lo is not None and np.any(x < lo if not s["excl_lo"] else x <= lo):
            return False
        if hi is not None and np.any(x > hi if not s["excl_hi"] else x >= hi):
            return False
        if "mustBeNonzero" in v and np.any(x == 0):
            return False
        return True

    def add(self, category, description, values: dict, expect="compare", target=None):
        cid = len(self.cases) + 1
        self.cases.append({"id": cid, "category": category, "description": description,
                           "inputs": {k: [float(x) for x in np.asarray(v, dtype=float).reshape(-1)]
                                      for k, v in values.items()},
                           "expect": expect, "target_input": target, "origin": "generated"})

    def base(self):
        return {s["name"]: self.nominal(s) for s in self.specs}

    # ------------------------------------------------------------ generation
    def generate(self) -> list[dict]:
        specs = self.specs
        for i in range(self.n_nominal):
            self.add("nominal", f"random values inside the valid range (draw {i + 1})", self.base())
        for s in specs:
            n = s["rows"] * s["cols"]
            name = s["name"]
            lo, hi = self.bounds(s)
            is_int = s["class"] in INT_RANGES
            candidates = [
                ("boundary_min", f"{name} at its minimum ({lo:g})", np.full(n, lo)),
                ("boundary_max", f"{name} at its maximum ({hi:g})", np.full(n, hi)),
                ("zero", f"{name} all zeros", np.zeros(n)),
                ("negative", f"{name} negative values", -np.abs(self.nominal(s)) - (0 if is_int else 0.5)),
                ("large", f"{name} large magnitude",
                 np.full(n, float(INT_RANGES[s['class']][1]) if is_int else (hi if s["hi"] is not None else 1e6))),
                ("tiny", f"{name} very small magnitude (1e-12)", np.full(n, 1e-12)),
            ]
            if not s["declared_range"] and not is_int:
                candidates[0] = ("boundary_min", f"{name} = -1e6 (no declared range)", np.full(n, -1e6))
                candidates[1] = ("boundary_max", f"{name} = 1e6 (no declared range)", np.full(n, 1e6))
                if s["class"] == "double":
                    candidates.append(("large", f"{name} = 1e150 (overflow check)", np.full(n, 1e150)))
                    candidates.append(("tiny", f"{name} subnormal (5e-324)", np.full(n, 5e-324)))
            if n > 1:
                imp = np.zeros(n)
                imp[0] = 1.0
                alt = np.array([hi if k % 2 == 0 else lo for k in range(n)])
                ramp = np.linspace(lo, hi, n)
                candidates += [("pattern_impulse", f"{name} unit impulse", imp),
                               ("pattern_step", f"{name} unit step", np.ones(n)),
                               ("pattern_alternating", f"{name} alternating between its limits", alt),
                               ("pattern_ramp", f"{name} ramp from minimum to maximum", ramp)]
            seen = set()
            for cat, desc, arr in candidates:
                arr = self.fix(s, arr)
                key = (cat.split("_")[0], tuple(arr[:4]))
                if key in seen:
                    continue
                if not self.valid(s, arr):
                    # clamp into the valid range rather than silently dropping the category
                    if cat in ("zero", "negative", "tiny", "large") and s["declared_range"]:
                        self.notes.append(f"{cat} case for '{name}' skipped: outside the declared valid range")
                        continue
                    arr = self.fix(s, np.clip(arr, lo, hi))
                    if not self.valid(s, arr):
                        continue
                seen.add(key)
                vals = self.base()
                vals[name] = arr
                self.add(cat, desc, vals, target=name)
        # hazard-directed cases
        for h in self.hazards:
            if h["kind"] in ("division", "domain") and h.get("depends_on"):
                for dep in h["depends_on"]:
                    s = next((x for x in specs if x["name"] == dep), None)
                    if s is None:
                        continue
                    n = s["rows"] * s["cols"]
                    for val, why in ((0.0, "zero"), (-1.0, "minus one")):
                        arr = self.fix(s, np.full(n, val))
                        if not self.valid(s, arr):
                            continue
                        vals = self.base()
                        vals[dep] = arr
                        self.add("hazard", f"{h['kind']} hazard at line {h['line']}: {dep} = {why}", vals,
                                 target=dep)
        # invalid inputs (validator violations)
        for s in specs:
            if not s["validators"] or set(s["validators"]) <= {"mustBeInteger"} and s["class"] in INT_RANGES:
                continue
            n = s["rows"] * s["cols"]
            probes = []
            if s["lo"] is not None and s["class"] not in INT_RANGES:
                probes.append((f"{s['name']} below its minimum", s["lo"] - max(1.0, abs(s["lo"]) * 0.1)))
            if s["hi"] is not None and s["class"] not in INT_RANGES:
                probes.append((f"{s['name']} above its maximum", s["hi"] + max(1.0, abs(s["hi"]) * 0.1)))
            if "mustBeFinite" in s["validators"] or "mustBeNonNan" in s["validators"]:
                probes.append((f"{s['name']} contains NaN", math.nan))
            if "mustBeFinite" in s["validators"]:
                probes.append((f"{s['name']} contains Inf", math.inf))
            if "mustBeNonzero" in s["validators"]:
                probes.append((f"{s['name']} is zero", 0.0))
            for desc, v in probes:
                vals = self.base()
                arr = np.array(vals[s["name"]], dtype=float)
                arr[0] = v
                if self.valid(s, arr):
                    continue
                vals[s["name"]] = arr
                self.add("invalid", desc + " (MATLAB must reject; generated validate function must reject)",
                         vals, expect="reject", target=s["name"])
        # robustness without validators: NaN / Inf propagation
        for s in specs:
            if s["class"] in ("double", "single") and not ({"mustBeFinite", "mustBeNonNan"} & set(s["validators"])):
                vals = self.base()
                arr = np.array(vals[s["name"]], dtype=float)
                arr[0] = math.nan
                vals[s["name"]] = arr
                self.add("robustness", f"{s['name']}(1) = NaN (propagation must match MATLAB)", vals, target=s["name"])
                vals = self.base()
                arr = np.array(vals[s["name"]], dtype=float)
                arr[-1] = math.inf
                vals[s["name"]] = arr
                self.add("robustness", f"{s['name']}(end) = Inf (propagation must match MATLAB)", vals,
                         target=s["name"])
        self.notes.append("Array sizes are fixed by the arguments block, so dimension-boundary cases (empty or "
                          "resized arrays) do not apply; size errors are rejected at generation time.")
        return self.cases


def generate_suite(report: dict, seed: int = 12345, n_nominal: int = 6) -> dict:
    specs = input_specs(report)
    g = Generator(specs, seed=seed, hazards=report.get("hazards", []), n_nominal=n_nominal)
    cases = g.generate()
    return {"entry": report["entry"], "seed": seed, "inputs": specs, "cases": cases, "notes": g.notes}
