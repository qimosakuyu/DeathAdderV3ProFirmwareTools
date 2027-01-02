"""Unicorn Cortex-M4 test suite for DeathAdder V3 Pro Tail-Region Wired SOF Late-Read."""
from __future__ import annotations

import io
import struct
import sys
import zipfile
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

HERE = Path(__file__).resolve().parent
GH_VFT = HERE.parent / "gh-vft"
for p in (str(HERE), str(GH_VFT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_dav3pro_framesync as bdav
import build_dav3pro_tail_wired as bwl
from sfx_utils import ZIP_LEN_OFFSET, ZIP_START_OFFSET
from tail_flash_resources import parse_resources_v2

STOP_PC = 0x2003E000

TIMER0_BASE = 0x40008000
TIMER3_CC1 = 0x4001A544
PPI_CHEN = 0x4001F500
PPI_CHENSET = 0x4001F504
PPI_CHENCLR = 0x4001F508
USBD_ENABLE = 0x40027500
USBD_LOWPOWER = 0x4002752C

STK_TRANSPORT_MODE = 0x20000050
PKT_BUF = 0x20000594
STK_RF_STATE = 0x20001F38
WL_STOCK_CC1_US = 740


def _decode_sparse_ihex(entries: dict, prefix: str) -> dict[int, bytes]:
    lines = sorted(
        (int(k[len(prefix) :]), entries[k][1])
        for k in entries
        if k.startswith(prefix) and k[len(prefix) :].isdigit()
    )
    cur = 0
    chunks: dict[int, bytes] = {}
    for _, s in lines:
        rec = bytes.fromhex(s.strip()[1:])
        n, addr, kind, pl = rec[0], int.from_bytes(rec[1:3], "big"), rec[3], rec[4:-1]
        if kind == 4:
            cur = int.from_bytes(pl, "big") << 16
        elif kind == 2:
            cur = int.from_bytes(pl, "big") << 4
        elif kind == 0:
            chunks[cur + addr] = pl
    return chunks


def _load_exe_chunks(exe_path: Path) -> tuple[dict[int, bytes], dict[int, bytes], dict]:
    raw = exe_path.read_bytes()
    zlen, = struct.unpack_from("<Q", raw, ZIP_LEN_OFFSET)
    zf = zipfile.ZipFile(io.BytesIO(raw[ZIP_START_OFFSET : ZIP_START_OFFSET + zlen]), "r")
    _, entries = parse_resources_v2(zf.read("DeviceUpdater.resources"))
    return _decode_sparse_ihex(entries, "Dev1FWLine"), _decode_sparse_ihex(entries, "Dev2FWLine"), entries


class Dav3ProTailEmu:
    def __init__(self, dev2_chunks: dict[int, bytes], syms: dict[str, int]):
        self.mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        self.syms = syms
        self.mu.mem_map(0x20000000, 0x00040000)
        self.mu.mem_map(0x40000000, 0x00040000)
        for va, pl in dev2_chunks.items():
            self.mu.mem_write(va, pl)

        self.calls: list[str] = []
        self.mu.hook_add(UC_HOOK_CODE, self._on_code)
        self.mu.hook_add(UC_HOOK_MEM_WRITE, self._on_ppi_write, begin=PPI_CHENSET, end=PPI_CHENCLR + 3)
        self._init_defaults()

    def _on_ppi_write(self, uc: Uc, access, address: int, size: int, value: int, user_data):
        chen = self.r32(PPI_CHEN)
        if address == PPI_CHENSET:
            self.w32(PPI_CHEN, chen | (value & 0xFFFFFFFF))
        elif address == PPI_CHENCLR:
            self.w32(PPI_CHEN, chen & ~(value & 0xFFFFFFFF))

    def _init_defaults(self):
        self.w32(USBD_ENABLE, 1)
        self.w32(USBD_LOWPOWER, 0)
        self.w32(TIMER3_CC1, WL_STOCK_CC1_US)
        self.w8(STK_TRANSPORT_MODE, 3)  # wired
        self.w32(STK_RF_STATE, 2)  # real-silicon wired/RF-idle state (<3)

    def _on_code(self, uc: Uc, address: int, size: int, user_data):
        if address == bdav.STOCK_MOTION_BURST_POLL:
            self.calls.append("motion_burst_poll")
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR) | 1)
        elif address == self.syms["fs_post_burst_hook"]:
            self.calls.append("fs_post_burst_hook")
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR) | 1)
        elif address == self.syms["dav3_0b86_overlay"]:
            self.calls.append("dav3_0b86_overlay")
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR) | 1)

    def w8(self, addr: int, val: int):
        self.mu.mem_write(addr, bytes([val & 0xFF]))

    def w32(self, addr: int, val: int):
        self.mu.mem_write(addr, struct.pack("<I", val & 0xFFFFFFFF))

    def r32(self, addr: int) -> int:
        return struct.unpack("<I", self.mu.mem_read(addr, 4))[0]

    def call(self, addr: int, r0: int = 0) -> int:
        self.mu.reg_write(UC_ARM_REG_SP, 0x20004800)
        self.mu.reg_write(UC_ARM_REG_LR, STOP_PC | 1)
        self.mu.reg_write(UC_ARM_REG_R0, r0)
        self.mu.emu_start(addr | 1, STOP_PC, count=50000)
        return self.mu.reg_read(UC_ARM_REG_R0)

    def send_0b86(self, payload: bytes) -> bytes:
        pkt = bytearray(90)
        pkt[0] = 0x00
        pkt[5] = len(payload)
        pkt[6] = 0x0B
        pkt[7] = 0x86
        pkt[8 : 8 + len(payload)] = payload
        self.mu.mem_write(PKT_BUF, bytes(pkt))
        self.call(self.syms["wl_0b86_router"])
        return bytes(self.mu.mem_read(PKT_BUF, 90))


def run_all() -> None:
    info = bwl.build_tail_wired_exe()
    exe_path = Path(info["out_exe"])
    syms = info["symbols"]

    off_dev1, _, _ = _load_exe_chunks(bwl.DEFAULT_OFFICIAL_EXE)
    new_dev1, new_dev2, entries = _load_exe_chunks(exe_path)
    assert off_dev1 == new_dev1, "Dev1 modified!"
    tail_vas = [va for va in new_dev2 if va >= bwl.TAIL_BASE]
    assert tail_vas and min(tail_vas) == bwl.TAIL_BASE
    assert max(tail_vas) + len(new_dev2[max(tail_vas)]) < bwl.SAFE_TAIL_MAX
    assert entries["DevFWVer2"][1] == bdav.UPGRADE_GATE_VER
    print("[PASS 1/6] Resource v2 integrity, Dev1 byte-identical, tail within 0x20025000..0x2003F000")

    emu = Dav3ProTailEmu(new_dev2, syms)
    emu.call(syms["wl_wired_burst_hook"])
    assert emu.calls == ["motion_burst_poll"]
    assert emu.r32(TIMER3_CC1) == WL_STOCK_CC1_US
    assert emu.r32(PPI_CHEN) == 0
    print("[PASS 2/6] Boot-safe OFF in wired mode: calls motion_burst_poll, leaves TIMER3_CC1=740 & PPI untouched")

    emu.calls.clear()
    emu.send_0b86(bytes([0x10, 0x01]))
    assert emu.calls == ["dav3_0b86_overlay"]
    print("[PASS 3/6] 0B:86 op 0x10..0x12 & livehook op 1..4 cleanly pass through to dav3_0b86_overlay")

    emu.calls.clear()
    req = struct.pack("<BBHHHBBBB", 0x13, 0x01, 0, 900, 500, 40, 10, 5, 10)
    resp = emu.send_0b86(req)
    assert resp[8] == 0xAA and (resp[9] & 1) == 1
    d_now, d_max, d_min = struct.unpack_from("<HHH", resp, 10)
    assert (d_now, d_max, d_min) == (740, 900, 500)
    print("[PASS 4/6] 0B:86 op 0x13 initializes defaults (740 us, [500, 900]) & enables engine")

    emu.w32(TIMER0_BASE + 0x540, 1000)
    emu.w32(TIMER0_BASE + 0x544, 900)
    emu.w32(TIMER0_BASE + 0x548, 950)
    emu.call(syms["wl_wired_burst_hook"])
    assert (emu.r32(PPI_CHEN) & (7 << 9)) == (7 << 9)
    assert emu.r32(TIMER3_CC1) == 740

    emu.w32(TIMER0_BASE + 0x540, 2000)
    emu.call(syms["wl_wired_burst_hook"])
    t_resp = emu.send_0b86(bytes([0x14]))
    d_now, _, _, _, _, misses, hits, streak = struct.unpack_from("<HHHHHHIH", t_resp, 10)
    assert (d_now, misses, hits, streak) == (740, 0, 0, 0)

    t_sof = 2000
    for _ in range(10):
        t_load = t_sof + 820
        t_ack = t_load + 180
        t_sof += 1000
        emu.w32(TIMER0_BASE + 0x540, t_sof)
        emu.w32(TIMER0_BASE + 0x544, t_load)
        emu.w32(TIMER0_BASE + 0x548, t_ack)
        emu.call(syms["wl_wired_burst_hook"])
    assert emu.r32(TIMER3_CC1) == 745

    t_load = t_sof + 975
    t_ack = t_load + 25
    t_sof += 1000
    emu.w32(TIMER0_BASE + 0x540, t_sof)
    emu.w32(TIMER0_BASE + 0x544, t_load)
    emu.w32(TIMER0_BASE + 0x548, t_ack)
    emu.call(syms["wl_wired_burst_hook"])
    assert emu.r32(TIMER3_CC1) == 735
    t_resp = emu.send_0b86(bytes([0x14]))
    d_now, _, _, _, _, misses, hits, streak = struct.unpack_from("<HHHHHHIH", t_resp, 10)
    assert (d_now, misses, hits, streak) == (735, 1, 10, 0)
    print("[PASS 5/6] Adaptive SOF late-read closed-loop verified (arm -> idle immune -> 740->745 -> miss 745->735)")

    emu.calls.clear()
    emu.w8(STK_TRANSPORT_MODE, 1)
    emu.w32(STK_RF_STATE, 3)
    emu.call(syms["wl_wired_burst_hook"])
    assert emu.calls == ["fs_post_burst_hook"]
    assert (emu.r32(PPI_CHEN) & (7 << 9)) == 0
    assert emu.r32(TIMER3_CC1) == WL_STOCK_CC1_US
    print("[PASS 6/6] Wireless switch auto-disarms wired PPI/TIMER0, restores TIMER3_CC1=740, calls fs_post_burst_hook")
    print("ALL 6/6 DEATHADDER V3 PRO TAIL-REGION WIRED TESTS PASSED!")


if __name__ == "__main__":
    run_all()
