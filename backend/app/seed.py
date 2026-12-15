"""Load the bundled MATLAB examples as projects on first start (idempotent by example key).

Only the source files are loaded. No analysis, conversion or validation result is pre-populated:
those exist only after the pipeline has been run."""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import services as SV
from .db import Project
from .settings import EXAMPLES_DIR

TITLES = {
    "01_basic_math": "Quadratic roots (basic math)",
    "02_matrix_ops": "Point transform (matrix operations)",
    "03_signal_processing": "DFT magnitude spectrum (signal processing)",
    "04_digital_filter": "15-tap FIR filter (digital filter)",
    "05_control_system": "PID step response (control system)",
    "06_numerical_solver": "Least-squares line fit (numerical solver)",
    "07_fixed_point": "Q15 scaling with saturation (integer arithmetic)",
    "08_unsupported_constructs": "Peak collector (unsupported constructs)",
}


def describe(text: str) -> str:
    lines = []
    for l in text.split("\n")[1:]:
        m = re.match(r"\s*%+\s?(.*)", l)
        if not m:
            break
        lines.append(m.group(1).strip())
    first = " ".join(lines).strip()
    return re.sub(r"^[A-Z0-9_]+\s+", "", first)[:600]


def seed_examples(s: Session) -> int:
    if not EXAMPLES_DIR.exists():
        return 0
    have = set(s.scalars(select(Project.example_key).where(Project.example_key.is_not(None))))
    n = 0
    for d in sorted(p for p in EXAMPLES_DIR.iterdir() if p.is_dir()):
        if d.name in have:
            continue
        files = sorted(d.glob("*.m"))
        if not files:
            continue
        main = files[0]
        p = Project(name=TITLES.get(d.name, d.name), description=describe(main.read_text(encoding="utf-8")),
                    example_key=d.name, entry=main.stem)
        s.add(p)
        s.flush()
        for f in files:
            SV.put_file(s, p, f.name, f.read_bytes())
        SV.log_activity(s, p.id, "project", f"Example project '{p.name}' loaded")
        n += 1
    return n
