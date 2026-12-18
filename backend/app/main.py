"""HTTP API. Run with `uvicorn app.main:app` from the backend directory."""
from __future__ import annotations

import atexit
import io
import json
import os
import re
import subprocess
import sys
import zipfile
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import m2c
from m2c import ai as AI
from m2c import reports as RP
from m2c.analysis.builtins import catalogue
from m2c.codegen.config import CodegenConfig
from m2c.optimize.engine import OPTIONS as OPT_OPTIONS

from . import github_import as GH
from . import services as SV
from . import experiments as EXP
from .db import (Activity, AIAdvice, Analysis, Conversion, Experiment, ExperimentReport, Job, OptimizationRun, Project,
                 SessionLocal, SourceFile, TestCase, TestSuite, ValidationRun, init_db)
from .seed import seed_examples
from .settings import BACKEND_DIR, CORS_ORIGINS, FRONTEND_DIST, SPAWN_WORKER, WORKER_THREADS

_worker = None


def finite_json(x):
    """JSON has no NaN/Inf; encode them as the strings "NaN", "Inf", "-Inf" (the UI and the user-case
    endpoint use the same spelling)."""
    if isinstance(x, float):
        if x != x:
            return "NaN"
        if x in (float("inf"), float("-inf")):
            return "Inf" if x > 0 else "-Inf"
        return x
    if isinstance(x, dict):
        return {k: finite_json(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [finite_json(v) for v in x]
    return x


class SafeJSONResponse(JSONResponse):
    def render(self, content) -> bytes:
        return json.dumps(finite_json(content), ensure_ascii=False, allow_nan=False, separators=(",", ":"),
                          default=str).encode("utf-8")


def start_worker():
    global _worker
    env = dict(os.environ, M2C_PARENT_PID=str(os.getpid()), M2C_WORKER_THREADS=str(WORKER_THREADS))
    _worker = subprocess.Popen([sys.executable, "-m", "app.worker"], cwd=str(BACKEND_DIR), env=env)
    atexit.register(stop_worker)


def stop_worker():
    if _worker and _worker.poll() is None:
        _worker.terminate()
        try:
            _worker.wait(10)
        except subprocess.TimeoutExpired:
            _worker.kill()


@asynccontextmanager
async def lifespan(_app):
    init_db()
    with SessionLocal() as s:
        seed_examples(s)
        s.commit()
    if SPAWN_WORKER:
        start_worker()
    yield
    stop_worker()


app = FastAPI(title="m2c - MATLAB to Embedded C", version=m2c.__version__, lifespan=lifespan,
              default_response_class=SafeJSONResponse,
              docs_url="/api/docs", openapi_url="/api/openapi.json")
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/reports") or "/reports/" in request.url.path:
        resp.headers.setdefault("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
    return resp


@app.exception_handler(SV.UserError)
async def user_error(_req, exc: SV.UserError):
    return SafeJSONResponse(status_code=422, content={"detail": str(exc)})


def get_db():
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def must(obj, what="resource"):
    if obj is None:
        raise HTTPException(404, f"{what} not found")
    return obj


# ------------------------------------------------------------------ serializers
def iso(d):
    return d.isoformat() + "Z" if d else None


def ser_project(p: Project, s: Session, detail=False) -> dict:
    a = SV.latest(s, Analysis, project_id=p.id)
    c = SV.latest(s, Conversion, project_id=p.id)
    v = SV.latest(s, ValidationRun, project_id=p.id)
    o = SV.latest(s, OptimizationRun, project_id=p.id)
    srcs = SV.sources_of(p)
    out = {"id": p.id, "name": p.name, "description": p.description, "entry": p.entry,
           "example": p.example_key, "entry_inputs": p.entry_inputs,
           "source_info": ({k: v for k, v in p.source_info.items() if k != "license_text"} if p.source_info else None),
           "created_at": iso(p.created_at), "updated_at": iso(p.updated_at),
           "file_count": len(p.files), "source_hash": SV.source_hash(srcs),
           "analysis": {"id": a.id, "status": a.status, "created_at": iso(a.created_at),
                        "stale": a.source_hash != SV.source_hash(srcs)} if a else None,
           "conversion": {"id": c.id, "status": c.status, "created_at": iso(c.created_at),
                          "stale": c.source_hash != SV.source_hash(srcs)} if c else None,
           "validation": {"id": v.id, "status": v.status, "created_at": iso(v.created_at),
                          "conversion_id": v.conversion_id, "summary": v.summary} if v else None,
           "optimization": {"id": o.id, "status": o.status, "created_at": iso(o.created_at),
                            "options": o.options} if o else None}
    if detail:
        out["files"] = [ser_file(f, content=False) for f in p.files]
    return out


def ser_file(f: SourceFile, content=True) -> dict:
    d = {"id": f.id, "name": f.name, "kind": f.kind, "size": f.size, "sha256": f.sha256,
         "lines": f.content.count("\n") + 1 if f.kind == "matlab" else None, "updated_at": iso(f.updated_at)}
    if content:
        d["content"] = f.content if f.kind == "matlab" else None
    return d


def ser_analysis(a: Analysis) -> dict:
    return {"id": a.id, "project_id": a.project_id, "created_at": iso(a.created_at), "entry": a.entry,
            "status": a.status, "source_hash": a.source_hash, "report": a.report, "simulink": a.simulink}


def ser_conversion(c: Conversion, full=True) -> dict:
    d = {"id": c.id, "project_id": c.project_id, "analysis_id": c.analysis_id, "created_at": iso(c.created_at),
         "status": c.status, "config": c.config, "error": c.error, "job_id": c.job_id,
         "entry_signature": c.entry_signature, "source_hash": c.source_hash}
    if full:
        d.update(files=c.files, trace=c.trace, functions=c.functions, decisions=c.decisions, memory=c.memory,
                 compile=c.compile, sources=c.sources, harness_info=c.harness_info)
    return d


def ser_job(j: Job) -> dict:
    return {"id": j.id, "kind": j.kind, "project_id": j.project_id, "target_id": j.target_id, "status": j.status,
            "log": j.log, "error": j.error, "worker": j.worker, "created_at": iso(j.created_at),
            "started_at": iso(j.started_at), "finished_at": iso(j.finished_at)}


def ser_validation(v: ValidationRun, full=True) -> dict:
    d = {"id": v.id, "conversion_id": v.conversion_id, "suite_id": v.suite_id, "project_id": v.project_id,
         "created_at": iso(v.created_at), "status": v.status, "reference_engine": v.reference_engine,
         "tolerance": v.tolerance, "summary": v.summary, "job_id": v.job_id}
    if full:
        d["record"] = v.record
    return d


def ser_opt(o: OptimizationRun, full=True) -> dict:
    d = {"id": o.id, "conversion_id": o.conversion_id, "project_id": o.project_id, "created_at": iso(o.created_at),
         "status": o.status, "options": o.options, "params": o.params, "job_id": o.job_id}
    if full:
        d["record"] = o.record
    elif o.record:
        r = o.record
        d["brief"] = {"regression_passed": r.get("regression_passed"),
                      "verdict": ((r.get("benchmark") or {}).get("comparison") or {}).get("verdict"),
                      "findings": len(r.get("findings") or [])}
    return d


def ser_suite(t: TestSuite, cases=True) -> dict:
    d = {"id": t.id, "project_id": t.project_id, "name": t.name, "created_at": iso(t.created_at),
         "entry": t.entry, "seed": t.seed, "inputs": t.inputs, "notes": t.notes, "case_count": len(t.cases)}
    if cases:
        d["cases"] = [{"id": c.id, "case_no": c.case_no, "category": c.category, "description": c.description,
                       "inputs": c.inputs, "expect": c.expect, "origin": c.origin} for c in t.cases]
    return d


# ------------------------------------------------------------------ system
@app.get("/api/health")
def health():
    return {"ok": True, "version": m2c.__version__}


@app.get("/api/environment")
def environment(refresh: bool = False):
    e = SV.environment(refresh)
    return {"m2c": m2c.__version__, "compiler": e["compiler"], "matlab": e["matlab"], "octave": e["octave"],
            "ai": e["ai"], "targets": e["targets"], "worker_mode": "local subprocess" if SPAWN_WORKER else "external",
            "optimization_options": OPT_OPTIONS}


@app.get("/api/dashboard")
def dashboard(s: Session = Depends(get_db)):
    counts = {"projects": s.scalar(select(func.count(Project.id))),
              "conversions": s.scalar(select(func.count(Conversion.id))),
              "validation_runs": s.scalar(select(func.count(ValidationRun.id))),
              "optimization_runs": s.scalar(select(func.count(OptimizationRun.id))),
              "test_cases": s.scalar(select(func.count(TestCase.id)))}
    by_status = dict(s.execute(select(ValidationRun.status, func.count()).group_by(ValidationRun.status)).all())
    projects = [ser_project(p, s) for p in s.scalars(SV.project_query(s).limit(50))]
    acts = s.scalars(select(Activity).order_by(Activity.id.desc()).limit(25)).all()
    names = {p["id"]: p["name"] for p in projects}
    jobs = s.scalars(select(Job).where(Job.status.in_(["queued", "running"])).order_by(Job.id)).all()
    return {"counts": counts, "validation_status_counts": by_status, "projects": projects,
            "activity": [{"id": a.id, "created_at": iso(a.created_at), "project_id": a.project_id,
                          "project": names.get(a.project_id), "kind": a.kind, "message": a.message} for a in acts],
            "active_jobs": [ser_job(j) for j in jobs]}


@app.get("/api/builtins")
def builtins():
    return catalogue()


@app.get("/api/settings")
def get_settings(s: Session = Depends(get_db)):
    return SV.get_settings(s)


@app.put("/api/settings")
def put_settings(body: dict, s: Session = Depends(get_db)):
    out = SV.put_settings(s, body)
    SV.log_activity(s, None, "settings", "Default settings updated")
    return out


# ------------------------------------------------------------------ projects and files
class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=4000)


class InputType(BaseModel):
    cls: str = Field(alias="class")
    rows: int = Field(ge=1, le=65536)
    cols: int = Field(ge=1, le=65536)


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    entry: str | None = Field(default=None, max_length=64)
    # {} clears them; omitted leaves them unchanged
    entry_inputs: dict[str, InputType] | None = None


ENTRY_CLASSES = ("double", "single", "int8", "int16", "int32", "uint8", "uint16", "uint32", "logical")


@app.get("/api/projects")
def list_projects(s: Session = Depends(get_db)):
    return [ser_project(p, s) for p in s.scalars(SV.project_query(s))]


@app.post("/api/projects", status_code=201)
def create_project(body: ProjectIn, s: Session = Depends(get_db)):
    p = Project(name=body.name.strip(), description=body.description.strip())
    s.add(p)
    s.flush()
    SV.log_activity(s, p.id, "project", f"Project '{p.name}' created")
    return ser_project(p, s, detail=True)


class GitHubImportIn(BaseModel):
    url: str = Field(max_length=200)
    ref: str = Field(default="HEAD", max_length=100)
    name: str | None = Field(default=None, max_length=120)


@app.post("/api/projects/import/github", status_code=201)
def import_github(body: GitHubImportIn, s: Session = Depends(get_db)):
    """Create a project from the .m files of a public GitHub repository at one commit (nothing is run)."""
    try:
        owner, repo = GH.parse_url(body.url)
        archive = GH.read_archive(GH.fetch(owner, repo, body.ref.strip() or "HEAD"))
    except GH.ImportError_ as e:
        raise HTTPException(422, str(e))
    if not archive["files"]:
        raise HTTPException(422, "the repository has no .m files")
    p = Project(name=(body.name or f"{owner}/{repo}").strip()[:120],
                description=f"Imported from https://github.com/{owner}/{repo}")
    s.add(p)
    s.flush()
    imported, skipped, seen = [], [], set()
    for path in sorted(archive["files"], key=lambda x: (x.count("/"), x.lower())):
        data, base = archive["files"][path], path.rsplit("/", 1)[-1]
        if base.lower() in seen:
            skipped.append((path, "a file with the same name was already imported from another folder"))
            continue
        try:
            SV.put_file(s, p, base, data)
        except SV.UserError as e:
            skipped.append((path, str(e)))
            continue
        seen.add(base.lower())
        imported.append((path, base, len(data), GH.sha256(data)))
    if not imported:
        raise HTTPException(422, "none of the repository's .m files could be imported: "
                            + "; ".join(f"{a}: {b}" for a, b in skipped[:5]))
    p.source_info = GH.provenance(owner, repo, body.ref, archive, imported, skipped)
    commit = (p.source_info["commit"] or body.ref)[:12]
    SV.log_activity(s, p.id, "project", f"Imported {len(imported)} file(s) from {owner}/{repo} at {commit}")
    s.flush()
    try:
        SV.run_analysis(s, p)
    except SV.UserError:
        pass
    return ser_project(p, s, detail=True)


@app.get("/api/projects/{pid}")
def get_project(pid: int, s: Session = Depends(get_db)):
    return ser_project(must(s.get(Project, pid), "project"), s, detail=True)


@app.patch("/api/projects/{pid}")
def patch_project(pid: int, body: ProjectPatch, s: Session = Depends(get_db)):
    p = must(s.get(Project, pid), "project")
    data = body.model_dump(exclude_none=True, by_alias=True)
    inputs = data.pop("entry_inputs", None)
    for k, v in data.items():
        setattr(p, k, v.strip() if isinstance(v, str) else v)
    if inputs is not None:
        for name, t in inputs.items():
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,62}", name):
                raise HTTPException(422, f"'{name}' is not a MATLAB identifier")
            if t["class"] not in ENTRY_CLASSES:
                raise HTTPException(422, f"class of '{name}' must be one of {', '.join(ENTRY_CLASSES)}")
            if t["rows"] * t["cols"] > 1_000_000:
                raise HTTPException(422, f"'{name}' is larger than 1,000,000 elements")
        p.entry_inputs = inputs or None
    SV.touch(p)
    if inputs is not None and SV.sources_of(p):
        SV.run_analysis(s, p)  # the verdict depends on the input types
    return ser_project(p, s, detail=True)


@app.delete("/api/projects/{pid}", status_code=204)
def delete_project(pid: int, s: Session = Depends(get_db)):
    p = must(s.get(Project, pid), "project")
    if s.scalar(select(func.count(Job.id)).where(Job.project_id == pid, Job.status.in_(["queued", "running"]))):
        raise HTTPException(409, "the project has jobs in progress")
    s.delete(p)
    SV.log_activity(s, None, "project", f"Project '{p.name}' deleted")
    return Response(status_code=204)


@app.post("/api/projects/{pid}/files")
async def upload_files(pid: int, files: list[UploadFile] = File(...), s: Session = Depends(get_db)):
    p = must(s.get(Project, pid), "project")
    if len(files) > 32:
        raise HTTPException(422, "too many files in one upload")
    out = []
    for uf in files:
        data = await uf.read(SV.MAX_SLX_BYTES + 1)
        out.append(ser_file(SV.put_file(s, p, uf.filename or "", data), content=False))
    SV.touch(p)
    SV.log_activity(s, p.id, "files", f"Uploaded {', '.join(f['name'] for f in out)}")
    return out


class FileIn(BaseModel):
    name: str = Field(max_length=80)
    content: str = Field(max_length=SV.MAX_FILE_BYTES)


@app.post("/api/projects/{pid}/files/text")
def put_text_file(pid: int, body: FileIn, s: Session = Depends(get_db)):
    p = must(s.get(Project, pid), "project")
    if not body.name.endswith(".m"):
        raise HTTPException(422, "text files must be .m files")
    f = SV.put_file(s, p, body.name, body.content.encode("utf-8"))
    SV.touch(p)
    return ser_file(f)


@app.get("/api/files/{fid}")
def get_file(fid: int, s: Session = Depends(get_db)):
    return ser_file(must(s.get(SourceFile, fid), "file"))


@app.delete("/api/files/{fid}", status_code=204)
def delete_file(fid: int, s: Session = Depends(get_db)):
    f = must(s.get(SourceFile, fid), "file")
    p = s.get(Project, f.project_id)
    s.delete(f)
    SV.touch(p)
    SV.log_activity(s, p.id, "files", f"Deleted {f.name}")
    return Response(status_code=204)


# ------------------------------------------------------------------ analysis
class AnalyzeIn(BaseModel):
    entry: str | None = None


@app.post("/api/projects/{pid}/analyze")
def analyze(pid: int, body: AnalyzeIn | None = None, s: Session = Depends(get_db)):
    p = must(s.get(Project, pid), "project")
    if body and body.entry:
        p.entry = body.entry
    a = SV.run_analysis(s, p, body.entry if body else None)
    return ser_analysis(a)


@app.get("/api/projects/{pid}/analysis")
def latest_analysis(pid: int, s: Session = Depends(get_db)):
    must(s.get(Project, pid), "project")
    return ser_analysis(must(SV.latest(s, Analysis, project_id=pid), "analysis"))


# ------------------------------------------------------------------ conversion
@app.post("/api/projects/{pid}/convert", status_code=202)
def convert(pid: int, body: dict | None = None, s: Session = Depends(get_db)):
    p = must(s.get(Project, pid), "project")
    srcs = SV.sources_of(p)
    if not srcs:
        raise HTTPException(422, "the project has no MATLAB files")
    cfg_in = {**SV.get_settings(s)["codegen"], **(body or {}).get("config", {})}
    try:
        cfg = CodegenConfig.from_dict(cfg_in).to_dict()
    except (AssertionError, TypeError, ValueError) as e:
        raise HTTPException(422, f"invalid configuration: {e}")
    a = SV.latest(s, Analysis, project_id=pid)
    if (a is None or a.source_hash != SV.source_hash(srcs)
            or (a.report or {}).get("entry_inputs") != (p.entry_inputs or None)):
        a = SV.run_analysis(s, p)
    if a.status == "not_convertible":
        raise HTTPException(422, "analysis reports blocking errors; see the analysis report")
    cfg["entry"] = a.entry
    cfg["entry_inputs"] = p.entry_inputs or None
    c = Conversion(project_id=pid, analysis_id=a.id, status="queued", source_hash=a.source_hash, sources=srcs,
                   config=cfg)
    s.add(c)
    s.flush()
    j = SV.enqueue(s, "convert", pid, c.id)
    c.job_id = j.id
    SV.touch(p)
    return {"conversion": ser_conversion(c, full=False), "job": ser_job(j)}


@app.get("/api/projects/{pid}/conversions")
def list_conversions(pid: int, s: Session = Depends(get_db)):
    q = select(Conversion).where(Conversion.project_id == pid).order_by(Conversion.id.desc())
    return [ser_conversion(c, full=False) for c in s.scalars(q)]


@app.get("/api/conversions/{cid}")
def get_conversion(cid: int, s: Session = Depends(get_db)):
    return ser_conversion(must(s.get(Conversion, cid), "conversion"))


@app.get("/api/conversions/{cid}/download")
def download_conversion(cid: int, s: Session = Depends(get_db)):
    c = must(s.get(Conversion, cid), "conversion")
    if not c.files:
        raise HTTPException(409, "the conversion has no generated files")
    p = s.get(Project, c.project_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, t in sorted(c.files.items()):
            z.writestr(f"generated/{n}", t)
        z.writestr("traceability.json", json.dumps({"functions": c.functions, "lines": c.trace}, indent=1))
        z.writestr("config.json", json.dumps(c.config, indent=1))
    stem = "".join(ch if ch.isalnum() else "_" for ch in p.name)[:40] or "project"
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{stem}_conversion_{cid}.zip"'})


# ------------------------------------------------------------------ test suites
class SuiteIn(BaseModel):
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    n_nominal: int | None = Field(default=None, ge=0, le=200)
    name: str | None = Field(default=None, max_length=120)


class CaseIn(BaseModel):
    inputs: dict
    description: str = Field(default="", max_length=500)
    expect: str = "compare"
    category: str = Field(default="user", pattern=r"^[a-z][a-z0-9_]{0,39}$")


@app.post("/api/projects/{pid}/suites", status_code=201)
def create_suite(pid: int, body: SuiteIn | None = None, s: Session = Depends(get_db)):
    p = must(s.get(Project, pid), "project")
    b = body or SuiteIn()
    return ser_suite(SV.create_suite(s, p, b.seed, b.n_nominal, b.name))


@app.get("/api/projects/{pid}/suites")
def list_suites(pid: int, s: Session = Depends(get_db)):
    q = select(TestSuite).where(TestSuite.project_id == pid).order_by(TestSuite.id.desc())
    return [ser_suite(t, cases=False) for t in s.scalars(q)]


@app.get("/api/suites/{sid}")
def get_suite(sid: int, s: Session = Depends(get_db)):
    return ser_suite(must(s.get(TestSuite, sid), "suite"))


@app.post("/api/suites/{sid}/cases", status_code=201)
def add_case(sid: int, body: CaseIn, s: Session = Depends(get_db)):
    t = must(s.get(TestSuite, sid), "suite")
    c = SV.add_user_case(s, t, body.inputs, body.description, body.expect, body.category)
    SV.log_activity(s, t.project_id, "tests", f"Added user test case {c.case_no} to suite #{t.id}")
    return {"id": c.id, "case_no": c.case_no}


@app.delete("/api/cases/{case_id}", status_code=204)
def delete_case(case_id: int, s: Session = Depends(get_db)):
    c = must(s.get(TestCase, case_id), "case")
    if c.origin != "user":
        raise HTTPException(409, "generated cases are part of the reproducible suite and cannot be deleted")
    s.delete(c)
    return Response(status_code=204)


@app.delete("/api/suites/{sid}", status_code=204)
def delete_suite(sid: int, s: Session = Depends(get_db)):
    s.delete(must(s.get(TestSuite, sid), "suite"))
    return Response(status_code=204)


# ------------------------------------------------------------------ validation
class ValidateIn(BaseModel):
    suite_id: int | None = None
    reference_engine: str | None = None
    tolerance: dict | None = None


def _suite_for(s: Session, conv: Conversion, suite_id: int | None) -> TestSuite:
    if suite_id:
        t = must(s.get(TestSuite, suite_id), "suite")
        if t.project_id != conv.project_id:
            raise HTTPException(422, "suite belongs to another project")
    else:
        t = SV.latest(s, TestSuite, project_id=conv.project_id)
        if t is None:
            t = SV.create_suite(s, s.get(Project, conv.project_id))
    if t.entry != (conv.harness_info or {}).get("entry"):
        raise HTTPException(422, "the suite was generated for a different entry function")
    sig_now = [{"name": n, "class": ty["class"], "rows": ty["rows"], "cols": ty["cols"]}
               for n, ty in conv.harness_info["params"]]
    sig_suite = [{"name": x["name"], "class": x["class"], "rows": x["rows"], "cols": x["cols"]} for x in t.inputs]
    if sig_now != sig_suite:
        raise HTTPException(422, "the suite's input types no longer match the entry function; generate a new suite")
    return t


@app.post("/api/conversions/{cid}/validate", status_code=202)
def start_validation(cid: int, body: ValidateIn | None = None, s: Session = Depends(get_db)):
    c = must(s.get(Conversion, cid), "conversion")
    if c.status not in ("generated", "compile_failed") or not c.files:
        raise HTTPException(409, "the conversion has not produced code yet")
    b = body or ValidateIn()
    st = SV.get_settings(s)["validation"]
    engine = b.reference_engine or st["reference_engine"]
    if engine not in ("matlab", "octave", "none"):
        raise HTTPException(422, "reference_engine must be matlab, octave or none")
    tol = {k: st[k] for k in ("abs_tol", "rel_tol", "single_abs_tol", "single_rel_tol", "rel_mode")}
    tol.update({k: v for k, v in (b.tolerance or {}).items() if k in tol})
    t = _suite_for(s, c, b.suite_id)
    v = ValidationRun(conversion_id=cid, suite_id=t.id, project_id=c.project_id, status="queued",
                      reference_engine=engine, tolerance=tol)
    s.add(v)
    s.flush()
    j = SV.enqueue(s, "validate", c.project_id, v.id)
    v.job_id = j.id
    return {"validation": ser_validation(v, full=False), "job": ser_job(j)}


@app.get("/api/projects/{pid}/validations")
def list_validations(pid: int, s: Session = Depends(get_db)):
    q = select(ValidationRun).where(ValidationRun.project_id == pid).order_by(ValidationRun.id.desc())
    return [ser_validation(v, full=False) for v in s.scalars(q)]


@app.get("/api/validations/{vid}")
def get_validation(vid: int, s: Session = Depends(get_db)):
    return ser_validation(must(s.get(ValidationRun, vid), "validation run"))


# ------------------------------------------------------------------ optimization
class OptimizeIn(BaseModel):
    options: list[str] = []
    suite_id: int | None = None
    reference_engine: str | None = None
    targets: list[str] | None = None


@app.post("/api/conversions/{cid}/optimize", status_code=202)
def start_optimization(cid: int, body: OptimizeIn, s: Session = Depends(get_db)):
    c = must(s.get(Conversion, cid), "conversion")
    if c.status != "generated":
        raise HTTPException(409, "optimization needs a conversion that compiled")
    bad = [o for o in body.options if o not in OPT_OPTIONS]
    if bad:
        raise HTTPException(422, f"unknown optimization options {bad}")
    st = SV.get_settings(s)
    targets = body.targets or st["optimization"]["targets"]
    bad = [t for t in targets if t not in SV.CC.TARGETS]
    if bad:
        raise HTTPException(422, f"unknown targets {bad}")
    engine = body.reference_engine or st["validation"]["reference_engine"]
    t = _suite_for(s, c, body.suite_id) if body.options else None
    tol = {k: st["validation"][k] for k in ("abs_tol", "rel_tol", "single_abs_tol", "single_rel_tol", "rel_mode")}
    params = {"suite_id": t.id if t else None, "reference_engine": engine, "targets": targets, "tolerance": tol,
              "bench_opt": st["optimization"]["bench_opt"]}
    o = OptimizationRun(conversion_id=cid, project_id=c.project_id, status="queued", options=body.options,
                        params=params)
    s.add(o)
    s.flush()
    j = SV.enqueue(s, "optimize", c.project_id, o.id)
    o.job_id = j.id
    return {"optimization": ser_opt(o, full=False), "job": ser_job(j)}


@app.get("/api/projects/{pid}/optimizations")
def list_optimizations(pid: int, s: Session = Depends(get_db)):
    q = select(OptimizationRun).where(OptimizationRun.project_id == pid).order_by(OptimizationRun.id.desc())
    return [ser_opt(o, full=False) for o in s.scalars(q)]


@app.get("/api/optimizations/{oid}")
def get_optimization(oid: int, s: Session = Depends(get_db)):
    return ser_opt(must(s.get(OptimizationRun, oid), "optimization run"))


# ------------------------------------------------------------------ jobs
@app.get("/api/jobs/{jid}")
def get_job(jid: int, s: Session = Depends(get_db)):
    return ser_job(must(s.get(Job, jid), "job"))


@app.get("/api/jobs")
def list_jobs(project_id: int | None = None, s: Session = Depends(get_db)):
    q = select(Job).order_by(Job.id.desc()).limit(100)
    if project_id:
        q = q.where(Job.project_id == project_id)
    return [ser_job(j) for j in s.scalars(q)]


# ------------------------------------------------------------------ reports
def report_context(s: Session, p: Project, conversion_id: int | None = None) -> dict:
    a = SV.latest(s, Analysis, project_id=p.id)
    c = s.get(Conversion, conversion_id) if conversion_id else SV.latest(s, Conversion, project_id=p.id)
    if c is not None and c.project_id != p.id:
        raise HTTPException(422, "conversion belongs to another project")
    v = SV.latest(s, ValidationRun, conversion_id=c.id) if c else None
    o = SV.latest(s, OptimizationRun, conversion_id=c.id) if c else None
    env = SV.environment()
    conv = None
    if c:
        conv = ser_conversion(c)
        conv["config"] = {k: v_ for k, v_ in c.config.items()}
    return {"project": {"id": p.id, "name": p.name, "description": p.description},
            "analysis": a.report if a else None, "conversion": conv,
            "validation": v.record if v and v.record else None,
            "optimization": o.record if o and o.record else None,
            "sources": c.sources if c else SV.sources_of(p),
            "environment": RP.environment(env["compiler"], env["matlab"], env["octave"]),
            "record_ids": {"analysis_id": a.id if a else None, "conversion_id": c.id if c else None,
                           "validation_run_id": v.id if v else None, "optimization_run_id": o.id if o else None}}


@app.get("/api/projects/{pid}/reports/{kind}")
def get_report(pid: int, kind: str, format: str = Query("json", pattern="^(json|html|pdf)$"),
               conversion_id: int | None = None, download: bool = False, s: Session = Depends(get_db)):
    p = must(s.get(Project, pid), "project")
    if kind not in RP.KINDS:
        raise HTTPException(404, f"unknown report kind; use one of {', '.join(RP.KINDS)}")
    rep = RP.build(kind, report_context(s, p, conversion_id))
    body, mime = RP.render(rep, format)
    headers = {}
    if download:
        stem = "".join(ch if ch.isalnum() else "_" for ch in p.name)[:40]
        headers["Content-Disposition"] = f'attachment; filename="{stem}_{kind}_report.{format}"'
    return Response(body, media_type=mime, headers=headers)


# ------------------------------------------------------------------ engineering experiments
class ExperimentIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    conversion_id: int
    validation_id: int
    optimization_id: int | None = None
    driver_script: str | None = Field(default=None, max_length=80)
    bench_case_id: int
    script_reps: int = Field(default=5, ge=1, le=50)
    entry_reps: int = Field(default=30, ge=5, le=200)
    c_rounds: int = Field(default=5, ge=1, le=15)
    interleaved_rounds: int = Field(default=21, ge=3, le=61)
    platform_fixes: list[str] = Field(default_factory=list, max_length=30)
    use_matlab: bool = True  # False skips the MATLAB stage (original run and MATLAB timing)


def ser_experiment(e: Experiment, s: Session, full=False) -> dict:
    p = s.get(Project, e.project_id)
    rec = e.record or {}
    va = (rec.get("validation") or {}).get("summary") or {}
    b = rec.get("benchmarks") or {}
    reports = s.scalars(select(ExperimentReport).where(ExperimentReport.experiment_id == e.id)
                        .order_by(ExperimentReport.version.desc())).all()
    out = {"id": e.id, "project_id": e.project_id, "project": p.name if p else None, "title": e.title,
           "created_at": iso(e.created_at), "status": e.status, "params": e.params, "job_id": e.job_id,
           "brief": {"conversion_status": (rec.get("conversion") or {}).get("compile", {}).get("host", {}).get("ok")
                     if rec else None,
                     "validation_status": va.get("status"), "passed": va.get("passed"), "cases": va.get("cases"),
                     "speedup_median": (b.get("speedup_matlab_over_c") or {}).get("median"),
                     "optimization_verdict": (b.get("c_vs_opt") or {}).get("verdict")} if rec else None,
           "reports": [{"id": r.id, "version": r.version, "created_at": iso(r.created_at), "note": r.note,
                        "record_sha256": r.record_sha256} for r in reports]}
    if full:
        out["record"] = rec
    return out


@app.post("/api/projects/{pid}/experiments", status_code=202)
def start_experiment(pid: int, body: ExperimentIn, s: Session = Depends(get_db)):
    p = must(s.get(Project, pid), "project")
    params = body.model_dump()
    conv, val, _ = EXP.check_params(s, params)
    if conv.project_id != p.id:
        raise HTTPException(422, "the conversion belongs to another project")
    suite = s.get(TestSuite, val.suite_id)
    if body.bench_case_id not in {c["id"] for c in SV.suite_cases(suite)}:
        raise HTTPException(422, "the benchmark case is not in the validation run's test suite")
    e = Experiment(project_id=p.id, title=body.title.strip(), status="queued", params=params)
    s.add(e)
    s.flush()
    j = SV.enqueue(s, "experiment", p.id, e.id)
    e.job_id = j.id
    SV.log_activity(s, p.id, "experiment", f"Experiment #{e.id} queued")
    return {"experiment": ser_experiment(e, s), "job": ser_job(j)}


@app.get("/api/experiments")
def list_experiments(project_id: int | None = None, s: Session = Depends(get_db)):
    q = select(Experiment).order_by(Experiment.id.desc())
    if project_id:
        q = q.where(Experiment.project_id == project_id)
    return [ser_experiment(e, s) for e in s.scalars(q)]


@app.get("/api/experiments/{eid}")
def get_experiment(eid: int, s: Session = Depends(get_db)):
    return ser_experiment(must(s.get(Experiment, eid), "experiment"), s, full=True)


class ReportIn(BaseModel):
    note: str = Field(default="", max_length=200)


@app.post("/api/experiments/{eid}/reports", status_code=201)
def create_experiment_report(eid: int, body: ReportIn | None = None, s: Session = Depends(get_db)):
    from m2c.experiment import report as XR
    e = must(s.get(Experiment, eid), "experiment")
    if e.status != "completed" or not e.record:
        raise HTTPException(409, "the experiment has not completed")
    version = (s.scalar(select(func.max(ExperimentReport.version)).where(ExperimentReport.experiment_id == eid)) or 0) + 1
    out = XR.render_all(e.record, e.id, e.title, version)
    r = ExperimentReport(experiment_id=eid, version=version, note=(body.note if body else "").strip(), **out)
    s.add(r)
    s.flush()
    SV.log_activity(s, e.project_id, "report", f"Engineering report v{version} for experiment #{eid}")
    return {"id": r.id, "version": r.version, "created_at": iso(r.created_at), "sections": r.sections}


REPORT_FORMATS = {"pdf": ("application/pdf", "pdf"), "docx": (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    "json": ("application/json", "json"), "html": ("text/html; charset=utf-8", "html"),
    "csv-tests": ("text/csv; charset=utf-8", "csv"), "csv-benchmarks": ("text/csv; charset=utf-8", "csv")}


@app.get("/api/experiment-reports/{rid}")
def experiment_report_meta(rid: int, s: Session = Depends(get_db)):
    r = must(s.get(ExperimentReport, rid), "report")
    return {"id": r.id, "experiment_id": r.experiment_id, "version": r.version, "created_at": iso(r.created_at),
            "note": r.note, "record_sha256": r.record_sha256, "sections": r.sections,
            "bytes": {"pdf": len(r.pdf), "docx": len(r.docx), "json": len(r.json_text)}}


@app.get("/api/experiment-reports/{rid}/{fmt}")
def experiment_report_file(rid: int, fmt: str, download: bool = False, s: Session = Depends(get_db)):
    r = must(s.get(ExperimentReport, rid), "report")
    if fmt not in REPORT_FORMATS:
        raise HTTPException(404, f"unknown format; use one of {', '.join(REPORT_FORMATS)}")
    mime, ext = REPORT_FORMATS[fmt]
    body = {"pdf": r.pdf, "docx": r.docx, "json": r.json_text, "html": r.html, "csv-tests": r.csv_tests,
            "csv-benchmarks": r.csv_benchmarks}[fmt]
    headers = {}
    if download:
        suffix = {"csv-tests": "_tests", "csv-benchmarks": "_benchmarks"}.get(fmt, "")
        headers["Content-Disposition"] = (f'attachment; filename="experiment_{r.experiment_id}_report_v{r.version}'
                                          f'{suffix}.{ext}"')
    if fmt == "html":
        headers["Content-Security-Policy"] = "default-src 'none'; img-src data:; style-src 'unsafe-inline'"
    return Response(body, media_type=mime, headers=headers)


@app.get("/api/reports/kinds")
def report_kinds():
    return [{"kind": k, "title": t} for k, t in RP.KINDS.items()]


# ------------------------------------------------------------------ AI (advisory)
class AIIn(BaseModel):
    task: str


@app.get("/api/ai/status")
def ai_status():
    return AI.status()


@app.post("/api/projects/{pid}/ai")
def ai_ask(pid: int, body: AIIn, s: Session = Depends(get_db)):
    p = must(s.get(Project, pid), "project")
    if body.task not in AI.TASKS:
        raise HTTPException(422, f"task must be one of {', '.join(AI.TASKS)}")
    st = AI.status()
    if not st["available"]:
        raise HTTPException(503, st["reason"])
    a = SV.latest(s, Analysis, project_id=pid)
    extra = {}
    c = SV.latest(s, Conversion, project_id=pid)
    if body.task in ("optimization", "report") and c:
        o = SV.latest(s, OptimizationRun, conversion_id=c.id)
        v = SV.latest(s, ValidationRun, conversion_id=c.id)
        if o and o.record:
            extra["optimization"] = {k: o.record.get(k) for k in ("findings", "benchmark", "code_size", "stack",
                                                                  "regression", "options")}
        if v and v.summary:
            extra["validation_summary"] = v.summary
        extra["conversion_settings"] = c.config
    try:
        rec = AI.ask(body.task, SV.sources_of(p), a.report if a else None, extra)
    except ValueError as e:
        raise HTTPException(422, str(e))
    adv = AIAdvice(project_id=pid, task=body.task, ok=rec["answer"] is not None, record=SV._jsonable(rec))
    s.add(adv)
    SV.log_activity(s, pid, "ai", f"AI {body.task} note {'stored' if adv.ok else 'failed: ' + str(rec['error'])}")
    s.flush()
    return {"id": adv.id, "created_at": iso(adv.created_at), **rec}


@app.get("/api/projects/{pid}/ai")
def ai_list(pid: int, s: Session = Depends(get_db)):
    q = select(AIAdvice).where(AIAdvice.project_id == pid).order_by(AIAdvice.id.desc()).limit(30)
    return [{"id": x.id, "created_at": iso(x.created_at), "task": x.task, **x.record} for x in s.scalars(q)]


# ------------------------------------------------------------------ frontend
if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        f = (FRONTEND_DIST / path).resolve()
        if path and f.is_file() and FRONTEND_DIST.resolve() in f.parents:
            return FileResponse(f)
        # index.html names the hashed bundles of the current build: never cache it
        return FileResponse(FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})
