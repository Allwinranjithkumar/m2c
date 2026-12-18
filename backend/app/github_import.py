"""Import the MATLAB files of a public GitHub repository at one commit.

Only github.com repositories are accepted, and the archive is fetched from GitHub's archive host
(codeload.github.com) with a size cap; nothing in it is executed. The exact commit comes from the archive
itself (git writes the commit id as the zip comment), so the import records what was actually downloaded,
even when a branch name was given. .m files go through the same checks as uploads (services.put_file);
the licence file is kept as provenance, not as a project file.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import re
import urllib.error
import urllib.request
import zipfile

MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?$")
REF_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
LICENSE_RE = re.compile(r"^(LICEN[CS]E|COPYING)(\.(md|txt))?$|^MIT-LICENSE(\.txt)?$", re.I)


class ImportError_(Exception):
    pass


def parse_url(url: str) -> tuple[str, str]:
    m = URL_RE.match(url.strip())
    if not m:
        raise ImportError_("give a repository URL of the form https://github.com/<owner>/<repository>")
    return m.group(1), m.group(2)


def spdx_guess(text: str) -> str:
    t = " ".join(text.split()).lower()
    if "permission is hereby granted, free of charge" in t:
        return "MIT"
    if "apache license" in t and "version 2.0" in t:
        return "Apache-2.0"
    if "redistribution and use in source and binary forms" in t:
        return "BSD-3-Clause" if "neither the name" in t else "BSD-2-Clause"
    if "gnu general public license" in t:
        return "GPL-3.0" if "version 3" in t else "GPL-2.0" if "version 2" in t else "GPL"
    if "mozilla public license" in t:
        return "MPL-2.0"
    return "unknown"


def fetch(owner: str, repo: str, ref: str) -> bytes:
    if not REF_RE.match(ref) or ".." in ref:
        raise ImportError_("invalid branch, tag or commit")
    url = f"https://codeload.github.com/{owner}/{repo}/zip/{ref}"
    req = urllib.request.Request(url, headers={"User-Agent": "m2c-importer"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(MAX_ARCHIVE_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise ImportError_(f"GitHub returned HTTP {e.code} for {owner}/{repo} at '{ref}'")
    except (urllib.error.URLError, TimeoutError) as e:
        raise ImportError_(f"could not reach GitHub: {getattr(e, 'reason', e)}")
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ImportError_(f"the repository archive is larger than {MAX_ARCHIVE_BYTES // (1024 * 1024)} MB")
    return data


def read_archive(data: bytes) -> dict:
    """Return {"commit", "files": {path: bytes} for .m files, "license": (path, text) | None}."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ImportError_("GitHub did not return a zip archive")
    commit = zf.comment.decode("ascii", "replace").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        commit = ""
    files, lic, total = {}, None, 0
    for info in zf.infolist():
        if info.is_dir():
            continue
        parts = info.filename.split("/")[1:]  # drop the "<repo>-<ref>/" root folder
        if not parts or any(p in ("", ".", "..") for p in parts):
            continue
        path = "/".join(parts)
        base = parts[-1]
        if base.lower().endswith(".m"):
            total += info.file_size
            if total > 50 * 1024 * 1024:
                raise ImportError_("the repository holds more than 50 MB of .m files")
            files[path] = zf.read(info)
        elif lic is None and len(parts) == 1 and LICENSE_RE.match(base) and info.file_size < 200_000:
            lic = (path, zf.read(info).decode("utf-8", "replace"))
    return {"commit": commit, "files": files, "license": lic}


def provenance(owner: str, repo: str, ref: str, archive: dict, imported: list, skipped: list) -> dict:
    lic = archive["license"]
    return {
        "provider": "github",
        "url": f"https://github.com/{owner}/{repo}",
        "owner": owner, "repo": repo, "ref": ref, "commit": archive["commit"] or None,
        "license_file": lic[0] if lic else None,
        "license_spdx": spdx_guess(lic[1]) if lic else "none found",
        "license_text": lic[1][:20000] if lic else None,
        "imported_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "files": [{"path": p, "name": n, "bytes": b, "sha256": h} for p, n, b, h in imported],
        "skipped": [{"path": p, "reason": r} for p, r in skipped],
    }


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()
