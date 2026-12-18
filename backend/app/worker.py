"""Job worker: the only process that compiles or executes code.

Run as `python -m app.worker`. It claims queued jobs from the database, runs them through the m2c
sandbox (job objects / rlimits, scratch directories, timeouts) and writes results back. The API
process never runs these steps itself, so the worker can be placed on a separate, isolated machine
that shares only the database.
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
import traceback

from sqlalchemy import select, update

from m2c.optimize import engine as OPT
from m2c.analysis.analyzer import analyze_project
from m2c.codegen.config import CodegenConfig
from m2c.codegen.emitter import generate
from m2c.validation import reference as R
from m2c.validation.engine import validate

from . import services as SV
from . import experiments as EXP
from .db import (Conversion, Experiment, Job, OptimizationRun, Project, SessionLocal, TestSuite, ValidationRun,
                 init_db, utcnow)

log = logging.getLogger("m2c.worker")
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"
STALE_SECONDS = 1800


class JobLog:
    def __init__(self, job_id: int):
        self.job_id = job_id
        self.t0 = time.time()
        self.lines = []

    def __call__(self, msg: str):
        self.lines.append({"t": round(time.time() - self.t0, 2), "msg": str(msg)[:2000]})
        with SessionLocal() as s:
            s.execute(update(Job).where(Job.id == self.job_id).values(log=list(self.lines), heartbeat=time.time()))
            s.commit()


def claim() -> int | None:
    with SessionLocal() as s:
        jid = s.scalars(select(Job.id).where(Job.status == "queued").order_by(Job.id).limit(1)).first()
        if jid is None:
            return None
        r = s.execute(update(Job).where(Job.id == jid, Job.status == "queued")
                      .values(status="running", worker=WORKER_ID, started_at=utcnow(), heartbeat=time.time()))
        s.commit()
        return jid if r.rowcount == 1 else None


def finish(jid: int, ok: bool, error: str | None = None):
    with SessionLocal() as s:
        s.execute(update(Job).where(Job.id == jid).values(status="succeeded" if ok else "failed", error=error,
                                                         finished_at=utcnow()))
        s.commit()


# ------------------------------------------------------------------ handlers
def h_convert(s, job: Job, L):
    conv = s.get(Conversion, job.target_id)
    conv.status = "running"
    s.commit()
    SV.do_convert(s, conv, L)
    SV.log_activity(s, conv.project_id, "conversion", f"Conversion #{conv.id}: {conv.status.replace('_', ' ')}")
    s.commit()
    if conv.status == "failed":
        raise RuntimeError((conv.error or {}).get("message", "conversion failed"))


def h_validate(s, job: Job, L):
    run = s.get(ValidationRun, job.target_id)
    conv = s.get(Conversion, run.conversion_id)
    suite = s.get(TestSuite, run.suite_id)
    run.status = "running"
    s.commit()
    if conv.status not in ("generated", "compile_failed") or not conv.files:
        raise RuntimeError("the conversion has no generated code")
    cases = SV.suite_cases(suite)
    engine = run.reference_engine
    allowed, why, ref_srcs = SV.reference_sources(conv)
    if engine != "none" and not allowed:
        L(f"reference run refused: {why}")
        engine = "none"
    if len(ref_srcs) < len(conv.sources):
        L(f"reference runs use {len(ref_srcs)} of {len(conv.sources)} file(s): those reached from the entry function")
    cache = None
    if engine != "none":
        key = R.cache_key(ref_srcs, conv.harness_info["entry"], cases, engine)
        cache = SV.reference_cache_get(s, key)
    gen = SV.gen_from_conversion(conv)
    std = conv.config.get("c_standard", "c99")
    if engine != "none" and cache is None:
        with SV.MATLAB_LOCK:
            rec = validate(gen, ref_srcs, cases, engine, run.tolerance, None, log=L, std=std)
    else:
        rec = validate(gen, ref_srcs, cases, engine, run.tolerance, cache, log=L, std=std)
    SV.reference_cache_put(s, rec.get("reference", {}), rec.get("reference_results", {}))
    rec.pop("reference_results", None)
    rec["suite"] = {"id": suite.id, "name": suite.name, "seed": suite.seed}
    rec["reference_engine_requested"] = run.reference_engine
    run.record = SV._jsonable(rec)
    run.summary = rec["summary"]
    run.status = rec["summary"]["status"]
    SV.log_activity(s, run.project_id, "validation",
                    f"Validation #{run.id}: {run.status.replace('_', ' ')} ({rec['summary']['passed']}/"
                    f"{rec['summary']['cases']} passed, reference {engine})")
    s.commit()


def h_optimize(s, job: Job, L):
    run = s.get(OptimizationRun, job.target_id)
    conv = s.get(Conversion, run.conversion_id)
    run.status = "running"
    s.commit()
    p = run.params or {}
    rep = analyze_project(conv.sources, conv.config.get("entry"), conv.config.get("entry_inputs"))
    cfg = CodegenConfig.from_dict(conv.config)
    base_gen = generate(rep["_program"], cfg, conv.sources)
    suite = s.get(TestSuite, p["suite_id"]) if p.get("suite_id") else None
    cases = SV.suite_cases(suite) if suite else []
    engine = p.get("reference_engine", "none")
    allowed, why, ref_srcs = SV.reference_sources(conv)
    if engine != "none" and not allowed:
        L(f"reference run refused: {why}")
        engine = "none"
    cache = None
    if engine != "none" and cases:
        cache = SV.reference_cache_get(s, R.cache_key(ref_srcs, conv.harness_info["entry"], cases, engine))
    lock = SV.MATLAB_LOCK if (engine != "none" and cache is None) else _NullLock()
    with lock:
        rec = OPT.run(rep, ref_srcs, cfg, base_gen, run.options, cases, engine, p.get("tolerance"), cache,
                      p.get("targets") or ["host"], bench_opt=p.get("bench_opt", "-O2"), log=L)
    rc = rec.pop("reference_cache", None)
    if rc and rc.get("data") and not (cache and cache.get("key") == rc.get("key")):
        SV.reference_cache_put(s, {**rc["data"], "key": rc["key"]}, rc["data"].get("results", {}))
    run.record = SV._jsonable(rec)
    run.status = rec.get("status", "completed")
    SV.log_activity(s, run.project_id, "optimization", f"Optimization #{run.id} ({', '.join(run.options) or 'findings'}"
                                                       f"): {run.status}")
    s.commit()


class _NullLock:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def h_experiment(s, job: Job, L):
    exp = s.get(Experiment, job.target_id)
    exp.status = "running"
    s.commit()
    rec = EXP.run_experiment(s, exp, L)
    exp.record = SV._jsonable(rec)
    exp.status = "completed"
    SV.log_activity(s, exp.project_id, "experiment", f"Experiment #{exp.id} completed in {rec['seconds']:.0f} s")
    s.commit()


HANDLERS = {"convert": h_convert, "validate": h_validate, "optimize": h_optimize, "experiment": h_experiment}
TARGET = {"convert": Conversion, "validate": ValidationRun, "optimize": OptimizationRun, "experiment": Experiment}


def run_job(jid: int):
    L = JobLog(jid)
    with SessionLocal() as s:
        job = s.get(Job, jid)
        try:
            L(f"{job.kind} job started on worker {WORKER_ID}")
            HANDLERS[job.kind](s, job, L)
            ok, err = True, None
        except Exception as e:  # record the failure on the job and its target row
            s.rollback()
            err = f"{type(e).__name__}: {e}"
            L("job failed: " + err)
            log.error("job %s failed\n%s", jid, traceback.format_exc())
            tgt = s.get(TARGET[job.kind], job.target_id)
            if tgt is not None and getattr(tgt, "status", None) in ("queued", "running"):
                tgt.status = "failed"
                if isinstance(tgt, Conversion) and not tgt.error:
                    tgt.error = {"message": err}
            proj = s.get(Project, job.project_id) if job.project_id else None
            if proj:
                SV.log_activity(s, proj.id, job.kind, f"{job.kind.capitalize()} job #{jid} failed: {err[:200]}")
            s.commit()
            ok = False
    finish(jid, ok, err)


def recover_stale():
    """Jobs left 'running' by a worker that died are marked failed so the UI does not wait forever."""
    with SessionLocal() as s:
        cutoff = time.time() - STALE_SECONDS
        for j in s.scalars(select(Job).where(Job.status == "running")):
            if (j.heartbeat or 0) < cutoff or (j.worker or "").split(":")[0] == socket.gethostname() and \
                    not _pid_alive(j.worker):
                j.status, j.error, j.finished_at = "failed", "worker stopped before the job finished", utcnow()
                tgt = s.get(TARGET.get(j.kind, Conversion), j.target_id)
                if tgt is not None and getattr(tgt, "status", None) in ("queued", "running"):
                    tgt.status = "failed"
        s.commit()


def _pid_alive(worker: str | None) -> bool:
    try:
        pid = int((worker or "").rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main(threads: int = 2):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s worker %(levelname)s %(message)s")
    init_db()
    recover_stale()
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            jid = claim()
            if jid is None:
                stop.wait(0.5)
                continue
            log.info("running job %s", jid)
            run_job(jid)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda *_: stop.set())
        except ValueError:
            pass
    ts = [threading.Thread(target=loop, daemon=True, name=f"w{i}") for i in range(threads)]
    for t in ts:
        t.start()
    log.info("worker %s ready with %d thread(s)", WORKER_ID, threads)
    parent = os.environ.get("M2C_PARENT_PID")
    while not stop.is_set():
        stop.wait(2)
        if parent and not _pid_alive(f"x:{parent}"):
            log.info("API process exited; stopping")
            stop.set()


if __name__ == "__main__":
    from .settings import WORKER_THREADS
    main(WORKER_THREADS)
