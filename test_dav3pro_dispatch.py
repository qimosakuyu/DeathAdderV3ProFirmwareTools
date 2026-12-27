"""Offline Unicorn ARM Cortex-M4 verification for DeathAdder V3 Pro (00B6, v2.02.00_r2) 0B:86 + replay.
Strictly offline: never runs any updater EXE, never touches USB/HID hardware.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import pathlib
import struct
import subprocess
import sys
import zipfile

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_SP,
)

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from sfx_utils import parse_dotnet_resources, resolve_stock_exe, resolve_tool

OFFICIAL_EXE = resolve_stock_exe("DAV3PRO_STOCK", "DeathAdderV3Pro_00B700B6_FirmwareUpdater_v2.02.00_r2.exe")
ZIG_EXE = resolve_tool("ZIG_EXE", "zig")

BASE = 0x20010000
SIZE = 0x14ED0
DISPATCH_ENTRY = 0x2001F55C
REQ_FLAG = 0x20000048
PKT_BUF = 0x20000594
SPI_BUSY = 0x20000316
PERSIST_RAM = 0x2003F000
MAGIC1 = 0x44335032
MAGIC2 = 0xBBCCAFCD

HOOK_CALL_SITE = 0x2001F5C8
STOCK_0B_HANDLER = 0x2001F8F0
STOCK_SPI_READ = 0x20022174
STOCK_SPI_WRITE = 0x200221DC
COMMON_MODE_TAIL = 0x20012C98
REPLAY_TAIL_SITE = 0x20012CA2
STOCK_TAIL_FN = 0x20021AF6
MODE_SUB_FN = 0x20021A60

MODE_TABLES = [
    (0x20012090, 0x2001238A),  # M0 (762 B)
    (0x2001238A, 0x2001267C),  # M1 (754 B)
    (0x2001267C, 0x20012988),  # M2 (780 B)
    (0x20012988, 0x20012C98),  # M3 (784 B)
]


def encode_bl(src: int, dst: int) -> bytes:
    off = dst - (src + 4)
    if not (-(1 << 24) <= off < (1 << 24)) or (off & 1):
        raise ValueError(f"BL out of range: 0x{src:X} -> 0x{dst:X}")
    s = (off >> 24) & 1
    i1 = (off >> 23) & 1
    i2 = (off >> 22) & 1
    j1 = (~i1 ^ s) & 1
    j2 = (~i2 ^ s) & 1
    imm10 = (off >> 12) & 0x3FF
    imm11 = (off >> 1) & 0x7FF
    h1 = 0xF000 | (s << 10) | imm10
    h2 = 0xD000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", h1, h2)


def encode_bw(src: int, dst: int) -> bytes:
    off = dst - (src + 4)
    if not (-(1 << 24) <= off < (1 << 24)) or (off & 1):
        raise ValueError(f"B.W out of range: 0x{src:X} -> 0x{dst:X}")
    s = (off >> 24) & 1
    i1 = (off >> 23) & 1
    i2 = (off >> 22) & 1
    j1 = (~i1 ^ s) & 1
    j2 = (~i2 ^ s) & 1
    imm10 = (off >> 12) & 0x3FF
    imm11 = (off >> 1) & 0x7FF
    h1 = 0xF000 | (s << 10) | imm10
    h2 = 0x9000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", h1, h2)


def load_dev2(exe_path: pathlib.Path | None = None) -> bytes:
    if exe_path is None:
        exe_path = OFFICIAL_EXE
    with zipfile.ZipFile(io.BytesIO(exe_path.read_bytes()), "r") as zf:
        ent = parse_dotnet_resources(zf.read("DeviceUpdater.resources"))
    items = sorted((int(k[10:]), ent[k]["val"]) for k in ent if k.startswith("Dev2FWLine") and k[10:].isdigit())
    img = bytearray(SIZE)
    cur = 0
    for _, line in items:
        rec = bytes.fromhex(line.strip()[1:])
        n, addr, kind, payload = rec[0], int.from_bytes(rec[1:3], "big"), rec[3], rec[4:-1]
        if kind == 4:
            cur = int.from_bytes(payload, "big") << 16
        elif kind == 0:
            img[cur + addr - BASE : cur + addr - BASE + n] = payload
    return bytes(img)


def compile_thumb(src_name: str, sym_name: bytes, out_name: str) -> bytes:
    src = HERE / src_name
    obj = HERE / f".{out_name}.o"
    cmd = [
        str(ZIG_EXE), "cc", "-target", "thumb-freestanding-eabi",
        "-mcpu=cortex_m4", "-Oz", "-ffreestanding", "-fno-builtin",
        "-fno-exceptions", "-fno-unwind-tables", "-c", str(src), "-o", str(obj),
    ]
    subprocess.run(cmd, check=True)
    elf = obj.read_bytes()
    obj.unlink(missing_ok=True)
    # Parse ELF32 .text section directly
    e_shoff, = struct.unpack_from("<I", elf, 32)
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", elf, 46)
    shstr_off = struct.unpack_from("<I", elf, e_shoff + e_shstrndx * e_shentsize + 16)[0]
    sections = {}
    for i in range(e_shnum):
        so = e_shoff + i * e_shentsize
        sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size = struct.unpack_from("<IIIIII", elf, so)
        end = elf.index(b"\x00", shstr_off + sh_name)
        name = elf[shstr_off + sh_name : end]
        sections[name] = (sh_type, sh_offset, sh_size)
    if b".rel.text" in sections and sections[b".rel.text"][2] > 0:
        raise RuntimeError(f"{src_name} has unexpected .rel.text relocations")
    if b".text" not in sections or sections[b".text"][2] == 0:
        raise RuntimeError(f"No .text section in {src_name}")
    _, t_off, t_sz = sections[b".text"]
    code = elf[t_off : t_off + t_sz]
    if b".symtab" in sections and b".strtab" in sections:
        _, sym_off, sym_sz = sections[b".symtab"]
        _, str_off, _ = sections[b".strtab"]
        found = False
        for pos in range(sym_off, sym_off + sym_sz, 16):
            st_name, st_val, _, _, _, _ = struct.unpack_from("<IIIBBH", elf, pos)
            if st_name:
                sn = elf[str_off + st_name : elf.index(b"\x00", str_off + st_name)]
                if sn == sym_name:
                    if (st_val & ~1) != 0:
                        raise RuntimeError(f"{src_name}: entry symbol {sym_name!r} at non-zero offset {st_val:#x}")
                    found = True
                    break
        if not found:
            raise RuntimeError(f"{src_name}: entry symbol {sym_name!r} not found")
    # Pad to 4-byte boundary for clean placement
    if len(code) & 1:
        code += b"\x00"
    (HERE / out_name).write_bytes(code)
    return code


def trace_mode_unicorn(img: bytes, mode_idx: int, stop_at_tail: bool = True, persist_bytes: bytes | None = None, sensor_init: dict | None = None) -> tuple[list[tuple[int, int]], dict]:
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc.mem_map(0x20000000, 0x40000)  # full 256 KB nRF52840 SRAM
    uc.mem_write(BASE, img)
    if persist_bytes:
        uc.mem_write(PERSIST_RAM, persist_bytes)
    uc.reg_write(UC_ARM_REG_SP, 0x20004B58)
    STOP_ADDR = 0x2000FF00
    uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)

    sensor = dict(sensor_init or {})
    cur_bank = [0]
    spi_log: list[tuple[int, int]] = []

    def hook_code(u, addr, size, _):
        if addr == STOP_ADDR or (stop_at_tail and addr == COMMON_MODE_TAIL):
            u.emu_stop()
            return
        if addr == STOCK_SPI_WRITE:
            reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
            val = u.reg_read(UC_ARM_REG_R1) & 0xFF
            spi_log.append((reg, val))
            if reg == 0x7F:
                cur_bank[0] = val
            else:
                sensor[(cur_bank[0], reg)] = val
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        if addr == STOCK_SPI_READ:
            reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
            val = sensor.get((cur_bank[0], reg), 0x00)
            u.reg_write(UC_ARM_REG_R0, val)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        if addr == MODE_SUB_FN:
            # Stub 0x20021A60 (DPI setup helper) cleanly
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return

    uc.hook_add(UC_HOOK_CODE, hook_code)
    start_addr = MODE_TABLES[mode_idx][0]
    uc.emu_start(start_addr | 1, STOP_ADDR, count=50000)
    return spi_log, sensor


def compact_mode_tables(stock_img: bytes) -> tuple[bytes, list[dict]]:
    mut = bytearray(stock_img)
    windows = []
    for idx, (start, end) in enumerate(MODE_TABLES[:2]):
        pairs, _ = trace_mode_unicorn(stock_img, idx, stop_at_tail=True)
        n = len(pairs)
        assert 1 <= n <= 255, f"M{idx}: unexpected pair count {n}"
        # Emit compact Thumb loop (24 bytes) + 2-byte aligned pairs
        # 0x00: push {r4, r5, lr}        (B530)
        # 0x02: adr r4, #data            (A405 -> PC=(start+4)&~3 + 20; if start%4==2, add 2-byte nop!)
        # Make header start cleanly:
        buf = bytearray()
        buf += struct.pack("<H", 0xB530)  # push {r4, r5, lr}
        # Compute ADR target (must be 4-byte aligned, right after b.w COMMON_MODE_TAIL)
        # Layout after push:
        #   +2: adr r4, data (2 B)
        #   +4: movs r5, #n  (2 B)
        #   +6: ldrb r0, [r4, #0] (2 B)
        #   +8: ldrb r1, [r4, #1] (2 B)
        #  +10: adds r4, #2       (2 B)
        #  +12: bl STOCK_SPI_WRITE (4 B)
        #  +16: subs r5, #1       (2 B)
        #  +18: bne -12 (to +6)   (2 B)
        #  +20: pop.w {r4, r5, lr} (4 B: E8BD 4030)
        #  +24: b.w COMMON_MODE_TAIL (4 B)
        #  +28: optional 2-byte nop if (start+28)&3 != 0
        data_addr = (start + 28 + 3) & ~3
        adr_pc = (start + 2 + 4) & ~3
        adr_imm = (data_addr - adr_pc) // 4
        assert 0 <= adr_imm <= 255
        buf += struct.pack("<H", 0xA400 | adr_imm)  # adr r4, data
        buf += struct.pack("<H", 0x2500 | n)        # movs r5, #n
        buf += struct.pack("<H", 0x7820)            # ldrb r0, [r4, #0]
        buf += struct.pack("<H", 0x7861)            # ldrb r1, [r4, #1]
        buf += struct.pack("<H", 0x3402)            # adds r4, #2
        buf += encode_bl(start + 12, STOCK_SPI_WRITE)
        buf += struct.pack("<H", 0x3D01)            # subs r5, #1
        # bne from start+18 (PC=start+22) to start+6 -> disp = -16 -> imm8 = (-16>>1)&0xFF = 0xF8
        buf += struct.pack("<H", 0xD1F8)            # bne loop
        buf += struct.pack("<HH", 0xE8BD, 0x4030)   # pop.w {r4, r5, lr}
        buf += encode_bw(start + 24, COMMON_MODE_TAIL)
        while start + len(buf) < data_addr:
            buf += struct.pack("<H", 0xBF00)        # nop
        for r, v in pairs:
            buf += bytes([r, v])
        # Align cave start to 4-byte boundary
        while (start + len(buf)) & 3:
            buf += b"\x00"
        cave_start = start + len(buf)
        spare = end - cave_start
        assert spare > 0, f"M{idx} overflow"
        mut[start - BASE : end - BASE] = buf + bytes(spare)
        windows.append({"mode": idx, "start": start, "end": end, "pairs": n, "cave": cave_start, "spare": spare})
    return bytes(mut), windows


def build_patched_image(stock_img: bytes) -> tuple[bytes, list[dict], bytes, bytes]:
    hook_code = compile_thumb("hook_0b86_dav3pro.c", b"overlay", "hook_0b86_dav3pro.thumb")
    replay_code = compile_thumb("replay_dav3pro.c", b"post_mode_tail", "replay_dav3pro.thumb")
    compacted, windows = compact_mode_tables(stock_img)

    cave_hook = windows[0]["cave"]
    cave_hook_sz = windows[0]["spare"]
    cave_replay = windows[1]["cave"]
    cave_replay_sz = windows[1]["spare"]
    assert len(hook_code) <= cave_hook_sz, f"hook too big: {len(hook_code)} > {cave_hook_sz}"
    assert len(replay_code) <= cave_replay_sz, f"replay too big: {len(replay_code)} > {cave_replay_sz}"

    mut = bytearray(compacted)
    assert mut[HOOK_CALL_SITE - BASE : HOOK_CALL_SITE - BASE + 4] == encode_bl(HOOK_CALL_SITE, STOCK_0B_HANDLER)
    assert mut[REPLAY_TAIL_SITE - BASE : REPLAY_TAIL_SITE - BASE + 4] == encode_bw(REPLAY_TAIL_SITE, STOCK_TAIL_FN)

    mut[cave_hook - BASE : cave_hook - BASE + len(hook_code)] = hook_code
    mut[cave_replay - BASE : cave_replay - BASE + len(replay_code)] = replay_code
    mut[HOOK_CALL_SITE - BASE : HOOK_CALL_SITE - BASE + 4] = encode_bl(HOOK_CALL_SITE, cave_hook)
    mut[REPLAY_TAIL_SITE - BASE : REPLAY_TAIL_SITE - BASE + 4] = encode_bw(REPLAY_TAIL_SITE, cave_replay)
    return bytes(mut), windows, hook_code, replay_code


def make_pkt(cmd_class: int, cmd_id: int, args: bytes, data_size: int | None = None, bad_xor: bool = False) -> bytes:
    pkt = bytearray(90)
    pkt[0] = 0x00
    pkt[1] = 0x1F
    pkt[5] = len(args) if data_size is None else data_size
    pkt[6] = cmd_class
    pkt[7] = cmd_id
    pkt[8 : 8 + len(args)] = args
    x = 0
    for b in pkt[2:88]:
        x ^= b
    pkt[88] = (x ^ 0xFF) if bad_xor else x
    return bytes(pkt)


def run_dispatch(img: bytes, pkt: bytes, persist_bytes: bytes | None = None, spi_busy: int = 0, sensor_init: dict | None = None) -> tuple[bytes, list[tuple[int, int]], bytes, dict, bool]:
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc.mem_map(0x20000000, 0x40000)
    uc.mem_write(BASE, img)
    uc.mem_write(REQ_FLAG, b"\x01")
    uc.mem_write(PKT_BUF, pkt)
    uc.mem_write(SPI_BUSY, bytes([spi_busy]))
    if persist_bytes:
        uc.mem_write(PERSIST_RAM, persist_bytes)
    uc.reg_write(UC_ARM_REG_SP, 0x20004B58)
    STOP_ADDR = 0x2000FF00
    uc.reg_write(UC_ARM_REG_LR, STOP_ADDR | 1)

    sensor = dict(sensor_init or {})
    cur_bank = [0]
    spi_log: list[tuple[int, int]] = []
    stock_0b_called = [False]

    def hook_code(u, addr, size, _):
        if addr == STOP_ADDR:
            u.emu_stop()
            return
        if addr == STOCK_0B_HANDLER:
            stock_0b_called[0] = True
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        if addr == STOCK_SPI_WRITE:
            reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
            val = u.reg_read(UC_ARM_REG_R1) & 0xFF
            spi_log.append((reg, val))
            if reg == 0x7F:
                cur_bank[0] = val
            else:
                sensor[(cur_bank[0], reg)] = val
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return
        if addr == STOCK_SPI_READ:
            reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
            val = sensor.get((cur_bank[0], reg), 0x00)
            u.reg_write(UC_ARM_REG_R0, val)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return

    uc.hook_add(UC_HOOK_CODE, hook_code)
    uc.emu_start(DISPATCH_ENTRY | 1, STOP_ADDR, count=50000)
    resp = bytes(uc.mem_read(PKT_BUF, 90))
    ram = bytes(uc.mem_read(PERSIST_RAM, 128))
    assert bytes(uc.mem_read(REQ_FLAG, 1)) == b"\x00", "REQ_FLAG not cleared"
    return resp, spi_log, ram, sensor, stock_0b_called[0]


def verify_xor(resp: bytes) -> bool:
    x = 0
    for b in resp[2:88]:
        x ^= b
    return resp[88] == x


def main() -> None:
    global OFFICIAL_EXE, ZIG_EXE
    ap = argparse.ArgumentParser(description="Offline Unicorn verification for DeathAdder V3 Pro 0B:86")
    ap.add_argument("--official", default=None, help="Path to stock DeathAdder V3 Pro v2.02.00_r2 updater EXE")
    ap.add_argument("--zig", default=None, help="Path to zig executable (or set ZIG_EXE)")
    args = ap.parse_args()
    if args.official:
        OFFICIAL_EXE = pathlib.Path(args.official)
    if args.zig:
        ZIG_EXE = pathlib.Path(args.zig)
    stock = load_dev2(OFFICIAL_EXE)
    patched, windows, hook_code, replay_code = build_patched_image(stock)
    print(f"COMPILED hook_0b86_dav3pro.c (-Oz): {len(hook_code)}/{windows[0]['spare']} B @ 0x{windows[0]['cave']:X} sha256={hashlib.sha256(hook_code).hexdigest()}")
    print(f"COMPILED replay_dav3pro.c (-Oz): {len(replay_code)}/{windows[1]['spare']} B @ 0x{windows[1]['cave']:X} sha256={hashlib.sha256(replay_code).hexdigest()}")

    # Case 0: ALL 4 modes zero-drift vs unmodified stock when PERSIST_RAM is empty
    for m in range(4):
        stock_log, _ = trace_mode_unicorn(stock, m, stop_at_tail=False)
        patch_log, _ = trace_mode_unicorn(patched, m, stop_at_tail=False)
        assert stock_log == patch_log, f"M{m} SPI drift! stock={len(stock_log)} patch={len(patch_log)}"
    print("PASS Case 0: All 4 compacted modes (M0..M3) SPI traces 100% byte-for-byte identical to unmodified stock")

    # Case 1: 0B:86 op=1 WRITE 07:42=0x55
    resp, log, ram, sensor, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([1, 7, 0x42, 0x55])))
    assert resp[0] == 2 and resp[8:12] == bytes([0xAA, 7, 0x42, 0x55]) and verify_xor(resp)
    assert log == [(0x7F, 7), (0x42, 0x55), (0x7F, 0)]
    m1, m2, cnt, e0 = struct.unpack_from("<IIII", ram, 0)
    assert (m1, m2, cnt, e0) == (MAGIC1, MAGIC2, 1, 0x074255)
    print("PASS Case 1: 0B:86 op=1 WRITE 07:42=0x55 via 0x2001F55C (status=2, 0xAA, valid XOR, D3P2 RAM persisted)")

    # Case 2: 0B:86 op=2 READ (bank 7 + bank 0 no-bank-switch, never persisted)
    resp, log, ram2, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([2, 7, 0x42, 0])), sensor_init={(7, 0x42): 0x3C})
    assert resp[0] == 2 and resp[8:12] == bytes([0xAA, 7, 0x42, 0x3C]) and verify_xor(resp)
    assert log == [(0x7F, 7), (0x7F, 0)] and ram2[:12] == bytes(12)
    resp0, log0, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([2, 0, 0x40, 0])), sensor_init={(0, 0x40): 0x81})
    assert resp0[0] == 2 and resp0[8:12] == bytes([0xAA, 0, 0x40, 0x81]) and log0 == []
    print("PASS Case 2: 0B:86 op=2 READ (bank 7 + bank 0 no-bank-switch, never persisted)")

    # Case 3: SPI_BUSY gate
    resp, log, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([1, 7, 0x42, 0x55])), spi_busy=1)
    assert resp[0] == 3 and resp[8] == 0xBB and verify_xor(resp) and log == []
    print("PASS Case 3: 0B:86 SPI_BUSY gate (status=3, 0xBB, valid XOR, 0 SPI TX)")

    # Case 4: 8 invalid inputs
    invalids = [
        make_pkt(0x0B, 0x86, bytes([1, 7, 0x42, 0x55]), data_size=3),
        make_pkt(0x0B, 0x86, bytes([1, 7, 0x42, 0x55]), data_size=5),
        make_pkt(0x0B, 0x86, bytes([0, 7, 0x42, 0x55])),
        make_pkt(0x0B, 0x86, bytes([5, 7, 0x42, 0x55])),
        make_pkt(0x0B, 0x86, bytes([1, 0x19, 0x42, 0x55])),
        make_pkt(0x0B, 0x86, bytes([1, 7, 0x7F, 0x55])),
        make_pkt(0x0B, 0x86, bytes([1, 7, 0x80, 0x55])),
        make_pkt(0x0B, 0x86, bytes([2, 7, 0x42, 0x01])),
    ]
    for p in invalids:
        r, lg, _, _, _ = run_dispatch(patched, p)
        assert r[0] == 5 and lg == []
    print("PASS Case 4: 8 invalid 0B:86 inputs rejected (status=5, 0 SPI TX)")

    # Case 5: bad XOR rejected
    r, lg, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([1, 7, 0x42, 0x55]), bad_xor=True))
    assert r[0] == 3 and lg == []
    print("PASS Case 5: bad XOR packet rejected at 0x2001F57A (status=3, 0 SPI TX)")

    # Case 6: op=4 QUERY & op=3 CLEAR
    rq, lgq, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([4, 0, 0, 0])), persist_bytes=ram)
    assert rq[0] == 2 and rq[8:12] == bytes([0xAA, 0, 0, 1]) and lgq == []
    rc, lgc, ram_clr, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([3, 0, 0, 0])), persist_bytes=ram)
    assert rc[0] == 2 and rc[8:12] == bytes([0xAA, 0, 0, 0]) and lgc == []
    rq2, _, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([4, 0, 0, 0])), persist_bytes=ram_clr)
    assert rq2[11] == 0
    print("PASS Case 6: 0B:86 op=4 QUERY (1->0) & op=3 CLEAR (status=2, 0xAA, 0 SPI TX)")

    # Case 7: All 4 modes replay 6 overrides with exact masked RMW & bank 0 restore
    entries = [
        (0x06, 0x53, 0x01),  # full write
        (0x05, 0x44, 0x40),  # mask 0x40
        (0x0D, 0x48, 0x01),  # mask 0x01
        (0x06, 0x6B, 0x2A),  # mask 0x3F
        (0x0D, 0x4F, 0x82),  # mask 0x83
        (0x00, 0x40, 0x80),  # mask 0x80
    ]
    ram_multi = bytearray(128)
    struct.pack_into("<III", ram_multi, 0, MAGIC1, MAGIC2, len(entries))
    for i, (b, r, v) in enumerate(entries):
        struct.pack_into("<I", ram_multi, 12 + i * 4, (b << 16) | (r << 8) | v)
    init_s = {(0x05, 0x44): 0x15, (0x0D, 0x48): 0xFE, (0x06, 0x6B): 0xC0, (0x0D, 0x4F): 0x7C, (0x00, 0x40): 0x11}
    for m in range(4):
        _, s_stk = trace_mode_unicorn(stock, m, stop_at_tail=False, sensor_init=init_s)
        _, s = trace_mode_unicorn(patched, m, stop_at_tail=False, persist_bytes=bytes(ram_multi), sensor_init=init_s)
        assert s[(0x06, 0x53)] == 0x01
        assert s[(0x05, 0x44)] == ((s_stk[(0x05, 0x44)] & ~0x40) | 0x40)
        assert s[(0x0D, 0x48)] == ((s_stk[(0x0D, 0x48)] & ~0x01) | 0x01)
        assert s[(0x06, 0x6B)] == ((s_stk[(0x06, 0x6B)] & ~0x3F) | 0x2A)
        assert s[(0x0D, 0x4F)] == ((s_stk[(0x0D, 0x4F)] & ~0x83) | 0x82)
        assert s[(0x00, 0x40)] == ((s_stk[(0x00, 0x40)] & ~0x80) | 0x80)
    print("PASS Case 7: All 4 compacted modes (M0..M3) -> 0x20012C98 -> post_mode_tail replay 6 overrides with exact masked RMW")

    # Case 8: op=3 CLEAR disables replay cleanly
    _, s_stock = trace_mode_unicorn(stock, 1, stop_at_tail=False)
    _, s_clr = trace_mode_unicorn(patched, 1, stop_at_tail=False, persist_bytes=ram_clr)
    assert s_clr == s_stock
    print("PASS Case 8: op=3 CLEAR disables replay cleanly (M1 restores exact stock sensor state)")

    # Case 9: 16-slot full table returns 0xEE while existing-key upsert succeeds
    ram16 = bytearray(128)
    struct.pack_into("<III", ram16, 0, MAGIC1, MAGIC2, 16)
    for i in range(16):
        struct.pack_into("<I", ram16, 12 + i * 4, (7 << 16) | ((0x10 + i) << 8) | i)
    rf, lgf, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([1, 7, 0x50, 0x99])), persist_bytes=bytes(ram16))
    assert rf[0] == 3 and rf[8] == 0xEE and lgf == []
    ru, lgu, ram16u, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([1, 7, 0x15, 0x77])), persist_bytes=bytes(ram16))
    assert ru[0] == 2 and ru[8:12] == bytes([0xAA, 7, 0x15, 0x77])
    assert struct.unpack_from("<I", ram16u, 12 + 5 * 4)[0] == 0x071577
    print("PASS Case 9: 16-slot full table returns status=3/0xEE (0 SPI TX) while existing-key upsert succeeds")

    # Case 10: stock 0x0B commands pass through untouched
    for cid in (0x01, 0x04, 0x05, 0x81, 0x85):
        r, lg, _, _, called = run_dispatch(patched, make_pkt(0x0B, cid, bytes([0, 0, 0, 0])))
        assert called and r[0] == 2 and lg == []
    print("PASS Case 10: 5 stock 0x0B commands pass through cleanly to 0x2001F8F1")

    # Case 11: op=0x1F auth fingerprint (valid 17B + short <17 reject + zero plaintext in thumb)
    r1f, lg1f, _, _, c1f = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([0x1F]) + bytes(16)))
    assert not c1f and r1f[0] == 2 and r1f[8] == 0xAA and lg1f == []
    fp = bytes(r1f[9:25])
    assert fp[:4] == b"SY\x01C" and fp[4:14] == bytes(b ^ 0x5A for b in bytes([0x2B,0x33,0x37,0x35,0x29,0x3B,0x31,0x2F,0x23,0x2F]))
    x = 0xA5
    for b in fp[:14]:
        x ^= b
    assert fp[14] == x and fp[15] == (sum(fp[:14]) & 0xFF)
    r1fs, lg1fs, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([0x1F]) + bytes(15), data_size=16))
    assert r1fs[0] == 5 and lg1fs == []
    assert bytes(b ^ 0x5A for b in bytes([0x2B,0x33,0x37,0x35,0x29,0x3B,0x31,0x2F,0x23,0x2F])) not in hook_code
    print("PASS Case 11: 0B:86 op=0x1F auth fingerprint valid 17B + short<17 reject + zero plaintext")
    # Case 12: op=1 SPI readback mismatch (rb != val) returns status=3/0xDD, keeps RAM untouched, restores Bank 0
    uc_mm = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc_mm.mem_map(0x20000000, 0x40000)
    uc_mm.mem_write(BASE, patched)
    uc_mm.mem_write(PKT_BUF, make_pkt(0x0B, 0x86, bytes([1, 7, 0x42, 0x55])))
    uc_mm.mem_write(REQ_FLAG, b"\x01")
    uc_mm.reg_write(UC_ARM_REG_SP, 0x20004B58)
    uc_mm.reg_write(UC_ARM_REG_LR, 0x2000FF01)
    mm_bank = [0]
    def _mm_hook(u, addr, sz, _):
        if addr == 0x2000FF00:
            u.emu_stop(); return
        if addr == STOCK_SPI_WRITE:
            r0, r1 = u.reg_read(UC_ARM_REG_R0) & 0xFF, u.reg_read(UC_ARM_REG_R1) & 0xFF
            if r0 == 0x7F: mm_bank[0] = r1
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR)); return
        if addr == STOCK_SPI_READ:
            u.reg_write(UC_ARM_REG_R0, 0xAA)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR)); return
    uc_mm.hook_add(UC_HOOK_CODE, _mm_hook)
    uc_mm.emu_start(DISPATCH_ENTRY | 1, 0x2000FF00, count=200000)
    r_mm = bytes(uc_mm.mem_read(PKT_BUF, 90))
    ram_mm = bytes(uc_mm.mem_read(PERSIST_RAM, 16))
    assert r_mm[0] == 3 and r_mm[8] == 0xDD and mm_bank[0] == 0 and ram_mm == bytes(16)
    print("PASS Case 12: op=1 SPI readback mismatch returns status=3/0xDD, RAM untouched, bank 0 restored")

    # Case 13 (P0/P1 regression): sfx_utils rejects truncated 7-bit int / bad resources / empty IHEX
    import sfx_utils
    try:
        sfx_utils.read_7bit_int(b"\x80", 0)
        raise AssertionError("truncated 7-bit int accepted")
    except ValueError:
        pass
    try:
        sfx_utils.parse_dotnet_resources(struct.pack("<IIII", 0xBEEFCACE, 0, 4, 999999))
        raise AssertionError("unreasonable resources count accepted")
    except ValueError:
        pass
    try:
        sfx_utils.decode_ihex({"a": {"val": ""}}, "a")
        raise AssertionError("empty IHEX accepted")
    except ValueError:
        pass
    print("PASS Case 13: sfx_utils rejects truncated 7-bit int / unreasonable resources / empty IHEX")

    # Case 14 (P1 regression): invalid op / 0xDD mismatch restores Bank 0
    # op=1 write mismatch already covered in Case 12; here verify invalid op=0 does not switch bank
    resp_inv, log_inv, _, _, _ = run_dispatch(patched, make_pkt(0x0B, 0x86, bytes([0, 7, 0x42, 0x55])))
    assert resp_inv[0] == 5 and log_inv == []
    assert resp_inv[8] != 0xAA
    print("PASS Case 14: invalid op=0 rejected with no SPI TX (Bank 0 untouched)")

    print("PASS ALL STAGE 10 DAV3PRO DISPATCH (15/15): 100% green (offline Unicorn simulation only, no real hardware)")


if __name__ == "__main__":
    main()
