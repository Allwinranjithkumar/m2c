"""Compare the independent results with the platform's stored results.

    python compare.py <platform validation json> <generated C output> <optimized C output>

indep_matlab_out.txt: written by indep_matlab.m (MATLAB, original repository files, no platform code).
The C outputs come from indep_main.c compiled against the exported generated_c/ and optimized_c/ sources.
"""
import json
import math
import statistics as S
import sys


def fl(s):
    return float("nan") if "nan" in str(s).lower() else float({"Inf": "inf", "-Inf": "-inf"}.get(str(s), s))


def same(a, b):
    return (math.isnan(a) and math.isnan(b)) or a == b


ind = {}
for line in open("indep_matlab_out.txt"):
    if line.startswith("CASE"):
        p = line.split()
        ind[int(p[1])] = [float(x) for x in p[5:17]]
print(f"independent MATLAB: {len(ind)} cases")
rec = json.load(open(sys.argv[1]))["record"]
d_ref = sum(not same(a, fl(b)) for c in rec["cases"] for a, b in zip(ind[c["id"]], c["outputs"][0]["ref"]))
d_c = sum(not same(a, fl(b)) for c in rec["cases"] for a, b in zip(ind[c["id"]], c["outputs"][0]["c"]))
print(f"values differing from the platform's MATLAB reference: {d_ref}; from the platform's C outputs: {d_c}")
for name, path in (("generated C (own driver)", sys.argv[2]), ("optimized C (own driver)", sys.argv[3])):
    out = {int(l.split()[0]): [fl(x) for x in l.split()[1:]] for l in open(path)}
    diff = sum(not same(a, b) for cid, ref in ind.items() for a, b in zip(ref, out[cid]))
    print(f"{name}: values differing from independent MATLAB: {diff}")
rounds = {}
for line in open("indep_bench_out.txt"):
    k, r, v = line.split()
    rounds.setdefault(k, {})[int(r)] = float(v)
m, g, o = rounds["matlab"], rounds["c_generated"], rounds["c_optimized"]
for label, a, b in (("MATLAB / generated C", m, g), ("MATLAB / optimized C", m, o), ("optimized C / generated C", o, g)):
    r = [a[i] / b[i] for i in sorted(a)]
    print(f"{label}: median {S.median(r):.3f}, range {min(r):.3f}-{max(r):.3f}, values > 1 in {sum(x > 1 for x in r)} of {len(r)} rounds")
