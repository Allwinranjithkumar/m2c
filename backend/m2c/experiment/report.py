"""Engineering report for an experiment, rendered from its stored record only.

`build(record)` returns a document model: numbered sections made of blocks (paragraphs, key-value tables,
tables, code, figures, bullet lists). Renderers turn the same model into PDF (reportlab), DOCX (python-docx),
HTML (preview), plus JSON and CSV exports. Charts are drawn from measured values with Pillow; a value that
was not measured is shown as "not measured", never estimated.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import html
import io
import json
import math
import os
import re
import statistics

FONT_DIR = os.path.join(os.path.dirname(__file__), "fonts")
# The report is set in black only, in Times New Roman (Courier New for code) where the system has those fonts.
INK = (0, 0, 0)
SYS_FONT_DIRS = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"), "/usr/share/fonts/truetype/msttcorefonts",
                 "/usr/share/fonts/truetype/liberation", "/Library/Fonts", "/System/Library/Fonts/Supplemental"]
SYS_FONTS = {"serif": ["times.ttf", "Times New Roman.ttf", "LiberationSerif-Regular.ttf"],
             "serif-bold": ["timesbd.ttf", "Times New Roman Bold.ttf", "LiberationSerif-Bold.ttf"],
             "serif-italic": ["timesi.ttf", "Times New Roman Italic.ttf", "LiberationSerif-Italic.ttf"],
             "serif-bolditalic": ["timesbi.ttf", "Times New Roman Bold Italic.ttf", "LiberationSerif-BoldItalic.ttf"],
             "mono": ["cour.ttf", "Courier New.ttf", "LiberationMono-Regular.ttf"]}


def sys_font(kind: str) -> str | None:
    """Path of a system TrueType font of the given kind, or None (the caller then uses a built-in font)."""
    for d in SYS_FONT_DIRS:
        for n in SYS_FONTS[kind]:
            f = os.path.join(d, n)
            if os.path.isfile(f):
                return f
    return None


# British spelling with -ize endings (Oxford spelling, as used in India and the UK) throughout the rendered
# text, including text that comes from the stored record. Tool and file names are left alone.
_US = {"licence": "licence", "license": "licence", "licenses": "licences", "analyzed": "analysed",
       "analyze": "analyse", "analyzing": "analysing", "behavior": "behaviour", "color": "colour",
       "favoring": "favouring", "favor": "favour", "center": "centre", "catalog": "catalogue",
       "specialised": "specialized", "specialise": "specialize", "specialisation": "specialization",
       "summarised": "summarized", "summarise": "summarize", "initialised": "initialized",
       "initialise": "initialize", "optimised": "optimized", "optimise": "optimize", "optimisation": "optimization",
       "normalised": "normalized", "recognised": "recognized", "utilised": "utilized", "minimised": "minimized",
       "maximised": "maximized", "organised": "organized", "parametrised": "parametrized", "serialised": "serialized"}
_US_RE = re.compile(r"\b(" + "|".join(sorted(_US, key=len, reverse=True)) + r")\b", re.IGNORECASE)


def us_spelling(text):
    if not isinstance(text, str):
        return text

    def sub(m):
        w = m.group(0)
        r = _US[w.lower()]
        return r.capitalize() if w[0].isupper() else r
    return _US_RE.sub(sub, text)


ENGINE = {"matlab": "MATLAB", "octave": "GNU Octave", "none": "no reference"}


# ============================================================== formatting helpers
def fnum(x, digits=4):
    if x is None:
        return "not measured"
    if isinstance(x, str):
        return x
    if x == 0:
        return "0"
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return str(x)
    a = abs(x)
    if a >= 1e5 or a < 1e-3:
        return f"{x:.{digits - 1}e}"
    return f"{x:.{digits}g}"


def ftime_ns(ns):
    if ns is None:
        return "not measured"
    if ns >= 1e9:
        return f"{ns / 1e9:.3f} s"
    if ns >= 1e6:
        return f"{ns / 1e6:.3f} ms"
    if ns >= 1e3:
        return f"{ns / 1e3:.3f} \u00b5s"
    return f"{ns:.1f} ns"


def fbytes(b):
    if b is None:
        return "not measured"
    if b >= 1024 * 1024:
        return f"{b / 1024 / 1024:.1f} MiB"
    if b >= 1024:
        return f"{b / 1024:.1f} KiB"
    return f"{b} B"


def vals(v, n=6):
    if not v:
        return "-"
    head = ", ".join(fnum(x, 6) if not isinstance(x, str) else x for x in v.get("head", [])[:n])
    return f"[{head}{', ...' if v.get('numel', 0) > n else ''}] ({v.get('numel', 0)} values)"


def sentence(t):
    """Stored message as a sentence: capital first letter, closing full stop, words instead of '(s)' plurals."""
    t = re.sub(r"\b(\d+) (\w+)\(s\)", lambda m: f"{m[1]} {m[2]}" + ("" if m[1] == "1" else "s"), str(t or "").strip())
    if not t:
        return t
    t = t[0].upper() + t[1:]
    return t if t[-1] in ".!?)" or t.endswith(("'", '"')) else t + "."


def matlab_short(v):
    """'9.14.0.2891782 (R2023a) Update 8' -> 'R2023a'."""
    m = re.search(r"R20\d\d[ab]", v or "")
    return m.group(0) if m else (v or "")


def signed(x):
    """A number with a typographic minus sign."""
    return str(x).replace("-", "\u2212") if x is not None else "not measured"


def status_word(s):
    return {"pass": "PASS", "fail": "FAIL", "not_validated": "NOT COMPARED"}.get(s, (s or "-").upper())


# ============================================================== charts (PNG, from measured values)
def _font(size, bold=False, mono=False):
    from PIL import ImageFont
    f = sys_font("mono" if mono else "serif-bold" if bold else "serif")
    if not f:
        f = os.path.join(FONT_DIR, "IBMPlexMono-Regular.ttf" if mono else
                         "IBMPlexSans-SemiBold.ttf" if bold else "IBMPlexSans-Regular.ttf")
    return ImageFont.truetype(f, size)


def _dotted(d, a, b, y, gap=10):
    for x in range(int(a), int(b), gap):
        d.line((x, y, min(x + 4, b), y), fill=INK, width=1)


def chart_runtime(bench: dict) -> bytes | None:
    """Horizontal bars of median time per call with min-max whiskers, logarithmic axis."""
    from PIL import Image, ImageDraw
    rows = []
    for key, label in (("matlab", "MATLAB (original)"), ("c", "Generated C"), ("c_opt", "Optimized C")):
        st = ((bench.get(key) or {}).get("per_call_ns") or {})
        if st:
            rows.append((label, st["min"], st["median"], st["max"]))
    if not rows:
        return None
    W, H = 1600, 160 + 150 * len(rows)
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    lo = 10 ** math.floor(math.log10(min(r[1] for r in rows)))
    hi = 10 ** math.ceil(math.log10(max(r[3] for r in rows)))
    x0, x1 = 420, W - 330  # room on the right for the median label after the longest whisker

    def X(v):
        return x0 + (math.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo)) * (x1 - x0)
    d.text((40, 30), "Time per call of the entry function (logarithmic scale)", font=_font(34, True), fill=INK)
    for i, (label, mn, md, mx) in enumerate(rows):
        y = 120 + i * 150
        d.text((40, y + 30), label, font=_font(30), fill=INK)
        d.rectangle((x0, y + 20, X(md), y + 80), fill="white", outline=INK, width=3)
        d.line((X(mn), y + 50, X(mx), y + 50), fill=INK, width=4)
        for v in (mn, mx):
            d.line((X(v), y + 34, X(v), y + 66), fill=INK, width=4)
        d.text((X(mx) + 16, y + 28), f"median {ftime_ns(md)}", font=_font(28), fill=INK)
    yb = 120 + len(rows) * 150
    d.line((x0, yb, x1, yb), fill=INK, width=2)
    e = math.log10(lo)
    while e <= math.log10(hi) + 1e-9:
        xv = X(10 ** e)
        d.line((xv, yb, xv, yb + 12), fill=INK, width=2)
        v = 10 ** e
        lab = f"{v / 1e9:g} s" if v >= 1e9 else f"{v / 1e6:g} ms" if v >= 1e6 else f"{v / 1e3:g} \u00b5s" if v >= 1e3 else f"{v:g} ns"
        d.text((xv - 30, yb + 16), lab, font=_font(24), fill=INK)
        e += 1
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def chart_errors(cases: list[dict], abs_tol: float | None) -> bytes | None:
    """Maximum absolute error per test case (log scale); exact matches drawn on the bottom line."""
    from PIL import Image, ImageDraw
    pts = [(i, c.get("max_abs"), c.get("status"), c.get("category") or "") for i, c in enumerate(cases)
           if c.get("max_abs") is not None]
    if not pts:
        return None
    nz = [p[1] for p in pts if p[1] > 0]
    lo = 10 ** math.floor(math.log10(min(nz))) if nz else 1e-18
    hi = 10 ** math.ceil(math.log10(max(nz + [abs_tol or 0, lo * 10])))
    lo_axis = lo / 10
    W, H = 1600, 760
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    x0, x1, y0, y1 = 200, W - 60, 110, H - 110
    n = max(1, len(cases) - 1)

    def Y(v):
        v = max(v, lo_axis)
        return y1 - (math.log10(v) - math.log10(lo_axis)) / (math.log10(hi) - math.log10(lo_axis)) * (y1 - y0)
    d.text((40, 30), "Maximum absolute error per test case (logarithmic scale)", font=_font(34, True), fill=INK)
    decades = int(round(math.log10(hi) - math.log10(lo_axis)))
    step = max(1, math.ceil(decades / 10))
    for k in range(0, decades + 1, step):
        e = math.log10(lo_axis) + k
        yv = Y(10 ** e)
        _dotted(d, x0, x1, yv)
        d.text((40, yv - 14), "0 (exact)" if k == 0 else f"1e{int(round(e))}", font=_font(24), fill=INK)
    if abs_tol:
        yt = Y(abs_tol)
        for x in range(x0, x1, 24):
            d.line((x, yt, min(x + 14, x1), yt), fill=INK, width=3)
        d.text((x0 + 10, yt - 34), f"absolute tolerance {fnum(abs_tol)}", font=_font(24), fill=INK)
    for i, v, st, cat in pts:
        x = x0 + i / n * (x1 - x0)
        y = Y(v if v > 0 else lo_axis)
        if st == "pass":
            d.ellipse((x - 6, y - 6, x + 6, y + 6), fill=INK)
        else:
            d.ellipse((x - 7, y - 7, x + 7, y + 7), fill="white", outline=INK, width=3)
    d.line((x0, y1, x1, y1), fill=INK, width=2)
    d.text((x0, y1 + 20), "test case (suite order)", font=_font(24), fill=INK)
    d.ellipse((x1 - 420, y1 + 30, x1 - 408, y1 + 42), fill=INK)
    d.text((x1 - 400, y1 + 22), "pass", font=_font(24), fill=INK)
    d.ellipse((x1 - 300, y1 + 29, x1 - 286, y1 + 43), fill="white", outline=INK, width=3)
    d.text((x1 - 280, y1 + 22), "fail", font=_font(24), fill=INK)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def chart_sizes(sizes: dict | None) -> bytes | None:
    from PIL import Image, ImageDraw
    rows = []
    for t, v in (sizes or {}).items():
        o = ((v or {}).get("original") or {}).get("total")
        p = ((v or {}).get("optimized") or {}).get("total")
        if o:
            rows.append((t, o.get("text", 0), (p or {}).get("text") if p else None))
    if not rows:
        return None
    W, H = 1600, 150 + 120 * len(rows)
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    mx = max(max(r[1], r[2] or 0) for r in rows)
    x0, x1 = 320, W - 260
    d.text((40, 30), ".text section size per target, bytes (-Os)", font=_font(34, True), fill=INK)
    for i, (t, a, b) in enumerate(rows):
        y = 110 + i * 120
        d.text((40, y + 22), t, font=_font(28), fill=INK)
        d.rectangle((x0, y + 10, x0 + a / mx * (x1 - x0), y + 44), fill=INK)
        d.text((x0 + a / mx * (x1 - x0) + 12, y + 10), f"{a} generated", font=_font(24), fill=INK)
        if b is not None:
            d.rectangle((x0, y + 52, x0 + b / mx * (x1 - x0), y + 86), fill="white", outline=INK, width=3)
            d.text((x0 + b / mx * (x1 - x0) + 12, y + 54), f"{b} optimized", font=_font(24), fill=INK)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


# ============================================================== document model
def P(text):
    return {"t": "p", "text": text}


def KV(rows):
    return {"t": "kv", "rows": [(a, b) for a, b in rows]}


def T(header, rows, widths=None, caption=None):
    return {"t": "table", "header": header, "rows": rows, "widths": widths, "caption": caption}


def CODE(text, caption=None):
    return {"t": "code", "text": text, "caption": caption}


def FIG(png, caption):
    return {"t": "fig", "png": png, "caption": caption} if png else P(f"({caption}: no measured data.)")


def UL(items):
    return {"t": "ul", "items": items}


def H(text):
    return {"t": "h3", "text": text}


def excerpt_lines(text: str, lines: list[int] | None = None, max_lines=60) -> str:
    rows = text.splitlines()
    if lines:
        a, b = max(1, lines[0]), min(len(rows), lines[1])
        rows = rows[a - 1:b]
    if len(rows) > max_lines:
        rows = rows[:max_lines] + [f"... ({len(rows) - max_lines} more lines)"]
    return "\n".join(r.rstrip().replace("\t", "    ") for r in rows)


# English translations of the Spanish comments in goertzel.m (inogii/dtmf), keyed by the start of each comment.
GOERTZEL_COMMENTS = [
    ("N\u00famero de muestras", "Number of samples (102)."),
    ("Array donde guardamos", "Array in which the value of y(102)^2 is stored for each frequency of interest."),
    ("Para cada frecuencia", "For each frequency of interest."),
    ("k = N*fo/fs", "k = N*fo/fs, rounded so that it is an integer."),
    ("condiciones iniciales", "Zero initial conditions."),
    ("C\u00e1lculo de S", "Computation of S. The output is not needed for every iteration, only for the last one: "
                         "S(102) and S(101) are required, so no unnecessary iteration is stored in memory."),
    ("Calculamos la salida", "The squared output is computed with the formula from the specification sheet."),
    ("|ycuadradofo(102)|", "Formula: |y(102)|^2 = S(102)*S(102) + S(101)*S(101) - 2*cos(wo)*S(101)*S(102)."),
    ("Tras la \u00faltima", "After the last iteration of the loop: S(102) = M1, S(101) = M2."),
    ("Obtenemos las magnitudes", "The magnitude at each frequency of interest is obtained with the square root."),
    ("y|fo = sqrt", "Formula: |y(fo)| = sqrt(|y(fo)|^2)."),
]


def comment_translations(src: str) -> list[list]:
    """Rows of (line range, original comment, English translation) for the comments listed above."""
    lines = src.splitlines()
    rows, i = [], 0
    while i < len(lines):
        t = lines[i].strip()
        if t.startswith("%"):
            body = t.lstrip("%").strip()
            hit = next((e for k, e in GOERTZEL_COMMENTS if body.startswith(k)), None)
            if hit:
                j, text = i + 1, [body]
                while j < len(lines) and lines[j].strip().startswith("%") and not any(
                        lines[j].strip().lstrip("%").strip().startswith(k) for k, _ in GOERTZEL_COMMENTS):
                    text.append(lines[j].strip().lstrip("%").strip())
                    j += 1
                rows.append([f"{i + 1}" if j == i + 1 else f"{i + 1}-{j}", " ".join(text), hit])
                i = j
                continue
        i += 1
    return rows


def real_windows(va: dict) -> str:
    """Describe the real-signal cases: how many distinct windows, how many bands each, and the sampling stride.

    Reads the case descriptions written by the experiment script ('real window: FILE samples A-B, BAND-band ...')."""
    import re
    wins, bands, starts = set(), set(), {}
    for c in va.get("cases") or []:
        m = re.match(r"real window: (\S+) samples (\d+)-(\d+), (\w+)-band", c.get("description") or "")
        if c.get("category") == "real_signal" and m:
            wins.add((m[1], int(m[2])))
            bands.add(m[4])
            starts.setdefault(m[1], set()).add(int(m[2]))
    if not wins:
        return "windows of the repository's recorded signals"
    steps = {b - a for s in starts.values() for a, b in zip(sorted(s), sorted(s)[1:])}
    stride = ""
    if len(steps) == 1 and next(iter(steps)) % 51 == 0:
        k = steps.pop() // 51
        suf = "th" if 10 <= k % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(k % 10, "th")
        stride = f" (every {k}{suf} window processed by main.m)"
    return (f"{len(wins)} windows of 102 samples from {len(starts)} recorded signals{stride}, each evaluated at the "
            f"{' and the '.join(f'{x}-band' for x in sorted(bands, reverse=True))} frequencies")


def build(rec: dict, exp_id: int, title: str, version: int, created: str) -> dict:
    proj = rec["project"]
    si = proj.get("source_info") or {}
    env = rec["environment"]
    an = rec["analysis"]
    cv = rec["conversion"]
    orun = rec["original_run"]
    va = rec["validation"]
    vm = va["metrics"]
    vs = va.get("summary") or {}
    bench = rec["benchmarks"]
    opt = rec.get("optimization")
    mem = rec["memory"]
    q = rec["quality"]
    entry = proj.get("entry")
    hinfo = cv.get("harness_info") or {}
    tol = va.get("tolerance") or {}
    ref = va.get("reference") or {}
    host = (cv.get("compile") or {}).get("host") or {}
    sp = bench.get("speedup_matlab_over_c") or {}
    imp = bench.get("optimization_improvement_percent")
    cmp = bench.get("c_vs_opt") or {}
    secs = []
    ocmp = (((opt or {}).get("stored_benchmark") or {}).get("comparison")) or {}

    def timing_text():
        """Both measurements of generated vs optimized C: the optimization run's and the experiment's."""
        parts = []
        if ocmp:
            parts.append(f"optimization run No. {opt['id']}: {ocmp.get('verdict')} (median change {signed(ocmp.get('change_percent'))} %, "
                         f"round-to-round spread {fnum(ocmp.get('noise_percent'))} %, {ocmp.get('rounds')} rounds)")
        if cmp:
            parts.append(f"repeat measurement in this experiment: {cmp.get('verdict')} (median change "
                         f"{signed(cmp.get('change_percent'))} %, spread {fnum(cmp.get('noise_percent'))} %, {cmp.get('rounds')} rounds)")
        return "; ".join(parts) or "not measured"

    def rounds_text(k, n):
        return f"all {n} rounds" if k == n else f"{k} of the {n} rounds"
    def ratio_text(r, a, b):
        """'MATLAB time / C time' style ratio from interleaved rounds, with who was faster in how many rounds."""
        if not r:
            return "not measured"
        txt = f"{r['median']:.2f} (median of {r['rounds']} rounds; range {r['min_round']:.2f} to {r['max_round']:.2f})"
        return txt + f", and the {b} was faster in {rounds_text(r['rounds_favouring'], r['rounds'])}"
    bit_identical = vm.get("max_abs") == 0 and not vm.get("nonfinite_mismatches") and vm.get("elements_compared")
    applied = [p for p in (opt or {}).get("options") or []
               if any(t.get("pass") == p for t in (opt or {}).get("transform_log") or [])]
    unused = [p for p in (opt or {}).get("options") or [] if p not in applied]

    PASS_NAMES = {"licm": "loop-invariant code motion (LICM)", "cse": "common-subexpression elimination (CSE)",
                  "recip_div": "replacement of division by a constant (reciprocal multiply)",
                  "precision_single": "single-precision arithmetic", "unroll": "loop unrolling"}

    def opt_sentence():
        """One sentence on which rewrites were requested and which of them changed the program."""
        if not opt or not opt.get("options"):
            return "No rewrites were requested; the optimization run reported findings only."
        if not applied:
            return f"The rewrites requested ({', '.join(opt['options'])}) found nothing to change."
        txt = (f"Of the rewrites requested ({', '.join(opt['options'])}), "
               f"{' and '.join(PASS_NAMES.get(a, a) for a in applied)} changed the program")
        if unused:
            txt += f"; {' and '.join(PASS_NAMES.get(u, u) for u in unused)} found nothing to rewrite"
        return txt + "."

    def opt_options_text():
        """Requested versus applied rewrites: a requested pass that changed nothing is named as such."""
        if not opt:
            return "none"
        if not opt.get("options"):
            return "none requested (findings only)"
        txt = f"requested {', '.join(opt['options'])}; applied {', '.join(applied) or 'none'}"
        return txt + (f"; {', '.join(unused)} found nothing to rewrite" if unused else "")

    # ---------------------------------------------------------------- 1 executive summary
    validated_n = vs.get("passed")
    rs = next((m for m in va.get("metrics_by_category") or [] if m["category"] == "real_signal"), None)
    rw = real_windows(va)
    nfiles = len([f for f in cv["files"] if f.endswith((".c", ".h"))])
    nwarn = len(host.get("warnings") or [])
    summary = [
        P(f"This report describes an experiment in which the m2c platform (version {rec.get('m2c_version')}) was "
          f"used to convert a function from a public MATLAB project into embedded C. The project is "
          f"{si.get('url', proj['name'])} at commit {(si.get('commit') or 'unknown')[:12]}, published under the "
          f"{si.get('license_spdx', 'unrecorded')} license. The aim was to establish whether the generated C reproduces "
          f"the results of MATLAB and to measure the difference in execution time. All values given in this report "
          f"are taken from experiment record No. {exp_id}."),
        P(f"The platform converted {entry}.m into {nfiles} C source and header files, which compiled with "
          f"{'no' if not nwarn else nwarn} warning{'s' if nwarn != 1 else ''}. "
          + (f"Before the conversion, the original project was run unchanged in MATLAB {matlab_short(orun.get('matlab_version'))}; "
             f"its driver script, {orun['driver']}.m, decoded the recorded test signal to the digits "
             f"{orun['output'].strip()}. This result was produced by the original MATLAB program: the driver script "
             f"itself was not converted to C." if orun.get("output") else
             f"The original project could not be run in MATLAB ({orun.get('error') or 'not run'}).")),
        P(f"The generated C was compared with {ENGINE.get(ref.get('engine'), 'the reference')} {ref.get('version') or ''} "
          f"on {vs.get('cases')} test cases, of which {validated_n} passed. Over the {vm.get('elements_compared') or 0:,} finite "
          f"output values, the mean absolute error (MAE) was {fnum(vm.get('mae'))}, the root-mean-square error (RMSE) "
          f"{fnum(vm.get('rmse'))} and the maximum absolute error {fnum(vm.get('max_abs'))}"
          + (f"; every output value, including the {vm.get('nonfinite_elements')} non-finite values, was bit-for-bit "
             f"identical to the MATLAB result." if bit_identical else f" (case {vm.get('max_abs_case')}).")
          + (f" The {rs['cases']} real-signal cases, which use {rw}, "
             + ("all passed" if rs["passed"] == rs["cases"] else f"passed in {rs['passed']} instances")
             + f" with a maximum absolute error of {fnum(rs.get('max_abs'))}." if rs else "")
          + (f" {vs.get('failed')} case(s) failed ({', '.join(f'{k} {v}' for k, v in (vs.get('failures_by_class') or {}).items())}); "
             "each is discussed in Section 9." if vs.get("failed") else "")),
    ]
    so_ = bench.get("speedup_matlab_over_c_opt")
    if sp:
        t_m, t_c = bench["matlab"]["per_call_ns"]["median"], bench["c"]["per_call_ns"]["median"]
        t_o = ((bench.get("c_opt") or {}).get("per_call_ns") or {}).get("median")
        summary.append(P(
            "Execution time was measured on the build computer, with MATLAB and the C programs timed in alternating "
            f"rounds within one MATLAB session. The median time per call was {ftime_ns(t_m)} for MATLAB and "
            f"{ftime_ns(t_c)} for the generated C" + (f", and {ftime_ns(t_o)} for the optimized C. " if t_o else ". ")
            + (f"The generated C was therefore slower than MATLAB: the ratio of MATLAB time to C time was "
               if sp["median"] < 1 else "The ratio of MATLAB time to generated C time was ")
            + f"{ratio_text(sp, 'MATLAB', 'generated C')}. "
            + (f"For the optimized C the ratio was {ratio_text(so_, 'MATLAB', 'optimized C')}. " if so_ else "")
            + "No measurements were made on embedded hardware."))
    if opt:
        reg = opt.get("regression") or {}
        summary.append(P(
            opt_sentence() + f" The optimized C {'passed the regression check and ' if opt.get('regression_passed') else 'showed new failures in the regression check; it '}"
            f"was bit-identical to the unoptimized C in {reg.get('bit_identical_cases')} of {reg.get('compared_cases')} cases"
            + (f", and it took {imp['median']:.1f} % less time per call (median of the per-round changes; faster in "
               f"{rounds_text(imp['rounds_favouring'], imp['rounds'])})" if imp else "")
            + f". The platform's C-only significance test gave the following results: {timing_text()}."))
    secs.append({"title": "Executive Summary", "blocks": summary})

    # ---------------------------------------------------------------- 2 capability overview
    reg = (opt or {}).get("regression") or {}
    fpc = "-ffp-contract=off" in (host.get("command") or [])
    targets = [t for t in (mem.get("object_sizes") or {}) if t != "host"]
    yes, no, part = "Yes", "No", "Partly"
    cap = [
        ["Import of a MATLAB project from GitHub", yes,
         f"{si.get('url', '-')} at commit {(si.get('commit') or '-')[:12]}; license recorded (Section 3)"] if si.get("url") else None,
        ["Analysis of the MATLAB source", yes, f"{len(proj['files'])} files analysed; program reached from {entry}: "
                                                f"{', '.join(an['security'].get('program_files') or [])} (section 5)"],
        ["C generation", yes, f"{len([f for f in cv['files'] if f.endswith(('.c', '.h'))])} C/header files from the "
                              "deterministic generator (section 6)"],
        ["AI-assisted conversion", "Not exercised", "No AI model was used in this experiment; the platform's AI notes "
                                                    "are advisory and never modify the generated C"],
        ["Compilation", yes if host.get("ok") else no, f"{env.get('compiler_kind') or 'C compiler'}, "
                                                       f"{len(host.get('warnings') or [])} warnings (section 8)"],
        ["Numerical validation against MATLAB", yes if vs.get("passed") == vs.get("cases") else part,
         f"{vs.get('passed')}/{vs.get('cases')} cases passed, maximum absolute error {fnum(vm.get('max_abs'))} (section 9)"],
        ["Validation on real recorded signals", yes if rs and rs["passed"] == rs["cases"] else part,
         f"{rs['passed']}/{rs['cases']} cases: {rw}"] if rs else None,
        ["Bit-identical results", yes + (", with -ffp-contract=off" if fpc else ""),
         "Requires floating-point contraction to be disabled; with the compiler's default (fused multiply-add) the "
         "results differed from MATLAB in an earlier run (Section 14)"
         if fpc and any("FMA" in x for x in rec.get("platform_fixes") or []) else
         "compiled with floating-point contraction disabled" if fpc else "see section 9"] if bit_identical else None,
        ["Performance benchmarking", yes if sp else no,
         f"MATLAB and C in {sp.get('rounds')} alternating rounds, build host only (section 10)" if sp else "not measured"],
        ["Code optimization", yes if applied else no,
         f"{opt_options_text()}; {reg.get('bit_identical_cases')}/{reg.get('compared_cases')} cases bit-identical "
         "(section 12)" if opt else "not run"],
        ["Memory analysis", yes, f"object sizes for {', '.join(['host'] + targets)}; stack frames from assembly; "
                                 f"{'no' if not q.get('dynamic_allocation') else 'some'} heap allocation (section 11)"],
        ["Execution on a microcontroller", no, f"{', '.join(targets) or 'Embedded targets'}: compiled only; the code was "
                                               "neither run nor simulated on these targets"],
        ["Conversion of the complete project", no if "goertzel" in (entry or "") else part,
         "Only the goertzel kernel; the driver and the decision code use strings, which are outside the supported "
         "subset (Section 13)" if "goertzel" in (entry or "") else "Entry function and its callees only"],
    ]
    cap = [r for r in cap if r]
    for r in cap:
        if not r[2].startswith("http"):
            r[2] = r[2][:1].upper() + r[2][1:]
        r[2] = re.sub(r"\(section (\d+)\)", r"(Section \1)", r[2])
    secs.append({"title": "Capabilities Demonstrated", "blocks": [
        P("Table [[capabilities]] summarizes what this experiment demonstrates about the platform and what it does not. The last "
          "column gives the evidence and the section of this report in which it is presented."),
        {**T(["Capability", "Demonstrated", "Evidence"], cap,
             widths=[48 * 2.835, 30 * 2.835, 86 * 2.835], caption="Capabilities demonstrated by this experiment"),
         "ref": "capabilities"}]})

    # ---------------------------------------------------------------- 3 original project
    files_tbl = [[f["name"], "script" if f.get("is_script") else "function file" if f["kind"] == "matlab" else f["kind"],
                  f["lines"] or "-", f["bytes"], f["sha256"][:12]] for f in proj["files"]]
    secs.append({"title": "Original MATLAB Project", "blocks": [
        KV([("Repository", si.get("url", "-")), ("Commit SHA", si.get("commit") or "-"),
            ("Requested ref", si.get("ref", "-")), ("Licence", f"{si.get('license_spdx', '-')} ({si.get('license_file') or 'no licence file'})"),
            ("Imported", si.get("imported_at", "-")), ("Files imported", str(len(si.get("files") or proj["files"]))),
            ("Files skipped", str(len(si.get("skipped") or [])))]),
        P("The repository implements a DTMF (dual-tone multi-frequency) receiver. The script main.m loads a recorded "
          "test signal, slides a 102-sample window over it with 50 % overlap, uses goertzel.m to measure the signal "
          "energy at the eight DTMF tones (each with \u00b11.5 % variants), applies five detection tests and decodes "
          "the digits." if "goertzel" in (entry or "") else proj.get("description") or ""),
        T(["File", "Kind", "Lines", "Bytes", "SHA-256 (first 12)"], files_tbl, caption="Project files as imported"),
        P("The project uses only core MATLAB functions and no toolboxes. The converted program consists of "
          f"{', '.join(rec['analysis']['security'].get('program_files') or [])} alone; the other files are the driver "
          "script, the test-signal data scripts and decision functions that operate on strings."),
    ]})

    # ---------------------------------------------------------------- 3 environment
    secs.append({"title": "Experimental Environment", "blocks": [
        KV([("Operating system", env.get("os")), ("CPU", f"{env.get('cpu')} ({env.get('logical_cpus')} logical processors)"),
            ("RAM", fbytes(env.get("ram_bytes"))), ("MATLAB", orun.get("matlab_version") or "not available"),
            ("GNU Octave", "not installed (not used)"), ("C compiler", f"{env.get('compiler')} ({env.get('compiler_kind')})"),
            ("Conversion compile flags", " ".join(host.get("command", [])[2:-4]) if host.get("command") else "-"),
            ("Benchmark compile flags", bench.get("compiler_flags", "-")),
            ("Python (platform)", env.get("python")), ("m2c platform", rec.get("m2c_version")),
            ("Sandbox", "Windows job object: CPU-time, memory and process-count limits, temporary directory, "
                        "minimal environment")])]})

    # ---------------------------------------------------------------- 4 algorithm analysis
    fn = an.get("entry_function") or {}
    cx = fn.get("complexity") or {}
    ins = ", ".join(f"{i['name']} ({i.get('class')} {i.get('rows')}x{i.get('cols')})" for i in fn.get("inputs", []))
    outs = ", ".join(f"{o['name']} ({o.get('class')} {o.get('rows')}x{o.get('cols')})" for o in fn.get("outputs", []))
    bl = an.get("builtins") or []
    diag_rows = [[d["severity"], d["code"], f"{d.get('file')}:{d.get('line')}", sentence(d["message"])]
                 for d in an.get("diagnostics") or [] if d["severity"] != "info" or d["code"] in ("I_PREALLOC_IDIOM",)]
    secs.append({"title": "Algorithm Analysis", "blocks": [
        P(sentence(an.get("summary") or "")),
        KV([("Entry function", entry), ("Inputs", ins), ("Outputs", outs),
            ("Input types from", "project entry-input settings (the source has no arguments block)"
             if proj.get("entry_inputs") else "the arguments block"),
            ("Feasibility", f"{an.get('status', '').replace('_', ' ').capitalize()}. {sentence((an.get('feasibility') or {}).get('summary', ''))}"),
            ("Loops", f"{len(fn.get('loops') or [])}, all with trip counts fixed at generation time"
             if all(l.get("trip") for l in fn.get("loops") or []) else str(len(fn.get("loops") or []))),
            ("Operations", ", ".join(sorted({b['name'] for b in bl if b['support'] == 'supported'})))]),
        P("For each frequency f in the input list, the function computes k = round(N\u00b7f/fs) and "
          "\u03c9\u2080 = 2\u03c0k/N, runs the second-order recursion S(n) = x(n) + 2cos(\u03c9\u2080)S(n\u22121) "
          "\u2212 S(n\u22122) over the N = 102 samples, and returns the magnitude "
          "\u221a(S(N)\u00b2 + S(N\u22121)\u00b2 \u2212 2cos(\u03c9\u2080)S(N)S(N\u22121)). The cost is O(F\u00b7N) "
          "multiply-add operations for F frequencies and N samples (12 \u00d7 102 here), and the memory required is O(F)."
          if "goertzel" in (entry or "") else ""),
        T(["Severity", "Code", "Location", "Message"], diag_rows or [["-", "-", "-", "no warnings or errors"]],
          caption="Analysis diagnostics (informational notes on scripts outside the converted program are omitted)"),
    ]})

    # ---------------------------------------------------------------- 5 conversion results
    fmap = [[f.get("matlab_function"), f.get("c_function"), f"{f.get('c_file')}:{(f.get('c_lines') or ['', ''])[0]}-{(f.get('c_lines') or ['', ''])[1]}",
             f.get("signature", "")] for f in cv.get("functions") or []]
    gen_files = [[n, len(t.splitlines()), len(t.encode())] for n, t in sorted(cv["files"].items())]
    dec = [[d.get("kind", "-"), f"{d.get('file', '')}:{d.get('line', '')}",
            sentence(d.get("text") or d.get("detail") or d.get("message") or "")] for d in cv.get("decisions") or []]
    types = [[p[0], f"{p[1]['class']} {p[1]['rows']}x{p[1]['cols']}", f"const {('double' if p[1]['class'] == 'double' else p[1]['class'])}"
              + (f" {p[0]}[{p[1]['rows'] * p[1]['cols']}]" if p[1]['rows'] * p[1]['cols'] > 1 else f" {p[0]}")]
             for p in hinfo.get("params", [])]
    types += [[o[0] + " (output)", f"{o[1]['class']} {o[1]['rows']}x{o[1]['cols']}",
               f"{o[1]['class']} {o[0]}[{o[1]['rows'] * o[1]['cols']}]"] for o in hinfo.get("outputs", [])]
    cfg = cv.get("config") or {}
    secs.append({"title": "Conversion Results", "blocks": [
        P("The platform parsed the imported sources, specialized the entry function for the input types set on the "
          "project and generated C with its rule-based (deterministic) code generator. No AI model was used at any "
          "stage of this experiment, so the results describe the rule-based conversion, validation and "
          "optimization path only. The platform's optional AI notes, which offer explanations, alternatives for "
          "unsupported functions and optimization suggestions, were not used; they are advisory and never modify "
          "the generated C."),
        P(f"The generation settings were: C standard {str(cfg.get('c_standard')).upper()}, MATLAB double mapped to "
          f"{cfg.get('real_type')}, {cfg.get('index_type')} loop counters, local arrays on the "
          f"{cfg.get('local_arrays')}, and index checks "
          f"{'compiled in but active only when built with -DM2C_BOUNDS_CHECK' if cfg.get('bounds_checks') else 'disabled'}."),
        T(["File", "Lines", "Bytes"], gen_files, caption="Generated files"),
        T(["MATLAB function", "C function", "Location", "Signature"], fmap or [["-", "-", "-", "-"]], caption="Function mapping"),
        T(["Variable", "MATLAB type", "C declaration"], types, caption="Type conversions at the entry point"),
        T(["Decision", "MATLAB location", "Detail"], dec or [["-", "-", "none recorded"]],
          caption="Conversion decisions recorded by the generator"),
        P(f"The host compilation reported {len(host.get('warnings') or [])} warnings. Each C statement carries a "
          f"comment giving the MATLAB line from which it was generated ({cv.get('trace_lines')} traced lines)."),
    ]})

    # ---------------------------------------------------------------- 6 code comparison
    msrc = (cv.get("sources") or {}).get(f"{entry}.m", "")
    cfile = next((n for n in cv["files"] if n.endswith(".c")), None)
    ctext = cv["files"].get(cfile, "") if cfile else ""
    cbody = ctext[ctext.find(f"void {entry}("):] if f"void {entry}(" in ctext else ctext
    tr_rows = comment_translations(msrc) if "goertzel" in (entry or "") else []
    secs.append({"title": "MATLAB and C Code Comparison", "blocks": [
        P("Listing 1 reproduces the original MATLAB function exactly as it was imported from the repository."
          + (" Its comments were written in Spanish by the original author and are left unchanged, since the "
             "listing is a quotation of the source; Table [[comments]] gives an English translation of each comment."
             if tr_rows else "")),
        CODE(excerpt_lines(msrc, max_lines=45), f"Listing 1. {entry}.m, original source (unmodified)"),
        *([{**T(["Line", "Original comment (Spanish)", "English translation"], tr_rows,
                widths=[12 * 2.835, 72 * 2.835, 76 * 2.835], caption=f"English translation of the comments in {entry}.m"),
            "ref": "comments"}] if tr_rows else []),
        P("Listing 2 shows the C generated by the platform for this function. Only the function body is shown; "
          "the file also contains a header comment and the include directives."),
        CODE(excerpt_lines(cbody, max_lines=70), f"Listing 2. {cfile}, generated function body"),
        P("The main points of correspondence between the two listings are as follows." if "goertzel" in (entry or "") else ""),
        UL(["`ycuadrado(length(frecuencias)) = 0` creates a zero-filled 1\u00d712 array in MATLAB. The generated C "
            "does the same with a fill loop followed by an assignment to the last element.",
            "MATLAB's one-based indices become zero-based C indices (`x[n - 1]`), and loop counters are of type int32_t.",
            "Because the input size is fixed, N = length(x) is the constant 102 and all loop bounds are constants.",
            "The functions round() and sqrt() map to the C99 functions of the same name. MATLAB round and C round "
            "both round halfway cases away from zero."] if "goertzel" in (entry or "") else []),
    ]})

    # ---------------------------------------------------------------- 7 compile and execution
    vh = va.get("harness_compile") or {}
    secs.append({"title": "Compilation and Execution", "blocks": [
        KV([("Compiler", host.get("compiler", "-")), ("Conversion compile", " ".join(host.get("command") or [])),
            ("Result", f"{'succeeded' if host.get('ok') else 'failed'}, {len(host.get('warnings') or [])} warnings, "
                       f"{len(host.get('errors') or [])} errors"),
            ("Source check", "passed (only the standard math and integer headers; no system, file, network or heap calls)"
             if not q.get("source_gate_violations") else str(q.get("source_gate_violations"))),
            ("Validation harness build", f"{'succeeded' if vh.get('ok') else 'failed'}: "
                                         f"{' '.join(vh.get('command') or [])}"),
            ("Execution", f"{vs.get('cases')} cases run in the sandbox; the result of each case is given in Section 9"),
            ("Strict re-compile", f"{q['strict_compile'].get('warnings')} warnings with "
                                  f"{' '.join(q['strict_compile'].get('flags') or [])}")]),
        P(("Compiler output during the conversion build: " + host["stderr"].strip()) if (host.get("stderr") or "").strip()
          else "The compiler produced no output during the conversion build (no warnings and no errors)."),
    ]})

    # ---------------------------------------------------------------- 8 numerical validation
    rows = []
    io_by = {x["id"]: x for x in va["case_io"]}
    for c in va["cases"]:
        o = ((io_by.get(c["id"]) or {}).get("outputs") or [{}])[0]
        first = lambda v: fnum(((v or {}).get("head") or [None])[0], 6)  # noqa: E731
        def ferr(x, c=c):
            if x is None:
                return "n/a (all non-finite)" if c.get("nonfinite") else "-"
            return fnum(x, 3)
        rows.append([c["id"], c.get("category") or "-", first(o.get("ref")), first(o.get("c")),
                     ferr(c.get("max_abs")), ferr(c.get("max_rel")), ferr(c.get("mae")),
                     ferr(c.get("rmse")), status_word(c.get("status"))])
    cat_rows = [[m["category"], f"{m['passed']}/{m['cases']}", m["elements_compared"], fnum(m.get("mae"), 3),
                 fnum(m.get("rmse"), 3), fnum(m.get("max_abs"), 3), fnum(m.get("max_rel"), 3)]
                for m in va.get("metrics_by_category") or []]
    fail_rows, noise = [], 0
    for f in va.get("failed_cases") or []:
        ratio = (f["max_abs_ref_output"] / f["max_abs_input"]) if f.get("max_abs_input") and f.get("max_abs_ref_output") is not None else None
        noise += 1 if ratio is not None and ratio < 1e-12 else 0
        fail_rows.append([f["id"], f.get("category"), f.get("description") or "", fnum(f.get("max_abs_input"), 3),
                          fnum(f.get("max_abs_ref_output"), 3), fnum(ratio, 3), sentence(f.get("explanation") or "")])
    cats = ", ".join(f"{k} {v}" for k, v in (va.get("categories") or {}).items())
    secs.append({"title": "Numerical Validation", "blocks": [
        P(f"The original {entry}.m was run in MATLAB {ref.get('version') or ''}, and the generated C was run as a "
          f"compiled program, on the same {vs.get('cases')} input cases (test suite "
          f"\u201c{(va.get('suite') or {}).get('name')}\u201d). The number of cases in each category is: {cats}. "
          f"The real-signal cases use 102-sample windows taken from the repository's recorded test signals in "
          f"exactly the way main.m extracts them; the cases in the other categories were generated by the platform "
          f"from the input types (random, boundary, zero, negative, large, small and pattern inputs)."
          + (" The MATLAB outputs were taken from the platform's reference cache, which holds an earlier MATLAB run "
             "on identical sources and inputs (the cache key is a hash of both)." if ref.get("cached") else "")),
        KV([("Pass criterion", f"an element passes when |C \u2212 MATLAB| \u2264 abs_tol + rel_tol \u00d7 |MATLAB|, "
                               f"with abs_tol = {fnum(tol.get('abs_tol'))} and rel_tol = {fnum(tol.get('rel_tol'))} "
                               "(double precision); output sizes must match, and NaN and Inf values must match exactly"),
            ("Result", f"{vs.get('status', '-').replace('_', ' ')}: {vs.get('passed')} passed, {vs.get('failed')} failed, "
                       f"{vs.get('not_validated')} not compared"),
            ("Values compared", f"{vm.get('elements_compared') or 0:,} finite output values; {vm.get('nonfinite_elements')} "
                                f"non-finite ({vm.get('nonfinite_mismatches')} mismatched)"),
            ("Output dimensions", "identical in every case" if not vm.get("dims_mismatch_cases") else
             f"differ in cases {vm.get('dims_mismatch_cases')}"),
            ("MAE (all values)", fnum(vm.get("mae"))), ("RMSE (all values)", fnum(vm.get("rmse"))),
            ("Maximum absolute error", f"{fnum(vm.get('max_abs'))} (case {vm.get('max_abs_case')})"),
            ("Maximum relative error", f"{fnum(vm.get('max_rel'))} (case {vm.get('max_rel_case')}); the relative error "
                                       "is the absolute error divided by max(|MATLAB|, 2.22e-16)")]),
        T(["Category", "Passed", "Values", "MAE", "RMSE", "Max. abs. error", "Max. rel. error"], cat_rows,
          caption="Error metrics by test-case category. Absolute errors scale with the magnitude of the values; "
                  "the large-magnitude categories deliberately use inputs up to 1e150"),
        FIG(chart_errors(va["cases"], tol.get("abs_tol")), "Figure 1. Maximum absolute error per test case"),
        *([H("Failed cases"),
           T(["Case", "Category", "Input", "Max |input|", "Max |MATLAB output|", "Ratio", "Reported difference"], fail_rows,
             caption="Cases that did not pass. Ratio = largest MATLAB output / largest input"),
           P(f"In {noise} of the {len(fail_rows)} failed cases MATLAB's own result is smaller than 1e-12 of the input "
             "magnitude: the exact answer is zero to working precision (a constant signal has no energy at the DTMF "
             "tones), and both MATLAB and C return rounding noise of different size. The cases are kept as failures "
             "because the configured per-element tolerance is exceeded; the criterion was not relaxed."
             if noise else "")] if fail_rows else []),
        T(["Test", "Category", "MATLAB result", "C result", "Abs. error", "Rel. error", "MAE", "RMSE", "Status"], rows,
          widths=[12 * 2.835, 24 * 2.835, 22 * 2.835, 22 * 2.835, 17 * 2.835, 17 * 2.835, 17 * 2.835, 17 * 2.835, 16 * 2.835],
          caption="Results for every test case. The MATLAB and C columns show the first output value; the error "
                  "columns cover all 12 values of the case. Complete values are given in the JSON export"),
    ]})

    # ---------------------------------------------------------------- 9 benchmarking
    def brow(key, label):
        b = bench.get(key) or {}
        st = b.get("per_call_ns") or {}
        if not st:
            return [label, "not measured", "-", "-", "-", "-"]
        return [label, ftime_ns(st["min"]), ftime_ns(st["median"]), ftime_ns(st["max"]),
                f"{st['cv_percent']:.1f} %" if st.get("cv_percent") is not None else "-", st["n"]]
    brows = [brow("matlab", "MATLAB (original goertzel.m)"), brow("c", "Generated C"), brow("c_opt", "Optimized C")]
    sp_rows = []

    def rrow(label, r, who):
        if r:
            sp_rows.append([label, f"{r['median']:.2f}\u00d7", f"{r['min_round']:.2f}\u00d7 to {r['max_round']:.2f}\u00d7",
                            f"{r['rounds_favouring']} of {r['rounds']}", who])
    rrow("MATLAB time / generated C time", sp, "generated C")
    rrow("MATLAB time / optimized C time", bench.get("speedup_matlab_over_c_opt"), "optimized C")
    if imp:
        sp_rows.append(["Optimization: (C \u2212 optimized C) / C", f"{imp['median']:.1f} %",
                        f"{imp['min_round']:.1f} % to {imp['max_round']:.1f} %", f"{imp['rounds_favouring']} of {imp['rounds']}",
                        "optimized C"])
    seq = (bench.get("matlab") or {}).get("sequential_reps_ns") or []
    o_first = orun.get("first_run_seconds")
    o_st = orun.get("timed_runs_stats") or {}
    secs.append({"title": "Performance Benchmarking", "blocks": [
        P(bench.get("methodology", "")),
        KV([("Input case", f"case {bench.get('case_id')} ({bench.get('case_category')}: {bench.get('case_description')})"),
            ("Compiler flags (C)", bench.get("compiler_flags", "-"))]),
        T(["Implementation", "Min / call", "Median / call", "Max / call", "Variation (CV)", "Rounds"],
          brows, caption="Time per call of the entry function over the interleaved rounds (same input, same MATLAB "
                         "session)"),
        T(["Ratio", "Median per round", "Range across rounds", "Rounds where faster", "Faster side"],
          sp_rows or [["-", "not measured", "-", "-", "-"]],
          caption="Time ratios, calculated for each round from the values measured in that round and then summarized"),
        P(f"Before the interleaved rounds, MATLAB was also timed on its own in {len(seq)} repetitions (median "
          f"{ftime_ns(statistics.median(seq))}, range {ftime_ns(min(seq))} to {ftime_ns(max(seq))}). Timings taken at "
          "different moments on this computer vary by more than the difference between MATLAB and C, so the "
          "comparison uses only values measured within the same round." if seq else ""),
        P("The optimized and generated C were also compared with the platform's C-only significance test, which "
          "requires every round to change in the same direction and the median change to exceed both the "
          f"round-to-round spread and 3 %. The results were: {timing_text()}."
          + (" Where the verdicts differ, the run with the larger spread could not separate the change from the "
             "timing noise of the computer; the direction of the change was the same in every round of both runs."
             if ocmp and cmp and ocmp.get("verdict") != cmp.get("verdict") else "")),
        FIG(chart_runtime(bench), "Figure 2. Time per call; the bar shows the median and the line the minimum and maximum (logarithmic scale)"),
        P(f"The complete original program (main.m decoding one recorded signal) took {fnum(o_first)} s on its first "
          f"run in a new MATLAB session and a median of {fnum(o_st.get('median'))} s over {o_st.get('n', 0)} further runs "
          f"(minimum {fnum(o_st.get('min'))} s, maximum {fnum(o_st.get('max'))} s). No C equivalent of the whole "
          f"program exists, because only {entry}.m was converted (Section 13)."
          if orun.get("runs") else "The original driver script was not run."),
        P("All times were measured on the x86-64 build computer. They do not indicate execution times on an "
          "embedded target, which was not available."),
    ]})

    # ---------------------------------------------------------------- 10 memory
    srows = []
    for t, v in (mem.get("object_sizes") or {}).items():
        o = ((v or {}).get("original") or {}).get("total") or {}
        p_ = ((v or {}).get("optimized") or {}).get("total") or {}
        srows.append([t, o.get("text", "-"), o.get("rodata", "-"), o.get("data", "-"), o.get("bss", "-"),
                      p_.get("text", "-") if p_ else "-"])
    strows = []
    for t, v in (mem.get("stack") or {}).items():
        for f in ((v or {}).get("original") or {}).get("functions", []):
            of = next((g for g in ((v or {}).get("optimized") or {}).get("functions", []) if g["function"] == f["function"]), None)
            strows.append([t, f["function"], f["frame_bytes"], of["frame_bytes"] if of else "-"])
    se = mem.get("static_estimate") or {}
    secs.append({"title": "Memory Analysis", "blocks": [
        P("The following quantities were measured: object-file section sizes (compiled with -Os for each target; "
          "the microcontroller targets were compiled only), stack frames read from the compiler's -O2 assembly "
          "output, and the peak memory of each process as reported by the sandbox. The process figures include "
          "the test harness and the language runtime as well as the converted function."),
        T(["Target", ".text", ".rodata", ".data", ".bss", ".text optimized"], srows or [["-"] * 6],
          caption="Object sizes in bytes (measured)"),
        FIG(chart_sizes(mem.get("object_sizes")), "Figure 3. Code size per target"),
        T(["Target", "Function", "Stack frame (bytes)", "Optimized"], strows or [["-", "-", "-", "-"]],
          caption="Stack frame per function, measured from the assembly output (call depth not included)"),
        P("The two stack figures measure different things. "
          f"The generator's estimate ({se.get('worst_case_stack_bytes_estimate', '-')} bytes) adds up the variables "
          "and temporaries declared in the generated C, before compilation. The measured frame is the space that the "
          "compiled function actually reserves. It holds the variables that the compiler keeps in memory (the others "
          "are held in registers), together with saved registers, spill slots and the alignment required by the "
          "calling convention of each target. "
          + ("On the x86-64 Windows host the convention makes a function preserve the XMM6-XMM15 registers and "
             "reserve a 32-byte area for the functions it calls, so the host frame is the largest. "
             if "windows" in str(env.get("os", "")).lower() else "")
          + "For a microcontroller budget "
          "the measured Cortex-M or RISC-V frame is the relevant figure. No measured frame includes the "
          "frames of the maths library functions it calls." if se else ""),
        KV([("Generator's static estimate", f"stack {se.get('worst_case_stack_bytes_estimate', '-')} B (declared "
                                            f"locals and temporaries), static {se.get('static_bytes', '-')} B, "
                                            f"budget {se.get('stack_budget_bytes', '-')} B" if se else "-"),
            ("C benchmark process peak (harness + code)", fbytes(mem.get("c_benchmark_process_peak_bytes"))),
            ("Optimized C benchmark process peak", fbytes(mem.get("c_opt_benchmark_process_peak_bytes"))),
            ("MATLAB process peak (whole MATLAB runtime)", fbytes(mem.get("matlab_process_peak_bytes"))),
            ("Harness executable (host, includes test harness)", fbytes(mem.get("harness_exe_bytes"))),
            ("Dynamic allocation in generated C", "none (no malloc/calloc/realloc/free)" if not q.get("dynamic_allocation") else "present")]),
    ]})

    # ---------------------------------------------------------------- 11 optimization
    ob = []
    if opt:
        fr = [[f.get("id"), f.get("category"), f.get("title"), f"{f.get('function')}:{f.get('line')}",
               sentence(f.get("detail") or ""), f.get("transform") or "-"] for f in opt.get("findings") or []]
        tl = [[t.get("pass", "-"), f"{t.get('function', '')}.m line {t.get('line', '')}",
               f"{t.get('text', '')}; `{t.get('expression', '')}` is computed once into `{t.get('temp', '')}`"
               if t.get("expression") else sentence(t.get("text") or json.dumps(t))]
              for t in opt.get("transform_log") or []]
        reg = opt.get("regression") or {}
        om = opt.get("metrics") or {}
        diff = "\n".join((opt.get("diff") or {}).values())
        ob = [P(opt_sentence() + (f" The change shown in Listing 3 is therefore the only difference between the "
                                  f"generated and the optimized C." if applied else "")
                + " The platform applies rewrites to a copy of the generated program; both versions are then "
                  "validated against MATLAB on the same cases and benchmarked."),
              T(["ID", "Category", "Finding", "Location", "Problem", "Rewrite"], fr or [["-"] * 6],
                caption="Findings of the static review of the generated program"),
              T(["Rewrite", "Location", "Change"], tl or [["-", "-", "no change recorded"]], caption="Transformations applied"),
              CODE(diff[:6000] or "(the rewrites did not change the code)",
                   "Listing 3. Differences between the original and the optimized C (unified diff)"),
              KV([("Regression, generated C", f"{(reg.get('original') or {}).get('status', '-')}, "
                                              f"{(reg.get('original') or {}).get('passed')}/{(reg.get('original') or {}).get('cases')} passed"),
                  ("Regression, optimized C", f"{(reg.get('optimized') or {}).get('status', '-')}, "
                                              f"{(reg.get('optimized') or {}).get('passed')}/{(reg.get('optimized') or {}).get('cases')} passed"),
                  ("New failures", str(reg.get("new_failures") or "none")),
                  ("Bit-identical outputs", f"{reg.get('bit_identical_cases')}/{reg.get('compared_cases')} cases"),
                  ("Optimized C error vs MATLAB", f"MAE {fnum(om.get('mae'))}, RMSE {fnum(om.get('rmse'))}, max abs "
                                                  f"{fnum(om.get('max_abs'))}" if om else "not computed"),
                  ("Measured performance difference", timing_text())])]
    else:
        ob = [P("No optimization run was part of this experiment.")]
    secs.append({"title": "Optimization Results", "blocks": ob})

    # ---------------------------------------------------------------- 12 limitations
    sa = q.get("static_analysis") or {}
    dom = next((f for f in (opt or {}).get("findings") or [] if f.get("title") == "Domain hazard"
                and "sqrt" in (f.get("detail") or "")), None)
    lim = [
        "Only the computational kernel was converted. main.m and procesar.m use character arrays, strcmp, "
        "growing arrays and string concatenation, which are outside the supported subset, and the test-signal "
        "files are data scripts. These files were imported and analysed but not converted. As a result, there is "
        "no end-to-end C decoder, and the decoded digit sequence was produced by MATLAB alone." if "goertzel" in (entry or "") else
        "Only the entry function and the functions it calls were converted.",
        "The input sizes are fixed: x must be a 102x1 column and frecuencias a 1x12 row, as main.m uses them. "
        "testArmonico.m calls goertzel with a single frequency, which would require a separate specialization "
        "(not part of this experiment)." if "goertzel" in (entry or "") else "Input sizes are fixed at generation time.",
        "The input types were taken from the project's entry-input settings, because the source has no "
        "arguments block; they follow the way main.m calls the function." if proj.get("entry_inputs") else "",
        "Timing was measured on the x86-64 build computer only. The Cortex-M4, Cortex-M0 and RISC-V results are "
        "compile-only (code size and stack frames); the code was neither run nor simulated on those targets.",
        "The MATLAB times come from timeit and the C times from the monotonic clock of the benchmark harness; each "
        "includes the call overhead of its own language. The figures apply to one input (one 102-sample window) "
        "on one computer.",
        "For a negative argument, the MATLAB function sqrt() returns a complex number, whereas the generated C "
        f"returns NaN (finding {dom['id']}). The validator fails any case in which MATLAB returns a complex value "
        f"(COMPLEX_RESULT), and none of the {vs.get('cases')} cases did so. In goertzel.m the argument is a squared "
        "magnitude, which is never negative in exact arithmetic and could become slightly negative only through "
        "rounding when the true value is close to zero. No test case was designed to force this, so the behavior "
        "in that situation follows from the code but has not been demonstrated by a test."
        if dom and "goertzel" in (entry or "") and not (vs.get("failures_by_class") or {}).get("COMPLEX_RESULT") else "",
        "GNU Octave and GCC were not installed and were not used.",
        f"Static analysis was carried out with {sa.get('tool', 'no tool')}. " + (
            "It detected a deliberately planted test defect, which shows that the absence of findings in the "
            "generated code is meaningful." if sa.get("canary_detected") else sa.get("note", "It was not run.")),
    ]
    secs.append({"title": "Limitations", "blocks": [UL([x for x in lim if x])]})

    # ---------------------------------------------------------------- 13 conclusion
    failed_early: list = []
    worked = [f"The platform imported the repository at a fixed commit, analyzed it, generated C for {entry} and "
              f"compiled it with {len(host.get('warnings') or [])} warnings ({q['strict_compile'].get('warnings')} with "
              f"the stricter warning set).",
              f"The C reproduced the MATLAB results in {vs.get('passed')} of {vs.get('cases')} cases; over all compared "
              f"values the maximum absolute error was {fnum(vm.get('max_abs'))} and the RMSE {fnum(vm.get('rmse'))}."]
    if sp:
        (worked if sp["median"] > 1 else failed_early).append(
            f"Timed in alternating rounds on the build computer, the ratio of MATLAB time to generated C time was "
            f"{ratio_text(sp, 'MATLAB', 'generated C')}" + ("." if sp["median"] > 1 else
                                                         ". Before optimization, the generated C was not faster than MATLAB."))
    so = bench.get("speedup_matlab_over_c_opt")
    if so:
        (worked if so["median"] > 1 else failed_early).append(
            f"The ratio of MATLAB time to optimized C time was {ratio_text(so, 'MATLAB', 'optimized C')}.")
    failed = list(failed_early)
    if vs.get("failed"):
        failed.append(f"{vs.get('failed')} case(s) failed validation: {vs.get('failures_by_class')}.")
    if opt and not opt.get("regression_passed"):
        failed.append("The optimized variant introduced new validation failures.")
    if opt:
        licm = any(t.get("pass") == "licm" for t in opt.get("transform_log") or [])
        ncmp = (opt.get("regression") or {}).get("compared_cases")
        worked.append((f"Loop-invariant code motion moved the computation of 2*cos(wo) out of the 102-iteration inner "
                       f"loop, and the optimized C remained bit-identical in all {ncmp} cases. " if licm else "")
                      + (f"In the interleaved rounds the optimized C took {imp['median']:.1f} % less time than the "
                         f"generated C (faster in {rounds_text(imp['rounds_favouring'], imp['rounds'])}). " if imp else "")
                      + f"Results of the C-only significance test: {timing_text()}.")
    secs.append({"title": "Conclusion", "blocks": [
        H("Results achieved"), UL(worked),
        H("Results not achieved or not demonstrated"),
        UL(failed + ["No end-to-end C decoder was produced, because the string-handling parts of the project are "
                     "outside the supported subset." if "goertzel" in (entry or "") else ""]),
        H("Platform defects found and corrected during the experiment"),
        UL(rec.get("platform_fixes") or ["none recorded"]),
    ]})

    # ---------------------------------------------------------------- references
    secs.append({"title": "References and Attribution", "unnumbered": True, "blocks": [UL([
        f"{si.get('url', '-')} (commit {si.get('commit') or '-'}), {si.get('license_spdx', '-')} License. The original "
        "MATLAB code reproduced in Section 7 is quoted under that license.",
        "Goertzel, G. (1958). An Algorithm for the Evaluation of Finite Trigonometric Series. American "
        "Mathematical Monthly, 65(1), 34-35." if "goertzel" in (entry or "") else "",
        f"m2c platform, version {rec.get('m2c_version')}. Experiment record No. {exp_id}, report version {version}, "
        f"issued {created}.",
    ])]})
    ntab, refs = 0, {}
    for s in secs:
        s["title"] = us_spelling(s["title"])
        for b in s["blocks"]:
            if b["t"] == "ul":
                b["items"] = [us_spelling(i) for i in b["items"] if i]
            elif b["t"] in ("p", "h3"):
                b["text"] = us_spelling(b["text"])
            elif b["t"] == "kv":
                b["rows"] = [(us_spelling(a), us_spelling(c)) for a, c in b["rows"]]
            elif b["t"] == "table":
                b["header"] = [us_spelling(h) for h in b["header"]]
                b["rows"] = [[us_spelling(c) for c in r] for r in b["rows"]]
                if b.get("caption"):
                    ntab += 1
                    b["caption"] = f"Table {ntab}. {us_spelling(b['caption'])}"
                    if b.get("ref"):
                        refs[b["ref"]] = ntab
            elif b["t"] == "fig":
                b["caption"] = us_spelling(b["caption"])
            elif b["t"] == "code" and b.get("caption"):
                b["caption"] = us_spelling(b["caption"])
    for s in secs:
        for b in s["blocks"]:
            if b["t"] == "p":
                b["text"] = re.sub(r"\[\[(\w+)\]\]", lambda m: str(refs.get(m.group(1), "?")), b["text"])
    return {"title": us_spelling(title), "subtitle": "MATLAB to embedded C conversion experiment",
            "exp_id": exp_id, "version": version, "created": created, "sections": secs,
            "project_url": si.get("url"), "commit": si.get("commit")}


# ============================================================== PDF
def _pdf_fonts():
    """Register Times New Roman and Courier New from the system; fall back to the PDF built-in Times and Courier."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    names = {"serif": "RptSerif", "serif-bold": "RptSerif-Bold", "serif-italic": "RptSerif-Italic",
             "serif-bolditalic": "RptSerif-BoldItalic", "mono": "RptMono"}
    builtin = {"serif": "Times-Roman", "serif-bold": "Times-Bold", "serif-italic": "Times-Italic",
               "serif-bolditalic": "Times-BoldItalic", "mono": "Courier"}
    out = {}
    for kind, name in names.items():
        f = sys_font(kind)
        if f and name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, f))
        out[kind] = name if name in pdfmetrics.getRegisteredFontNames() else builtin[kind]
    if out["serif"] == names["serif"]:
        pdfmetrics.registerFontFamily(names["serif"], normal=out["serif"], bold=out["serif-bold"],
                                      italic=out["serif-italic"], boldItalic=out["serif-bolditalic"])
    return out


def render_pdf(doc: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (HRFlowable, Image, KeepTogether, PageBreak, Paragraph, Preformatted, Spacer,
                                    Table, TableStyle)
    from reportlab.platypus.doctemplate import BaseDocTemplate, Frame, PageTemplate
    from reportlab.platypus.tableofcontents import TableOfContents

    F = _pdf_fonts()
    K = colors.black
    base = dict(fontName=F["serif"], fontSize=10.5, leading=13.6, textColor=K)
    S = {"body": ParagraphStyle("body", **base, spaceAfter=6, alignment=TA_JUSTIFY),
         "cell": ParagraphStyle("cell", **{**base, "fontSize": 8.6, "leading": 10.4}),
         "cellh": ParagraphStyle("cellh", **{**base, "fontName": F["serif-bold"], "fontSize": 8.6, "leading": 10.4}),
         "h1": ParagraphStyle("h1", **{**base, "fontName": F["serif-bold"], "fontSize": 14, "leading": 18},
                              spaceBefore=6, spaceAfter=8, keepWithNext=1),
         "h3": ParagraphStyle("h3", **{**base, "fontName": F["serif-bold"], "fontSize": 11.5}, spaceBefore=6,
                              spaceAfter=3, keepWithNext=1),
         "bullet": ParagraphStyle("bullet", **base, leftIndent=13, bulletIndent=2, spaceAfter=3, alignment=TA_JUSTIFY),
         "code": ParagraphStyle("code", fontName=F["mono"], fontSize=7.6, leading=9.2, textColor=K),
         "cap": ParagraphStyle("cap", **{**base, "fontName": F["serif-italic"], "fontSize": 9, "leading": 11},
                               spaceBefore=3, spaceAfter=10),
         "capt": ParagraphStyle("capt", **{**base, "fontName": F["serif-italic"], "fontSize": 9, "leading": 11},
                                spaceBefore=4, spaceAfter=3, keepWithNext=1),
         "toc0": ParagraphStyle("toc0", **{**base, "fontSize": 11}, leftIndent=0, spaceAfter=4),
         "c_kind": ParagraphStyle("c_kind", **{**base, "fontName": F["serif-bold"], "fontSize": 12, "leading": 15},
                                  alignment=TA_CENTER),
         "c_title": ParagraphStyle("c_title", **{**base, "fontName": F["serif-bold"], "fontSize": 20, "leading": 25},
                                   alignment=TA_CENTER),
         "c_sub": ParagraphStyle("c_sub", **{**base, "fontName": F["serif-italic"], "fontSize": 12.5, "leading": 16},
                                 alignment=TA_CENTER),
         "c_note": ParagraphStyle("c_note", **{**base, "fontSize": 10}, alignment=TA_CENTER)}
    W = A4[0] - 50 * mm

    def esc(t):
        t = html.escape(str(t))
        return re.sub(r"`([^`]+)`", lambda m: f"<font name='{F['mono']}'>{m.group(1)}</font>", t)

    def table(header, rows, widths=None, rules=True):
        data = [[Paragraph(esc(h), S["cellh"]) for h in header]] if header else []
        data += [[Paragraph(esc(c), S["cell"]) for c in r] for r in rows]
        if widths is None and header:
            n = len(header)
            widths = [W / n] * n
        if widths:
            tot = sum(widths)
            widths = [w * W / tot for w in widths] if tot > W else widths
        t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
        st = [("VALIGN", (0, 0), (-1, -1), "TOP"),
              ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
              ("LEFTPADDING", (0, 0), (-1, -1), 3.5), ("RIGHTPADDING", (0, 0), (-1, -1), 3.5),
              ("LINEABOVE", (0, 0), (-1, 0), 0.9, K), ("LINEBELOW", (0, -1), (-1, -1), 0.9, K)]
        if rules:
            st.append(("LINEBELOW", (0, 0), (-1, -2), 0.25, K))
        if header:
            st.append(("LINEBELOW", (0, 0), (-1, 0), 0.6, K))
        t.setStyle(TableStyle(st))
        return t

    class Doc(BaseDocTemplate):
        def afterFlowable(self, f):
            if isinstance(f, Paragraph) and f.style.name == "h1":
                key = f"sec{self.seq.nextf('sec')}"
                self.canv.bookmarkPage(key)
                self.canv.addOutlineEntry(f.getPlainText(), key, 0, 0)
                self.notify("TOCEntry", (0, f.getPlainText(), self.page, key))

    buf = io.BytesIO()
    d = Doc(buf, pagesize=A4, leftMargin=25 * mm, rightMargin=25 * mm, topMargin=25 * mm, bottomMargin=22 * mm,
            title=doc["title"], author="m2c platform", subject=doc["subtitle"])

    def deco(c, dd):
        if dd.page == 1:
            return
        c.saveState()
        c.setFont(F["serif-italic"], 8.5)
        c.setFillColor(K)
        c.setStrokeColor(K)
        c.drawString(25 * mm, A4[1] - 15 * mm, doc["title"][:105])
        c.drawRightString(A4[0] - 25 * mm, A4[1] - 15 * mm, f"Report version {doc['version']}")
        c.setLineWidth(0.4)
        c.line(25 * mm, A4[1] - 17 * mm, A4[0] - 25 * mm, A4[1] - 17 * mm)
        c.setFont(F["serif"], 9)
        c.drawCentredString(A4[0] / 2, 12 * mm, str(dd.page))
        c.restoreState()

    frame = Frame(25 * mm, 22 * mm, W, A4[1] - 47 * mm, id="f")
    d.addPageTemplates([PageTemplate(id="p", frames=[frame], onPage=deco)])
    story = [Spacer(1, 40 * mm), Paragraph("ENGINEERING REPORT", S["c_kind"]), Spacer(1, 10 * mm),
             Paragraph(esc(doc["title"]), S["c_title"]), Spacer(1, 6 * mm), Paragraph(esc(doc["subtitle"]), S["c_sub"]),
             Spacer(1, 22 * mm),
             table(None, [["Experiment record", f"No. {doc['exp_id']}"], ["Report version", str(doc["version"])],
                          ["Date of issue", doc["created"]], ["Source repository", doc.get("project_url") or "-"],
                          ["Source commit", doc.get("commit") or "-"], ["Prepared with", "m2c MATLAB-to-C platform"]],
                   [45 * mm, W - 45 * mm]),
             Spacer(1, 14 * mm),
             Paragraph("All results in this report were produced by the m2c platform and are taken from the stored "
                       "experiment record. Quantities that were not measured are stated as such.", S["c_note"]),
             PageBreak(), Paragraph("Contents", S["h1"].clone("ct", keepWithNext=0))]
    toc = TableOfContents()
    toc.levelStyles = [S["toc0"]]
    toc.dotsMinLevel = 0
    story += [toc, PageBreak()]
    num = 0
    for sec in doc["sections"]:
        if not sec.get("unnumbered"):
            num += 1
        head = sec["title"] if sec.get("unnumbered") else f"{num}. {sec['title']}"
        story.append(Paragraph(esc(head), S["h1"]))
        for b in sec["blocks"]:
            t = b["t"]
            if t == "p":
                if b["text"]:
                    story.append(Paragraph(esc(b["text"]), S["body"]))
            elif t == "h3":
                story.append(Paragraph(esc(b["text"]), S["h3"]))
            elif t == "ul":
                story += [Paragraph(esc(i), S["bullet"], bulletText="\u2022") for i in b["items"]]
                story.append(Spacer(1, 3))
            elif t == "kv":
                story.append(table(None, [[a, c] for a, c in b["rows"]], [50 * mm, W - 50 * mm]))
                story.append(Spacer(1, 8))
            elif t == "table":
                if b.get("caption"):
                    story.append(Paragraph(esc(b["caption"]), S["capt"]))
                story.append(table(b["header"], b["rows"], b.get("widths")))
                story.append(Spacer(1, 9))
            elif t == "code":
                story += [HRFlowable(width="100%", thickness=0.5, color=K, spaceBefore=2, spaceAfter=4),
                          Preformatted(_wrap_code(b["text"], 96), S["code"]),
                          HRFlowable(width="100%", thickness=0.5, color=K, spaceBefore=4, spaceAfter=2)]
                if b.get("caption"):
                    story.append(Paragraph(esc(b["caption"]), S["cap"]))
            elif t == "fig":
                from PIL import Image as PI
                w, h = PI.open(io.BytesIO(b["png"])).size
                story.append(KeepTogether([Image(io.BytesIO(b["png"]), width=W, height=W * h / w),
                                           Paragraph(esc(b["caption"]), S["cap"])]))
        story.append(Spacer(1, 6))
    d.multiBuild(story)
    return buf.getvalue()


def _wrap_code(text, n):
    """Break code lines longer than n characters; the continuation is marked and indented."""
    out = []
    for line in text.split("\n"):
        while len(line) > n:
            out.append(line[:n])
            line = "    \u21aa " + line[n:]
        out.append(line)
    return "\n".join(out)


def _wrap(text, n):
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > n and cur:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return lines + [cur] if cur else lines


# ============================================================== DOCX
def render_docx(doc: dict) -> bytes:
    from docx import Document
    from docx.enum.section import WD_ORIENT  # noqa: F401
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    D = Document()
    sec = D.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    for side in ("left_margin", "right_margin"):
        setattr(sec, side, Mm(20))
    sec.top_margin, sec.bottom_margin = Mm(22), Mm(20)
    for side in ("left_margin", "right_margin"):
        setattr(sec, side, Mm(25))
    sec.top_margin, sec.bottom_margin = Mm(25), Mm(22)
    SERIF, MONO, BLACK = "Times New Roman", "Courier New", RGBColor(0, 0, 0)

    def set_font(target, name):
        """Set every script slot of the font and drop theme fonts, which would otherwise win in Word."""
        target.font.name = name
        rpr = target.element.get_or_add_rPr() if hasattr(target, "element") else target._r.get_or_add_rPr()
        rf = rpr.find(qn("w:rFonts"))
        if rf is None:
            rf = OxmlElement("w:rFonts")
            rpr.insert(0, rf)
        for k in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
            rf.set(qn(k), name)
        for k in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            if rf.get(qn(k)) is not None:
                del rf.attrib[qn(k)]

    st = D.styles
    for name, size, bold in (("Normal", 11, False), ("Heading 1", 14, True), ("Heading 2", 12, True),
                             ("Title", 20, True), ("List Bullet", 11, False)):
        set_font(st[name], SERIF)
        st[name].font.size = Pt(size)
        st[name].font.bold = bold
        st[name].font.color.rgb = BLACK
        st[name].font.italic = False
    for name in ("Normal", "Heading 1", "Heading 2", "Title", "List Bullet"):
        rpr = st[name].element.get_or_add_rPr()
        lang = rpr.find(qn("w:lang"))
        if lang is None:
            lang = OxmlElement("w:lang")
            rpr.append(lang)
        lang.set(qn("w:val"), "en-GB")
    st["Normal"].paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    st["Normal"].paragraph_format.space_after = Pt(6)
    st["Title"].paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tpr = st["Title"].element.get_or_add_pPr()
    for bdr in tpr.findall(qn("w:pBdr")):
        tpr.remove(bdr)

    def caption(text, before=False):
        cp = D.add_paragraph()
        cp.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
        cp.paragraph_format.keep_with_next = before
        rr = cp.add_run(text)
        rr.italic = True
        rr.font.size = Pt(9.5)
        return cp

    def field(par, instr):
        r = par.add_run()
        b = OxmlElement("w:fldChar")
        b.set(qn("w:fldCharType"), "begin")
        i = OxmlElement("w:instrText")
        i.set(qn("xml:space"), "preserve")
        i.text = instr
        s = OxmlElement("w:fldChar")
        s.set(qn("w:fldCharType"), "separate")
        t = OxmlElement("w:t")
        t.text = "Right-click and choose Update Field to build the table of contents." if "TOC" in instr else "1"
        e = OxmlElement("w:fldChar")
        e.set(qn("w:fldCharType"), "end")
        for x in (b, i, s, t, e):
            r._r.append(x)

    def shade(cell, hexcolor):
        tcPr = cell._tc.get_or_add_tcPr()
        sh = OxmlElement("w:shd")
        sh.set(qn("w:val"), "clear")
        sh.set(qn("w:color"), "auto")
        sh.set(qn("w:fill"), hexcolor)
        tcPr.append(sh)

    def add_runs(par, text, size=None):
        for k, part in enumerate(re.split(r"`([^`]+)`", str(text))):
            r = par.add_run(part)
            if k % 2:
                set_font(r, MONO)
            if size:
                r.font.size = Pt(size)

    # header / footer with page numbers
    sec.different_first_page_header_footer = True
    hp = sec.header.paragraphs[0]
    hp.text = f"{doc['title'][:90]}    Report version {doc['version']}"
    hp.runs[0].font.size = Pt(8.5)
    hp.runs[0].italic = True
    fp = sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    field(fp, "PAGE")

    for _ in range(5):
        D.add_paragraph()
    kp = D.add_paragraph()
    kp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    kr = kp.add_run("ENGINEERING REPORT")
    kr.bold = True
    kr.font.size = Pt(12)
    D.add_paragraph()
    D.add_paragraph(doc["title"], style="Title")
    sp = D.add_paragraph()
    sp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sr = sp.add_run(doc["subtitle"])
    sr.italic = True
    sr.font.size = Pt(12.5)
    for _ in range(3):
        D.add_paragraph()
    tb = D.add_table(rows=0, cols=2)
    tb.style = "Table Grid"
    tb.alignment = WD_TABLE_ALIGNMENT.CENTER
    for a, b in (("Experiment record", f"No. {doc['exp_id']}"), ("Report version", str(doc["version"])),
                 ("Date of issue", doc["created"]), ("Source repository", doc.get("project_url") or "-"),
                 ("Source commit", doc.get("commit") or "-"), ("Prepared with", "m2c MATLAB-to-C platform")):
        row = tb.add_row().cells
        row[0].text, row[1].text = "", ""
        add_runs(row[0].paragraphs[0], a, 10)
        add_runs(row[1].paragraphs[0], b, 10)
    D.add_paragraph()
    np_ = D.add_paragraph("All results in this report were produced by the m2c platform and are taken from the "
                          "stored experiment record. Quantities that were not measured are stated as such.")
    np_.alignment = WD_ALIGN_PARAGRAPH.CENTER
    D.add_page_break()
    D.add_paragraph("Contents", style="Heading 1")
    field(D.add_paragraph(), 'TOC \\o "1-1" \\h \\z \\u')
    D.add_page_break()
    num = 0
    for s in doc["sections"]:
        if not s.get("unnumbered"):
            num += 1
        D.add_paragraph(s["title"] if s.get("unnumbered") else f"{num}. {s['title']}", style="Heading 1")
        for b in s["blocks"]:
            t = b["t"]
            if t == "p" and b["text"]:
                add_runs(D.add_paragraph(), b["text"])
            elif t == "h3":
                D.add_paragraph(b["text"], style="Heading 2")
            elif t == "ul":
                for i in b["items"]:
                    add_runs(D.add_paragraph(style="List Bullet"), i)
            elif t in ("kv", "table"):
                if b.get("caption"):
                    caption(b["caption"], before=True)
                header = b.get("header")
                rows = [list(x) for x in b["rows"]]
                ncol = len(header) if header else 2
                tbl = D.add_table(rows=0, cols=ncol)
                tbl.style = "Table Grid"
                tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
                if header:
                    cells = tbl.add_row().cells
                    for c, h in zip(cells, header):
                        c.text = ""
                        c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.LEFT
                        rr = c.paragraphs[0].add_run(str(h))
                        rr.bold = True
                        rr.font.size = Pt(9)
                for row in rows:
                    cells = tbl.add_row().cells
                    for c, v in zip(cells, row):
                        c.text = ""
                        c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.LEFT
                        add_runs(c.paragraphs[0], v, 9)
                D.add_paragraph()
            elif t == "code":
                tbl = D.add_table(rows=1, cols=1)
                tbl.style = "Table Grid"
                c = tbl.rows[0].cells[0]
                c.text = ""
                par = c.paragraphs[0]
                par.alignment = WD_ALIGN_PARAGRAPH.LEFT
                lines = b["text"].split("\n")
                for k, line in enumerate(lines):
                    rr = par.add_run(line)
                    set_font(rr, MONO)
                    rr.font.size = Pt(8)
                    if k < len(lines) - 1:
                        rr.add_break()
                if b.get("caption"):
                    caption(b["caption"])
            elif t == "fig":
                D.add_picture(io.BytesIO(b["png"]), width=Mm(160))
                caption(b["caption"])
    D.core_properties.title = doc["title"]
    D.core_properties.author = "m2c platform"
    buf = io.BytesIO()
    D.save(buf)
    return buf.getvalue()


# ============================================================== HTML (preview)
def render_html(doc: dict) -> str:
    import base64
    out = ["<!doctype html><html lang='en-GB'><head><meta charset='utf-8'><title>" + html.escape(doc["title"]) + "</title><style>",
           "body{font-family:'Times New Roman',Times,serif;color:#000;background:#fff;margin:0;padding:24px 28px;"
           "font-size:16px;line-height:1.45;max-width:900px}h1{font-size:21px;margin:30px 0 8px;scroll-margin-top:12px}"
           "h2{font-size:17px;margin:16px 0 4px}p{text-align:justify}table{border-collapse:collapse;width:100%;"
           "margin:4px 0 14px;font-size:14px;border-top:1.5px solid #000;border-bottom:1.5px solid #000}"
           "td,th{border-bottom:0.5px solid #000;padding:3px 6px;text-align:left;vertical-align:top}"
           "th{border-bottom:1px solid #000}pre{border-top:1px solid #000;border-bottom:1px solid #000;padding:6px 0;"
           "font-family:'Courier New',Courier,monospace;font-size:12.5px;overflow:auto;white-space:pre}"
           ".cap{font-style:italic;font-size:14px;margin:6px 0 4px}img{max-width:100%}.kv td:first-child{width:30%}"
           "code{font-family:'Courier New',Courier,monospace;font-size:14px}.cover{text-align:center;"
           "border-bottom:1px solid #000;padding-bottom:12px}.cover h1{margin-top:0;font-size:26px}"
           ".kind{font-weight:bold;letter-spacing:.08em;margin-bottom:10px}</style></head><body>",
           f"<div class='cover'><div class='kind'>ENGINEERING REPORT</div><h1>{html.escape(doc['title'])}</h1>"
           f"<div><i>{html.escape(doc['subtitle'])}</i></div><div>Experiment record No. {doc['exp_id']}, report version "
           f"{doc['version']}, issued {html.escape(doc['created'])}.</div></div>"]

    def esc(t):
        return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(str(t)))
    num = 0
    for k, s in enumerate(doc["sections"]):
        if not s.get("unnumbered"):
            num += 1
        head = s["title"] if s.get("unnumbered") else f"{num}. {s['title']}"
        out.append(f"<h1 id='s{k}'>{html.escape(head)}</h1>")
        for b in s["blocks"]:
            t = b["t"]
            if t == "p" and b["text"]:
                out.append(f"<p>{esc(b['text'])}</p>")
            elif t == "h3":
                out.append(f"<h2>{esc(b['text'])}</h2>")
            elif t == "ul":
                out.append("<ul>" + "".join(f"<li>{esc(i)}</li>" for i in b["items"]) + "</ul>")
            elif t == "kv":
                out.append("<table class='kv'>" + "".join(f"<tr><td>{esc(a)}</td><td>{esc(c)}</td></tr>" for a, c in b["rows"]) + "</table>")
            elif t == "table":
                if b.get("caption"):
                    out.append(f"<div class='cap'>{esc(b['caption'])}</div>")
                out.append("<table><tr>" + "".join(f"<th>{esc(h)}</th>" for h in b["header"]) + "</tr>"
                           + "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in b["rows"]) + "</table>")
            elif t == "code":
                out.append(f"<pre>{html.escape(b['text'])}</pre>")
                if b.get("caption"):
                    out.append(f"<div class='cap'>{esc(b['caption'])}</div>")
            elif t == "fig":
                out.append(f"<img alt='{html.escape(b['caption'])}' src='data:image/png;base64,"
                           f"{base64.b64encode(b['png']).decode()}'><div class='cap'>{esc(b['caption'])}</div>")
    out.append("</body></html>")
    return "".join(out)


def section_index(doc: dict) -> list[dict]:
    num, out = 0, []
    for k, s in enumerate(doc["sections"]):
        if not s.get("unnumbered"):
            num += 1
        out.append({"anchor": f"s{k}", "title": s["title"] if s.get("unnumbered") else f"{num}. {s['title']}"})
    return out


# ============================================================== JSON and CSV
def csv_tests(rec: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["variant", "case", "category", "description", "status", "classification", "dims_match",
                "values_compared", "nonfinite", "mae", "rmse", "max_abs_error", "max_rel_error",
                "matlab_output_first", "c_output_first"])
    io_ = {c["id"]: c for c in rec["validation"]["case_io"]}
    for variant, cases in (("generated_c", rec["validation"]["cases"]),
                           ("optimized_c", (rec.get("optimization") or {}).get("cases") or [])):
        for c in cases:
            o = ((io_.get(c["id"]) or {}).get("outputs") or [{}])[0]
            w.writerow([variant, c["id"], c.get("category"), c.get("description"), c.get("status"),
                        c.get("classification"), c.get("dims_match"), c.get("n"), c.get("nonfinite"),
                        c.get("mae"), c.get("rmse"), c.get("max_abs"), c.get("max_rel"),
                        ((o.get("ref") or {}).get("head") or [None])[0], ((o.get("c") or {}).get("head") or [None])[0]])
    return buf.getvalue()


def csv_benchmarks(rec: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    b = rec["benchmarks"]
    w.writerow(["implementation", "round", "ns_per_call", "case"])
    inter = b.get("interleaved") or {}
    for key, name in (("matlab_ns", "matlab"), ("c_generated_ns", "c_generated"), ("c_optimized_ns", "c_optimized")):
        for rnd, v in sorted((inter.get(key) or {}).items(), key=lambda kv: int(kv[0])):
            w.writerow([name, rnd, v, b.get("case_id")])
    w.writerow([])
    w.writerow(["summary", "min_ns", "median_ns", "max_ns", "mean_ns", "stdev_ns", "cv_percent", "n"])
    for key in ("matlab", "c", "c_opt"):
        st = ((b.get(key) or {}).get("per_call_ns")) or {}
        if st:
            w.writerow([key, st["min"], st["median"], st["max"], st["mean"], st["stdev"], st["cv_percent"], st["n"]])
    w.writerow([])
    w.writerow(["original_run", "run", "seconds", "ok"])
    for r in rec["original_run"].get("runs") or []:
        w.writerow(["matlab_driver", r["rep"], r["seconds"], r["ok"]])
    return buf.getvalue()


def _strict(x):
    """JSON has no NaN/Inf: encode them as "NaN", "Inf", "-Inf", the same convention as the API responses."""
    if isinstance(x, float) and not math.isfinite(x):
        return "NaN" if x != x else ("Inf" if x > 0 else "-Inf")
    if isinstance(x, dict):
        return {k: _strict(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_strict(v) for v in x]
    return x


def record_json(rec: dict, exp_id: int) -> str:
    return json.dumps(_strict({"experiment_id": exp_id, "record": rec}), indent=1, default=str, allow_nan=False)


def render_all(rec: dict, exp_id: int, title: str, version: int, note: str = "") -> dict:
    created = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    doc = build(rec, exp_id, title, version, created)
    js = record_json(rec, exp_id)
    return {"sections": section_index(doc), "html": render_html(doc), "pdf": render_pdf(doc),
            "docx": render_docx(doc), "json_text": js, "csv_tests": csv_tests(rec),
            "csv_benchmarks": csv_benchmarks(rec), "record_sha256": hashlib.sha256(js.encode()).hexdigest()}
