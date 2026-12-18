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
BLUE = (8, 100, 232)
INK = (11, 22, 48)
GREY = (92, 102, 124)
LIGHT = (213, 219, 232)
YELLOWISH = (245, 255, 0)
OK_GREEN = (22, 128, 61)
FAIL_RED = (190, 38, 38)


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
        return f"{ns / 1e3:.3f} us"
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


def status_word(s):
    return {"pass": "PASS", "fail": "FAIL", "not_validated": "NOT COMPARED"}.get(s, (s or "-").upper())


# ============================================================== charts (PNG, from measured values)
def _font(size, bold=False, mono=False):
    from PIL import ImageFont
    name = "IBMPlexMono-Regular.ttf" if mono else ("IBMPlexSans-SemiBold.ttf" if bold else "IBMPlexSans-Regular.ttf")
    return ImageFont.truetype(os.path.join(FONT_DIR, name), size)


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
        d.rectangle((x0, y + 20, X(md), y + 80), fill=BLUE if i else (60, 60, 60))
        d.line((X(mn), y + 50, X(mx), y + 50), fill=INK, width=4)
        for v in (mn, mx):
            d.line((X(v), y + 34, X(v), y + 66), fill=INK, width=4)
        d.text((X(mx) + 16, y + 28), f"median {ftime_ns(md)}", font=_font(26), fill=INK)
    yb = 120 + len(rows) * 150
    d.line((x0, yb, x1, yb), fill=GREY, width=2)
    e = math.log10(lo)
    while e <= math.log10(hi) + 1e-9:
        xv = X(10 ** e)
        d.line((xv, yb, xv, yb + 12), fill=GREY, width=2)
        v = 10 ** e
        lab = f"{v / 1e9:g} s" if v >= 1e9 else f"{v / 1e6:g} ms" if v >= 1e6 else f"{v / 1e3:g} us" if v >= 1e3 else f"{v:g} ns"
        d.text((xv - 30, yb + 16), lab, font=_font(22), fill=GREY)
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
        d.line((x0, yv, x1, yv), fill=(236, 239, 245), width=2)
        d.text((40, yv - 14), "0 (exact)" if k == 0 else f"1e{int(round(e))}", font=_font(22), fill=GREY)
    if abs_tol:
        yt = Y(abs_tol)
        d.line((x0, yt, x1, yt), fill=(220, 150, 0), width=3)
        d.text((x0 + 10, yt - 34), f"absolute tolerance {fnum(abs_tol)}", font=_font(22), fill=(160, 100, 0))
    for i, v, st, cat in pts:
        x = x0 + i / n * (x1 - x0)
        y = Y(v if v > 0 else lo_axis)
        col = OK_GREEN if st == "pass" else FAIL_RED if st == "fail" else GREY
        d.ellipse((x - 6, y - 6, x + 6, y + 6), fill=col)
    d.line((x0, y1, x1, y1), fill=GREY, width=2)
    d.text((x0, y1 + 20), "test case (suite order)", font=_font(22), fill=GREY)
    d.ellipse((x1 - 420, y1 + 30, x1 - 408, y1 + 42), fill=OK_GREEN)
    d.text((x1 - 400, y1 + 22), "pass", font=_font(22), fill=GREY)
    d.ellipse((x1 - 300, y1 + 30, x1 - 288, y1 + 42), fill=FAIL_RED)
    d.text((x1 - 280, y1 + 22), "fail", font=_font(22), fill=GREY)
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
        d.rectangle((x0, y + 10, x0 + a / mx * (x1 - x0), y + 44), fill=(60, 60, 60))
        d.text((x0 + a / mx * (x1 - x0) + 12, y + 10), f"{a} generated", font=_font(22), fill=INK)
        if b is not None:
            d.rectangle((x0, y + 52, x0 + b / mx * (x1 - x0), y + 86), fill=BLUE)
            d.text((x0 + b / mx * (x1 - x0) + 12, y + 54), f"{b} optimized", font=_font(22), fill=INK)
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
        stride = f", every {k}{suf} window that main.m processes"
    return (f"{len(wins)} 102-sample windows from {len(starts)} recorded signals{stride}, each checked at the "
            f"{' and '.join(f'{x}-band' for x in sorted(bands, reverse=True))} frequencies; a sample, not every window")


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
            parts.append(f"optimization run #{opt['id']}: {ocmp.get('verdict')} (median change {ocmp.get('change_percent')} %, "
                         f"round-to-round spread {fnum(ocmp.get('noise_percent'))} %, {ocmp.get('rounds')} rounds)")
        if cmp:
            parts.append(f"this experiment's re-measurement: {cmp.get('verdict')} (median change {cmp.get('change_percent')} %, "
                         f"spread {fnum(cmp.get('noise_percent'))} %, {cmp.get('rounds')} rounds)")
        return "; ".join(parts) or "not measured"
    def ratio_text(r, a, b):
        """'MATLAB time / C time' style ratio from interleaved rounds, with who was faster in how many rounds."""
        if not r:
            return "not measured"
        txt = f"{r['median']:.2f}x (median of {r['rounds']} rounds, range {r['min_round']:.2f}-{r['max_round']:.2f})"
        return txt + f"; {b} was faster in {r['rounds_favouring']} of {r['rounds']} rounds"
    bit_identical = vm.get("max_abs") == 0 and not vm.get("nonfinite_mismatches") and vm.get("elements_compared")
    applied = [p for p in (opt or {}).get("options") or []
               if any(t.get("pass") == p for t in (opt or {}).get("transform_log") or [])]
    unused = [p for p in (opt or {}).get("options") or [] if p not in applied]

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
    facts = [
        f"Project: {si.get('url', proj['name'])} at commit {(si.get('commit') or 'unknown')[:12]} "
        f"({si.get('license_spdx', 'licence not recorded')} licence).",
        f"Converted function: {entry}, from {', '.join(rec['analysis']['security'].get('program_files') or [])}. "
        f"The platform generated {len([f for f in cv['files'] if f.endswith(('.c', '.h'))])} C/header files; "
        f"host compilation: {'succeeded' if host.get('ok') else 'failed'}, {len(host.get('warnings') or [])} warnings.",
        f"Original project, unconverted, run in MATLAB {orun.get('matlab_version') or ''}: "
        + (f"driver '{orun['driver']}' completed and printed {orun['output'].strip()!r}. This decoded output comes from "
           f"the original MATLAB code; the driver was not converted, and no C program produced it."
           if orun.get("output") else f"{orun.get('error') or 'not run'}."),
        f"Validation against {ENGINE.get(ref.get('engine'), 'the reference')} {ref.get('version') or ''}: {vs.get('status', '-').replace('_', ' ')}, "
        f"{validated_n}/{vs.get('cases')} cases passed; over {vm.get('elements_compared')} compared values MAE "
        f"{fnum(vm.get('mae'))}, RMSE {fnum(vm.get('rmse'))}, maximum absolute error {fnum(vm.get('max_abs'))}"
        + (" - every output value, including the non-finite ones, is bit-for-bit identical to MATLAB's."
           if bit_identical else f" (case {vm.get('max_abs_case')})."),
    ]
    rs = next((m for m in va.get("metrics_by_category") or [] if m["category"] == "real_signal"), None)
    rw = real_windows(va)
    if rs:
        facts.append(f"On {rs['cases']} real-signal cases ({rw}): {rs['passed']}/{rs['cases']} "
                     f"passed, MAE {fnum(rs.get('mae'))}, RMSE {fnum(rs.get('rmse'))}, maximum absolute error "
                     f"{fnum(rs.get('max_abs'))}, maximum relative error {fnum(rs.get('max_rel'))}.")
    if vs.get("failed"):
        facts.append(f"{vs.get('failed')} case(s) failed: {', '.join(f'{k} {v}' for k, v in (vs.get('failures_by_class') or {}).items())}; "
                     "see section 9 for each one.")
    if sp:
        facts.append(f"Time per call on the same input, MATLAB and C timed in alternating rounds in one session: "
                     f"MATLAB median {ftime_ns(bench['matlab']['per_call_ns']['median'])}, generated C "
                     f"{ftime_ns(bench['c']['per_call_ns']['median'])}"
                     + (f", optimized C {ftime_ns(bench['c_opt']['per_call_ns']['median'])}" if (bench.get('c_opt') or {}).get('per_call_ns') else "")
                     + f". MATLAB time / generated C time: {ratio_text(sp, 'MATLAB', 'generated C')}"
                     + (f". MATLAB time / optimized C time: {ratio_text(bench.get('speedup_matlab_over_c_opt'), 'MATLAB', 'optimized C')}"
                        if bench.get('speedup_matlab_over_c_opt') else "")
                     + ". Measured on the build host, not on embedded hardware.")
    if opt:
        reg = opt.get("regression") or {}
        facts.append(f"Optimization ({opt_options_text()}): regression "
                     f"{'passed' if opt.get('regression_passed') else 'shows new failures'}, "
                     f"{reg.get('bit_identical_cases')}/{reg.get('compared_cases')} cases bit-identical to the "
                     f"unoptimized C. Optimized C median {ftime_ns((bench.get('c_opt') or {}).get('per_call_ns', {}).get('median'))} "
                     f"against {ftime_ns(bench['c']['per_call_ns'].get('median'))}"
                     + (f" ({imp['median']:.1f} % lower, median of per-round changes; faster in {imp['rounds_favouring']} of "
                        f"{imp['rounds']} rounds)" if imp else "") + f". C-only significance rule: {timing_text()}.")
    secs.append({"title": "Executive Summary", "blocks": [
        P(f"This report records a complete experiment on a real MATLAB project from GitHub, carried out with the m2c "
          f"MATLAB-to-embedded-C platform (version {rec.get('m2c_version')}). The objective was to find out whether "
          f"the platform converts the project's algorithm into C that reproduces MATLAB's results, and what "
          f"performance difference can be measured. Every value below was produced by the platform's own "
          f"workflow and stored in experiment record #{exp_id}; nothing is estimated unless it says so."),
        UL(facts)]})

    # ---------------------------------------------------------------- 2 capability overview
    reg = (opt or {}).get("regression") or {}
    fpc = "-ffp-contract=off" in (host.get("command") or [])
    targets = [t for t in (mem.get("object_sizes") or {}) if t != "host"]
    yes, no, part = "Yes", "No", "Partly"
    cap = [
        ["Import of a MATLAB project from GitHub", yes,
         f"{si.get('url', '-')} at commit {(si.get('commit') or '-')[:12]}, licence recorded"] if si.get("url") else None,
        ["Analysis of the MATLAB source", yes, f"{len(proj['files'])} files analysed; program reached from {entry}: "
                                                f"{', '.join(an['security'].get('program_files') or [])} (section 5)"],
        ["C generation", yes, f"{len([f for f in cv['files'] if f.endswith(('.c', '.h'))])} C/header files from the "
                              "deterministic generator (section 6)"],
        ["AI-assisted conversion", "Not exercised", "no AI model was used in this experiment; the platform's AI notes "
                                                    "are advisory and never write the C"],
        ["Compilation", yes if host.get("ok") else no, f"{env.get('compiler_kind') or 'C compiler'}, "
                                                       f"{len(host.get('warnings') or [])} warnings (section 8)"],
        ["Numerical validation against MATLAB", yes if vs.get("passed") == vs.get("cases") else part,
         f"{vs.get('passed')}/{vs.get('cases')} cases passed, maximum absolute error {fnum(vm.get('max_abs'))} (section 9)"],
        ["Validation on real recorded signals", yes if rs and rs["passed"] == rs["cases"] else part,
         f"{rs['passed']}/{rs['cases']} cases: {rw}"] if rs else None,
        ["Bit-identical results", yes + (", with -ffp-contract=off" if fpc else ""),
         "depends on disabling floating-point contraction; with the compiler's default (fused multiply-add) the "
         "results differed from MATLAB in an earlier run (section 14)"
         if fpc and any("FMA" in x for x in rec.get("platform_fixes") or []) else
         "compiled with floating-point contraction disabled" if fpc else "see section 9"] if bit_identical else None,
        ["Performance benchmarking", yes if sp else no,
         f"MATLAB and C in {sp.get('rounds')} alternating rounds, build host only (section 10)" if sp else "not measured"],
        ["Code optimization", yes if applied else no,
         f"{opt_options_text()}; {reg.get('bit_identical_cases')}/{reg.get('compared_cases')} cases bit-identical "
         "(section 12)" if opt else "not run"],
        ["Memory analysis", yes, f"object sizes for {', '.join(['host'] + targets)}; stack frames from assembly; "
                                 f"{'no' if not q.get('dynamic_allocation') else 'some'} heap allocation (section 11)"],
        ["Execution on a microcontroller", no, f"{', '.join(targets) or 'embedded targets'}: compile-only; nothing ran "
                                               "on, or was simulated for, them"],
        ["Conversion of the complete project", no if "goertzel" in (entry or "") else part,
         "only the goertzel kernel; the driver and decision code use strings, outside the supported subset "
         "(section 13)" if "goertzel" in (entry or "") else "entry function and its callees only"],
    ]
    secs.append({"title": "Capabilities Demonstrated", "blocks": [
        P("What this experiment shows about the platform, and what it does not. Each row points to the section "
          "holding the evidence."),
        T(["Capability", "Demonstrated", "Evidence"], [r for r in cap if r],
          widths=[48 * 2.835, 30 * 2.835, 86 * 2.835], caption="Capabilities demonstrated by this experiment")]})

    # ---------------------------------------------------------------- 3 original project
    files_tbl = [[f["name"], "script" if f.get("is_script") else "function file" if f["kind"] == "matlab" else f["kind"],
                  f["lines"] or "-", f["bytes"], f["sha256"][:12]] for f in proj["files"]]
    secs.append({"title": "Original MATLAB Project", "blocks": [
        KV([("Repository", si.get("url", "-")), ("Commit SHA", si.get("commit") or "-"),
            ("Requested ref", si.get("ref", "-")), ("Licence", f"{si.get('license_spdx', '-')} ({si.get('license_file') or 'no licence file'})"),
            ("Imported", si.get("imported_at", "-")), ("Files imported", str(len(si.get("files") or proj["files"]))),
            ("Files skipped", str(len(si.get("skipped") or [])))]),
        P("The repository implements a DTMF (dual-tone multi-frequency) receiver: main.m loads a recorded test "
          "signal, slides a 102-sample window over it with 50 % overlap, uses goertzel.m to measure the signal "
          "energy at the eight DTMF tones (each with +/-1.5 % variants), applies five detection tests and decodes "
          "the digits." if "goertzel" in (entry or "") else proj.get("description") or ""),
        T(["File", "Kind", "Lines", "Bytes", "SHA-256 (first 12)"], files_tbl, caption="Project files as imported"),
        P("Dependencies: the project uses only core MATLAB functions (no toolboxes). The converted program "
          f"reaches {', '.join(rec['analysis']['security'].get('program_files') or [])} only; the other files "
          "are the driver script, test-signal data scripts and decision functions that use strings."),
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
    diag_rows = [[d["severity"], d["code"], f"{d.get('file')}:{d.get('line')}", d["message"][:150]]
                 for d in an.get("diagnostics") or [] if d["severity"] != "info" or d["code"] in ("I_PREALLOC_IDIOM",)]
    secs.append({"title": "Algorithm Analysis", "blocks": [
        P(an.get("summary") or ""),
        KV([("Entry function", entry), ("Inputs", ins), ("Outputs", outs),
            ("Input types from", "project entry-input settings (the source has no arguments block)"
             if proj.get("entry_inputs") else "the arguments block"),
            ("Feasibility", f"{an.get('status', '').replace('_', ' ')}: {(an.get('feasibility') or {}).get('summary', '')}"),
            ("Loops", f"{len(fn.get('loops') or [])}, all with trip counts fixed at generation time"
             if all(l.get("trip") for l in fn.get("loops") or []) else str(len(fn.get("loops") or []))),
            ("Operations", ", ".join(sorted({b['name'] for b in bl if b['support'] == 'supported'})))]),
        P("Mathematical operation: for each frequency f in the input list, k = round(N f / fs) and "
          "w0 = 2 pi k / N; the second-order recursion S(n) = x(n) + 2 cos(w0) S(n-1) - S(n-2) runs over the "
          "N = 102 samples, and the squared magnitude is S(N)^2 + S(N-1)^2 - 2 cos(w0) S(N) S(N-1). "
          "Complexity: O(F x N) multiply-adds for F frequencies and N samples (12 x 102 here), O(F) memory."
          if "goertzel" in (entry or "") else ""),
        T(["Severity", "Code", "Location", "Message"], diag_rows or [["-", "-", "-", "no warnings or errors"]],
          caption="Analysis diagnostics (informational notes about scripts not part of the program are omitted)"),
    ]})

    # ---------------------------------------------------------------- 5 conversion results
    fmap = [[f.get("matlab_function"), f.get("c_function"), f"{f.get('c_file')}:{(f.get('c_lines') or ['', ''])[0]}-{(f.get('c_lines') or ['', ''])[1]}",
             f.get("signature", "")[:90]] for f in cv.get("functions") or []]
    gen_files = [[n, len(t.splitlines()), len(t.encode())] for n, t in sorted(cv["files"].items())]
    dec = [[d.get("kind", "-"), f"{d.get('file', '')}:{d.get('line', '')}",
            (d.get("text") or d.get("detail") or d.get("message") or "")[:200]] for d in cv.get("decisions") or []]
    types = [[p[0], f"{p[1]['class']} {p[1]['rows']}x{p[1]['cols']}", f"const {('double' if p[1]['class'] == 'double' else p[1]['class'])}"
              + (f" {p[0]}[{p[1]['rows'] * p[1]['cols']}]" if p[1]['rows'] * p[1]['cols'] > 1 else f" {p[0]}")]
             for p in hinfo.get("params", [])]
    types += [[o[0] + " (output)", f"{o[1]['class']} {o[1]['rows']}x{o[1]['cols']}",
               f"{o[1]['class']} {o[0]}[{o[1]['rows'] * o[1]['cols']}]"] for o in hinfo.get("outputs", [])]
    cfg = cv.get("config") or {}
    secs.append({"title": "Conversion Results", "blocks": [
        P("Methodology: the platform parsed the imported sources, specialised the entry function for the input "
          "types set on the project, and emitted C with its deterministic generator. No AI model was used at any "
          "step of this experiment: it tests the platform's rule-based conversion, validation and optimization "
          "path. The platform's optional AI notes (explanations, alternatives for unsupported functions, "
          "optimization ideas) were not used; they are advisory, do not write the generated C, and nothing here "
          "measures them. "
          f"Settings: C standard {cfg.get('c_standard')}, MATLAB double mapped to {cfg.get('real_type')}, loop "
          f"counters {cfg.get('index_type')}, local arrays on the {cfg.get('local_arrays')}, index checks "
          f"{'compiled in (active with -DM2C_BOUNDS_CHECK)' if cfg.get('bounds_checks') else 'off'}."),
        T(["File", "Lines", "Bytes"], gen_files, caption="Generated files"),
        T(["MATLAB function", "C function", "Location", "Signature"], fmap or [["-", "-", "-", "-"]], caption="Function mapping"),
        T(["Variable", "MATLAB type", "C declaration"], types, caption="Type conversions at the entry point"),
        T(["Decision", "MATLAB location", "Detail"], dec or [["-", "-", "none recorded"]],
          caption="Conversion decisions recorded by the generator"),
        P(f"Warnings: host compilation reported {len(host.get('warnings') or [])} warnings. Every C statement "
          f"carries a comment with the MATLAB line it came from ({cv.get('trace_lines')} traced lines)."),
    ]})

    # ---------------------------------------------------------------- 6 code comparison
    msrc = (cv.get("sources") or {}).get(f"{entry}.m", "")
    cfile = next((n for n in cv["files"] if n.endswith(".c")), None)
    ctext = cv["files"].get(cfile, "") if cfile else ""
    cbody = ctext[ctext.find(f"void {entry}("):] if f"void {entry}(" in ctext else ctext
    secs.append({"title": "MATLAB and C Code Comparison", "blocks": [
        P("The original MATLAB function, unmodified, as imported from the repository:"),
        CODE(excerpt_lines(msrc, max_lines=45), f"{entry}.m (original)"),
        P("The C generated by the platform for it (the function body; the file also holds the header comment and "
          "includes):"),
        CODE(excerpt_lines(cbody, max_lines=70), f"{cfile} (generated)"),
        UL(["`ycuadrado(length(frecuencias)) = 0` creates a zero-filled 1x12 array in MATLAB; the platform "
            "generates the same: a fill loop followed by the assignment of the last element.",
            "MATLAB's 1-based indices become 0-based C indices (`x[n - 1]`); loop counters are int32_t.",
            "N = length(x) is a constant 102 because the input size is fixed, so loop bounds are constants.",
            "round() and sqrt() map to the C99 functions of the same name; MATLAB round and C round both round "
            "halfway cases away from zero."] if "goertzel" in (entry or "") else []),
    ]})

    # ---------------------------------------------------------------- 7 compile and execution
    vh = va.get("harness_compile") or {}
    secs.append({"title": "Compilation and Execution", "blocks": [
        KV([("Compiler", host.get("compiler", "-")), ("Conversion compile", " ".join(host.get("command") or [])),
            ("Result", f"{'succeeded' if host.get('ok') else 'failed'}, {len(host.get('warnings') or [])} warnings, "
                       f"{len(host.get('errors') or [])} errors"),
            ("Source gate", "passed (only standard maths and integer headers; no system, file, network or heap calls)"
             if not q.get("source_gate_violations") else str(q.get("source_gate_violations"))),
            ("Validation harness build", f"{'succeeded' if vh.get('ok') else 'failed'}: "
                                         f"{' '.join(vh.get('command') or [])}"),
            ("Execution", f"{vs.get('cases')} cases run in the sandbox; C status per case in section 9"),
            ("Strict re-compile", f"{q['strict_compile'].get('warnings')} warnings with "
                                  f"{' '.join(q['strict_compile'].get('flags') or [])}")]),
        P("Compilation log (conversion): " + ((host.get("stderr") or "").strip() or "the compiler printed nothing "
          "(no warnings, no errors).")),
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
        fail_rows.append([f["id"], f.get("category"), (f.get("description") or "")[:70], fnum(f.get("max_abs_input"), 3),
                          fnum(f.get("max_abs_ref_output"), 3), fnum(ratio, 3), (f.get("explanation") or "")[:120]])
    cats = ", ".join(f"{k} {v}" for k, v in (va.get("categories") or {}).items())
    secs.append({"title": "Numerical Validation", "blocks": [
        P(f"MATLAB {ref.get('version') or ''} ran the original {entry}.m and the compiled C ran the generated "
          f"code on the same {vs.get('cases')} input cases (suite '{(va.get('suite') or {}).get('name')}'). "
          f"Cases by category: {cats}. Real-signal windows are 102-sample windows taken from the repository's "
          f"recorded test signals exactly as main.m slices them; the other categories are generated by the "
          f"platform from the input types (random, boundary, zero, negative, large, small and pattern inputs)."
          + (" The MATLAB outputs were taken from the platform's reference cache: an earlier MATLAB run on the "
             "identical sources and inputs (the cache key is a hash of both)." if ref.get("cached") else "")),
        KV([("Criterion", f"element passes when |C - MATLAB| <= abs_tol + rel_tol x |MATLAB|; abs_tol "
                          f"{fnum(tol.get('abs_tol'))}, rel_tol {fnum(tol.get('rel_tol'))} (double precision); "
                          "output sizes must match; NaN and Inf must match exactly"),
            ("Result", f"{vs.get('status', '-').replace('_', ' ')}: {vs.get('passed')} passed, {vs.get('failed')} failed, "
                       f"{vs.get('not_validated')} not compared"),
            ("Values compared", f"{vm.get('elements_compared')} finite output values; {vm.get('nonfinite_elements')} "
                                f"non-finite ({vm.get('nonfinite_mismatches')} mismatched)"),
            ("Output dimensions", "identical in every case" if not vm.get("dims_mismatch_cases") else
             f"differ in cases {vm.get('dims_mismatch_cases')}"),
            ("MAE (all values)", fnum(vm.get("mae"))), ("RMSE (all values)", fnum(vm.get("rmse"))),
            ("Maximum absolute error", f"{fnum(vm.get('max_abs'))} (case {vm.get('max_abs_case')})"),
            ("Maximum relative error", f"{fnum(vm.get('max_rel'))} (case {vm.get('max_rel_case')}); relative error = "
                                       "abs_error / max(|MATLAB|, 2.22e-16)")]),
        T(["Category", "Passed", "Values", "MAE", "RMSE", "Max abs error", "Max rel error"], cat_rows,
          caption="Error metrics by test-case category. Absolute errors scale with the size of the values: "
                  "the large-magnitude categories use inputs up to 1e150 on purpose"),
        FIG(chart_errors(va["cases"], tol.get("abs_tol")), "Figure 1. Maximum absolute error per test case"),
        *([H("Failed cases"),
           T(["Case", "Category", "Input", "Max |input|", "Max |MATLAB output|", "Ratio", "Reported difference"], fail_rows,
             caption="Cases that did not pass. Ratio = largest MATLAB output / largest input"),
           P(f"In {noise} of the {len(fail_rows)} failed cases MATLAB's own result is smaller than 1e-12 of the input "
             "magnitude: the exact answer is zero to working precision (a constant signal has no energy at the DTMF "
             "tones), and both MATLAB and C return rounding noise of different size. The cases are kept as failures "
             "because the configured per-element tolerance is exceeded; the criterion was not relaxed."
             if noise else "")] if fail_rows else []),
        T(["Test", "Category", "MATLAB result", "C result", "Abs error", "Rel error", "MAE", "RMSE", "Status"], rows,
          widths=[12 * 2.835, 24 * 2.835, 22 * 2.835, 22 * 2.835, 17 * 2.835, 17 * 2.835, 17 * 2.835, 17 * 2.835, 16 * 2.835],
          caption="Every test case. MATLAB and C results show the first output value; errors are over all 12 values "
                  "of the case. Full values are in the JSON export"),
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
            sp_rows.append([label, f"{r['median']:.2f}x", f"{r['min_round']:.2f}x - {r['max_round']:.2f}x",
                            f"{r['rounds_favouring']} of {r['rounds']}", who])
    rrow("MATLAB time / generated C time", sp, "generated C")
    rrow("MATLAB time / optimized C time", bench.get("speedup_matlab_over_c_opt"), "optimized C")
    if imp:
        sp_rows.append(["Optimization: (C - optimized C) / C", f"{imp['median']:.1f} %",
                        f"{imp['min_round']:.1f} % - {imp['max_round']:.1f} %", f"{imp['rounds_favouring']} of {imp['rounds']}",
                        "optimized C"])
    seq = (bench.get("matlab") or {}).get("sequential_reps_ns") or []
    o_first = orun.get("first_run_seconds")
    o_st = orun.get("timed_runs_stats") or {}
    secs.append({"title": "Performance Benchmarking", "blocks": [
        P(bench.get("methodology", "")),
        KV([("Input case", f"case {bench.get('case_id')} ({bench.get('case_category')}: {bench.get('case_description')})"),
            ("Compiler flags (C)", bench.get("compiler_flags", "-"))]),
        T(["Implementation", "Min / call", "Median / call", "Max / call", "Variation (CV)", "Rounds"],
          brows, caption="Time per call of the entry function across the interleaved rounds: same input, same "
                         "MATLAB session, same machine conditions"),
        T(["Ratio", "Median per round", "Range across rounds", "Rounds where faster", "Faster side"],
          sp_rows or [["-", "not measured", "-", "-", "-"]],
          caption="Ratios are computed round by round (both values from the same round) and then summarised"),
        P(f"For transparency: before the interleaved rounds, MATLAB was also timed on its own in {len(seq)} repetitions "
          f"(median {ftime_ns(statistics.median(seq))}, range {ftime_ns(min(seq))} - {ftime_ns(max(seq))}). Timings "
          "taken at different moments on this machine differ by more than the MATLAB-versus-C gap, which is why "
          "the comparison uses only same-round values." if seq else ""),
        P("Optimized C against generated C, judged by the platform's significance rule (every interleaved round "
          "must point the same way and the median change must exceed both the round-to-round spread and 3 %). "
          f"Besides the rounds above, the pair was measured by the C-only rule: {timing_text()}. "
          "Where the verdicts differ, the run with the larger spread could not separate the change from the "
          "machine's timing noise; the direction was the same in every round of both runs."
          if ocmp and cmp and ocmp.get("verdict") != cmp.get("verdict") else
          f"Measurements: {timing_text()}."),
        FIG(chart_runtime(bench), "Figure 2. Time per call (median bar, minimum-maximum line), logarithmic scale"),
        P(f"Whole original program in MATLAB (main.m, decoding one recorded signal): first run "
          f"{fnum(o_first)} s (cold: the first call in a fresh MATLAB session), then median {fnum(o_st.get('median'))} s over "
          f"{o_st.get('n', 0)} runs (min {fnum(o_st.get('min'))} s, max {fnum(o_st.get('max'))} s). There is no C "
          f"equivalent of the whole program to compare it with: only goertzel was converted (section 13)."
          if orun.get("runs") else "The original driver was not run."),
        P("All times were measured on the build host (x86-64). They say nothing about the time on an embedded "
          "target, which was not available."),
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
        P("Measured: object-file section sizes (compiled with -Os for each target; compile-only for the "
          "microcontroller targets), stack frames read from the compiler's -O2 assembly, and the peak memory "
          "of the processes as reported by the sandbox. The process figures include the test harness and the "
          "language runtime, not only the converted function."),
        T(["Target", ".text", ".rodata", ".data", ".bss", ".text optimized"], srows or [["-"] * 6],
          caption="Object sizes in bytes (measured)"),
        FIG(chart_sizes(mem.get("object_sizes")), "Figure 3. Code size per target"),
        T(["Target", "Function", "Stack frame (bytes)", "Optimized"], strows or [["-", "-", "-", "-"]],
          caption="Stack frame per function (measured from assembly; call depth not included)"),
        P("The two stack figures measure different things. "
          f"The generator's estimate ({se.get('worst_case_stack_bytes_estimate', '-')} bytes) adds up the variables "
          "and temporaries declared in the generated C, before compilation. The measured frame is what the compiled "
          "function actually reserves: space for the variables the compiler keeps in memory (others live in "
          "registers), plus saved registers, spill slots and the alignment each target's calling convention requires. "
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
               (f.get("detail") or "")[:160], f.get("transform") or "-"] for f in opt.get("findings") or []]
        tl = [[t.get("pass", "-"), f"{t.get('function', '')}.m line {t.get('line', '')}",
               f"{t.get('text', '')}; `{t.get('expression', '')}` is computed once into `{t.get('temp', '')}`"
               if t.get("expression") else (t.get("text") or json.dumps(t))[:200]]
              for t in opt.get("transform_log") or []]
        reg = opt.get("regression") or {}
        om = opt.get("metrics") or {}
        diff = "\n".join((opt.get("diff") or {}).values())
        ob = [P(f"Rewrites: {opt_options_text()}. The applied rewrite{'s' if len(applied) != 1 else ''} shown below "
                f"{'are' if len(applied) != 1 else 'is'} the only difference between the generated and optimized C. "
                "Rewrites are applied "
                "by the platform to a copy of the generated program; both versions are then validated against "
                "MATLAB on the same cases and benchmarked."),
              T(["ID", "Category", "Finding", "Location", "Problem", "Rewrite"], fr or [["-"] * 6],
                caption="Findings from the static look at the generated program"),
              T(["Rewrite", "Where", "What changed"], tl or [["-", "-", "no change recorded"]], caption="Applied transformations"),
              CODE(diff[:6000] or "(the rewrites did not change the code)", "Original versus optimized C (unified diff)"),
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
        "growing arrays and string concatenation, which are outside the supported subset; the test-signal files "
        "are data scripts. These files were imported and analysed but not converted, so no end-to-end C decoder "
        "exists and the decoded digit sequence was produced by MATLAB only." if "goertzel" in (entry or "") else
        "Only the entry function and the functions it calls were converted.",
        "The input sizes are fixed: x must be a 102x1 column and frecuencias a 1x12 row, as main.m uses them. "
        "testArmonico.m calls goertzel with a single frequency, which would need a separate specialisation "
        "(not part of this experiment)." if "goertzel" in (entry or "") else "Input sizes are fixed at generation time.",
        "Input types came from the project's entry-input settings because the source has no arguments block; "
        "they were taken from how main.m calls the function." if proj.get("entry_inputs") else "",
        "Timing was measured on the x86-64 build host only. Cortex-M4, Cortex-M0 and RISC-V results are "
        "compile-only (code size, stack frames); nothing ran on, or was simulated for, those targets.",
        "MATLAB's times come from timeit and C's from the benchmark harness's monotonic clock; each includes its "
        "own language's call overhead. The figures are for one input (one 102-sample window) on one machine.",
        "Complex results: sqrt() of a negative value gives a complex number in MATLAB and NaN in the generated C "
        f"(finding {dom['id']}). The validator fails any case where MATLAB returns a complex value "
        f"(COMPLEX_RESULT); none of the {vs.get('cases')} cases did. In goertzel.m the argument is a squared "
        "magnitude, which is never negative in exact arithmetic and could only become slightly negative through "
        "rounding when the true value is near zero. No test case was built to force that, so the behaviour in "
        "that situation is known from the code, not demonstrated."
        if dom and "goertzel" in (entry or "") and not (vs.get("failures_by_class") or {}).get("COMPLEX_RESULT") else "",
        "GNU Octave and GCC were not installed and were not used.",
        f"Static analysis: {sa.get('tool', '-')}; " + ("it reported the planted test defect, so the absence of "
                                                       "findings on the generated code is meaningful." if sa.get("canary_detected")
                                                       else sa.get("note", "not run")),
    ]
    secs.append({"title": "Limitations", "blocks": [UL([x for x in lim if x])]})

    # ---------------------------------------------------------------- 13 conclusion
    failed_early: list = []
    worked = [f"The platform imported the repository at a pinned commit, analysed it, generated C for {entry} "
              f"and compiled it with {len(host.get('warnings') or [])} warnings ({q['strict_compile'].get('warnings')} "
              f"with the stricter warning set).",
              f"The C reproduced MATLAB in {vs.get('passed')} of {vs.get('cases')} cases; over all compared values "
              f"the maximum absolute error was {fnum(vm.get('max_abs'))} and the RMSE {fnum(vm.get('rmse'))}."]
    if sp:
        (worked if sp["median"] > 1 else failed_early).append(
            f"Timed in alternating rounds on the build host, MATLAB time / generated C time was "
            f"{ratio_text(sp, 'MATLAB', 'generated C')}" + ("." if sp["median"] > 1 else
                                                         ": the generated C, before optimization, was not faster than MATLAB."))
    so = bench.get("speedup_matlab_over_c_opt")
    if so:
        (worked if so["median"] > 1 else failed_early).append(
            f"MATLAB time / optimized C time was {ratio_text(so, 'MATLAB', 'optimized C')}.")
    failed = list(failed_early)
    if vs.get("failed"):
        failed.append(f"{vs.get('failed')} case(s) failed validation: {vs.get('failures_by_class')}.")
    if opt and not opt.get("regression_passed"):
        failed.append("The optimized variant introduced new validation failures.")
    if opt:
        worked.append(f"The platform's loop-invariant hoisting removed a cos() call from the 102-iteration inner loop; "
                      f"the optimized C stayed bit-identical on all {(opt.get('regression') or {}).get('compared_cases')} "
                      f"cases. In the interleaved rounds it took {imp['median']:.1f} % less time than the generated C "
                      f"(faster in {imp['rounds_favouring']} of {imp['rounds']} rounds); C-only rule: {timing_text()}."
                      if imp and any(t.get('pass') == 'licm' for t in opt.get('transform_log') or []) else
                      f"The platform's loop-invariant hoisting removed a cos() call from the 102-iteration inner loop; "
                      f"the optimized C stayed bit-identical on all {(opt.get('regression') or {}).get('compared_cases')} "
                      f"cases. Timing: {timing_text()}." if any(t.get('pass') == 'licm' for t in opt.get('transform_log') or [])
                      else f"Optimization timing: {timing_text()}.")
    secs.append({"title": "Conclusion", "blocks": [
        H("What worked"), UL(worked),
        H("What did not, or was not shown"), UL(failed + ["No end-to-end C decoder: the string-handling parts of "
                                                         "the project are outside the supported subset."
                                                         if "goertzel" in (entry or "") else ""]),
        H("Platform issues found and fixed during this experiment"),
        UL(rec.get("platform_fixes") or ["none recorded"]),
    ]})

    # ---------------------------------------------------------------- references
    secs.append({"title": "References and Attribution", "unnumbered": True, "blocks": [UL([
        f"{si.get('url', '-')} (commit {si.get('commit') or '-'}), {si.get('license_spdx', '-')} licence. "
        "The original MATLAB code is quoted in section 7 under that licence.",
        "Goertzel, G. (1958). An Algorithm for the Evaluation of Finite Trigonometric Series. American "
        "Mathematical Monthly, 65(1), 34-35." if "goertzel" in (entry or "") else "",
        f"m2c platform {rec.get('m2c_version')}; experiment record #{exp_id}, report version {version}, "
        f"generated {created}.",
        "Fonts: IBM Plex Sans and IBM Plex Mono, SIL Open Font License 1.1."])]})
    for s in secs:
        for b in s["blocks"]:
            if b["t"] == "ul":
                b["items"] = [i for i in b["items"] if i]
    return {"title": title, "subtitle": "Engineering report: MATLAB to embedded C conversion experiment",
            "exp_id": exp_id, "version": version, "created": created, "sections": secs,
            "project_url": si.get("url"), "commit": si.get("commit")}


# ============================================================== PDF
def render_pdf(doc: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, Preformatted, Spacer, Table,
                                    TableStyle)
    from reportlab.platypus.doctemplate import BaseDocTemplate, Frame, PageTemplate
    from reportlab.platypus.tableofcontents import TableOfContents

    for n, f in (("Plex", "IBMPlexSans-Regular.ttf"), ("Plex-SemiBold", "IBMPlexSans-SemiBold.ttf"),
                 ("Plex-Bold", "IBMPlexSans-Bold.ttf"), ("PlexMono", "IBMPlexMono-Regular.ttf")):
        if n not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(n, os.path.join(FONT_DIR, f)))
    pdfmetrics.registerFontFamily("Plex", normal="Plex", bold="Plex-SemiBold", italic="Plex", boldItalic="Plex-SemiBold")
    C_BLUE, C_INK, C_GREY, C_LINE = (colors.HexColor("#0864E8"), colors.HexColor("#0B1630"),
                                     colors.HexColor("#5C667C"), colors.HexColor("#D5DBE8"))
    base = dict(fontName="Plex", fontSize=9.4, leading=13.4, textColor=C_INK)
    S = {"body": ParagraphStyle("body", **base, spaceAfter=5),
         "cell": ParagraphStyle("cell", **{**base, "fontSize": 7.6, "leading": 9.8}),
         "cellh": ParagraphStyle("cellh", **{**base, "fontName": "Plex-SemiBold", "fontSize": 7.6, "leading": 9.8}),
         "h1": ParagraphStyle("h1", **{**base, "fontName": "Plex-Bold", "fontSize": 15, "leading": 19, "textColor": C_BLUE},
                              spaceBefore=2, spaceAfter=8, keepWithNext=1),
         "h3": ParagraphStyle("h3", **{**base, "fontName": "Plex-SemiBold", "fontSize": 10.5}, spaceBefore=6, spaceAfter=3,
                              keepWithNext=1),
         "bullet": ParagraphStyle("bullet", **base, leftIndent=11, bulletIndent=1, spaceAfter=3),
         "code": ParagraphStyle("code", fontName="PlexMono", fontSize=6.9, leading=8.6, textColor=C_INK),
         "cap": ParagraphStyle("cap", **{**base, "fontSize": 7.8, "leading": 10, "textColor": C_GREY}, spaceBefore=3, spaceAfter=9),
         "toc0": ParagraphStyle("toc0", **{**base, "fontSize": 10}, leftIndent=0, spaceAfter=3)}
    W = A4[0] - 40 * mm

    def esc(t):
        t = html.escape(str(t))
        return re.sub(r"`([^`]+)`", r"<font name='PlexMono'>\1</font>", t)

    def table(header, rows, widths=None):
        data = [[Paragraph(esc(h), S["cellh"]) for h in header]] if header else []
        data += [[Paragraph(esc(c), S["cell"]) for c in r] for r in rows]
        if widths is None and header:
            n = len(header)
            widths = [W / n] * n
        t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
        st = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, C_LINE),
              ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
              ("LEFTPADDING", (0, 0), (-1, -1), 3.5), ("RIGHTPADDING", (0, 0), (-1, -1), 3.5)]
        if header:
            st += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF3FC")), ("LINEBELOW", (0, 0), (-1, 0), 0.8, C_INK)]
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
    d = Doc(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=22 * mm, bottomMargin=20 * mm,
            title=doc["title"], author="m2c platform", subject=doc["subtitle"])

    def deco(c, dd):
        c.saveState()
        if dd.page > 1:
            c.setFont("Plex", 7.5)
            c.setFillColor(C_GREY)
            c.drawString(20 * mm, A4[1] - 13 * mm, doc["title"][:110])
            c.drawRightString(A4[0] - 20 * mm, A4[1] - 13 * mm, f"Experiment #{doc['exp_id']}, report v{doc['version']}")
            c.setStrokeColor(C_LINE)
            c.line(20 * mm, A4[1] - 15 * mm, A4[0] - 20 * mm, A4[1] - 15 * mm)
            c.line(20 * mm, 14 * mm, A4[0] - 20 * mm, 14 * mm)
            c.drawString(20 * mm, 9.5 * mm, "m2c engineering report. Values from the stored experiment record.")
            c.drawRightString(A4[0] - 20 * mm, 9.5 * mm, f"Page {dd.page}")
        else:
            c.setFillColor(C_BLUE)
            c.rect(0, A4[1] - 95 * mm, A4[0], 95 * mm, stroke=0, fill=1)
            c.setFillColor(colors.white)
            c.setFont("Plex-Bold", 22)
            y = A4[1] - 45 * mm
            for line in _wrap(doc["title"], 46):
                c.drawString(20 * mm, y, line)
                y -= 9.5 * mm
            c.setFont("Plex", 11.5)
            c.drawString(20 * mm, A4[1] - 82 * mm, doc["subtitle"])
        c.restoreState()

    frame = Frame(20 * mm, 20 * mm, W, A4[1] - 42 * mm, id="f")
    d.addPageTemplates([PageTemplate(id="p", frames=[frame], onPage=deco)])
    story = [Spacer(1, 78 * mm)]
    story.append(table(None, [["Experiment record", f"#{doc['exp_id']}"], ["Report version", str(doc["version"])],
                              ["Generated", doc["created"]], ["Source repository", doc.get("project_url") or "-"],
                              ["Commit", doc.get("commit") or "-"]], [45 * mm, W - 45 * mm]))
    story.append(Spacer(1, 8))
    story.append(Paragraph("Every figure in this report was produced by the m2c platform's own workflow and is "
                           "read from the stored experiment record. Values that could not be measured are marked "
                           "as such; none are estimated.", S["cap"]))
    story.append(PageBreak())
    story.append(Paragraph("Contents", ParagraphStyle("ct", parent=S["h3"], fontSize=13, textColor=C_BLUE)))
    toc = TableOfContents()
    toc.levelStyles = [S["toc0"]]
    story.append(toc)
    story.append(PageBreak())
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
            elif t == "kv":
                story.append(table(None, [[a, c] for a, c in b["rows"]], [52 * mm, W - 52 * mm]))
                story.append(Spacer(1, 6))
            elif t == "table":
                story.append(table(b["header"], b["rows"], b.get("widths")))
                if b.get("caption"):
                    story.append(Paragraph(esc(b["caption"]), S["cap"]))
            elif t == "code":
                box = Table([[Preformatted(b["text"], S["code"])]], colWidths=[W])
                box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F4F6FA")),
                                         ("BOX", (0, 0), (-1, -1), 0.5, C_LINE)]))
                story.append(box)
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
    st = D.styles
    st["Normal"].font.name = "Calibri"
    st["Normal"].font.size = Pt(10)
    for lvl, size in (("Heading 1", 15), ("Heading 2", 11.5), ("Title", 24)):
        st[lvl].font.name = "Calibri"
        st[lvl].font.size = Pt(size)
        st[lvl].font.color.rgb = RGBColor(0x08, 0x64, 0xE8) if lvl != "Heading 2" else RGBColor(0x0B, 0x16, 0x30)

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
                r.font.name = "Consolas"
            if size:
                r.font.size = Pt(size)

    # header / footer with page numbers
    hp = sec.header.paragraphs[0]
    hp.text = f"{doc['title'][:90]}    Experiment #{doc['exp_id']}, report v{doc['version']}"
    hp.runs[0].font.size = Pt(8)
    fp = sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r = fp.add_run("m2c engineering report.  Page ")
    r.font.size = Pt(8)
    field(fp, "PAGE")

    D.add_paragraph(doc["title"], style="Title")
    D.add_paragraph(doc["subtitle"])
    tb = D.add_table(rows=0, cols=2)
    tb.style = "Table Grid"
    for a, b in (("Experiment record", f"#{doc['exp_id']}"), ("Report version", str(doc["version"])),
                 ("Generated", doc["created"]), ("Source repository", doc.get("project_url") or "-"),
                 ("Commit", doc.get("commit") or "-")):
        row = tb.add_row().cells
        row[0].text, row[1].text = a, b
    D.add_paragraph("Every figure in this report was produced by the m2c platform's own workflow and is read from "
                    "the stored experiment record.")
    D.add_page_break()
    D.add_paragraph("Contents", style="Heading 2")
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
                        rr = c.paragraphs[0].add_run(str(h))
                        rr.bold = True
                        rr.font.size = Pt(8)
                        shade(c, "EEF3FC")
                for row in rows:
                    cells = tbl.add_row().cells
                    for c, v in zip(cells, row):
                        c.text = ""
                        add_runs(c.paragraphs[0], v, 8)
                if b.get("caption"):
                    cp = D.add_paragraph()
                    rr = cp.add_run(b["caption"])
                    rr.italic = False
                    rr.font.size = Pt(8)
                    rr.font.color.rgb = RGBColor(0x5C, 0x66, 0x7C)
                else:
                    D.add_paragraph()
            elif t == "code":
                tbl = D.add_table(rows=1, cols=1)
                tbl.style = "Table Grid"
                c = tbl.rows[0].cells[0]
                shade(c, "F4F6FA")
                c.text = ""
                par = c.paragraphs[0]
                lines = b["text"].split("\n")
                for k, line in enumerate(lines):
                    rr = par.add_run(line)
                    rr.font.name = "Consolas"
                    rr.font.size = Pt(7.5)
                    if k < len(lines) - 1:
                        rr.add_break()
                if b.get("caption"):
                    cp = D.add_paragraph()
                    rr = cp.add_run(b["caption"])
                    rr.font.size = Pt(8)
                    rr.font.color.rgb = RGBColor(0x5C, 0x66, 0x7C)
            elif t == "fig":
                D.add_picture(io.BytesIO(b["png"]), width=Mm(170))
                cp = D.add_paragraph()
                rr = cp.add_run(b["caption"])
                rr.font.size = Pt(8)
                rr.font.color.rgb = RGBColor(0x5C, 0x66, 0x7C)
    D.core_properties.title = doc["title"]
    D.core_properties.author = "m2c platform"
    buf = io.BytesIO()
    D.save(buf)
    return buf.getvalue()


# ============================================================== HTML (preview)
def render_html(doc: dict) -> str:
    import base64
    out = ["<!doctype html><html><head><meta charset='utf-8'><title>" + html.escape(doc["title"]) + "</title><style>",
           "body{font-family:'IBM Plex Sans',Calibri,Arial,sans-serif;color:#0B1630;margin:0;padding:24px 28px;"
           "font-size:14px;line-height:1.5;max-width:1000px}h1{color:#0864E8;font-size:20px;margin:28px 0 8px;"
           "scroll-margin-top:12px}h2{font-size:15px;margin:14px 0 4px}table{border-collapse:collapse;width:100%;"
           "margin:6px 0 4px;font-size:12px}td,th{border-bottom:1px solid #D5DBE8;padding:4px 6px;text-align:left;"
           "vertical-align:top}th{background:#EEF3FC}pre{background:#F4F6FA;border:1px solid #D5DBE8;padding:8px;"
           "font-size:11.5px;overflow:auto;white-space:pre}.cap{color:#5C667C;font-size:12px;margin:2px 0 12px}"
           "img{max-width:100%;border:1px solid #D5DBE8}.kv td:first-child{width:30%;color:#46506A}"
           "code{font-family:'IBM Plex Mono',Consolas,monospace;font-size:12px}.cover{border-bottom:2px solid #0864E8;"
           "padding-bottom:10px}.cover h1{margin-top:0;font-size:24px}</style></head><body>",
           f"<div class='cover'><h1>{html.escape(doc['title'])}</h1><div>{html.escape(doc['subtitle'])}. Experiment "
           f"#{doc['exp_id']}, report version {doc['version']}, generated {html.escape(doc['created'])}.</div></div>"]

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
                out.append("<table><tr>" + "".join(f"<th>{esc(h)}</th>" for h in b["header"]) + "</tr>"
                           + "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in b["rows"]) + "</table>")
                if b.get("caption"):
                    out.append(f"<div class='cap'>{esc(b['caption'])}</div>")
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
