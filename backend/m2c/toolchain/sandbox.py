"""Process isolation for compiling and running untrusted code.

Windows: the child is created suspended, assigned to a Job Object with
  * per-process CPU time limit, per-process committed-memory limit,
  * optional active-process limit (1 = the program cannot start other processes),
  * UI restrictions (no clipboard, desktop, global atoms, system parameters),
  * die-on-unhandled-exception (no error-report dialogs) and kill-on-job-close,
then resumed. A wall-clock timeout terminates the whole job.
POSIX: setrlimit (CPU, address space, file size, process count) in the child before exec.

Network access is NOT blocked by the job object; see docs/ARCHITECTURE.md (source gate).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

IS_WINDOWS = os.name == "nt"


@dataclass
class RunResult:
    argv: list
    returncode: int | None
    stdout: str
    stderr: str
    wall_seconds: float
    timed_out: bool = False
    peak_memory_bytes: int | None = None
    limit_hit: str | None = None
    sandbox: str = ""
    notes: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    def to_json(self) -> dict:
        d = dict(self.__dict__)
        d["stdout"] = self.stdout[-20000:]
        d["stderr"] = self.stderr[-20000:]
        return d


@contextmanager
def scratch_dir(prefix="m2c_"):
    d = tempfile.mkdtemp(prefix=prefix)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount",
                                                       "OtherOperationCount", "ReadTransferCount",
                                                       "WriteTransferCount", "OtherTransferCount")]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class JOBOBJECT_BASIC_UI_RESTRICTIONS(ctypes.Structure):
        _fields_ = [("UIRestrictionsClass", wintypes.DWORD)]

    JobObjectExtendedLimitInformation = 9
    JobObjectBasicUIRestrictions = 4
    JOB_OBJECT_LIMIT_PROCESS_TIME = 0x00000002
    JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
    JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
    JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    CREATE_SUSPENDED = 0x00000004
    CREATE_NO_WINDOW = 0x08000000

    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
                                                   wintypes.LPVOID]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]

    def _make_job(cpu_seconds: float | None, memory_mb: int | None, max_processes: int | None):
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObject failed")
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION
        if cpu_seconds:
            flags |= JOB_OBJECT_LIMIT_PROCESS_TIME
            info.BasicLimitInformation.PerProcessUserTimeLimit = int(cpu_seconds * 10_000_000)
        if memory_mb:
            flags |= JOB_OBJECT_LIMIT_PROCESS_MEMORY
            info.ProcessMemoryLimit = int(memory_mb) * 1024 * 1024
        if max_processes:
            flags |= JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            info.BasicLimitInformation.ActiveProcessLimit = int(max_processes)
        info.BasicLimitInformation.LimitFlags = flags
        if not kernel32.SetInformationJobObject(job, JobObjectExtendedLimitInformation, ctypes.byref(info),
                                                ctypes.sizeof(info)):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
        ui = JOBOBJECT_BASIC_UI_RESTRICTIONS(0x000000FF)  # all JOB_OBJECT_UILIMIT_* flags
        kernel32.SetInformationJobObject(job, JobObjectBasicUIRestrictions, ctypes.byref(ui), ctypes.sizeof(ui))
        return job

    def _peak_memory(job) -> int | None:
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        if kernel32.QueryInformationJobObject(job, JobObjectExtendedLimitInformation, ctypes.byref(info),
                                              ctypes.sizeof(info), None):
            return int(info.PeakProcessMemoryUsed)
        return None


NTSTATUS = {0xC0000005: "access violation (invalid memory access)", 0xC00000FD: "stack overflow",
            0xC0000094: "integer division by zero", 0xC0000095: "integer overflow",
            0xC000008E: "floating-point division by zero", 0xC0000409: "stack buffer overrun detected",
            0xC0000017: "memory limit", 0xC000001D: "illegal instruction"}


def minimal_env(extra: dict | None = None, inherit: bool = False) -> dict:
    if inherit:
        env = dict(os.environ)
    else:
        keep = ["SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "COMSPEC", "PATHEXT", "LOCALAPPDATA", "APPDATA",
                "USERPROFILE", "HOME", "LANG"] if IS_WINDOWS else ["PATH", "HOME", "LANG", "TMPDIR"]
        env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update(extra or {})
    return env


def run(argv: list[str], cwd: str, timeout: float = 10.0, cpu_seconds: float | None = 10.0,
        memory_mb: int | None = 512, max_processes: int | None = 1, env: dict | None = None,
        stdin: str | None = None) -> RunResult:
    """Run argv under resource limits. max_processes=None leaves the process count unlimited
    (needed for compilers and MATLAB, which start helper processes)."""
    env = env if env is not None else minimal_env()
    t0 = time.perf_counter()
    if IS_WINDOWS:
        job = _make_job(cpu_seconds, memory_mb, max_processes)
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE if stdin is not None else
                                    subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    creationflags=CREATE_SUSPENDED | CREATE_NO_WINDOW)
            handle = int(proc._handle)  # noqa: SLF001 - documented attribute of Popen on Windows
            if not kernel32.AssignProcessToJobObject(job, handle):
                proc.kill()
                raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
            ntdll.NtResumeProcess(handle)
            timed_out = False
            try:
                out, err = proc.communicate(input=stdin.encode() if stdin is not None else None, timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                kernel32.TerminateJobObject(job, 1)
                out, err = proc.communicate()
            peak = _peak_memory(job)
        finally:
            kernel32.CloseHandle(job)
        rc = proc.returncode
        limit = None
        if timed_out:
            limit = "wall-clock timeout"
        elif rc is not None and (rc & 0xFFFFFFFF) == 0xC0000017 or (peak and memory_mb and
                                                                     peak >= memory_mb * 1024 * 1024 * 0.98):
            limit = "memory limit"
        elif rc is not None and (rc & 0xFFFFFFFF) in (0xC000009D, 0xC0000044):
            limit = "CPU time limit"
        elif rc is not None and (rc & 0xFFFFFFFF) in NTSTATUS:
            limit = NTSTATUS[rc & 0xFFFFFFFF]
        return RunResult(argv, rc, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"),
                         time.perf_counter() - t0, timed_out, peak, limit, "windows-job-object")
    # POSIX
    def limits():  # pragma: no cover - exercised on Linux/macOS only
        import resource
        if cpu_seconds:
            resource.setrlimit(resource.RLIMIT_CPU, (int(cpu_seconds) + 1, int(cpu_seconds) + 1))
        if memory_mb:
            resource.setrlimit(resource.RLIMIT_AS, (memory_mb * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 * 1024,) * 2)
        if max_processes:
            try:
                resource.setrlimit(resource.RLIMIT_NPROC, (max_processes + 64,) * 2)
            except (ValueError, OSError):
                pass
        os.setsid()

    timed_out = False
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE if stdin is not None else
                            subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=limits)
    try:
        out, err = proc.communicate(input=stdin.encode() if stdin is not None else None, timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        import signal
        os.killpg(proc.pid, signal.SIGKILL)
        out, err = proc.communicate()
    rc = proc.returncode
    limit = "wall-clock timeout" if timed_out else ("CPU time limit" if rc == -24 else None)
    return RunResult(argv, rc, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"),
                     time.perf_counter() - t0, timed_out, None, limit, "posix-rlimit")


def describe() -> dict:
    return {
        "mode": "windows-job-object" if IS_WINDOWS else "posix-rlimit",
        "isolates": ["separate process", "temporary working directory deleted after use",
                     "CPU time limit", "memory limit", "process-count limit for generated programs",
                     "wall-clock timeout", "minimal environment variables"] +
                    (["UI restrictions", "no crash dialogs"] if IS_WINDOWS else []),
        "does_not_isolate": ["network access (mitigated by the source gate: generated C may use only an "
                             "allow-list of headers and no system/file/network functions)",
                             "read access to files the server account can read (mitigated by the source gate)"],
        "container": "not available in this build",
    }
