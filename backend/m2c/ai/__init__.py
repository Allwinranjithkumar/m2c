"""Optional AI assistance (Claude via the Anthropic Python SDK).

The deterministic pipeline never depends on this module. AI output is advisory text attached to a
project: explanations of an algorithm, suggested rewrites for unsupported constructs, comments on
optimization findings and report summaries. It never edits generated C. Any MATLAB change it
suggests has to be applied by the user and then go through analysis, conversion, compilation and
validation like every other change.

Credentials are read on the server only (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or an
`ant auth login` profile). Nothing here is sent to the browser except the model's answer.
"""
from __future__ import annotations

import json
import os
import time

MODEL = os.environ.get("M2C_AI_MODEL", "claude-opus-5-5")
MAX_SOURCE_BYTES = 120_000

TASKS = {
    "explain": "Explain what the MATLAB algorithm computes, step by step, for an embedded engineer who will "
               "review the generated C. Refer to MATLAB line numbers.",
    "unsupported": "For each diagnostic that blocks conversion, propose a MATLAB rewrite that stays inside the "
                   "fixed-size subset described in the context, keeps the numerical behaviour, and say what "
                   "behaviour could change. Do not propose C code.",
    "optimization": "Review the optimization findings and measurements. Say which recommendations are worth "
                    "applying for a small microcontroller target and why, and which carry numerical risk. Only "
                    "cite measurements that appear in the context.",
    "report": "Write a short engineering summary of this conversion for a project review: what was converted, "
              "the validation status as recorded, open risks and limitations. Use only facts in the context.",
}

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "detail": {"type": "string"},
                    "matlab_line": {"type": ["integer", "null"]},
                    "suggested_matlab": {"type": ["string", "null"]},
                    "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                },
                "required": ["title", "detail", "matlab_line", "suggested_matlab", "confidence"],
                "additionalProperties": False,
            },
        },
        "caveats": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "items", "caveats"],
    "additionalProperties": False,
}

SYSTEM = (
    "You assist engineers who convert MATLAB algorithms to embedded C with a deterministic compiler. "
    "The compiler, not you, generates the C code, and every result must be compiled and validated against "
    "MATLAB before anyone relies on it. Your answers are shown to the engineer as advisory notes.\n"
    "Rules: use only facts present in the provided context; never state that code was tested, validated, "
    "faster or smaller unless the context contains that measurement; when something is uncertain, say so in "
    "caveats. Supported MATLAB subset: real double/single/integer/logical scalars, vectors and matrices with "
    "sizes fixed at conversion time, entry-point input types from an arguments block, no cell arrays, "
    "structs, strings, complex numbers, dynamic growth, recursion, global/persistent variables, eval or file "
    "and system access."
)


def credentials_present() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    return os.environ.get("M2C_AI_USE_PROFILE") == "1"  # opt-in: use an `ant auth login` profile


def status() -> dict:
    try:
        import anthropic  # noqa: F401
        sdk = anthropic.__version__
    except Exception:  # pragma: no cover
        sdk = None
    enabled = os.environ.get("M2C_AI_DISABLED") != "1"
    available = bool(sdk) and enabled and credentials_present()
    reason = None
    if not sdk:
        reason = "The anthropic package is not installed on the server."
    elif not enabled:
        reason = "AI assistance is disabled by the server configuration (M2C_AI_DISABLED=1)."
    elif not credentials_present():
        reason = ("No server-side credentials. Run `ant auth login` and set M2C_AI_USE_PROFILE=1, or set "
                  "ANTHROPIC_API_KEY in the server environment.")
    return {"available": available, "model": MODEL, "sdk_version": sdk, "reason": reason}


def build_context(task: str, sources: dict, analysis: dict | None, extra: dict | None) -> str:
    parts = []
    size = 0
    for name, text in sorted(sources.items()):
        numbered = "\n".join(f"{i:4d}  {l}" for i, l in enumerate(text.split("\n"), 1))
        size += len(numbered)
        if size > MAX_SOURCE_BYTES:
            raise ValueError("The MATLAB sources are too large to send in one request "
                             f"(limit {MAX_SOURCE_BYTES // 1000} kB).")
        parts.append(f"<matlab_file name=\"{name}\">\n{numbered}\n</matlab_file>")
    if analysis:
        keep = {k: analysis.get(k) for k in ("entry", "feasibility", "diagnostics", "hazards", "builtins",
                                             "dynamic_memory", "summary")}
        parts.append("<analysis>\n" + json.dumps(keep, default=str)[:60_000] + "\n</analysis>")
    for k, v in (extra or {}).items():
        parts.append(f"<{k}>\n" + json.dumps(v, default=str)[:60_000] + f"\n</{k}>")
    parts.append(f"<task>\n{TASKS[task]}\n</task>")
    return "\n\n".join(parts)


def ask(task: str, sources: dict, analysis: dict | None = None, extra: dict | None = None) -> dict:
    """Run one advisory request. Returns a record with the parsed answer or an error; never raises for
    API problems so the caller can store the outcome."""
    if task not in TASKS:
        raise ValueError(f"unknown AI task {task!r}")
    st = status()
    rec = {"task": task, "model": MODEL, "advisory": True, "created": time.time(), "answer": None,
           "error": None, "usage": None, "stop_reason": None}
    if not st["available"]:
        rec["error"] = st["reason"]
        return rec
    import anthropic

    content = build_context(task, sources, analysis, extra)
    client = anthropic.Anthropic(timeout=180.0)
    t0 = time.time()
    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.AuthenticationError:
        rec["error"] = "The server's Anthropic credentials were rejected."
        return rec
    except anthropic.RateLimitError:
        rec["error"] = "The AI service is rate limiting requests; try again later."
        return rec
    except anthropic.BadRequestError as e:
        rec["error"] = f"The AI request was rejected: {e.message}"
        return rec
    except anthropic.APIStatusError as e:
        rec["error"] = f"AI service error ({e.status_code})."
        return rec
    except anthropic.APIConnectionError:
        rec["error"] = "Could not reach the AI service from the server."
        return rec
    rec["seconds"] = round(time.time() - t0, 1)
    rec["stop_reason"] = resp.stop_reason
    rec["served_by"] = resp.model
    rec["usage"] = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
    if resp.stop_reason == "refusal":
        rec["error"] = "The model declined this request."
        return rec
    if resp.stop_reason == "max_tokens":
        rec["error"] = "The answer was cut off at the output limit."
        return rec
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        rec["answer"] = json.loads(text)
    except json.JSONDecodeError:
        rec["error"] = "The model returned output that is not valid JSON."
    return rec
