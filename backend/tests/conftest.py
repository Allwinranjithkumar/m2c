import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

# The API tests use their own database and never start a worker subprocess.
_tmp = tempfile.mkdtemp(prefix="m2c_test_")
os.environ.setdefault("M2C_DATA_DIR", _tmp)
os.environ["M2C_SPAWN_WORKER"] = "0"

EXAMPLES = BACKEND / "examples"


def example_sources(key: str) -> dict:
    d = next(p for p in EXAMPLES.iterdir() if p.name.startswith(key))
    return {p.name: p.read_text() for p in d.glob("*.m")}


CONVERTIBLE = ["01", "02", "03", "04", "05", "06", "07"]


def pytest_configure(config):
    config.addinivalue_line("markers", "matlab: needs a MATLAB installation (slow; run with -m matlab)")


def _has_compiler():
    from m2c.toolchain.compiler import compiler_info
    return compiler_info()["available"]


def _has_matlab():
    from m2c.validation.reference import matlab_info
    return matlab_info()["available"]


needs_cc = pytest.mark.skipif(not _has_compiler(), reason="no C compiler available")
needs_matlab = pytest.mark.skipif(not _has_matlab(), reason="MATLAB is not installed")
