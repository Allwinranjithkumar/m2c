"""Small static-inline helpers emitted into m2c_runtime.h, only when used."""
from __future__ import annotations

from ..analysis.types import INT_RANGES

INT_CTYPE = {"int8": "int8_t", "int16": "int16_t", "int32": "int32_t",
             "uint8": "uint8_t", "uint16": "uint16_t", "uint32": "uint32_t"}
SAT_NAME = {"int8": "mc_sat_i8", "int16": "mc_sat_i16", "int32": "mc_sat_i32",
            "uint8": "mc_sat_u8", "uint16": "mc_sat_u16", "uint32": "mc_sat_u32"}


def sat_helper(cls: str) -> str:
    lo, hi = INT_RANGES[cls]
    ct = INT_CTYPE[cls]
    lo_lit = f"({lo + 1} - 1)" if cls == "int32" else str(lo)
    return f"""/* MATLAB conversion to {cls}: round half away from zero, saturate, NaN -> 0 */
static inline {ct} {SAT_NAME[cls]}(double v)
{{
    if (v != v) {{
        return 0;
    }}
    v = round(v);
    if (v >= {float(hi)!r}) {{
        return ({ct}){hi}{'U' if cls.startswith('uint') else ''};
    }}
    if (v <= {float(lo)!r}) {{
        return ({ct}){lo_lit};
    }}
    return ({ct})v;
}}
"""


def mod_helper(t: str) -> str:
    s = "f" if t == "float" else ""
    sfx = "_f" if t == "float" else "_d"
    return f"""/* MATLAB mod(): result has the sign of the divisor; mod(a, 0) = a */
static inline {t} mc_mod{sfx}({t} a, {t} b)
{{
    {t} r;
    if (b == 0) {{
        return a;
    }}
    r = fmod{s}(a, b);
    if (r != 0 && ((r < 0) != (b < 0))) {{
        r += b;
    }}
    return r;
}}
"""


def sign_helper(t: str) -> str:
    sfx = "_f" if t == "float" else "_d"
    return f"""/* MATLAB sign(): NaN is propagated */
static inline {t} mc_sign{sfx}({t} x)
{{
    return (x > 0) ? ({t})1 : ((x < 0) ? ({t})-1 : x);
}}
"""


COLON_COUNT = """/* number of elements of the MATLAB range a:d:b (evaluated once, as MATLAB does) */
static inline int32_t mc_colon_count(double a, double d, double b)
{
    if (d == 0.0 || a != a || b != b || d != d || (d > 0.0 && a > b) || (d < 0.0 && a < b)) {
        return 0;
    }
    return (int32_t)(floor((b - a) / d + 1e-10) + 1.0);
}
"""


def solve_helper(t: str) -> str:
    s = "f" if t == "float" else ""
    sfx = "_f" if t == "float" else "_d"
    return f"""/* A\\B for square A: Gaussian elimination with partial pivoting.
   A (n x n) and B (n x nrhs) are column-major and are overwritten; B receives the solution.
   A singular matrix produces Inf/NaN, as MATLAB does (MATLAB also prints a warning). */
static void mc_solve{sfx}({t} *A, {t} *B, int32_t n, int32_t nrhs)
{{
    int32_t i, j, k, c, p;
    {t} piv, f, tmp, best;
    for (k = 0; k < n; k++) {{
        p = k;
        best = fabs{s}(A[k + k * n]);
        for (i = k + 1; i < n; i++) {{
            if (fabs{s}(A[i + k * n]) > best) {{
                best = fabs{s}(A[i + k * n]);
                p = i;
            }}
        }}
        if (p != k) {{
            for (j = 0; j < n; j++) {{
                tmp = A[k + j * n]; A[k + j * n] = A[p + j * n]; A[p + j * n] = tmp;
            }}
            for (c = 0; c < nrhs; c++) {{
                tmp = B[k + c * n]; B[k + c * n] = B[p + c * n]; B[p + c * n] = tmp;
            }}
        }}
        piv = ({t})1 / A[k + k * n];  /* LAPACK dgetf2 scales by the reciprocal pivot */
        for (i = k + 1; i < n; i++) {{
            f = A[i + k * n] * piv;
            for (j = k + 1; j < n; j++) {{
                A[i + j * n] -= f * A[k + j * n];
            }}
            for (c = 0; c < nrhs; c++) {{
                B[i + c * n] -= f * B[k + c * n];
            }}
        }}
    }}
    for (c = 0; c < nrhs; c++) {{
        for (i = n - 1; i >= 0; i--) {{
            tmp = B[i + c * n];
            for (j = i + 1; j < n; j++) {{
                tmp -= A[i + j * n] * B[j + c * n];
            }}
            B[i + c * n] = tmp / A[i + i * n];
        }}
    }}
}}
"""


INDEX_CHECK = """/* Index checking. Compiled in only when M2C_BOUNDS_CHECK is defined (validation builds);
   the application must then provide m2c_index_error(). */
#ifdef M2C_BOUNDS_CHECK
void m2c_index_error(const char *array, double index, int32_t extent, int line);
static inline int32_t mc_idx(double v, int32_t n, const char *name, int line)
{
    if (!(v >= 1.0 && v <= (double)n) || v != floor(v)) {
        m2c_index_error(name, v, n, line);
    }
    return (int32_t)v - 1;
}
#define MC_IDX(v, n, name) mc_idx((double)(v), (n), (name), __LINE__)
#else
#define MC_IDX(v, n, name) ((int32_t)(v) - 1)
#endif
"""


def runtime_header(helpers: dict[str, str], banner: str) -> str:
    body = "\n".join(helpers[k] for k in sorted(helpers))
    return f"""{banner}
#ifndef M2C_RUNTIME_H
#define M2C_RUNTIME_H

#include <math.h>
#include <stdint.h>
#include <stdbool.h>

{body}
#endif /* M2C_RUNTIME_H */
"""
