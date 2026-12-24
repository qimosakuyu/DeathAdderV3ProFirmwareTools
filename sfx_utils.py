"""Self-contained offline helpers for Razer .NET SFX firmware containers.
Pure Python standard library; zero cross-repository or machine-specific path dependencies.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import struct

ZIP_LEN_OFFSET = 0x1FA35
ZIP_START_OFFSET = 0x1FA3D


def read_7bit_int(data: bytes, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while True:
        b = data[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7


def parse_dotnet_resources(res_bytes: bytes) -> dict:
    magic, = struct.unpack_from("<I", res_bytes, 0)
    if magic != 0xBEEFCACE:
        raise ValueError(f"Invalid .resources magic: 0x{magic:08X}")
    _, header_size = struct.unpack_from("<II", res_bytes, 4)
    pos = 12 + header_size
    _, num_res, num_types = struct.unpack_from("<III", res_bytes, pos)
    pos += 12
    for _ in range(num_types):
        slen, pos = read_7bit_int(res_bytes, pos)
        pos += slen
    if pos % 8:
        pos += 8 - (pos % 8)
    pos += 4 * num_res  # name hashes
    name_offsets = struct.unpack_from("<" + "I" * num_res, res_bytes, pos)
    pos += 4 * num_res
    data_section_off, = struct.unpack_from("<I", res_bytes, pos)
    names_base = pos + 4
    entries = {}
    for idx in range(num_res):
        nlen, q = read_7bit_int(res_bytes, names_base + name_offsets[idx])
        name = res_bytes[q : q + nlen].decode("utf-16le")
        val_off, = struct.unpack_from("<I", res_bytes, q + nlen)
        vpos = data_section_off + val_off
        kind, vpos = read_7bit_int(res_bytes, vpos)
        if kind == 1:
            slen, vpos = read_7bit_int(res_bytes, vpos)
            val = res_bytes[vpos : vpos + slen].decode("utf-8")
            entries[name] = {"val": val, "str_offset": vpos, "str_len": slen}
        else:
            entries[name] = {"kind": kind, "vpos": vpos}
    return entries


def decode_ihex(entries: dict, prefix: str) -> bytes:
    items = []
    for k, v in entries.items():
        if k.startswith(prefix) and k[len(prefix) :].isdigit():
            items.append((int(k[len(prefix) :]), v["val"]))
    items.sort()
    mem = {}
    base = 0
    for _, line in items:
        s = line.strip(); assert s.startswith(":"); rec = bytes.fromhex(s[1:]); assert (sum(rec) & 0xFF) == 0
        addr = int.from_bytes(rec[1:3], "big")
        kind = rec[3]
        payload = rec[4:-1]
        if kind == 0:
            for i, b in enumerate(payload):
                mem[base + addr + i] = b
        elif kind == 2:
            base = int.from_bytes(payload, "big") << 4
        elif kind == 4:
            base = int.from_bytes(payload, "big") << 16
    lo, hi = min(mem), max(mem)
    buf = bytearray(hi - lo + 1)
    for a, b in mem.items():
        buf[a - lo] = b
    return bytes(buf)


def calc_pe_checksum(data: bytes) -> int:
    pe_off, = struct.unpack_from("<I", data, 0x3C)
    csum_off = pe_off + 24 + 64
    total = 0
    n = len(data)
    padded = data + (b"\x00" if n % 2 else b"")
    for i in range(0, len(padded), 2):
        if i == csum_off or i == csum_off + 2:
            continue
        w, = struct.unpack_from("<H", padded, i)
        total += w
        total = (total & 0xFFFF) + (total >> 16)
    total = (total & 0xFFFF) + (total >> 16)
    return (total + n) & 0xFFFFFFFF


def resolve_stock_exe(env_name: str, filename: str, cli_value: str | None = None) -> Path:
    if cli_value:
        return Path(cli_value)
    env_val = os.environ.get(env_name)
    if env_val:
        return Path(env_val)
    stock_dir = os.environ.get("RAZER_STOCK_DIR")
    if stock_dir:
        cand = Path(stock_dir) / filename
        if cand.is_file():
            return cand
    dl = Path.home() / "Downloads" / filename
    if dl.is_file():
        return dl
    return Path.cwd() / filename


def resolve_out_dir(here: Path, cli_value: str | None = None) -> Path:
    if cli_value:
        out = Path(cli_value)
    elif os.environ.get("RAZER_OUT_DIR"):
        out = Path(os.environ["RAZER_OUT_DIR"])
    else:
        out = here / "out"
    out.mkdir(parents=True, exist_ok=True)
    return out


def resolve_tool(env_name: str, exe_name: str, cli_value: str | None = None) -> Path:
    if cli_value:
        return Path(cli_value)
    env_val = os.environ.get(env_name)
    if env_val:
        return Path(env_val)
    found = shutil.which(exe_name)
    if found:
        return Path(found)
    return Path(exe_name)
