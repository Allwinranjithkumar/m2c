"""Section sizes of COFF (Windows) and ELF32/ELF64 object files, without external tools."""
from __future__ import annotations

import struct


def _classify(name: str, flags_exec: bool, flags_write: bool, nobits: bool) -> str:
    n = name.lower()
    if n.startswith((".text", ".init", ".fini")) or flags_exec:
        return "text"
    if n.startswith((".bss", ".sbss")) or nobits:
        return "bss"
    if n.startswith((".rodata", ".rdata", ".srodata")):
        return "rodata"
    if n.startswith((".data", ".sdata")) or flags_write:
        return "data"
    return "other"


def section_sizes(obj: bytes) -> dict:
    out = {"text": 0, "rodata": 0, "data": 0, "bss": 0, "format": None, "sections": []}
    if obj[:4] == b"\x7fELF":
        is64 = obj[4] == 2
        end = "<" if obj[5] == 1 else ">"
        out["format"] = "elf64" if is64 else "elf32"
        if is64:
            shoff = struct.unpack_from(end + "Q", obj, 0x28)[0]
            shentsize, shnum, shstrndx = struct.unpack_from(end + "HHH", obj, 0x3A)
        else:
            shoff = struct.unpack_from(end + "I", obj, 0x20)[0]
            shentsize, shnum, shstrndx = struct.unpack_from(end + "HHH", obj, 0x2E)
        secs = []
        for i in range(shnum):
            off = shoff + i * shentsize
            if is64:
                name, typ, flags, _, _, size = struct.unpack_from(end + "IIQQQQ", obj, off)
            else:
                name, typ, flags, _, _, size = struct.unpack_from(end + "IIIIII", obj, off)
            secs.append((name, typ, flags, size, off))
        stro = secs[shstrndx]
        str_off = struct.unpack_from(end + ("Q" if is64 else "I"), obj, stro[4] + (0x18 if is64 else 0x10))[0]
        for name_off, typ, flags, size, _ in secs:
            if not (flags & 0x2):  # SHF_ALLOC
                continue
            nm = obj[str_off + name_off:obj.index(b"\0", str_off + name_off)].decode()
            kind = _classify(nm, bool(flags & 0x4), bool(flags & 0x1), typ == 8)
            out["sections"].append({"name": nm, "size": size, "kind": kind})
            if kind in out:
                out[kind] += size
        return out
    # COFF object
    machine, nsec = struct.unpack_from("<HH", obj, 0)
    opt_size = struct.unpack_from("<H", obj, 16)[0]
    out["format"] = "coff"
    base = 20 + opt_size
    for i in range(nsec):
        off = base + i * 40
        raw = obj[off:off + 8].rstrip(b"\0").decode(errors="replace")
        size = struct.unpack_from("<I", obj, off + 16)[0]
        ch = struct.unpack_from("<I", obj, off + 36)[0]
        if ch & 0x02000000 or ch & 0x00000200 or raw.startswith((".debug", ".llvm", ".drectve", ".xdata", ".pdata")):
            continue  # discardable / linker info / unwind tables
        kind = _classify(raw, bool(ch & 0x20000000), bool(ch & 0x80000000), bool(ch & 0x80))
        out["sections"].append({"name": raw, "size": size, "kind": kind})
        if kind in out:
            out[kind] += size
    return out
