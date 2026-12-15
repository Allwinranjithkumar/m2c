# Installation

Tested on Windows 11 with Python 3.11.9, Node 24 and MATLAB R2023a. The backend is written to run
on Linux as well, using POSIX resource limits instead of Windows job objects, but it has not been run
on Linux during development.

## Backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On first start the server:
- creates `backend/data/m2c.db`;
- loads the eight example projects (sources only, no results);
- starts one worker subprocess that runs conversion, validation and optimization jobs.

It serves the built frontend from `frontend/dist` when that folder exists.

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | SQLite file in `M2C_DATA_DIR` | e.g. `postgresql+psycopg://user:pass@host/m2c` (install `psycopg[binary]`; not tested) |
| `M2C_DATA_DIR` | `backend/data` | Database location |
| `M2C_SPAWN_WORKER` | `1` | `0` = the API does not start a worker; run `python -m app.worker` elsewhere against the same database |
| `M2C_WORKER_THREADS` | `2` | Concurrent jobs per worker |
| `M2C_MATLAB` | found on `PATH` or under `Program Files\MATLAB` | Path to `matlab.exe` |
| `M2C_OCTAVE` | found on `PATH` | Path to `octave-cli` |
| `M2C_CORS_ORIGINS` | `http://localhost:5173` | Origins allowed to call the API during frontend development |
| `ANTHROPIC_API_KEY` | not set | Turns on the optional AI notes. The key stays on the server. |
| `M2C_AI_USE_PROFILE` | `0` | `1` = use the `ant auth login` profile instead of an API key |
| `M2C_AI_MODEL` | `claude-opus-5-5` | Model for AI notes |

### Tools the worker looks for

- **C compiler:** the bundled `ziglang` package (clang). If that is missing, `gcc` or `clang` on
  `PATH`. Cross targets (Cortex-M4, Cortex-M0, RV32) use the bundled clang and are compile-only.
- **MATLAB:** `matlab -batch` is used for reference outputs. Without MATLAB, validation runs the C code
  and reports every case as not validated.
- **GNU Octave:** optional, used only if selected. Agreement with Octave is not reported as MATLAB
  validation.

The Settings page shows what the worker found.

## Frontend

```powershell
cd frontend
npm install
npm run build          # output in frontend/dist, served by the backend at http://127.0.0.1:8000
```

For development with hot reload, run `npm run dev` (http://localhost:5173). It proxies `/api` to port
8000.

## Tests

```powershell
cd backend
.venv\Scripts\python -m pytest              # 92 tests, about 1 min; MATLAB tests are skipped by default
.venv\Scripts\python -m pytest -m matlab    # differential tests against MATLAB, about 2 min
```

## Example runs

```powershell
cd backend
.venv\Scripts\python scripts\run_examples.py --engine matlab
```

This runs every example through analysis, conversion, validation and optimization, using the same API
routes as the web interface. It writes the generated C, the final report (PDF, HTML, JSON) and a
`summary.json` per example to `docs/examples/`, plus a results table in `docs/examples/RESULTS.md`.
