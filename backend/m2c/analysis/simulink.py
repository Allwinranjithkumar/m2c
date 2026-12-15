"""Experimental: read-only block inventory of a Simulink .slx model.

An .slx file is a ZIP (Open Packaging Conventions) archive whose simulink/blockdiagram.xml (or
simulink/systems/system_*.xml in newer releases) lists blocks and lines. This module only lists
block types, counts, sample times found in parameters and MATLAB Function block code; it does not
convert models. The archive is untrusted input: sizes are checked before decompression and only
XML entries under simulink/ are read.
"""
from __future__ import annotations

import io
import re
import zipfile
from collections import Counter
from xml.etree import ElementTree as ET

MAX_ENTRY_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_RATIO = 200

# block types with a reasonably direct MATLAB/C equivalent in this subset
SIMPLE_BLOCKS = {"Gain", "Sum", "Product", "Constant", "Inport", "Outport", "UnitDelay", "Saturate",
                 "Abs", "MinMax", "RelationalOperator", "Logic", "Switch", "Math", "Trigonometry", "Sqrt",
                 "DiscreteIntegrator", "DiscreteFilter", "DiscreteTransferFcn", "DiscreteFir", "Mux", "Demux",
                 "Terminator", "Ground", "DataTypeConversion", "Delay", "ZeroOrderHold"}


class SimulinkError(ValueError):
    pass


def _safe_entries(z: zipfile.ZipFile):
    total = 0
    for info in z.infolist():
        if info.file_size > MAX_ENTRY_BYTES:
            raise SimulinkError(f"archive entry {info.filename} is larger than {MAX_ENTRY_BYTES} bytes")
        if info.compress_size and info.file_size / max(info.compress_size, 1) > MAX_RATIO:
            raise SimulinkError(f"archive entry {info.filename} has a suspicious compression ratio")
        total += info.file_size
        if total > MAX_TOTAL_BYTES:
            raise SimulinkError("archive expands beyond the size limit")
    return [i for i in z.infolist() if i.filename.startswith("simulink/") and i.filename.endswith(".xml")]


def inventory(data: bytes, name: str = "model.slx") -> dict:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise SimulinkError("not an .slx archive (expected a ZIP container); .mdl text models are not supported")
    entries = _safe_entries(z)
    if not entries:
        raise SimulinkError("the archive has no simulink/*.xml parts")
    blocks = []
    lines = 0
    ml_functions = []
    for info in entries:
        raw = z.read(info)
        if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
            raise SimulinkError(f"{info.filename} declares a DTD or entities; refusing to parse")
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as e:
            raise SimulinkError(f"{info.filename}: XML parse error: {e}")
        for b in root.iter("Block"):
            btype = b.get("BlockType", "?")
            params = {p.get("Name"): (p.text or "") for p in b.findall("P")}
            blocks.append({"type": btype, "name": b.get("Name", ""), "sid": b.get("SID", ""),
                           "sample_time": params.get("SampleTime"), "part": info.filename})
        lines += sum(1 for _ in root.iter("Line"))
        if "stateflow" in info.filename or info.filename.endswith("chart.xml"):
            for s in root.iter("script"):
                if s.text:
                    ml_functions.append({"part": info.filename, "code": s.text[:20000]})
    counts = Counter(b["type"] for b in blocks)
    unsupported = sorted(t for t in counts if t not in SIMPLE_BLOCKS and t != "SubSystem")
    sample_times = sorted({b["sample_time"] for b in blocks if b["sample_time"] and b["sample_time"] != "-1"})
    return {
        "name": name,
        "experimental": True,
        "blocks": len(blocks),
        "signal_lines": lines,
        "block_types": [{"type": t, "count": n, "direct_equivalent": t in SIMPLE_BLOCKS}
                        for t, n in counts.most_common()],
        "types_without_direct_equivalent": unsupported,
        "sample_times": sample_times,
        "matlab_function_blocks": ml_functions,
        "note": "Inventory only. Simulink models are not converted; MATLAB Function block code can be copied "
                "into a .m file and converted through the normal pipeline.",
    }


def looks_like_slx(name: str) -> bool:
    return bool(re.search(r"\.slx$", name, re.I))
