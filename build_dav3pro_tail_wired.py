"""Offline Tail-Region Wired SOF Late-Read builder for Razer DeathAdder V3 Pro (00B7/00B6, v2.02.00_r2).

Builds on top of build_dav3pro_framesync.py WITHOUT modifying framesync_dav3pro.c or framesync_dav3pro.ld:
  1. Builds the verified 85,712 B FrameSync + 0B:86 Dev2 image (0x20010000..0x20024ED0).
  2. Compiles wired_lateread_dav3pro.c into free tail region at 0x20025000.. (well below 0x2003F000).
  3. Redirects ONLY two 4-byte BL sites in Dev2:
       - 0x2001D5C2 -> wl_wired_burst_hook
       - 0x2001F5C8 -> wl_0b86_router
  4. Re-serializes DeviceUpdater.resources (.NET Resource v2), updating modified stock IHEX lines
     and appending 16-byte IHEX records for 0x20025000.., updating Dev2FWLineNum, and verifying
     via Windows .NET ResourceReader.

Strictly offline: never runs any vendor updater and never touches hardware.
physical_flash_verified = False.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
GH_VFT = HERE.parent / "gh-vft"
for p in (str(HERE), str(GH_VFT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_dav3pro_framesync as bdav
from sfx_utils import ZIP_LEN_OFFSET, ZIP_START_OFFSET, decode_ihex, parse_dotnet_resources
from tail_flash_resources import (
    TYPE_INT32,
    TYPE_STRING,
    append_dev2_tail_blocks,
    make_ihex_record,
    parse_resources_v2,
    serialize_resources_v2,
    verify_with_dotnet_reader,
)

TAIL_BASE = 0x20025000
SAFE_TAIL_MAX = 0x2003F000  # exclusive; 0x2003F000 is PERSIST_RAM_BASE
EXPECTED_OFFICIAL_SHA256 = "5ed5a01874006c814e74aa4713f3f4b7c71a60a31e0eb856eca89fbc51c0ea14"
DEFAULT_OFFICIAL_EXE = Path(os.environ.get("RAZER_OFFICIAL_DIR", ".")) / "DeathAdderV3Pro_00B700B6_FirmwareUpdater_v2.02.00_r2.exe"
DEFAULT_OUT_EXE = HERE / "DeathAdderV3Pro_v2.99.00_tail_wired_preview.exe"


def _find_arm_tool(name: str) -> str:
    hit = shutil.which(name)
    if hit:
        return hit
    candidates = [
        Path(r"C:\Program Files (x86)\Arm GNU Toolchain arm-none-eabi\14.2 rel1\bin") / f"{name}.exe",
        Path(r"C:\msys64\mingw64\bin") / f"{name}.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    raise FileNotFoundError(f"ARM GCC tool not found: {name}")


def _calc_pe_checksum(data: bytes) -> int:
    pe_off, = struct.unpack_from("<I", data, 0x3C)
    csum_off = pe_off + 24 + 64
    total = 0
    for i in range(0, len(data), 2):
        if i == csum_off or i == csum_off + 2:
            continue
        w = data[i] | ((data[i + 1] << 8) if i + 1 < len(data) else 0)
        total += w
        total = (total & 0xFFFF) + (total >> 16)
    total = (total & 0xFFFF) + (total >> 16)
    return (total + len(data)) & 0xFFFFFFFF


def compile_tail_wired(fn_fs_burst: int, fn_dav3_0b86: int, elf_out: Path) -> tuple[bytes, dict[str, int]]:
    gcc = _find_arm_tool("arm-none-eabi-gcc")
    objcopy = _find_arm_tool("arm-none-eabi-objcopy")
    nm = _find_arm_tool("arm-none-eabi-nm")

    src = HERE / "wired_lateread_dav3pro.c"
    ld = HERE / "wired_lateread_dav3pro.ld"
    cmd = [
        gcc,
        "-mcpu=cortex-m4",
        "-mthumb",
        "-Os",
        "-ffreestanding",
        "-fno-builtin",
        "-fno-common",
        "-Wall",
        "-Wextra",
        "-Werror",
        f"-DFN_FS_BURST_HOOK=0x{fn_fs_burst:08X}U",
        f"-DFN_DAV3_0B86=0x{fn_dav3_0b86:08X}U",
        "-nostdlib",
        "-T",
        str(ld),
        "-o",
        str(elf_out),
        str(src),
    ]
    subprocess.run(cmd, check=True)

    with tempfile.TemporaryDirectory() as td:
        bin_path = Path(td) / "wl_tail.bin"
        subprocess.run(
            [objcopy, "-O", "binary", "-j", ".text.wl_tail", str(elf_out), str(bin_path)],
            check=True,
        )
        tail_bytes = bin_path.read_bytes()

    nm_out = subprocess.check_output([nm, "-n", str(elf_out)], text=True)
    syms: dict[str, int] = {}
    for line in nm_out.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)

    assert len(tail_bytes) > 0
    assert TAIL_BASE + len(tail_bytes) <= SAFE_TAIL_MAX
    return tail_bytes, syms


def patch_resources_with_tail(
    res_bytes: bytes,
    dev2_main: bytes,
    tail_addr: int,
    tail_bytes: bytes,
    gate_ver: str,
) -> tuple[bytes, dict]:
    assert len(dev2_main) == bdav.SIZE
    assert TAIL_BASE <= tail_addr and tail_addr + len(tail_bytes) <= SAFE_TAIL_MAX
    header, entries = parse_resources_v2(res_bytes)

    ver_tc, ver_val = entries["DevFWVer2"]
    assert ver_tc == TYPE_STRING and ver_val == bdav.STOCK_VER
    entries["DevFWVer2"] = (TYPE_STRING, gate_ver)

    line_items = sorted(
        (int(k[10:]), k, entries[k][1])
        for k in entries
        if k.startswith("Dev2FWLine") and k[10:].isdigit()
    )
    orig_count = len(line_items)
    assert entries["Dev2FWLineNum"] == (TYPE_INT32, orig_count)

    cur = 0
    patched_stock_lines = 0
    for _, key, raw_line in line_items[:-2]:
        s = raw_line.strip()
        rec = bytes.fromhex(s[1:])
        n, addr, kind, payload = rec[0], int.from_bytes(rec[1:3], "big"), rec[3], rec[4:-1]
        if kind == 4:
            cur = int.from_bytes(payload, "big") << 16
            continue
        if kind == 2:
            cur = int.from_bytes(payload, "big") << 4
            continue
        if kind != 0:
            continue
        va = cur + addr
        if bdav.BASE <= va < bdav.BASE + len(dev2_main):
            np = dev2_main[va - bdav.BASE : va - bdav.BASE + n]
            if np != payload:
                entries[key] = (TYPE_STRING, make_ihex_record(addr, 0x00, np))
                patched_stock_lines += 1

    new_entries = append_dev2_tail_blocks(
        entries,
        [(tail_addr, tail_bytes)],
        safe_min=TAIL_BASE,
        safe_max=SAFE_TAIL_MAX,
    )
    new_count = new_entries["Dev2FWLineNum"][1]
    new_res = serialize_resources_v2(header, new_entries)
    return new_res, {
        "orig_lines": orig_count,
        "new_lines": new_count,
        "appended_lines": new_count - orig_count,
        "patched_stock_lines": patched_stock_lines,
        "total_entries": len(new_entries),
    }


def build_tail_wired_exe(
    official_exe: Path = DEFAULT_OFFICIAL_EXE,
    out_exe: Path = DEFAULT_OUT_EXE,
    txpower8: bool = False,
    verify_dotnet: bool = True,
) -> dict:
    raw = official_exe.read_bytes()
    assert hashlib.sha256(raw).hexdigest().lower() == EXPECTED_OFFICIAL_SHA256, "Official DAV3Pro EXE SHA-256 mismatch"
    orig_zip_len, = struct.unpack_from("<Q", raw, ZIP_LEN_OFFSET)
    old_zip = zipfile.ZipFile(io.BytesIO(raw[ZIP_START_OFFSET : ZIP_START_OFFSET + orig_zip_len]), "r")
    res_bytes = old_zip.read("DeviceUpdater.resources")
    old_entries = parse_dotnet_resources(res_bytes)
    stock_dev1 = decode_ihex(old_entries, "Dev1FWLine")
    stock_dev2 = decode_ihex(old_entries, "Dev2FWLine")

    fs_dev2, fs_meta = bdav.build_framesync_image(stock_dev2, txpower8=txpower8)
    fn_fs_burst = fs_meta["symbols"]["fs_post_burst_hook"] & ~1
    fn_dav3_0b86 = fs_meta["symbols"]["dav3_0b86_overlay"] & ~1

    elf_path = HERE / "wired_lateread_dav3pro.elf"
    tail_bytes, tail_syms = compile_tail_wired(fn_fs_burst, fn_dav3_0b86, elf_path)
    fn_wl_burst = tail_syms["wl_wired_burst_hook"]
    fn_wl_router = tail_syms["wl_0b86_router"]
    fn_wl_cmd = tail_syms["wl_cmd_handler"]
    assert fn_wl_burst == TAIL_BASE

    mut_dev2 = bytearray(fs_dev2)
    mut_dev2[bdav.HOOK_BURST_CALL_SITE - bdav.BASE : bdav.HOOK_BURST_CALL_SITE - bdav.BASE + 4] = bdav.encode_bl(
        bdav.HOOK_BURST_CALL_SITE, fn_wl_burst
    )
    mut_dev2[bdav.HOOK_0B_CALL_SITE - bdav.BASE : bdav.HOOK_0B_CALL_SITE - bdav.BASE + 4] = bdav.encode_bl(
        bdav.HOOK_0B_CALL_SITE, fn_wl_router
    )

    new_res, res_meta = patch_resources_with_tail(
        res_bytes, bytes(mut_dev2), TAIL_BASE, tail_bytes, bdav.UPGRADE_GATE_VER
    )

    new_entries_str = parse_dotnet_resources(new_res)
    assert decode_ihex(new_entries_str, "Dev1FWLine") == stock_dev1, "Dev1 was modified!"

    if verify_dotnet:
        verify_with_dotnet_reader(
            new_res,
            {"COUNT": res_meta["total_entries"], "DEV2NUM": res_meta["new_lines"]},
        )

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as nz:
        for info in old_zip.infolist():
            data = new_res if info.filename == "DeviceUpdater.resources" else old_zip.read(info.filename)
            zi = zipfile.ZipInfo(filename=info.filename, date_time=info.date_time)
            zi.compress_type = info.compress_type
            zi.external_attr = info.external_attr
            nz.writestr(zi, data, compress_type=info.compress_type)
    zip_bytes = zbuf.getvalue()

    sfx_mut = bytearray(raw[:ZIP_START_OFFSET])
    struct.pack_into("<Q", sfx_mut, ZIP_LEN_OFFSET, len(zip_bytes))
    pe_off, = struct.unpack_from("<I", sfx_mut, 0x3C)
    opt_magic, = struct.unpack_from("<H", sfx_mut, pe_off + 24)
    dd_off = pe_off + 24 + (96 if opt_magic == 0x10B else 112)
    struct.pack_into("<II", sfx_mut, dd_off + 32, 0, 0)
    final_exe = bytearray(sfx_mut) + zip_bytes
    csum_off = pe_off + 24 + 64
    struct.pack_into("<I", final_exe, csum_off, _calc_pe_checksum(final_exe))

    out_exe.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_exe.with_name(f".{out_exe.name}.{os.getpid()}.tmp")
    try:
        with open(tmp_out, "wb") as f:
            f.write(final_exe)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_out, out_exe)
    finally:
        if tmp_out.exists():
            tmp_out.unlink()

    return {
        "out_exe": str(out_exe),
        "out_size": len(final_exe),
        "out_sha256": hashlib.sha256(final_exe).hexdigest(),
        "tail_base": TAIL_BASE,
        "tail_size": len(tail_bytes),
        "tail_end": TAIL_BASE + len(tail_bytes),
        "symbols": {
            "wl_wired_burst_hook": fn_wl_burst,
            "wl_0b86_router": fn_wl_router,
            "wl_cmd_handler": fn_wl_cmd,
            "fs_post_burst_hook": fn_fs_burst,
            "dav3_0b86_overlay": fn_dav3_0b86,
        },
        "resources": res_meta,
        "physical_flash_verified": False,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Build DeathAdder V3 Pro tail-region Wired SOF Late-Read preview EXE")
    ap.add_argument("--official", type=Path, default=DEFAULT_OFFICIAL_EXE)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT_EXE)
    ap.add_argument("--txpower8", action="store_true")
    ap.add_argument("--skip-dotnet-check", action="store_true")
    args = ap.parse_args()
    info = build_tail_wired_exe(
        official_exe=args.official,
        out_exe=args.out,
        txpower8=args.txpower8,
        verify_dotnet=not args.skip_dotnet_check,
    )
    print("BUILD OK:", info["out_exe"])
    print(f"  Size   : {info['out_size']:,} B")
    print(f"  SHA256 : {info['out_sha256']}")
    print(f"  Tail   : 0x{info['tail_base']:08X}..0x{info['tail_end']:08X} ({info['tail_size']} B)")
    print(f"  Lines  : {info['resources']['orig_lines']} -> {info['resources']['new_lines']} (+{info['resources']['appended_lines']})")
    print(f"  Syms   : " + ", ".join(f"{k}=0x{v:08X}" for k, v in info["symbols"].items()))
    print(f"  physical_flash_verified: {info['physical_flash_verified']}")


if __name__ == "__main__":
    main()
