"""Server configuration from environment variables."""
from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("M2C_DATA_DIR", BACKEND_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

# SQLite by default; set DATABASE_URL=postgresql+psycopg://user:pass@host/db for PostgreSQL.
DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'm2c.db').as_posix()}")

EXAMPLES_DIR = BACKEND_DIR / "examples"
FRONTEND_DIST = Path(os.environ.get("M2C_FRONTEND_DIST", BACKEND_DIR.parent / "frontend" / "dist"))

MAX_FILE_BYTES = 256 * 1024          # per MATLAB file
MAX_SLX_BYTES = 20 * 1024 * 1024     # per Simulink archive
MAX_FILES_PER_PROJECT = 32
MAX_PROJECT_BYTES = 2 * 1024 * 1024
MAX_USER_CASES = 500

# Execution jobs (compile, run, MATLAB reference) are executed by worker processes, never by the API
# process. With M2C_SPAWN_WORKER=1 (default) the API starts one local worker subprocess; set it to 0
# and run `python -m app.worker` on a separate, isolated host that shares the database.
SPAWN_WORKER = os.environ.get("M2C_SPAWN_WORKER", "1") == "1"
WORKER_THREADS = int(os.environ.get("M2C_WORKER_THREADS", "2"))

CORS_ORIGINS = [o for o in os.environ.get("M2C_CORS_ORIGINS", "http://localhost:5173").split(",") if o]
