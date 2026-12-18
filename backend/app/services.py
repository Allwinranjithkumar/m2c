"""Pipeline operations shared by the API (cheap, parse-only work) and the worker (anything that
compiles or executes code)."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from m2c.ai import status as ai_status
from m2c.analysis import simulink
from m2c.analysis.analyzer import analyze_project, public
from m2c.codegen.config import CodegenConfig
from m2c.codegen.emitter import CodegenError, generate
from m2c.toolchain import compiler as CC
from m2c.validation import reference as R
from m2c.validation.testgen import generate_suite, input_specs

from . import db
from .db import (Activity, Analysis, Conversion, Job, Project, ReferenceCache, Setting, SourceFile, TestCase,
                 TestSuite)
from .settings import MAX_FILE_BYTES, MAX_FILES_PER_PROJECT, MAX_PROJECT_BYTES, MAX_SLX_BYTES

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,62}\.(m|slx)$")

DEFAULT_SETTINGS = {
    "codegen": CodegenConfig().to_dict(),
    "validation": {"reference_engine": "matlab", "abs_tol": 1e-12, "rel_tol": 1e-9, "single_abs_tol": 1e-5,
                   "single_rel_tol": 1e-4, "rel_mode": "element", "n_nominal": 6, "seed": 12345},
    "optimization": {"targets": ["host", "cortex-m4"], "bench_opt": "-O2"},
}


class UserError(ValueError):
    """Raised for invalid user input; mapped to HTTP 400/422."""


# ------------------------------------------------------------------ files
def validate_upload(name: str, data: bytes) -> tuple[str, str, bytes | None]:
    """Return (kind, text, blob). Rejects anything that is not a plain-text .m file or an .slx archive."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    if not NAME_RE.match(base):
        raise UserError(f"'{base}': file names must be a MATLAB identifier followed by .m or .slx")
    if base.lower().endswith(".slx"):
        if len(data) > MAX_SLX_BYTES:
            raise UserError(f"'{base}' is larger than {MAX_SLX_BYTES // (1024 * 1024)} MB")
        if not data.startswith(b"PK"):
            raise UserError(f"'{base}' is not an .slx (ZIP) archive")
        return "simulink", "", data
    if len(data) > MAX_FILE_BYTES:
        raise UserError(f"'{base}' is larger than {MAX_FILE_BYTES // 1024} KB")
    if b"\x00" in data:
        raise UserError(f"'{base}' contains binary data; only text MATLAB files are accepted")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1252")
        except UnicodeDecodeError:
            raise UserError(f"'{base}' is not valid UTF-8 or Windows-1252 text")
    if text.startswith("﻿"):
        text = text[1:]
    return "matlab", text.replace("\r\n", "\n"), None


def put_file(s: Session, project: Project, name: str, data: bytes) -> SourceFile:
    kind, text, blob = validate_upload(name, data)
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    existing = next((f for f in project.files if f.name == base), None)
    if existing is None and len(project.files) >= MAX_FILES_PER_PROJECT:
        raise UserError(f"a project can hold at most {MAX_FILES_PER_PROJECT} files")
    total = sum(f.size for f in project.files if f is not existing) + len(data)
    if total > MAX_PROJECT_BYTES:
        raise UserError(f"project sources would exceed {MAX_PROJECT_BYTES // (1024 * 1024)} MB")
    sha = hashlib.sha256(data).hexdigest()
    if existing:
        existing.content, existing.blob, existing.sha256, existing.size, existing.kind = text, blob, sha, len(data), kind
        f = existing
    else:
        f = SourceFile(project_id=project.id, name=base, kind=kind, content=text, blob=blob, sha256=sha,
                       size=len(data))
        s.add(f)
        project.files.append(f)
    return f


def sources_of(project: Project) -> dict[str, str]:
    return {f.name: f.content for f in project.files if f.kind == "matlab"}


def source_hash(sources: dict) -> str:
    h = hashlib.sha256()
    for k in sorted(sources):
        h.update(k.encode() + b"\0" + sources[k].encode() + b"\0")
    return h.hexdigest()


def log_activity(s: Session, project_id, kind: str, message: str):
    s.add(Activity(project_id=project_id, kind=kind, message=message))


# ------------------------------------------------------------------ settings
def get_settings(s: Session) -> dict:
    out = json.loads(json.dumps(DEFAULT_SETTINGS))
    for row in s.scalars(select(Setting)):
        if row.key in out and isinstance(row.value, dict):
            out[row.key].update(row.value)
    return out


def put_settings(s: Session, data: dict) -> dict:
    cur = get_settings(s)
    for key, val in data.items():
        if key not in DEFAULT_SETTINGS or not isinstance(val, dict):
            raise UserError(f"unknown settings section {key!r}")
        merged = {**cur[key], **{k: v for k, v in val.items() if k in DEFAULT_SETTINGS[key]}}
        if key == "codegen":
            try:
                CodegenConfig.from_dict(merged)
            except (AssertionError, TypeError, ValueError) as e:
                raise UserError(f"invalid code generation setting: {e}")
        if key == "validation":
            if merged["reference_engine"] not in ("matlab", "octave", "none"):
                raise UserError("reference_engine must be matlab, octave or none")
            for t in ("abs_tol", "rel_tol", "single_abs_tol", "single_rel_tol"):
                if not (0 <= float(merged[t]) < 1):
                    raise UserError(f"{t} must be between 0 and 1")
        if key == "optimization":
            bad = [t for t in merged["targets"] if t not in CC.TARGETS]
            if bad:
                raise UserError(f"unknown targets {bad}")
        row = s.get(Setting, key)
        if row:
            row.value = merged
        else:
            s.add(Setting(key=key, value=merged))
    return get_settings(s)


# ------------------------------------------------------------------ environment
_env_cache: dict = {}
_env_lock = threading.Lock()


def environment(refresh: bool = False) -> dict:
    with _env_lock:
        if refresh or not _env_cache:
            _env_cache.update(compiler=CC.compiler_info(), matlab=R.matlab_info(), octave=R.octave_info())
    return {**_env_cache, "ai": ai_status(), "targets": list(CC.TARGETS)}


# ------------------------------------------------------------------ analysis (parse-only, runs in the API)
def run_analysis(s: Session, project: Project, entry: str | None = None,
                 input_overrides: dict | None = None) -> Analysis:
    srcs = sources_of(project)
    if not srcs:
        raise UserError("the project has no MATLAB (.m) files")
    if input_overrides is None:
        input_overrides = project.entry_inputs or None
    rep = analyze_project(srcs, entry or project.entry, input_overrides)
    slx = []
    for f in project.files:
        if f.kind == "simulink" and f.blob:
            try:
                slx.append(simulink.inventory(f.blob, f.name))
            except simulink.SimulinkError as e:
                slx.append({"name": f.name, "experimental": True, "error": str(e)})
    a = Analysis(project_id=project.id, entry=rep.get("entry"), status=rep["feasibility"]["status"],
                 source_hash=source_hash(srcs), report=_jsonable({**public(rep), "entry_inputs": input_overrides}), simulink=slx or None)
    s.add(a)
    if rep.get("entry") and not project.entry:
        project.entry = rep["entry"]
    log_activity(s, project.id, "analysis", f"Analysis: {rep['feasibility']['status'].replace('_', ' ')} "
                                            f"(entry {rep.get('entry')})")
    s.flush()
    return a


def _jsonable(x):
    return json.loads(json.dumps(x, default=str))


def latest(s: Session, model, **filters):
    q = select(model)
    for k, v in filters.items():
        q = q.where(getattr(model, k) == v)
    return s.scalars(q.order_by(model.id.desc()).limit(1)).first()


# ------------------------------------------------------------------ test suites
def specs_signature(specs: list) -> str:
    return hashlib.sha256(json.dumps(specs, sort_keys=True, default=str).encode()).hexdigest()


def create_suite(s: Session, project: Project, seed: int | None = None, n_nominal: int | None = None,
                 name: str | None = None) -> TestSuite:
    st = get_settings(s)["validation"]
    srcs = sources_of(project)
    rep = analyze_project(srcs, project.entry, project.entry_inputs or None)
    if rep["feasibility"]["status"] == "not_convertible" or not rep.get("entry"):
        raise UserError("test cases need a convertible entry function with input types (an arguments block "
                        "or the project's entry input types)")
    seed = int(st["seed"] if seed is None else seed)
    n_nominal = int(st["n_nominal"] if n_nominal is None else n_nominal)
    if not (0 <= n_nominal <= 200):
        raise UserError("n_nominal must be between 0 and 200")
    suite = generate_suite(rep, seed=seed, n_nominal=n_nominal)
    specs = _jsonable(input_specs(rep))
    ts = TestSuite(project_id=project.id, name=name or f"Generated suite (seed {seed})", entry=rep["entry"],
                   seed=seed, inputs=specs, notes=suite.get("notes", []), signature=specs_signature(specs))
    s.add(ts)
    s.flush()
    for c in suite["cases"]:
        s.add(TestCase(suite_id=ts.id, case_no=c["id"], category=c["category"], description=c["description"],
                       inputs=c["inputs"], expect=c["expect"], origin="generated"))
    log_activity(s, project.id, "tests", f"Generated {len(suite['cases'])} test cases (seed {seed})")
    s.flush()
    return ts


def add_user_case(s: Session, suite: TestSuite, inputs: dict, description: str, expect: str,
                  category: str = "user") -> TestCase:
    if expect not in ("compare", "reject"):
        raise UserError("expect must be 'compare' or 'reject'")
    if len(suite.cases) >= 2000:
        raise UserError("suite is full")
    clean = {}
    for spec in suite.inputs:
        name = spec["name"]
        if name not in inputs:
            raise UserError(f"missing input '{name}'")
        v = inputs[name]
        vals = v if isinstance(v, list) else [v]
        n = int(spec["rows"]) * int(spec["cols"])
        if len(vals) != n:
            raise UserError(f"input '{name}' needs {n} value(s) ({spec['rows']}x{spec['cols']}, column-major), "
                            f"got {len(vals)}")
        out = []
        for x in vals:
            if isinstance(x, str) and x.lower() in ("nan", "inf", "-inf"):
                x = float(x)
            if isinstance(x, bool) or not isinstance(x, (int, float)):
                raise UserError(f"input '{name}' must contain numbers")
            out.append(float(x))
        clean[name] = out
    extra = set(inputs) - {sp["name"] for sp in suite.inputs}
    if extra:
        raise UserError(f"unknown input(s): {', '.join(sorted(extra))}")
    no = max((c.case_no for c in suite.cases), default=0) + 1
    tc = TestCase(suite_id=suite.id, case_no=no, category=category or "user", description=description[:500] or "user case",
                  inputs=clean, expect=expect, origin="user")
    s.add(tc)
    suite.cases.append(tc)
    s.flush()
    return tc


def suite_cases(suite: TestSuite) -> list[dict]:
    return [{"id": c.case_no, "category": c.category, "description": c.description, "inputs": c.inputs,
             "expect": c.expect, "origin": c.origin} for c in suite.cases]


# ------------------------------------------------------------------ jobs
def enqueue(s: Session, kind: str, project_id: int, target_id: int, params: dict | None = None) -> Job:
    j = Job(kind=kind, project_id=project_id, target_id=target_id, params=params or {}, status="queued", log=[])
    s.add(j)
    s.flush()
    return j


# ------------------------------------------------------------------ worker-side operations
def compile_check(files: dict, target: str, std: str) -> dict:
    """Compile every generated .c file to an object file for one target. Compile only: nothing runs."""
    cfiles = [n for n in files if n.endswith(".c")]
    out = {"ok": True, "target": target, "files": [], "warnings": [], "errors": [], "command": [],
           "compiler": None, "seconds": 0.0, "gate_violations": []}
    for c in cfiles:
        ordered = {c: files[c], **{k: v for k, v in files.items() if k != c}}
        r = CC.compile_sources(ordered, mode="obj", std=std, opt="-O2", target=target)
        out["files"].append({"file": c, "ok": r.ok})
        out["ok"] &= r.ok
        out["warnings"] += r.warnings
        out["errors"] += r.errors
        out["gate_violations"] += r.gate_violations
        out["command"] = r.command
        out["compiler"] = r.compiler
        out["seconds"] = round(out["seconds"] + r.seconds, 2)
    return out


def do_convert(s: Session, conv: Conversion, log) -> None:
    cfg = CodegenConfig.from_dict(conv.config)
    log("analysing MATLAB sources")
    rep = analyze_project(conv.sources, conv.config.get("entry"), conv.config.get("entry_inputs"))
    if rep["feasibility"]["status"] == "not_convertible":
        conv.status = "failed"
        conv.error = {"message": "analysis reports blocking errors", "diagnostics":
                      [d for d in public(rep)["diagnostics"] if d["severity"] == "error"]}
        return
    log("generating C")
    try:
        gen = generate(rep["_program"], cfg, conv.sources)
    except CodegenError as e:
        conv.status = "failed"
        conv.error = {"message": e.msg, "file": e.file, "line": e.line, "function": e.function}
        return
    conv.files, conv.trace, conv.functions = gen.files, gen.trace, gen.functions
    conv.decisions, conv.memory = _jsonable(gen.decisions), _jsonable(gen.memory)
    conv.entry_signature = gen.entry_signature
    conv.harness_info = _jsonable({**gen.harness_info, "header_name": gen.header_name})
    log(f"compiling for host ({cfg.c_standard}, -Wall -Wextra -pedantic)")
    comp = {"host": compile_check(gen.files, "host", cfg.c_standard), "targets": {}}
    targets = [cfg.target_arch] if cfg.target_arch != "host" else []
    for t in targets:
        log(f"compile-only check for {t}")
        comp["targets"][t] = compile_check(gen.files, t, cfg.c_standard)
    conv.compile = _jsonable(comp)
    ok = comp["host"]["ok"] and all(v["ok"] for v in comp["targets"].values())
    conv.status = "generated" if ok else "compile_failed"
    log(f"conversion {conv.status}: {len(gen.files)} files, {len(comp['host']['warnings'])} warning(s)")


def gen_from_conversion(conv: Conversion):
    return SimpleNamespace(files=conv.files, harness_info=conv.harness_info,
                           header_name=conv.harness_info["header_name"])


def reference_cache_get(s: Session, key: str):
    row = s.get(ReferenceCache, key)
    return {"key": key, "data": row.data} if row else None


def reference_cache_put(s: Session, ref: dict, results: dict):
    key = ref.get("key")
    if not key or not ref.get("available") or ref.get("error") or ref.get("cached"):
        return
    data = {**{k: v for k, v in ref.items() if k not in ("cached",)}, "results": results}
    row = s.get(ReferenceCache, key)
    if row:
        row.data = _jsonable(data)
    else:
        s.add(ReferenceCache(key=key, engine=ref.get("engine", ""), data=_jsonable(data)))


MATLAB_LOCK = threading.Lock()  # one MATLAB/Octave process per worker at a time


def reference_allowed(conv: Conversion) -> tuple[bool, str]:
    ok, why, _ = reference_sources(conv)
    return ok, why


def reference_sources(conv: Conversion) -> tuple[bool, str, dict]:
    """Whether MATLAB may run this conversion's sources, and the files it gets: only the files of the program
    reached from the entry function (driver scripts and unrelated files stay out of the run directory)."""
    rep = analyze_project(conv.sources, conv.config.get("entry"), conv.config.get("entry_inputs"))
    sec = rep.get("security", {})
    files = sec.get("program_files") or list(conv.sources)
    srcs = {k: v for k, v in conv.sources.items() if k in files}
    if not sec.get("matlab_execution_allowed"):
        return False, ("The program reached from the entry function contains calls that are never executed "
                       "(system access, eval, file I/O)."), srcs
    return True, "", srcs


def project_query(s: Session):
    return select(Project).order_by(Project.updated_at.desc())


def touch(project: Project):
    project.updated_at = db.utcnow()
