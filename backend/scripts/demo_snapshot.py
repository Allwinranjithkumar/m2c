"""Record the read-only API responses of a running m2c server into frontend/public/demo, for the hosted
demo build (npm run build:demo). Nothing is computed here: every file is a response the server returned.

    python scripts/demo_snapshot.py [http://127.0.0.1:8000]
"""
import json
import re
import shutil
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
FRONT = Path(__file__).resolve().parents[2] / "frontend"
OUT = FRONT / "public" / "demo"


def demo_path(url: str) -> str:
    """Same mapping as demoUrl() in frontend/src/api.ts."""
    path, _, query = url.partition("?")
    q = [(k, v) for k, v in parse_qsl(query) if k != "download"]
    ext = "json"
    xr = re.search(r"/experiment-reports/\d+/(pdf|docx|json|html|csv-tests|csv-benchmarks)$", path)
    if xr:
        ext = "csv" if xr.group(1).startswith("csv") else xr.group(1)
    elif "/reports/" in path and any(k == "format" for k, _ in q):
        ext = dict(q)["format"]
        q = [(k, v) for k, v in q if k != "format"]
    elif path.endswith("/download"):
        ext = "zip"
    key = re.sub(r"[^A-Za-z0-9=_-]", "_", "&".join(f"{k}={v}" for k, v in sorted(q)))
    return f"{path}{'__' + key if key else ''}.{ext}"


saved = 0


def grab(url: str, required=True):
    global saved
    try:
        with urllib.request.urlopen(BASE + url, timeout=120) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        if required:
            raise
        print(f"  skipped {url}: HTTP {e.code}")
        return None
    dest = OUT / demo_path(url).lstrip("/")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(body)
    saved += 1
    return json.loads(body) if dest.suffix == ".json" else None


if OUT.exists():
    shutil.rmtree(OUT)
OUT.mkdir(parents=True)

for u in ("/api/environment", "/api/dashboard", "/api/settings", "/api/reports/kinds", "/api/builtins", "/api/jobs"):
    grab(u)
kinds = [k["kind"] for k in json.loads((OUT / "api/reports/kinds.json").read_text())]
jobs = set()
for p in grab("/api/projects"):
    pid = p["id"]
    print(p["name"])
    detail = grab(f"/api/projects/{pid}")
    for f in detail.get("files", []):
        grab(f"/api/files/{f['id']}")
    grab(f"/api/projects/{pid}/analysis", required=False)
    grab(f"/api/projects/{pid}/ai", required=False)
    for j in grab(f"/api/jobs?project_id={pid}"):
        jobs.add(j["id"])
    convs = grab(f"/api/projects/{pid}/conversions")
    for c in convs:
        grab(f"/api/conversions/{c['id']}")
        if c["status"] in ("generated", "compile_failed"):
            grab(f"/api/conversions/{c['id']}/download", required=False)
    for s in grab(f"/api/projects/{pid}/suites"):
        grab(f"/api/suites/{s['id']}")
    for v in grab(f"/api/projects/{pid}/validations"):
        grab(f"/api/validations/{v['id']}")
    for o in grab(f"/api/projects/{pid}/optimizations"):
        grab(f"/api/optimizations/{o['id']}")
    for conv in [None] + [c["id"] for c in convs]:
        for k in kinds:
            for fmt in ("html", "pdf", "json"):
                q = f"format={fmt}" + (f"&conversion_id={conv}" if conv else "")
                grab(f"/api/projects/{pid}/reports/{k}?{q}", required=False)
for e in grab("/api/experiments"):
    grab(f"/api/experiments?project_id={e['project_id']}")
    full = grab(f"/api/experiments/{e['id']}")
    for r in full["reports"][:1]:  # latest version only, to keep the recording small
        grab(f"/api/experiment-reports/{r['id']}")
        for fmt in ("pdf", "docx", "json", "html", "csv-tests", "csv-benchmarks"):
            grab(f"/api/experiment-reports/{r['id']}/{fmt}")
for jid in sorted(jobs):
    grab(f"/api/jobs/{jid}")

recorded = datetime.now(timezone.utc).strftime("%d %b %Y")
(FRONT / ".env.demo").write_text(f"VITE_DEMO=1\nVITE_DEMO_RECORDED={recorded}\n", encoding="utf-8")
size = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
print(f"saved {saved} responses, {size / 1e6:.1f} MB, recorded {recorded}")
