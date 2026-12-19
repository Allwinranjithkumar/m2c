"""Build docs/m2c_project_brief.pdf, the client-facing project brief.

    backend/.venv/Scripts/python docs/brief/make_brief.py

Every figure in the brief comes from docs/examples/RESULTS.md or from the recorded runs shown in the hosted
demo (validation run #2 and optimization run #2 of the FIR example). Screenshots come from
video/build/shots (run video/capture.mjs first).
"""
from __future__ import annotations

import io
import json
import struct
import zlib
from pathlib import Path

from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, Preformatted, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "m2c_project_brief.pdf"
SHOTS = ROOT / "video" / "build" / "shots"
FONTS = ROOT / "frontend" / "node_modules" / "@fontsource"
TMP = ROOT / "video" / "build" / "fonts"

DEMO = "https://m2c-two.vercel.app"
REPO = "https://github.com/Allwinranjithkumar/m2c"
VIDEO = REPO + "/blob/main/video/m2c_walkthrough.mp4"

BLUE = colors.HexColor("#0864E8")
YELLOW = colors.HexColor("#F5FF00")
INK = colors.HexColor("#0B1630")
INK2 = colors.HexColor("#46506A")
LINE = colors.HexColor("#D5DBE8")
PANEL = colors.HexColor("#F2F5FB")


# ------------------------------------------------------------------ fonts (WOFF 1.0 -> TTF)
def woff_to_ttf(src: Path, dst: Path):
    data = src.read_bytes()
    sig, flavor, length, num, _r, _total, _maj, _min, *_ = struct.unpack(">4sIIHHIHHIIIII", data[:44])
    assert sig == b"wOFF"
    entries = []
    for i in range(num):
        tag, off, comp, orig, csum = struct.unpack(">4sIIII", data[44 + 20 * i: 64 + 20 * i])
        raw = data[off:off + comp]
        entries.append((tag, csum, zlib.decompress(raw) if comp < orig else raw))
    entries.sort(key=lambda e: e[0])
    es = 1 << (num.bit_length() - 1)
    head = struct.pack(">IHHHH", flavor, num, es * 16, es.bit_length() - 1, num * 16 - es * 16)
    off = 12 + 16 * num
    dirs, body = b"", b""
    for tag, csum, t in entries:
        dirs += struct.pack(">4sIII", tag, csum, off + len(body), len(t))
        body += t + b"\0" * (-len(t) % 4)
    dst.write_bytes(head + dirs + body)


def register_fonts():
    TMP.mkdir(parents=True, exist_ok=True)
    for name, fam, w in [("Plex", "ibm-plex-sans", 400), ("Plex-Medium", "ibm-plex-sans", 500),
                         ("Plex-Bold", "ibm-plex-sans", 600), ("Plex-Black", "ibm-plex-sans", 700),
                         ("PlexMono", "ibm-plex-mono", 400)]:
        ttf = TMP / f"{name}.ttf"
        woff_to_ttf(FONTS / fam / "files" / f"{fam}-latin-{w}-normal.woff", ttf)
        pdfmetrics.registerFont(TTFont(name, str(ttf)))
    pdfmetrics.registerFontFamily("Plex", normal="Plex", bold="Plex-Bold", italic="Plex", boldItalic="Plex-Bold")


# ------------------------------------------------------------------ styles
def styles():
    base = dict(fontName="Plex", fontSize=10, leading=14.5, textColor=INK, alignment=TA_LEFT)
    S = {
        "body": ParagraphStyle("body", **base, spaceAfter=6),
        "small": ParagraphStyle("small", **{**base, "fontSize": 8.6, "leading": 12, "textColor": INK2}),
        "cell": ParagraphStyle("cell", **{**base, "fontSize": 8.8, "leading": 12}),
        "cellb": ParagraphStyle("cellb", **{**base, "fontName": "Plex-Bold", "fontSize": 8.8, "leading": 12}),
        "h1": ParagraphStyle("h1", **{**base, "fontName": "Plex-Bold", "fontSize": 18, "leading": 23, "textColor": BLUE}, spaceBefore=4, spaceAfter=8),
        "h2": ParagraphStyle("h2", **{**base, "fontName": "Plex-Bold", "fontSize": 12, "leading": 16}, spaceBefore=8, spaceAfter=4),
        "bullet": ParagraphStyle("bullet", **base, leftIndent=12, bulletIndent=2, spaceAfter=3),
        "code": ParagraphStyle("code", fontName="PlexMono", fontSize=7.4, leading=9.6, textColor=INK),
        "caption": ParagraphStyle("caption", **{**base, "fontSize": 8.4, "leading": 11, "textColor": INK2}, spaceBefore=3, spaceAfter=10),
    }
    return S


def bullets(S, items):
    return [Paragraph(t, S["bullet"], bulletText="•") for t in items]


def table(rows, widths, S, header=True, zebra=False):
    data = [[Paragraph(str(c), S["cellb"] if (header and i == 0) else S["cell"]) for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    st = [("VALIGN", (0, 0), (-1, -1), "TOP"),
          ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
          ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
          ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5)]
    if header:
        st += [("BACKGROUND", (0, 0), (-1, 0), YELLOW), ("LINEBELOW", (0, 0), (-1, 0), 0.8, INK)]
    t.setStyle(TableStyle(st))
    return t


def shot(name, width, crop=None, max_h=None):
    """Screenshot scaled to width (points), re-encoded as JPEG to keep the PDF small."""
    im = PILImage.open(SHOTS / f"{name}.png").convert("RGB")
    if crop:
        im = im.crop(crop)
    w, h = im.size
    target_w = int(width / 72 * 150)  # 150 dpi
    if w > target_w:
        im = im.resize((target_w, int(h * target_w / w)), PILImage.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=84, optimize=True)
    buf.seek(0)
    ih = width * im.size[1] / im.size[0]
    if max_h and ih > max_h:
        return Image(buf, width=width * max_h / ih, height=max_h)
    img = Image(buf, width=width, height=ih)
    return img


def framed(flowable):
    t = Table([[flowable]], colWidths=[flowable.drawWidth + 2])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, LINE), ("LEFTPADDING", (0, 0), (-1, -1), 1),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 1), ("TOPPADDING", (0, 0), (-1, -1), 1),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    return t


# ------------------------------------------------------------------ page decoration
def cover(c, doc):
    W, H = A4
    c.saveState()
    c.setFillColor(BLUE)
    c.rect(0, H - 128 * mm, W, 128 * mm, stroke=0, fill=1)
    c.setFillColor(YELLOW)
    c.setFont("Plex-Black", 64)
    c.drawString(22 * mm, H - 62 * mm, "m2c")
    c.setFillColor(colors.white)
    c.setFont("Plex-Bold", 21)
    c.drawString(22 * mm, H - 80 * mm, "MATLAB algorithms to portable embedded C,")
    c.drawString(22 * mm, H - 90 * mm, "checked against MATLAB itself.")
    c.setFillColor(YELLOW)
    c.rect(22 * mm, H - 100 * mm, 26 * mm, 1.6 * mm, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont("Plex", 11)
    c.drawString(22 * mm, H - 112 * mm, "Project brief, December 2026")
    c.restoreState()
    footer(c, doc)


def footer(c, doc):
    W, _ = A4
    c.saveState()
    c.setStrokeColor(LINE)
    c.line(20 * mm, 14 * mm, W - 20 * mm, 14 * mm)
    c.setFont("Plex", 8)
    c.setFillColor(INK2)
    c.drawString(20 * mm, 9.5 * mm, "m2c project brief")
    c.drawRightString(W - 20 * mm, 9.5 * mm, f"Page {doc.page}")
    c.restoreState()


# ------------------------------------------------------------------ content
MATLAB_SRC = """function y = fir_filter(x)
arguments
    x (1,128) double {mustBeFinite}
end
h = [0.0021315396 0.0063149441 0 ...];
N = numel(x);
L = numel(h);
y = zeros(1, N);
for n = 1:N
    acc = 0;
    for k = 1:L
        if n - k + 1 >= 1
            acc = acc + h(k) * x(n - k + 1);
        end
    end
    y(n) = acc;
end"""

C_SRC = """void fir_filter(const double x[128], double y[128])
{
    static const double h[15] = {0.0021315396, ...};
    int32_t n;  /* loop counter */
    double acc = 0.0;
    int32_t k;  /* loop counter */
    ...
    /* fir_filter.m:14  for n = 1:N */
    for (n = 1; n <= 128; n++) {
        acc = 0.0;
        for (k = 1; k <= 15; k++) {
            /* fir_filter.m:17  if n - k + 1 >= 1 */
            if ((-k + n + 1) >= 1) {
                acc = acc + (h[MC_IDX(k, 15, "h")]
                      * x[MC_IDX(-k + n + 1, 128, "x")]);
            }
        }
        y[n - 1] = acc;
    }
}"""


def build():
    register_fonts()
    S = styles()
    W = A4[0] - 40 * mm
    story = []

    # cover page body
    story += [Spacer(1, 120 * mm)]
    story.append(Paragraph(
        "m2c takes a MATLAB algorithm, checks whether it fits a subset that can run on a microcontroller, "
        "generates plain C from it, compiles that C, and then runs the original MATLAB and the generated C on the "
        "same test inputs and compares every output. Each result says how far it got: compiled, executed, or "
        "numerically validated against MATLAB.", S["body"]))
    story.append(Spacer(1, 4))
    links = [["Live demo (read-only)", f'<link href="{DEMO}" color="#0864E8">{DEMO.replace("https://", "")}</link>'],
             ["Source code", f'<link href="{REPO}" color="#0864E8">{REPO.replace("https://", "")}</link>'],
             ["Walkthrough video, 5 min 50 s", f'<link href="{VIDEO}" color="#0864E8">video/m2c_walkthrough.mp4 in the repository</link>']]
    story.append(table(links, [52 * mm, W - 52 * mm], S, header=False))
    story.append(Spacer(1, 8))
    story.append(Paragraph(
        "Every number in this brief was measured on the development machine with MATLAB R2023a and clang 22.1.8. "
        "Nothing is estimated. Where something has not been tested, the brief says so.", S["small"]))
    story.append(PageBreak())

    # what it does
    story.append(Paragraph("What m2c does", S["h1"]))
    story.append(Paragraph(
        "Engineers often prototype signal-processing, control and numerical algorithms in MATLAB and then rewrite "
        "them by hand in C for embedded hardware. The rewrite is slow and a common source of bugs. m2c automates "
        "the conversion for a well-defined subset of MATLAB and, more importantly, proves the result: the C is "
        "checked case by case against MATLAB running the original code.", S["body"]))
    story.append(Paragraph("What you get from a conversion", S["h2"]))
    story += bullets(S, [
        "C99 or C11 source and header files with fixed-size arrays, no heap allocation and no MATLAB runtime.",
        "Every C statement tagged with the MATLAB line it came from, and a clickable side-by-side view of both.",
        "Compiler results for the host with <font name='PlexMono'>-Wall -Wextra -pedantic</font>, plus "
        "compile checks for Cortex-M4, Cortex-M0 and RISC-V 32-bit.",
        "A generated test suite and a case-by-case comparison with MATLAB, with the largest errors and the case they came from.",
        "Optional optimizations, each regression-tested against MATLAB, with code size and stack use per target.",
        "Eight report types (analysis, conversion, validation, optimization, limitations, unsupported functions, "
        "traceability, final), each as PDF, HTML or JSON.",
    ])
    story.append(Paragraph("How a conversion is checked", S["h2"]))
    story.append(table([
        ["Stage", "What happens", "Result"],
        ["Analysis", "Parses every .m file, takes types and fixed sizes from the entry function's arguments block, "
                     "builds the call graph and lists unsupported constructs with a suggested change. Nothing is run.",
         "Feasibility verdict, diagnostics, hazards"],
        ["Generation", "A deterministic compiler, written for this project, emits C. No AI model is involved in it.",
         ".c and .h files, MATLAB-to-C trace map"],
        ["Compilation", "Compiles for the host with strict warnings; compile-only checks for microcontroller targets.",
         "Compiler diagnostics, object sizes"],
        ["Execution", "A test harness runs the C in a sandboxed worker process with CPU, memory and time limits.",
         "C outputs for every test case"],
        ["Validation", "MATLAB runs the original source on the same inputs. Floating-point outputs are compared "
                       "with absolute and relative tolerances; integers must match exactly.",
         "Validated, partially validated or not validated, case by case"],
        ["Optimization", "Optional rewrites on a copy of the code; both versions are regression-tested and measured. "
                         "A speed change is reported only when it is larger than the run-to-run noise.",
         "Regression result, timing verdict, size and stack per target"],
    ], [26 * mm, W - 26 * mm - 50 * mm, 50 * mm], S))
    story.append(PageBreak())

    # example
    story.append(Paragraph("Example: a 15-tap FIR filter", S["h1"]))
    story.append(Paragraph(
        "The bundled FIR low-pass filter shows the whole flow. The MATLAB on the left is the input; the C on the "
        "right is an excerpt of what the generator produced, with the trace comments it writes into the code.", S["body"]))
    code = Table([[Paragraph("MATLAB input", S["cellb"]), Paragraph("Generated C (excerpt)", S["cellb"])],
                  [Preformatted(MATLAB_SRC, S["code"]), Preformatted(C_SRC, S["code"])]],
                 colWidths=[W * 0.42, W * 0.58])
    code.setStyle(TableStyle([("BACKGROUND", (0, 1), (-1, 1), PANEL), ("BACKGROUND", (0, 0), (-1, 0), YELLOW),
                              ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEAFTER", (0, 0), (0, -1), 0.8, colors.white),
                              ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    story.append(code)
    story.append(Spacer(1, 8))
    story.append(framed(shot("07_compare_trace", W - 2, crop=(300, 190, 1800, 900))))
    story.append(Paragraph(
        "Code comparison page: clicking MATLAB line 17 highlights the two C lines generated from it.", S["caption"]))
    story.append(table([
        ["FIR result", "Measured"],
        ["Host compile", "0 warnings"],
        ["Validation against MATLAB R2023a", "20 of 20 cases passed; every output value identical to MATLAB's (maximum error 0)"],
        ["Test suite", "20 generated cases: random, boundary, zero, negative, very large, very small, impulse, step, "
                       "alternating, ramp, and invalid inputs"],
    ], [62 * mm, W - 62 * mm], S))
    story.append(PageBreak())

    # results
    story.append(Paragraph("Measured results on the bundled examples", S["h1"]))
    story.append(Paragraph(
        "Eight examples ship with m2c, covering basic maths, matrices, signal processing, filtering, control, a "
        "numerical solver, fixed-point arithmetic, and one deliberately unsupported program. All were run through "
        "the full pipeline against MATLAB R2023a.", S["body"]))
    story.append(table([
        ["Example", "Analysis", "Compile (host; M4/M0/RV32)", "Validation", "Passed / cases"],
        ["Basic maths (quadratic roots)", "convertible", "0 warnings; ok", "validated", "42 / 42"],
        ["Matrix operations (point transform)", "convertible", "0 warnings; ok", "validated", "44 / 44"],
        ["Signal processing (DFT spectrum)", "convertible", "0 warnings; ok", "partially validated", "19 / 20"],
        ["Digital filter (15-tap FIR)", "convertible", "0 warnings; ok", "validated", "20 / 20"],
        ["Control system (PID step response)", "convertible", "0 warnings; ok", "validated", "30 / 30"],
        ["Numerical solver (least-squares fit)", "convertible", "0 warnings; ok", "partially validated", "27 / 34"],
        ["Fixed point (Q15 scaling)", "convertible", "0 warnings; ok", "validated", "26 / 26"],
        ["Unsupported constructs (peak collector)", "not convertible", "-", "-", "-"],
    ], [56 * mm, 25 * mm, 36 * mm, 30 * mm, W - 147 * mm], S))
    story.append(Spacer(1, 6))
    story.append(Paragraph("Reading the partial results", S["h2"]))
    story += bullets(S, [
        "Signal processing: one case differs from MATLAB at the floating-point noise floor.",
        "Numerical solver: seven cases differ: three Inf mismatches, one NaN mismatch and three at the floating-point "
        "noise floor. On singular systems the C linear solver does not reproduce MATLAB's behaviour.",
        "The unsupported example is refused with three errors (no declared input types, and a call to "
        "<font name='PlexMono'>eval</font>), each with the change that would make it convertible.",
    ])
    story.append(Paragraph("An optimization, measured honestly", S["h2"]))
    story.append(Paragraph(
        "On the FIR filter, switching the generated code from double to single precision reduced Cortex-M4 code "
        "from 172 to 150 bytes. It also made cases fail validation that pass in double precision (only 4 of 20 "
        "outputs stayed bit-identical), so the run is marked <b>new failures</b>, and the host timing showed "
        "<b>no measurable difference</b> because the change was smaller than the run-to-run variation. m2c reports "
        "all three facts rather than only the good one.", S["body"]))
    story.append(PageBreak())

    # real-project experiment (numbers read from the exported experiment record)
    xj = json.loads((ROOT / "docs" / "experiments" / "dtmf_goertzel" / "report" / "engineering_report.json").read_text())
    xr = xj["record"]
    xs, xm, xb = xr["validation"]["summary"], xr["validation"]["metrics"], xr["benchmarks"]
    xo = xr["optimization"]
    xsi = xr["project"]["source_info"]
    us = lambda ns: f"{ns / 1000:.2f} us"  # noqa: E731
    rs = next(m for m in xr["validation"]["metrics_by_category"] if m["category"] == "real_signal")
    ocmp = (xo.get("stored_benchmark") or {}).get("comparison") or {}
    story.append(Paragraph("A real project from GitHub", S["h1"]))
    story.append(Paragraph(
        f"To test the platform on code it was not written for, it imported a public MATLAB project, a DTMF telephone-"
        f"tone decoder ({xsi['url'].replace('https://', '')}, commit {xsi['commit'][:12]}, {xsi['license_spdx']} licence), "
        f"and converted its Goertzel function, goertzel.m, without editing it. MATLAB R2023a ran the original project "
        f"and every comparison. The full engineering report (PDF, Word, JSON, CSV) is in the repository under "
        f"docs/experiments/dtmf_goertzel.", S["body"]))
    story.append(table([
        ["Measure", "Result"],
        ["Original project in MATLAB", f"main.m decoded the recorded signal to the digits {xr['original_run']['output'].strip()}. "
                                       "This is the original MATLAB program; the decoder itself was not converted to C"],
        ["Generated C", f"compiled with 0 warnings, also under the stricter warning set; clang static analyzer: no findings"],
        ["Validation against MATLAB", f"{xs['passed']} of {xs['cases']} cases, including {rs['cases'] // 2} windows sampled from the "
                                      f"project's recorded signals, each checked in both frequency bands ({rs['cases']} cases); all {xm['elements_compared'] + xm['nonfinite_elements']} output values "
                                      f"identical to MATLAB's (maximum error {xm['max_abs']:g})"],
        ["Time per call (build host, MATLAB and C timed in alternating rounds)",
         f"MATLAB {us(xb['matlab']['per_call_ns']['median'])}, generated C {us(xb['c']['per_call_ns']['median'])}, "
         f"optimized C {us(xb['c_opt']['per_call_ns']['median'])} (medians of {xb['interleaved']['matlab_over_c']['rounds']} rounds). "
         f"The generated C was not faster than MATLAB (faster in {xb['interleaved']['matlab_over_c']['rounds_favouring']} of "
         f"{xb['interleaved']['matlab_over_c']['rounds']} rounds); the optimized C was "
         f"{xb['interleaved']['matlab_over_c_opt']['median']:.1f}x faster than MATLAB, in every round"
         if xb['interleaved']['matlab_over_c']['median'] < 1 else
         f"MATLAB {us(xb['matlab']['per_call_ns']['median'])}, generated C {us(xb['c']['per_call_ns']['median'])}, "
         f"optimized C {us(xb['c_opt']['per_call_ns']['median'])}"],
        ["Optimization", f"hoisting cos() out of the inner loop cut the C's time per call by {xb['optimization_improvement_percent']['median']:.0f} % "
                         f"(faster in {xb['optimization_improvement_percent']['rounds_favouring']} of "
                         f"{xb['optimization_improvement_percent']['rounds']} rounds), with outputs bit-identical in "
                         f"{xo['regression']['bit_identical_cases']}/{xo['regression']['compared_cases']} cases"],
    ], [52 * mm, W - 52 * mm], S))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "Every result above was also checked without the platform: the original program, all 386 outputs and the "
        "timings were reproduced with separate scripts (docs/experiments/dtmf_goertzel/independent_verification). "
        "The experiment exposed platform defects, which were fixed and are listed in the report: the compiler was "
        "fusing multiply-adds (FMA), which made the C round differently from MATLAB; an early timing method compared "
        "MATLAB and C measured at different moments; the analyzer rejected a common preallocation idiom; and input "
        "types could only come from an arguments block. Only the numeric kernel was converted: the project's "
        "string-handling decoder logic is outside the supported subset. No AI model was used in this experiment, and "
        "nothing ran on a microcontroller: the embedded targets were compiled for size and stack only.", S["body"]))
    story.append(PageBreak())

    # workspace
    story.append(Paragraph("The workspace", S["h1"]))
    story.append(Paragraph("A web interface covers the whole pipeline. Each project has these pages:", S["body"]))
    story.append(table([
        ["Page", "Purpose"],
        ["Dashboard", "All projects with the state of each stage, recent activity, filter and delete."],
        ["New conversion", "Create a project from uploaded .m files or pasted code; analysis runs immediately."],
        ["Project overview", "Pipeline status and the MATLAB sources, which can be edited."],
        ["MATLAB analysis", "Feasibility verdict, diagnostics with suggested changes, inferred types, built-ins used."],
        ["Code generation", "Settings (C standard, double or float, loop counter type, arrays), generated files, compiler output."],
        ["Code comparison", "MATLAB and C side by side, linked line by line."],
        ["Test cases", "Generated suites (same seed, same cases) and hand-added cases."],
        ["Validation", "Runs against MATLAB and shows every case with inputs, both outputs and errors."],
        ["Optimization", "Findings, rewrites, regression, timing, code size and stack per target, code diff."],
        ["Reports", "Eight report types as PDF, HTML or JSON, with a sandboxed preview."],
        ["Settings", "Defaults, the tools found on the worker, and the execution safeguards."],
    ], [36 * mm, W - 36 * mm], S))
    story.append(Spacer(1, 8))
    story.append(KeepTogether([framed(shot("09_validation", W - 2, crop=(280, 0, 1800, 1120))),
                               Paragraph("Validation page for the FIR filter: 20 of 20 cases validated against MATLAB R2023a.", S["caption"])]))
    story.append(PageBreak())

    # safety
    story.append(Paragraph("Safety and honesty rules", S["h1"]))
    story.append(Paragraph("Uploaded MATLAB and generated C are treated as untrusted. The rules below are enforced in code and covered by automated tests.", S["body"]))
    story += bullets(S, [
        "The web server never compiles or runs anything. A separate worker process does, each job in a temporary "
        "directory that is deleted afterwards, under CPU-time, memory, process-count and wall-clock limits.",
        "Generated C must pass a source gate before compiling: only math.h, stdint.h, stdbool.h, stddef.h, float.h "
        "and limits.h are allowed, and calls such as system, fopen, malloc and socket are rejected.",
        "MATLAB files that call system, eval, file or network functions are never run, not even as the reference.",
        "Uploads are limited to MATLAB identifier names, 256 KB per file, 32 files and 2 MB per project.",
        "Reports open in a sandboxed frame, so nothing inside a report can run code.",
        "AI assistance is optional and advisory. It never edits generated code, and its key stays on the server.",
        "Results are never upgraded: compiled, executed and validated are separate statuses, and a speed-up is only "
        "reported when it is larger than the measurement noise.",
    ])
    story.append(Paragraph("Supported MATLAB", S["h2"]))
    story += bullets(S, [
        "Functions and local functions across multiple files, with types and fixed sizes from <font name='PlexMono'>arguments</font> blocks.",
        "Classes double, single, int8 to int32, uint8 to uint32 and logical, with MATLAB integer saturation and rounding.",
        "Control flow, matrix literals, matrix multiply, transpose, linear solves (mldivide), reductions and element-wise maths; 80 built-in functions.",
    ])
    story.append(Paragraph("Not supported", S["h2"]))
    story += bullets(S, [
        "Variable-size data, cell arrays, structs, strings, classdef, int64/uint64, and Simulink conversion "
        "(.slx files are listed for information only). Each is reported with a reason.",
    ])
    story.append(PageBreak())

    # status and deployment
    story.append(Paragraph("Current status and deployment", S["h1"]))
    story.append(table([
        ["Area", "Status"],
        ["Analysis, C generation, host compilation, sandboxed execution, validation against MATLAB, optimization, reports",
         "Implemented and covered by 100 automated tests, plus 7 tests that run MATLAB"],
        ["Cross compilation for Cortex-M4, Cortex-M0, RISC-V 32", "Compile-only. Code is not run on, or simulated for, the targets"],
        ["GNU Octave as reference, GCC as compiler, PostgreSQL", "Supported in code, not tested (not installed on the development machine)"],
        ["AI notes (Anthropic API)", "Implemented; not exercised against the live API because no key was configured"],
        ["User accounts and authentication, rate limiting, container sandbox", "Not implemented. Run on a trusted network or behind an authenticating proxy"],
        ["Validation on target hardware, cycle-accurate timing", "Not implemented"],
    ], [92 * mm, W - 92 * mm], S))
    story.append(Spacer(1, 8))
    story.append(Paragraph("Two ways to use it", S["h2"]))
    story.append(table([
        ["", "Hosted demo", "Full installation"],
        ["Where", DEMO.replace("https://", ""), "A machine or server you control (tested on Windows; Linux supported in code, untested)"],
        ["What it does", "Shows every page with results recorded from a real run. Read-only: it cannot convert new code.",
         "Everything: upload MATLAB, convert, compile, validate against MATLAB, optimize, export reports"],
        ["Needs", "A web browser", "Python 3.11 and Node.js; the C compiler comes with the Python packages. "
                                  "MATLAB is needed for validation against MATLAB; without it, C still compiles and runs."],
    ], [26 * mm, (W - 26 * mm) / 2, (W - 26 * mm) / 2], S))
    story.append(Spacer(1, 10))
    story.append(Paragraph(
        f'Installation steps are in docs/INSTALL.md in the <link href="{REPO}" color="#0864E8">repository</link>. '
        "Detailed capability tables and the architecture are in docs/CAPABILITIES.md and docs/ARCHITECTURE.md, and "
        "the per-case results of every example are in docs/examples/RESULTS.md.", S["body"]))

    doc = SimpleDocTemplate(str(OUT), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                            bottomMargin=20 * mm, title="m2c project brief", author="m2c",
                            subject="MATLAB to embedded C, checked against MATLAB")
    doc.build(story, onFirstPage=cover, onLaterPages=footer)
    print("wrote", OUT, f"{OUT.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    build()
