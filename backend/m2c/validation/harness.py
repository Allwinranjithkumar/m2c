"""Generated C test harness (not part of the deliverable code).

Reads cases from a text file, converts inputs to their declared classes exactly as a MATLAB
arguments block does (round half away from zero and saturate for integer classes), calls
<entry>_validate_inputs when present, calls the entry point and prints every output with
17 significant digits. A benchmark mode times repeated calls.

Case file format: first line is the number of cases; each following line is
`<case id> <values of input 1 (column-major)> <values of input 2> ...`.
"""
from __future__ import annotations

import math

from ..analysis.types import INT_RANGES
from ..codegen.runtime import INT_CTYPE


def ctype(cls, real_type):
    if cls == "double":
        return real_type
    if cls == "single":
        return "float"
    if cls == "logical":
        return "bool"
    return INT_CTYPE[cls]


def harness_source(info: dict, header: str) -> str:
    rt = info["real_type"]
    params = info["params"]
    outputs = info["outputs"]
    cname = info["c_name"]
    decl, read, args, vargs = [], [], [], []
    for i, (name, t) in enumerate(params):
        ct = ctype(t["class"], rt)
        n = t["rows"] * t["cols"]
        decl.append(f"static {ct} in{i}[{n}];")
        conv = h_conv(t["class"], "v")
        read.append(f"    for (k = 0; k < {n}; k++) {{ double v; if (!read_value(f, &v)) return 0; "
                    f"in{i}[k] = {conv}; }}")
        a = f"in{i}[0]" if n == 1 else f"in{i}"
        args.append(a)
        vargs.append(a)
    odecl, oargs, oprint = [], [], []
    ret_assign = ""
    for j, (name, t) in enumerate(outputs):
        ct = ctype(t["class"], rt)
        n = t["rows"] * t["cols"]
        odecl.append(f"static {ct} out{j}[{n}];")
        if j == 0 and info["returns_scalar"]:
            ret_assign = "out0[0] = "
        else:
            oargs.append(f"&out{j}[0]" if n == 1 else f"out{j}")
        oprint.append(f'    print_values({j + 1}, "{t["class"]}", {t["rows"]}, {t["cols"]}, {n}, '
                      f'out{j}, {pr_kind(t["class"])});')
    call = f"{ret_assign}{cname}({', '.join(args + oargs)});"
    validate = (f"    rc = {cname}_validate_inputs({', '.join(vargs)});\n"
                if info.get("has_validate") else "    rc = 0;\n")
    return f"""/* m2c validation harness - generated, not part of the deliverable code */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <stdint.h>
#include <stdbool.h>
#include "{header}"
#ifdef _WIN32
#include <windows.h>
static double now_ns(void) {{ LARGE_INTEGER f, c; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&c);
    return (double)c.QuadPart * 1e9 / (double)f.QuadPart; }}
#else
#include <time.h>
static double now_ns(void) {{ struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1e9 + (double)ts.tv_nsec; }}
#endif

void m2c_index_error(const char *array, double index, int32_t extent, int line)
{{
    printf("RUNTIME_ERROR index out of bounds: %s(%.17g), valid 1..%d (C line %d)\\n", array, index, (int)extent, line);
    fflush(stdout);
    exit(3);
}}

static double h_round(double v) {{ return v < 0 ? -floor(-v + 0.5) : floor(v + 0.5); }}
static double h_sat(double v, double lo, double hi) {{
    if (v != v) return 0; v = h_round(v); if (v < lo) return lo; if (v > hi) return hi; return v; }}

static int read_value(FILE *f, double *v)
{{
    char tok[64];
    if (fscanf(f, "%63s", tok) != 1) return 0;
    if (strcmp(tok, "NaN") == 0) {{ *v = NAN; return 1; }}
    if (strcmp(tok, "Inf") == 0) {{ *v = INFINITY; return 1; }}
    if (strcmp(tok, "-Inf") == 0) {{ *v = -INFINITY; return 1; }}
    *v = strtod(tok, NULL);
    return 1;
}}

enum {{ K_REAL = 0, K_FLOAT = 1, K_BOOL = 2, K_I8, K_I16, K_I32, K_U8, K_U16, K_U32 }};

static void print_one(double d)
{{
    if (d != d) printf(" NaN");
    else if (d == INFINITY) printf(" Inf");
    else if (d == -INFINITY) printf(" -Inf");
    else printf(" %.17g", d);
}}

static void print_values(int j, const char *cls, int r, int c, int n, const void *p, int kind)
{{
    int k;
    printf("OUT %d %s %d %d", j, cls, r, c);
    for (k = 0; k < n; k++) {{
        double d;
        switch (kind) {{
        case K_FLOAT: d = (double)((const float *)p)[k]; break;
        case K_BOOL: d = ((const bool *)p)[k] ? 1.0 : 0.0; break;
        case K_I8: d = (double)((const int8_t *)p)[k]; break;
        case K_I16: d = (double)((const int16_t *)p)[k]; break;
        case K_I32: d = (double)((const int32_t *)p)[k]; break;
        case K_U8: d = (double)((const uint8_t *)p)[k]; break;
        case K_U16: d = (double)((const uint16_t *)p)[k]; break;
        case K_U32: d = (double)((const uint32_t *)p)[k]; break;
        default: d = (double)((const {rt} *)p)[k]; break;
        }}
        print_one(d);
    }}
    printf("\\n");
}}

{chr(10).join(decl)}
{chr(10).join(odecl)}

static int read_case(FILE *f, long *id)
{{
    int32_t k;
    if (fscanf(f, "%ld", id) != 1) return 0;
{chr(10).join(read)}
    (void)k;
    return 1;
}}

int main(int argc, char **argv)
{{
    FILE *f;
    long ncases, c, id, only = -1;
    int rc;
    if (argc < 2) {{ fprintf(stderr, "usage: harness cases.txt [only <index> | bench <ms>]\\n"); return 2; }}
    f = fopen(argv[1], "r");
    if (!f) {{ fprintf(stderr, "cannot open %s\\n", argv[1]); return 2; }}
    if (fscanf(f, "%ld", &ncases) != 1) return 2;
    if (argc >= 4 && strcmp(argv[2], "only") == 0) only = atol(argv[3]);
    if (argc >= 4 && strcmp(argv[2], "bench") == 0) {{
        double budget = atof(argv[3]) * 1e6, t0, t1, best = 1e300, per;
        long iters = 1, i, rep;
        volatile double sink = 0;
        if (!read_case(f, &id)) return 2;
        for (;;) {{
            t0 = now_ns();
            for (i = 0; i < iters; i++) {{ {call} sink += (double)out0[0]; }}
            t1 = now_ns();
            if (t1 - t0 > budget / 10 || iters > 100000000) break;
            iters *= 2;
        }}
        printf("BENCH_ITERS %ld\\n", iters);
        for (rep = 0; rep < 9; rep++) {{
            t0 = now_ns();
            for (i = 0; i < iters; i++) {{ {call} sink += (double)out0[0]; }}
            t1 = now_ns();
            per = (t1 - t0) / (double)iters;
            if (per < best) best = per;
            printf("BENCH_REP %.3f\\n", per);
        }}
        printf("BENCH_BEST %.3f\\n", best);
        (void)sink;
        return 0;
    }}
    for (c = 0; c < ncases; c++) {{
        if (!read_case(f, &id)) {{ fprintf(stderr, "bad case file\\n"); return 2; }}
        if (only >= 0 && c != only) continue;
{validate}        if (rc != 0) {{
            printf("CASE %ld REJECTED %d\\n", id, rc);
            fflush(stdout);
            continue;
        }}
        {call}
        printf("CASE %ld OK\\n", id);
{chr(10).join(oprint)}
        fflush(stdout);
    }}
    fclose(f);
    return 0;
}}
"""


def pr_kind(cls):
    return {"single": "K_FLOAT", "logical": "K_BOOL", "int8": "K_I8", "int16": "K_I16", "int32": "K_I32",
            "uint8": "K_U8", "uint16": "K_U16", "uint32": "K_U32"}.get(cls, "K_REAL")


def h_conv(cls, v):
    if cls in INT_RANGES:
        lo, hi = INT_RANGES[cls]
        return f"({INT_CTYPE[cls]})h_sat({v}, {float(lo)!r}, {float(hi)!r})"
    if cls == "logical":
        return f"({v} != 0)"
    if cls == "single":
        return f"(float){v}"
    return v


def fmt(v: float) -> str:
    if math.isnan(v):
        return "NaN"
    if math.isinf(v):
        return "Inf" if v > 0 else "-Inf"
    return repr(float(v))


def cases_file(cases: list[dict], param_names: list[str]) -> str:
    lines = [str(len(cases))]
    for c in cases:
        vals = []
        for p in param_names:
            vals += [fmt(x) for x in c["inputs"][p]]
        lines.append(f"{c['id']} " + " ".join(vals))
    return "\n".join(lines) + "\n"


def parse_output(text: str) -> dict:
    """Parse harness or MATLAB-runner output into {case_id: {status, outputs: [...], message}}."""
    res: dict = {}
    cur = None
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "CASE" and len(parts) >= 3:
            cid = int(parts[1])
            status = parts[2]
            cur = {"status": status.lower(), "outputs": [], "message": " ".join(parts[3:])}
            res[cid] = cur
        elif parts[0] == "OUT" and cur is not None:
            j, cls = int(parts[1]), parts[2]
            if cls == "COMPLEX":
                cur["outputs"].append({"index": j, "class": "complex", "rows": None, "cols": None, "values": None})
                continue
            r, c = int(parts[3]), int(parts[4])
            vals = [float(x.replace("Inf", "inf").replace("NaN", "nan")) for x in parts[5:]]
            cur["outputs"].append({"index": j, "class": cls, "rows": r, "cols": c, "values": vals})
        elif parts[0] == "RUNTIME_ERROR" and cur is None:
            pass
    return res
