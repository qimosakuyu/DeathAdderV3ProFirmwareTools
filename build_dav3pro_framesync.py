"""Offline lossless Frame Sync + 0B:86 builder for Razer DeathAdder V3 Pro (00B7/00B6, v2.02.00_r2).

Compiles framesync_dav3pro.c with ARM GCC 14.2.1 (-Wall -Wextra -Werror), performs 100% lossless
compression of the PAW3950 Init table + M0..M3 mode tables + 3 verified duplicate/loop blocks,
installs the full hardware Frame Sync engine (GPIOTE P1.00 + PPI CH8 + TIMER4 CC1/CC2) and
unified 0B:86 persistent livehook, and preserves exact Dev2 image length (85,712 B).

Strictly offline: never runs any vendor updater and never touches hardware.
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

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from sfx_utils import (
    ZIP_LEN_OFFSET,
    ZIP_START_OFFSET,
    decode_ihex,
    parse_dotnet_resources,
    resolve_out_dir,
    resolve_stock_exe,
)

BASE = 0x20010000
SIZE = 0x14ED0
SP_INIT = 0x20004800

STOCK_SPI_READ = 0x20022174
STOCK_SPI_WRITE = 0x200221DC
STOCK_DELAY_MS = 0x2001B6F0
STOCK_0B_HANDLER = 0x2001F8F0
STOCK_BURST_THUNK = 0x2002199C
STOCK_MOTION_BURST_POLL = 0x200220A0
COMMON_MODE_TAIL = 0x20012C98

HOOK_0B_CALL_SITE = 0x2001F5C8
HOOK_BURST_CALL_SITE = 0x2001D5C2

INIT_START = 0x20011160
INIT_END = 0x20011754
TBL_BLOB_VA = 0x2001116C

MODE_TABLES = [
    (0x20012090, 0x2001238A),  # M0
    (0x2001238A, 0x2001267C),  # M1
    (0x2001267C, 0x20012988),  # M2
    (0x20012988, 0x20012C98),  # M3
]

MODE_STUB_VAS = [0x20012090, 0x20012098, 0x200120A0, 0x200120A8]

# All 4 external BL sites calling M0..M3 (Ghidra & binary verified)
MODE_CALLERS = [
    (0x20012CDE, 1, 0x2001238A),
    (0x20012CE8, 0, 0x20012090),
    (0x20012D0E, 3, 0x20012988),
    (0x20012D1C, 2, 0x2001267C),
]

ELF_SLOTS = {
    ".text.main": (0x200120B0, 3048),
    ".text.init": (0x200114B4, 672),
    ".text.vec":  (0x20010100, 256),
    ".text.d1":   (0x2001FDA4, 158),
    ".text.d2":   (0x2001B014, 132),
    ".text.d3":   (0x2001AF70, 24),
}

OFFICIAL_FILENAME = "DeathAdderV3Pro_00B700B6_FirmwareUpdater_v2.02.00_r2.exe"
UPGRADE_GATE_VER = "2.99.00"
ROLLBACK_GATE_VER = "9.99.99"
STOCK_VER = "2.02.00"
INTERNAL_VER_VA = 0x20024226       # read directly by 00:81 & 00:87
INTERNAL_VER_STOCK = bytes([2, 2, 0])
INTERNAL_VER_PATCHED = bytes([2, 99, 0])  # v2.99.00 matches UPGRADE_GATE_VER
TXPOWER_PATCH_VAS = (0x20017AB8, 0x20022C90)  # movs r1, #4 (04 21) -> #8 (08 21) for +8 dBm RADIO->TXPOWER


def encode_bl(src: int, dst: int) -> bytes:
    off = dst - (src + 4)
    assert -(1 << 24) <= off < (1 << 24) and (off & 1) == 0
    s = (off >> 24) & 1
    i1 = (off >> 23) & 1
    i2 = (off >> 22) & 1
    j1 = (1 ^ i1) ^ s
    j2 = (1 ^ i2) ^ s
    imm10 = (off >> 12) & 0x3FF
    imm11 = (off >> 1) & 0x7FF
    return struct.pack("<HH", 0xF000 | (s << 10) | imm10, 0xD000 | (j1 << 13) | (j2 << 11) | imm11)


def encode_bw(src: int, dst: int) -> bytes:
    off = dst - (src + 4)
    assert -(1 << 24) <= off < (1 << 24) and (off & 1) == 0
    s = (off >> 24) & 1
    i1 = (off >> 23) & 1
    i2 = (off >> 22) & 1
    j1 = (1 ^ i1) ^ s
    j2 = (1 ^ i2) ^ s
    imm10 = (off >> 12) & 0x3FF
    imm11 = (off >> 1) & 0x7FF
    return struct.pack("<HH", 0xF000 | (s << 10) | imm10, 0x9000 | (j1 << 13) | (j2 << 11) | imm11)


def encode_b16(src: int, dst: int) -> bytes:
    off = (dst - (src + 4)) // 2
    assert -1024 <= off <= 1023, f"b16 out of range: {src:#x} -> {dst:#x}"
    return struct.pack("<H", 0xE000 | (off & 0x7FF))


def encode_beq16(src: int, dst: int) -> bytes:
    off = (dst - (src + 4)) // 2
    assert -128 <= off <= 127, f"beq16 out of range: {src:#x} -> {dst:#x}"
    return struct.pack("<H", 0xD000 | (off & 0xFF))


def encode_cbz(src: int, rn: int, dst: int) -> bytes:
    off = dst - (src + 4)
    assert 0 <= off <= 126 and (off & 1) == 0, f"cbz out of range: {src:#x} -> {dst:#x}"
    i = (off >> 6) & 1
    imm5 = (off >> 1) & 0x1F
    return struct.pack("<H", 0xB100 | (i << 9) | (imm5 << 3) | (rn & 7))


def encode_adr16(src: int, rd: int, dst: int) -> bytes:
    pc = (src + 4) & ~3
    diff = dst - pc
    assert 0 <= diff <= 1020 and (diff & 3) == 0, f"adr16 out of range: {src:#x} -> {dst:#x}"
    return struct.pack("<H", 0xA000 | ((rd & 7) << 8) | (diff >> 2))


def encode_adrw_sub(src: int, rd: int, dst: int) -> bytes:
    pc = (src + 4) & ~3
    imm = pc - dst
    assert 0 <= imm <= 4095, f"adrw_sub out of range: {src:#x} -> {dst:#x} (imm={imm})"
    i = (imm >> 11) & 1
    imm3 = (imm >> 8) & 7
    imm8 = imm & 0xFF
    hw1 = 0xF2AF | (i << 10)
    hw2 = (imm3 << 12) | ((rd & 0xF) << 8) | imm8
    return struct.pack("<HH", hw1, hw2)


def encode_movw(rd: int, imm16: int) -> bytes:
    imm4 = (imm16 >> 12) & 0xF
    i = (imm16 >> 11) & 1
    imm3 = (imm16 >> 8) & 7
    imm8 = imm16 & 0xFF
    return struct.pack("<HH", 0xF240 | (i << 10) | imm4, (imm3 << 12) | ((rd & 0xF) << 8) | imm8)


def encode_movt(rd: int, imm16: int) -> bytes:
    imm4 = (imm16 >> 12) & 0xF
    i = (imm16 >> 11) & 1
    imm3 = (imm16 >> 8) & 7
    imm8 = imm16 & 0xFF
    return struct.pack("<HH", 0xF2C0 | (i << 10) | imm4, (imm3 << 12) | ((rd & 0xF) << 8) | imm8)


def load_stock_dev2(official_exe: Path) -> bytes:
    raw = official_exe.read_bytes()
    zlen, = struct.unpack_from("<Q", raw, ZIP_LEN_OFFSET)
    zf = zipfile.ZipFile(io.BytesIO(raw[ZIP_START_OFFSET : ZIP_START_OFFSET + zlen]), "r")
    ents = parse_dotnet_resources(zf.read("DeviceUpdater.resources"))
    dev2 = decode_ihex(ents, "Dev2FWLine")
    assert len(dev2) == SIZE, f"Unexpected Dev2 size: {len(dev2):#x}"
    return dev2


def _trace_stock_init(stock_img: bytes) -> list[tuple[str, int, int]]:
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc.mem_map(0x20000000, 0x40000)
    uc.mem_write(BASE, stock_img)
    uc.reg_write(UC_ARM_REG_SP, SP_INIT)
    stop = 0x2000FF00
    uc.reg_write(UC_ARM_REG_LR, stop | 1)
    ops: list[tuple[str, int, int]] = []

    def hk(u, addr, _sz, _):
        if addr == stop:
            u.emu_stop()
            return
        if addr == STOCK_SPI_WRITE:
            ops.append(("W", u.reg_read(UC_ARM_REG_R0) & 0xFF, u.reg_read(UC_ARM_REG_R1) & 0xFF))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        if addr == STOCK_DELAY_MS:
            ops.append(("D", u.reg_read(UC_ARM_REG_R0) & 0xFF, 0))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return

    uc.hook_add(UC_HOOK_CODE, hk)
    uc.emu_start(INIT_START | 1, stop, count=50000)
    assert len(ops) == 190
    return ops


def _trace_stock_mode(stock_img: bytes, mode_idx: int, rd40_val: int = 0) -> list[tuple[str, int, int]]:
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc.mem_map(0x20000000, 0x40000)
    uc.mem_write(BASE, stock_img)
    uc.reg_write(UC_ARM_REG_SP, SP_INIT)
    stop = 0x2000FF00
    uc.reg_write(UC_ARM_REG_LR, stop | 1)
    ops: list[tuple[str, int, int]] = []

    def hk(u, addr, _sz, _):
        if addr in (stop, COMMON_MODE_TAIL):
            u.emu_stop()
            return
        if addr == STOCK_SPI_WRITE:
            ops.append(("W", u.reg_read(UC_ARM_REG_R0) & 0xFF, u.reg_read(UC_ARM_REG_R1) & 0xFF))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        if addr == STOCK_SPI_READ:
            reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
            ops.append(("RD", reg, 0))
            u.reg_write(UC_ARM_REG_R0, rd40_val)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return

    uc.hook_add(UC_HOOK_CODE, hk)
    uc.emu_start(MODE_TABLES[mode_idx][0] | 1, stop, count=50000)
    return ops


def build_lossless_blob(stock_img: bytes) -> tuple[bytes, dict[str, int]]:
    def encode_tokens(ops: list[tuple[str, int, int]]) -> list[bytes]:
        toks = []
        for k, a, b in ops:
            if k == "W":
                if a == 0x7F and b < 0x20:
                    toks.append(bytes([0x80 | b]))
                else:
                    toks.append(bytes([a, b]))
            elif k == "D":
                toks.append(bytes([0xFD, a]))
            elif k == "RD40":
                toks.append(bytes([0xFC]))
            elif k == "RMW40":
                toks.append(bytes([0xFE, a]))
        return toks

    streams: dict[str, list[bytes]] = {"INIT": encode_tokens(_trace_stock_init(stock_img))}
    for i in range(4):
        raw0 = _trace_stock_mode(stock_img, i, rd40_val=0x00)
        rawf = _trace_stock_mode(stock_img, i, rd40_val=0xFF)
        assert len(raw0) == len(rawf)
        ops = []
        for (k0, a0, b0), (_, _, bf) in zip(raw0, rawf):
            if k0 == "RD" and a0 == 0x40:
                ops.append(("RD40", 0, 0))
            elif k0 == "W" and a0 == 0x40 and b0 != bf:
                assert (bf & 0xFC) == 0xFC and (b0 & 0xFC) == 0x00
                ops.append(("RMW40", b0 & 0x03, 0))
            else:
                assert b0 == bf
                ops.append((k0, a0, b0))
        streams[f"M{i}"] = encode_tokens(ops)

    # Shared 11-write block at 0x2001FD7E / 0x2001FDDE
    streams["D1"] = encode_tokens([
        ("W", 0x7F, 5), ("W", 0x44, 0x45), ("W", 0x7F, 0x0D), ("W", 0x48, 0xCC),
        ("W", 0x7F, 5), ("W", 0x46, 0xFB), ("W", 0x7F, 0), ("W", 0x54, 0),
        ("W", 0x7F, 6), ("W", 0x71, 0x95), ("W", 0x7F, 0),
    ])

    blob = bytearray()
    pure: list[bool] = []
    offsets: dict[str, int] = {}
    for name in ("INIT", "M0", "M2", "M1", "M3", "D1"):
        toks = streams[name]
        raw_seq = b"".join(toks)
        bounds = set()
        pos_b = 0
        for t in toks:
            bounds.add(pos_b)
            pos_b += len(t)
        bounds.add(pos_b)
        offsets[name] = len(blob)
        i = 0
        while i < len(raw_seq):
            best_len = 0
            best_off = 0
            max_b = min(255, len(raw_seq) - i)
            if max_b >= 6:
                for pos in range(0, len(blob) - 5):
                    if not pure[pos]:
                        continue
                    l = 0
                    while l < max_b and pos + l < len(blob) and pure[pos + l] and blob[pos + l] == raw_seq[i + l]:
                        l += 1
                    while l >= 6 and (i + l) not in bounds:
                        l -= 1
                    if l >= 6 and l > best_len:
                        best_len = l
                        best_off = pos
            if best_len >= 6:
                blob.extend([0xFB, best_off & 0xFF, (best_off >> 8) & 0xFF, best_len])
                pure.extend([False] * 4)
                i += best_len
            else:
                tlen = 1 if ((0x80 <= raw_seq[i] < 0xA0) or raw_seq[i] == 0xFC) else 2
                blob.extend(raw_seq[i : i + tlen])
                pure.extend([True] * tlen)
                i += tlen
        blob.append(0xFF)
        pure.append(False)

    assert TBL_BLOB_VA + len(blob) <= ELF_SLOTS[".text.init"][0], (
        f"Blob overflow: {TBL_BLOB_VA + len(blob):#x} > {ELF_SLOTS['.text.init'][0]:#x}"
    )
    return bytes(blob), offsets


def _find_arm_tool(name: str = "arm-none-eabi-gcc") -> str:
    if name == "arm-none-eabi-gcc":
        env_gcc = os.environ.get("ARM_NONE_EABI_GCC")
        if env_gcc and Path(env_gcc).is_file():
            return env_gcc
    env_dir = os.environ.get("ARM_GCC_DIR")
    if env_dir:
        base = Path(env_dir)
        for cand in (base / name, base / f"{name}.exe", base / "bin" / name, base / "bin" / f"{name}.exe"):
            if cand.is_file():
                return str(cand)
    hit = shutil.which(name)
    if hit:
        return hit
    if os.name == "nt":
        roots = [
            Path(p)
            for p in (
                os.environ.get("ProgramFiles(x86)"),
                os.environ.get("ProgramFiles"),
                os.environ.get("SystemDrive", "C:") + "/Tools",
            )
            if p
        ]
        for root in roots:
            if not root.is_dir():
                continue
            for pat in (
                f"Arm GNU Toolchain arm-none-eabi/*/bin/{name}.exe",
                f"xpack-arm-none-eabi-gcc*/bin/{name}.exe",
            ):
                for cand in sorted(root.glob(pat), reverse=True):
                    if cand.is_file():
                        return str(cand)
    raise FileNotFoundError(
        f"Tool not found: {name}. Install Arm GNU Toolchain on PATH or set ARM_GCC_DIR / ARM_NONE_EABI_GCC."
    )


def compile_framesync_elf() -> tuple[dict[str, bytes], dict[str, int], bytes]:
    gcc = _find_arm_tool("arm-none-eabi-gcc")

    with tempfile.TemporaryDirectory() as tmp:
        elf_path = Path(tmp) / "framesync_dav3pro.elf"
        cmd = [
            gcc, "-mcpu=cortex-m4", "-mthumb", "-Oz", "-fomit-frame-pointer",
            "-ffreestanding", "-fno-builtin", "-Wall", "-Wextra", "-Werror",
            "-T", str(HERE / "framesync_dav3pro.ld"), "-nostdlib",
            "-Wl,--gc-sections,-z,max-page-size=4096",
            str(HERE / "framesync_dav3pro.c"), "-o", str(elf_path),
        ]
        subprocess.run(cmd, check=True)
        raw = elf_path.read_bytes()

    assert raw[:4] == b"\x7fELF" and raw[4] == 1 and raw[5] == 1
    e_shoff, = struct.unpack_from("<I", raw, 32)
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", raw, 46)
    shdrs = [struct.unpack_from("<10I", raw, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    shstr_off = shdrs[e_shstrndx][4]

    def get_str(tbl: int, idx: int) -> str:
        end = raw.index(b"\x00", tbl + idx)
        return raw[tbl + idx : end].decode("ascii")

    sections: dict[str, bytes] = {}
    symbols: dict[str, int] = {}
    symtab_idx = strtab_idx = None
    for idx, sh in enumerate(shdrs):
        nm = get_str(shstr_off, sh[0])
        sh_type, sh_flags, sh_addr, sh_offset, sh_size = sh[1], sh[2], sh[3], sh[4], sh[5]
        if nm in ELF_SLOTS:
            exp_va, max_len = ELF_SLOTS[nm]
            assert sh_addr == exp_va, f"{nm} addr {sh_addr:#x} != {exp_va:#x}"
            assert 0 < sh_size <= max_len, f"{nm} size {sh_size} > {max_len}"
            sections[nm] = raw[sh_offset : sh_offset + sh_size]
        elif (sh_flags & 0x2) and sh_size > 0:
            raise AssertionError(f"Unexpected SHF_ALLOC section: {nm} ({sh_size} B)")
        elif sh_type == 2:
            symtab_idx, strtab_idx = idx, sh[6]

    assert len(sections) == len(ELF_SLOTS)
    assert symtab_idx is not None and strtab_idx is not None
    sym_off, sym_sz = shdrs[symtab_idx][4], shdrs[symtab_idx][5]
    str_off = shdrs[strtab_idx][4]
    for pos in range(sym_off, sym_off + sym_sz, 16):
        st_name, st_val, _, _, _, _ = struct.unpack_from("<IIIBBH", raw, pos)
        if st_name:
            symbols[get_str(str_off, st_name)] = st_val
    return sections, symbols, raw


def _build_loop_d1(tbl_d1_va: int, table_exec_va: int) -> bytes:
    """0x2001FD7E..0x2001FDA0 (34 B): shared 11-write SPI block + pop + SPI_WRITE(0x40, 0x83/0x80)."""
    base = 0x2001FD7E
    code = bytearray()
    code += struct.pack("<H", 0x2083)                      # FD7E: movs r0, #0x83
    code += encode_b16(base + len(code), 0x2001FD84)       # FD80: b FD84
    code += struct.pack("<H", 0x2080)                      # FD82: movs r0, #0x80  (beq target!)
    code += struct.pack("<H", 0xB403)                      # FD84: push {r0, r1}
    code += encode_movw(0, tbl_d1_va & 0xFFFF)             # FD86: movw r0, lo
    code += encode_movt(0, (tbl_d1_va >> 16) & 0xFFFF)     # FD8A: movt r0, hi
    code += encode_bl(base + len(code), table_exec_va)     # FD8E: bl dav3_table_exec
    code += struct.pack("<H", 0xBC06)                      # FD92: pop {r1, r2} (r1 = 0x83/0x80)
    code += struct.pack("<HH", 0xE8BD, 0x43F8)             # FD94: pop.w {r3, r4, r5, r6, r7, r8, sb, lr}
    code += struct.pack("<H", 0x2040)                      # FD98: movs r0, #0x40
    code += encode_b16(base + len(code), 0x2001FD9E)       # FD9A: b FD9E (skip stock 0x2001FD9C trampoline!)
    code += encode_b16(base + len(code), 0x2001FECA)       # FD9C: b FECA (PRESERVED stock 0xFE:0xB8 trampoline!)
    code += encode_bw(base + len(code), STOCK_SPI_WRITE)   # FD9E: b.w SPI_WRITE
    code += struct.pack("<H", 0xBF00)                      # FDA2: nop (4-byte align SLOT_D1 @ 0x2001FDA4)
    if not (len(code) == 38 and base + len(code) == 0x2001FDA4):
        raise RuntimeError(f"Unexpected D1 stub size: {len(code)}")
    return bytes(code)


def _build_loop_d2() -> bytes:
    """0x2001AFEA..0x2001B014 (42 B): 14-pin gpio_cfg_out(0x2001C420) + gpio_outclr(0x2001C4C8) + return."""
    base = 0x2001AFEA
    done_va = 0x2001B000
    pins_va = 0x2001B004
    code = bytearray()
    code += encode_adr16(base + len(code), 4, pins_va)     # AFEA: adr r4, pins
    code += struct.pack("<H", 0x7820)                      # AFEC: ldrb r0, [r4, #0]
    code += struct.pack("<H", 0x28FF)                      # AFEE: cmp r0, #0xFF
    code += encode_beq16(base + len(code), done_va)        # AFF0: beq done
    code += encode_bl(base + len(code), 0x2001C420)        # AFF2: bl 0x2001C420
    code += struct.pack("<H", 0x7820)                      # AFF6: ldrb r0, [r4, #0]
    code += struct.pack("<H", 0x3401)                      # AFF8: adds r4, #1
    code += encode_bl(base + len(code), 0x2001C4C8)        # AFFA: bl 0x2001C4C8
    code += encode_b16(base + len(code), 0x2001AFEC)       # AFFE: b loop
    assert base + len(code) == done_va
    code += struct.pack("<HH", 0xE8BD, 0x801C)             # B000: pop.w {r2, r3, r4, pc}
    assert base + len(code) == pins_va
    code += bytes([1, 0x1A, 0x28, 0x13, 0x17, 0x26, 0x27, 9, 10, 0x2F, 3, 0x1D, 0x1E, 0x1F, 0xFF, 0])
    assert base + len(code) == 0x2001B014
    return bytes(code)


def _build_loop_d3() -> bytes:
    """0x2001AF4C..0x2001AF70 (36 B): 6-pin gpio_cfg_in_sense(pin, 0, 3) -> b 0x2001AF88."""
    base = 0x2001AF4C
    done_va = 0x2001AF60
    pins_va = 0x2001AF64
    code = bytearray()
    code += struct.pack("<H", 0xB430)                      # AF4C: push {r4, r5}
    code += encode_adr16(base + len(code), 4, pins_va)     # AF4E: adr r4, pins
    code += struct.pack("<H", 0x7820)                      # AF50: ldrb r0, [r4, #0]
    code += encode_cbz(base + len(code), 0, done_va)       # AF52: cbz r0, done
    code += struct.pack("<H", 0x3401)                      # AF54: adds r4, #1
    code += struct.pack("<H", 0x2100)                      # AF56: movs r1, #0
    code += struct.pack("<H", 0x2203)                      # AF58: movs r2, #3
    code += encode_bl(base + len(code), 0x2001C470)        # AF5A: bl 0x2001C470
    code += encode_b16(base + len(code), 0x2001AF50)       # AF5E: b loop
    assert base + len(code) == done_va
    code += struct.pack("<H", 0xBC30)                      # AF60: pop {r4, r5}
    code += encode_b16(base + len(code), 0x2001AF88)       # AF62: b 0x2001AF88
    assert base + len(code) == pins_va
    code += bytes([5, 4, 0x22, 2, 0x1C, 0x0E, 0, 0, 0, 0, 0, 0])
    assert base + len(code) == 0x2001AF70
    return bytes(code)


def build_framesync_image(stock_img: bytes, *, txpower8: bool = False) -> tuple[bytes, dict]:
    assert len(stock_img) == SIZE
    blob, offsets = build_lossless_blob(stock_img)
    sections, symbols, _ = compile_framesync_elf()

    fn_table_exec = symbols["dav3_table_exec"] & ~1
    fn_mode_exec = symbols["dav3_mode_exec"] & ~1
    fn_0b86 = symbols["dav3_0b86_overlay"] & ~1
    fn_burst_hook = symbols["fs_post_burst_hook"] & ~1

    mut = bytearray(stock_img)

    # Verify original stock call sites before patching
    assert mut[HOOK_0B_CALL_SITE - BASE : HOOK_0B_CALL_SITE - BASE + 4] == encode_bl(HOOK_0B_CALL_SITE, STOCK_0B_HANDLER)
    assert mut[HOOK_BURST_CALL_SITE - BASE : HOOK_BURST_CALL_SITE - BASE + 4] == encode_bl(HOOK_BURST_CALL_SITE, STOCK_BURST_THUNK)
    for caller_va, _, old_dst in MODE_CALLERS:
        assert mut[caller_va - BASE : caller_va - BASE + 4] == encode_bl(caller_va, old_dst), f"mode caller drift @ {caller_va:#x}"
    assert mut[0x2001FD78 - BASE : 0x2001FD78 - BASE + 2] == encode_beq16(0x2001FD78, 0x2001FDDE)
    assert mut[0x20010100 - BASE : 0x20010200 - BASE] == bytes(256)

    # Zero compressed regions before populating
    for s_va, e_va in [
        (INIT_START, INIT_END),
        (MODE_TABLES[0][0], MODE_TABLES[3][1]),
        (0x2001FD7E, 0x2001FE42),
        (0x2001AFEA, 0x2001B098),
        (0x2001AF4C, 0x2001AF88),
    ]:
        mut[s_va - BASE : e_va - BASE] = bytes(e_va - s_va)

    # 1. Init entry stub (0x20011160..0x2001116C, 12 B) + compressed blob @ 0x2001116C
    init_stub = bytearray()
    init_stub += encode_adr16(INIT_START, 0, TBL_BLOB_VA)                  # 11160: adr r0, TBL_BLOB_VA
    init_stub += encode_bw(INIT_START + 2, fn_table_exec)                  # 11162: b.w dav3_table_exec
    init_stub += struct.pack("<HHH", 0xBF00, 0xBF00, 0xBF00)               # pad to 0x2001116C
    assert INIT_START + len(init_stub) == TBL_BLOB_VA
    mut[INIT_START - BASE : TBL_BLOB_VA - BASE] = init_stub
    mut[TBL_BLOB_VA - BASE : TBL_BLOB_VA - BASE + len(blob)] = blob

    # 2. 4x 8-byte mode stubs at 0x20012090..0x200120B0 + redirect 4 caller BLs
    for idx in range(4):
        sva = MODE_STUB_VAS[idx]
        tva = TBL_BLOB_VA + offsets[f"M{idx}"]
        stub = encode_adrw_sub(sva, 0, tva) + encode_bw(sva + 4, fn_mode_exec)
        assert len(stub) == 8
        mut[sva - BASE : sva - BASE + 8] = stub
    for caller_va, midx, _ in MODE_CALLERS:
        mut[caller_va - BASE : caller_va - BASE + 4] = encode_bl(caller_va, MODE_STUB_VAS[midx])

    # 3. Install D1..D3 lossless loop replacements
    mut[0x2001FD78 - BASE : 0x2001FD78 - BASE + 2] = encode_beq16(0x2001FD78, 0x2001FD82)
    d1_code = _build_loop_d1(TBL_BLOB_VA + offsets["D1"], fn_table_exec)
    mut[0x2001FD7E - BASE : 0x2001FD7E - BASE + len(d1_code)] = d1_code
    d2_code = _build_loop_d2()
    mut[0x2001AFEA - BASE : 0x2001AFEA - BASE + len(d2_code)] = d2_code
    d3_code = _build_loop_d3()
    mut[0x2001AF4C - BASE : 0x2001AF4C - BASE + len(d3_code)] = d3_code

    # 4. Place compiled ELF sections into their verified slots
    for sec_name, sec_bytes in sections.items():
        va, max_len = ELF_SLOTS[sec_name]
        assert len(sec_bytes) <= max_len, f"{sec_name} exceeds slot capacity: {len(sec_bytes)} > {max_len}"
        mut[va - BASE : va - BASE + len(sec_bytes)] = sec_bytes

    # 5. Install 0B:86 hook and motion_burst_poll Frame Sync hook
    mut[HOOK_0B_CALL_SITE - BASE : HOOK_0B_CALL_SITE - BASE + 4] = encode_bl(HOOK_0B_CALL_SITE, fn_0b86)
    mut[HOOK_BURST_CALL_SITE - BASE : HOOK_BURST_CALL_SITE - BASE + 4] = encode_bl(HOOK_BURST_CALL_SITE, fn_burst_hook)

    # 6. Bump internal firmware version (00:81 / 00:87) from v2.02.00 -> v2.99.00
    assert mut[INTERNAL_VER_VA - BASE : INTERNAL_VER_VA - BASE + 3] == INTERNAL_VER_STOCK, (
        f"INTERNAL_VER drift @ {INTERNAL_VER_VA:#x}"
    )
    mut[INTERNAL_VER_VA - BASE : INTERNAL_VER_VA - BASE + 3] = INTERNAL_VER_PATCHED

    # 7. Optional +8 dBm RADIO->TXPOWER unlock (stock +4 dBm -> +8 dBm)
    if txpower8:
        for va in TXPOWER_PATCH_VAS:
            assert mut[va - BASE : va - BASE + 2] == b"\x04\x21", f"TXPOWER drift @ {va:#x}"
            mut[va - BASE : va - BASE + 2] = b"\x08\x21"

    assert len(mut) == SIZE
    meta = {
        "blob_len": len(blob),
        "blob_offsets": offsets,
        "section_sizes": {k: len(v) for k, v in sections.items()},
        "total_code_bytes": sum(len(v) for v in sections.values()),
        "symbols": {k: symbols[k] for k in ("fs_post_burst_hook", "fs_cmd_handler", "dav3_0b86_overlay", "dav3_table_exec", "dav3_mode_exec", "fs_invalidate_cur_p")},
        "dev2_sha256": hashlib.sha256(mut).hexdigest(),
    }
    return bytes(mut), meta


def main() -> None:
    ap = argparse.ArgumentParser(description="Build DeathAdder V3 Pro full hardware Frame Sync firmware EXE")
    ap.add_argument("--official", default=None, help="Path to stock DeathAdder V3 Pro v2.02.00_r2 updater EXE")
    ap.add_argument("--out-dir", default=None, help="Output directory (default: ./out)")
    ap.add_argument("--txpower8", action="store_true", help="Unlock nRF52840 RADIO->TXPOWER from +4 dBm to +8 dBm")
    args = ap.parse_args()

    from build_dav3pro_exe_offline import build_sfx

    official_exe = resolve_stock_exe("DAV3PRO_STOCK", OFFICIAL_FILENAME, args.official)
    out_dir = resolve_out_dir(HERE, args.out_dir)
    got_sha = hashlib.sha256(official_exe.read_bytes()).hexdigest().lower()
    exp_sha = "5ed5a01874006c814e74aa4713f3f4b7c71a60a31e0eb856eca89fbc51c0ea14"
    if not (got_sha == exp_sha):
        raise RuntimeError(f"Official EXE SHA-256 mismatch: got {got_sha}, expected {exp_sha}")
    stock_dev2 = load_stock_dev2(official_exe)
    patched_dev2, meta = build_framesync_image(stock_dev2, txpower8=args.txpower8)
    print("BUILD META:", meta)

    tag = "_MaxRF8dBm" if args.txpower8 else ""
    fs_out = out_dir / f"DeathAdderV3Pro_00B700B6_FrameSync{tag}_v{UPGRADE_GATE_VER}.exe"
    rb_out = out_dir / f"DeathAdderV3Pro_00B700B6_Rollback_v{STOCK_VER}.exe"
    r_fs = build_sfx(official_exe, fs_out, patched_dev2, UPGRADE_GATE_VER)
    r_rb = build_sfx(official_exe, rb_out, None, ROLLBACK_GATE_VER)
    print("FRAMESYNC:", r_fs)
    print("ROLLBACK :", r_rb)
    print("DAV3PRO_FRAMESYNC_EXE_VERIFIED_OK")


if __name__ == "__main__":
    main()
