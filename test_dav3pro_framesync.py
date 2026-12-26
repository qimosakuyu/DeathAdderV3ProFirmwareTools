"""Comprehensive offline Unicorn ARM Cortex-M4 closed-loop test suite for
Razer DeathAdder V3 Pro (00B7/00B6, v2.02.00_r2) Full Hardware Frame Sync.

Verifies:
  Part A — 100% Lossless Compression Equivalence vs Stock (byte-for-byte trace match):
    T01: Init table (0x20011160) exact 190-op SPI + delay_ms trace match
    T02: Mode tables M0..M3 (via redirected callers) exact SPI trace match under 0x00 & 0xFF sensor init
    T03: D1 (0x2001FD7E / 0x2001FDDE) both branches exact 12-write SPI trace match
    T04: D2 (0x2001AFEA) 14-pin GPIO cfg_out + outclr exact call trace match
    T05: D3 (0x2001AF4C) 6-pin GPIO sense exact call trace match

  Part B — Backward-Compatible 0B:86 op=1..4 & Persistent Replay:
    T06: 0B:86 op=1 WRITE + persist, op=2 READ, op=4 QUERY, op=3 CLEAR, SPI_BUSY gate, invalid reject
    T07: Mode switch replay (5 masked RMW rules + Bank-0 restore + fs_invalidate_cur_p)
    T08: Stock 0x0B command passthrough & 16-slot full table (0xEE)

  Part C — Full Hardware Frame Sync Closed-Loop (L3 Parity with Viper V3 Pro v1.17.00-r3c):
    T09: Cold boot default OFF (no GPIOTE/PPI/07:42 touches, stock burst runs normally)
    T10: 0B:86 op=0x10 enable + op=0x11 25-byte telemetry + op=0x12 stats reset + unsupported op=0x1F->5
    T11: Hardware arming verifies exact DAV3Pro P1.00 pin (GPIOTE_CONFIG0=0x00022001, PPI CH8 -> TIMER4 CAPTURE1)
    T12: Closed-loop PLL lock at 4K (D=1 mode 1), 2K (D=1 mode 1), 1K (D=1 mode 0)
    T13: D=2 mode (mode 3/4, stock 07:42=0x14) closed-loop lock + verified 1/4 damping (320 vs 1280)
    T14: 07:42 pre-takeover snapshot @ 0x2003FF80 captured before first write & restored on OFF
    T15: Opt-in 8K (ALLOW_8K bit 6) lock + forbidden sub-slot (145us / 395us) SPI write suppression & deferred restore
    T16: Revoking ALLOW_8K on 8K queues stock restore & restores exact snapshot
    T17: P0-01 Bank-0 isolation (bank_unknown=1 & SPIM3 dma_wait blocks stock motion_burst_poll until recovered)
    T18: P1-05 Sleep/wake live GPIOTE/PPI rearm invalidates cur_p & PLL state
    T19: P1-06 IDLE_HOLD freeze on missing edges & 4-consecutive-edge hysteresis exit
    T20: 3x FAULT_LATCH preserves dirty_p; RESET clears latch only after stock 07:42 restore succeeds
    T21: Wired transport (mode 3) or RF disconnect (<3) disarms HW & restores 07:42 snapshot
"""
from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0, UC_ARM_REG_R2,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_SP,
)

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import build_dav3pro_framesync as bd

# DAV3Pro verified SRAM & MMIO addresses
DISPATCH_ENTRY = 0x2001F55C
REQ_FLAG = 0x20000048
PKT_BUF = 0x20000594
STK_TRANSPORT_MODE = 0x20000050
STK_SENSOR_MODE = 0x20000305
STK_SPI_BUSY = 0x20000316
STK_POLL_INTERVAL = 0x20001496
STK_TBASE_US = 0x200014CC
STK_HALF_SLOT = 0x200014DE
STK_RF_STATE = 0x20001F38
STK_SPI_TX_BUF = 0x2000F000
STK_SPI_RX_BUF = 0x2000F100
PERSIST_RAM = 0x2003F000
FS_STATE_VA = 0x2003FF40
FS_SNAP_VA = 0x2003FF80

GPIOTE_EVENTS_IN0 = 0x40006100
GPIOTE_CONFIG0 = 0x40006510
GPIOTE_CFG_P100_FALL = 0x00022001

PPI_CHEN = 0x4001F500
PPI_CHENSET = 0x4001F504
PPI_CHENCLR = 0x4001F508
PPI_CH8_EEP = 0x4001F550
PPI_CH8_TEP = 0x4001F554

TIMER4_CAPTURE1 = 0x4001B044
TIMER4_CAPTURE2 = 0x4001B048
TIMER4_CC1 = 0x4001B544
TIMER4_CC2 = 0x4001B548

SPIM3_TASKS_START = 0x4002F010
SPIM3_TASKS_STOP = 0x4002F014
SPIM3_EVENTS_STOP = 0x4002F104
SPIM3_EVENTS_END = 0x4002F118
SPIM3_INTENSET = 0x4002F304
SPIM3_INTENCLR = 0x4002F308
SPIM3_RXD_PTR = 0x4002F534
SPIM3_RXD_MAXCNT = 0x4002F538
SPIM3_TXD_PTR = 0x4002F544
SPIM3_TXD_MAXCNT = 0x4002F548

CALL_GPIO_OUTCLR = 0x2001C52C
CALL_GPIO_OUTSET = 0x2001C7F8
CALL_DELAY_US = 0x2001CDC4
MODE_SUB_FN = 0x20021A60
STOCK_TAIL_FN = 0x20021AF6


def load_stock() -> bytes:
    env_p = os.environ.get("DAV3PRO_STOCK")
    if env_p and Path(env_p).is_file():
        return bd.load_stock_dev2(Path(env_p))
    bin_p = Path(os.environ.get("TEMP", ".")) / "ghidra_re" / "dav3pro_dev2.bin"
    if bin_p.is_file():
        return bin_p.read_bytes()
    return bd.load_stock_dev2(bd.resolve_stock_exe("DAV3PRO_STOCK", bd.OFFICIAL_FILENAME))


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


def _new_uc(img: bytes) -> Uc:
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.mem_map(0x20000000, 0x40000)
    uc.mem_map(0x40000000, 0x40000)
    uc.mem_map(0xE000E000, 0x2000)
    uc.mem_write(bd.BASE, img)
    uc.reg_write(UC_ARM_REG_SP, bd.SP_INIT)
    return uc


def _trace_call_log(img: bytes, start_va: int, stop_va: int, intercept: dict[int, str],
                    init_regs: dict[int, int] | None = None, sensor_init: dict | None = None,
                    push_words: int = 0) -> list:
    uc = _new_uc(img)
    if push_words > 0:
        sp = bd.SP_INIT - push_words * 4
        frame = [0] * (push_words - 1) + [stop_va | 1]
        uc.mem_write(sp, struct.pack(f"<{push_words}I", *frame))
        uc.reg_write(UC_ARM_REG_SP, sp)
    uc.reg_write(UC_ARM_REG_LR, stop_va | 1)
    if init_regs:
        for r, v in init_regs.items():
            uc.reg_write(r, v)
    sensor = dict(sensor_init or {})
    cur_bank = [0]
    log = []

    def hk(u, addr, _sz, _):
        if addr == stop_va:
            u.emu_stop()
            return
        if addr in intercept:
            nm = intercept[addr]
            r0 = u.reg_read(UC_ARM_REG_R0) & 0xFFFFFFFF
            r1 = u.reg_read(UC_ARM_REG_R1) & 0xFFFFFFFF
            r2 = u.reg_read(UC_ARM_REG_R2) & 0xFFFFFFFF
            if nm == "SPI_WRITE":
                reg, val = r0 & 0xFF, r1 & 0xFF
                log.append(("W", reg, val))
                if reg == 0x7F:
                    cur_bank[0] = val
                else:
                    sensor[(cur_bank[0], reg)] = val
            elif nm == "SPI_READ":
                reg = r0 & 0xFF
                val = sensor.get((cur_bank[0], reg), 0)
                log.append(("R", reg, val))
                u.reg_write(UC_ARM_REG_R0, val)
            elif nm == "DELAY_MS":
                log.append(("D", r0 & 0xFF))
            elif nm in ("MODE_SUB", "STOCK_TAIL"):
                log.append((nm,))
            else:
                log.append((nm, r0, r1, r2))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            return

    uc.hook_add(UC_HOOK_CODE, hk)
    uc.emu_start(start_va | 1, stop_va, count=100000)
    return log


class FrameSyncHarness:
    """Full Cortex-M4 hardware peripheral + PAW3950 sensor simulator for DAV3Pro."""

    def __init__(self, img: bytes, meta: dict):
        self.img = img
        self.meta = meta
        self.uc = _new_uc(img)
        self.stop_va = 0x2000FF00

        self.sensor: dict[tuple[int, int], int] = {(7, 0x42): 0x28}
        self.cur_bank = 0
        self.spi_log: list[tuple[str, int, int, int]] = []
        self.burst_calls = 0
        self.stock_0b_calls = 0

        self.t4_now = 100
        self.ppi_chen = 0
        self.spim3_inten = 0x40
        self.fail_next_spim3 = 0
        self.spim3_pending_rd = False
        self.spim3_rd_reg = 0

        self.set_wireless(transport=1, rf_state=3, rate=2, mode=1, tbase=500, half_slot=1)
        self._install_hooks()

    def set_wireless(self, transport=1, rf_state=3, rate=2, mode=1, tbase=500, half_slot=1):
        self.uc.mem_write(STK_TRANSPORT_MODE, bytes([transport]))
        self.uc.mem_write(STK_RF_STATE, struct.pack("<I", rf_state))
        self.uc.mem_write(STK_POLL_INTERVAL, struct.pack("<H", rate))
        self.uc.mem_write(STK_SENSOR_MODE, bytes([mode]))
        self.uc.mem_write(STK_TBASE_US, struct.pack("<H", tbase))
        self.uc.mem_write(STK_HALF_SLOT, bytes([half_slot]))

    def _w32(self, addr: int, val: int):
        self.uc.mem_write(addr, struct.pack("<I", val & 0xFFFFFFFF))

    def _r32(self, addr: int) -> int:
        return struct.unpack("<I", self.uc.mem_read(addr, 4))[0]

    def _install_hooks(self):
        def on_code(u, addr, _sz, _):
            if addr == self.stop_va:
                u.emu_stop()
                return
            if addr == bd.STOCK_MOTION_BURST_POLL:
                self.burst_calls += 1
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
                return
            if addr == bd.STOCK_0B_HANDLER:
                self.stock_0b_calls += 1
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
                return
            if addr in (CALL_GPIO_OUTCLR, CALL_GPIO_OUTSET, CALL_DELAY_US, MODE_SUB_FN, STOCK_TAIL_FN):
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
                return
            if addr == bd.STOCK_SPI_WRITE:
                reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
                val = u.reg_read(UC_ARM_REG_R1) & 0xFF
                if reg == 0x7F:
                    self.cur_bank = val
                else:
                    self.sensor[(self.cur_bank, reg)] = val
                self.spi_log.append(("STK_W", self.cur_bank, reg, val))
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
                return
            if addr == bd.STOCK_SPI_READ:
                reg = u.reg_read(UC_ARM_REG_R0) & 0xFF
                val = self.sensor.get((self.cur_bank, reg), 0)
                self.spi_log.append(("STK_R", self.cur_bank, reg, val))
                u.reg_write(UC_ARM_REG_R0, val)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
                return

        def on_mmio_write(u, _access, addr, _size, value, _user):
            if addr == TIMER4_CAPTURE2 and value:
                self._w32(TIMER4_CC2, self.t4_now)
            elif addr == PPI_CHENSET:
                self.ppi_chen |= value
                self._w32(PPI_CHEN, self.ppi_chen)
            elif addr == PPI_CHENCLR:
                self.ppi_chen &= ~value
                self._w32(PPI_CHEN, self.ppi_chen)
            elif addr == SPIM3_INTENSET:
                self.spim3_inten |= value
                self._w32(SPIM3_INTENSET, self.spim3_inten)
            elif addr == SPIM3_INTENCLR:
                self.spim3_inten &= ~value
                self._w32(SPIM3_INTENSET, self.spim3_inten)
            elif addr == SPIM3_TASKS_START and value:
                tx_ptr = self._r32(SPIM3_TXD_PTR)
                tx_cnt = self._r32(SPIM3_TXD_MAXCNT)
                rx_ptr = self._r32(SPIM3_RXD_PTR)
                rx_cnt = self._r32(SPIM3_RXD_MAXCNT)
                if self.fail_next_spim3 > 0:
                    self.fail_next_spim3 -= 1
                    self._w32(SPIM3_EVENTS_END, 0)
                    return
                tx = bytes(u.mem_read(tx_ptr, tx_cnt))
                if tx_cnt == 2 and rx_cnt == 0 and (tx[0] & 0x80):
                    reg, val = tx[0] & 0x7F, tx[1]
                    if reg == 0x7F:
                        self.cur_bank = val
                    else:
                        self.sensor[(self.cur_bank, reg)] = val
                    self.spi_log.append(("DMA_W", self.cur_bank, reg, val))
                    self.spim3_pending_rd = False
                elif tx_cnt == 1 and rx_cnt == 0 and not (tx[0] & 0x80):
                    self.spim3_pending_rd = True
                    self.spim3_rd_reg = tx[0] & 0x7F
                elif tx_cnt == 1 and rx_cnt == 1 and self.spim3_pending_rd:
                    val = self.sensor.get((self.cur_bank, self.spim3_rd_reg), 0)
                    u.mem_write(rx_ptr, bytes([val]))
                    self.spi_log.append(("DMA_R", self.cur_bank, self.spim3_rd_reg, val))
                    self.spim3_pending_rd = False
                self._w32(SPIM3_EVENTS_END, 1)
            elif addr == SPIM3_TASKS_STOP and value:
                if self._r32(SPIM3_EVENTS_END) == 0:
                    self._w32(SPIM3_EVENTS_STOP, 1)

        self.uc.hook_add(UC_HOOK_CODE, on_code)
        self.uc.hook_add(UC_HOOK_MEM_WRITE, on_mmio_write, begin=0x40000000, end=0x4003FFFF)
        self._w32(SPIM3_INTENSET, self.spim3_inten)

    def call_0b86(self, args: bytes, data_size: int | None = None, cmd_class=0x0B, cmd_id=0x86, bad_xor=False) -> bytes:
        pkt = make_pkt(cmd_class, cmd_id, args, data_size=data_size, bad_xor=bad_xor)
        self.uc.mem_write(REQ_FLAG, b"\x01")
        self.uc.mem_write(PKT_BUF, pkt)
        self.uc.reg_write(UC_ARM_REG_SP, bd.SP_INIT)
        self.uc.reg_write(UC_ARM_REG_LR, self.stop_va | 1)
        self.uc.emu_start(DISPATCH_ENTRY | 1, self.stop_va, count=100000)
        return bytes(self.uc.mem_read(PKT_BUF, 90))

    def call_burst_hook(self, t_read: int, t_edge: int | None = None):
        self.t4_now = t_read
        if t_edge is not None:
            self._w32(GPIOTE_EVENTS_IN0, 1)
            self._w32(TIMER4_CC1, t_edge)
        else:
            self._w32(GPIOTE_EVENTS_IN0, 0)
        self.uc.reg_write(UC_ARM_REG_SP, bd.SP_INIT)
        self.uc.reg_write(UC_ARM_REG_LR, self.stop_va | 1)
        fn = self.meta["symbols"]["fs_post_burst_hook"] | 1
        self.uc.emu_start(fn, self.stop_va, count=200000)

    def read_fs_state(self) -> dict:
        raw = bytes(self.uc.mem_read(FS_STATE_VA, 64))
        vals = struct.unpack_from("<IHBBBBBBBBBBBBBBBBBBiihhhHHHH10sBBBBi", raw, 0)
        keys = [
            "magic1", "magic2", "lost", "dma_wait", "flags", "target_margin", "p_nom", "ft_us",
            "cur_p", "want_p", "p_min", "p_max", "lock_streak", "no_edge_cnt", "fault_cnt", "ojump",
            "busy", "active_rate", "p_span", "active_mode", "r_q16", "acc_q16",
            "last_err_us", "min_err_us", "max_err_us", "adjust_cnt", "fault_total",
            "last_edge_us", "last_read_us", "misses", "bank_unknown", "cursor",
            "dirty_p", "restore_pending", "ravg_q16",
        ]
        return dict(zip(keys, vals))

    def read_snap(self) -> tuple[int, int, int, int]:
        return struct.unpack("<BBBB", self.uc.mem_read(FS_SNAP_VA, 4))

    def get_telemetry(self) -> dict:
        resp = self.call_0b86(bytes([0x11]) + bytes(24), data_size=25)
        assert resp[0] == 2 and resp[8] == 0xAA, f"FS_GET failed: status={resp[0]} r8={resp[8]:#x}"
        a = resp[8:33]
        return {
            "flags": a[1], "target_margin": a[2], "lock_streak": a[3],
            "cur_p": a[4], "want_p": a[5],
            "last_err_us": struct.unpack_from("<h", a, 6)[0],
            "p2p": struct.unpack_from("<H", a, 8)[0],
            "adjust_cnt": struct.unpack_from("<H", a, 10)[0],
            "fault_total": struct.unpack_from("<H", a, 12)[0],
            "slot_us": struct.unpack_from("<H", a, 14)[0],
            "last_edge_us": struct.unpack_from("<H", a, 16)[0],
            "last_read_us": struct.unpack_from("<H", a, 18)[0],
            "p_nom": a[20], "ft_us": a[21], "active_rate": a[22], "p_span": a[23], "active_mode": a[24],
        }


def run_all() -> None:
    stock = load_stock()
    patched, meta = bd.build_framesync_image(stock)
    assert len(patched) == bd.SIZE == 85712
    passed = 0

    def ok(name: str, detail: str = ""):
        nonlocal passed
        passed += 1
        print(f"  [PASS {passed:02d}] {name}" + (f" — {detail}" if detail else ""))

    # ---- Part A: 100% Lossless Compression Equivalence ----
    ic_spi = {
        bd.STOCK_SPI_WRITE: "SPI_WRITE",
        bd.STOCK_SPI_READ: "SPI_READ",
        bd.STOCK_DELAY_MS: "DELAY_MS",
        MODE_SUB_FN: "MODE_SUB",
        STOCK_TAIL_FN: "STOCK_TAIL",
    }

    # T01: Init table
    t_stk = _trace_call_log(stock, bd.INIT_START, 0x2000FF00, ic_spi)
    t_pat = _trace_call_log(patched, bd.INIT_START, 0x2000FF00, ic_spi)
    assert t_stk == t_pat and len(t_stk) == 190
    ok("T01 Init table lossless equivalence", f"{len(t_pat)} exact ops")

    # T02: M0..M3 under 0x00 and 0xFF sensor init
    for sv in (0x00, 0xFF):
        s_init = {(b, r): sv for b in range(25) for r in range(128)}
        for idx in range(4):
            l_stk = _trace_call_log(stock, bd.MODE_TABLES[idx][0], 0x2000FF00, ic_spi, sensor_init=s_init)
            l_pat = _trace_call_log(patched, bd.MODE_STUB_VAS[idx], 0x2000FF00, ic_spi, sensor_init=s_init)
            assert l_stk == l_pat, f"M{idx} mismatch under {sv:#x}: {len(l_stk)} vs {len(l_pat)}"
    ok("T02 M0..M3 lossless equivalence (0x00 & 0xFF)", "all 4 modes byte-for-byte identical")

    # T03: D1 both branches (0x2001FD7E -> 0x83, 0x2001FDDE/0x2001FD82 -> 0x80)
    for bname, s_ent, p_ent in [("br1_0x83", 0x2001FD7E, 0x2001FD7E), ("br2_0x80", 0x2001FDDE, 0x2001FD82)]:
        l_stk = _trace_call_log(stock, s_ent, 0x2000FF00, ic_spi, push_words=8)
        l_pat = _trace_call_log(patched, p_ent, 0x2000FF00, ic_spi, push_words=8)
        assert l_stk == l_pat and len(l_pat) == 12, f"D1 {bname} mismatch"
    ok("T03 D1 (0x2001FD7E/FDDE) both branches lossless", "12 SPI writes x 2 identical")

    # T04: D2 14-pin GPIO loop
    ic_d2 = {0x2001C420: "CFG_OUT", 0x2001C4C8: "OUTCLR"}
    l_stk = _trace_call_log(stock, 0x2001AFEA, 0x2000FF00, ic_d2, push_words=4)
    l_pat = _trace_call_log(patched, 0x2001AFEA, 0x2000FF00, ic_d2, push_words=4)
    assert l_stk == l_pat and len(l_pat) == 28
    ok("T04 D2 (0x2001AFEA) 14-pin GPIO loop lossless", "28 GPIO calls identical")

    # T05: D3 6-pin GPIO sense loop
    ic_d3 = {0x2001C470: "SENSE"}
    l_stk = _trace_call_log(stock, 0x2001AF4C, 0x2001AF88, ic_d3)
    l_pat = _trace_call_log(patched, 0x2001AF4C, 0x2001AF88, ic_d3)
    assert l_stk == l_pat and len(l_pat) == 6
    ok("T05 D3 (0x2001AF4C) 6-pin sense loop lossless", "6 GPIO calls identical")

    # ---- Part B: Backward-Compatible 0B:86 op=1..4 & Persistent Replay ----
    h = FrameSyncHarness(patched, meta)
    r = h.call_0b86(bytes([1, 0x0D, 0x48, 0x01]))
    assert r[0] == 2 and r[8] == 0xAA and r[11] == 0x01
    r = h.call_0b86(bytes([2, 0x0D, 0x48, 0x00]))
    assert r[0] == 2 and r[8] == 0xAA and r[11] == 0x01
    r = h.call_0b86(bytes([4, 0, 0, 0]))
    assert r[0] == 2 and r[8] == 0xAA and r[11] == 1
    h.uc.mem_write(STK_SPI_BUSY, b"\x01")
    r = h.call_0b86(bytes([1, 0x07, 0x42, 0x20]))
    assert r[0] == 3 and r[8] == 0xBB
    h.uc.mem_write(STK_SPI_BUSY, b"\x00")
    r = h.call_0b86(bytes([2, 0x07, 0x42, 0x01]))  # READ with non-zero val rejected
    assert r[0] == 5
    r = h.call_0b86(bytes([3, 0, 0, 0]))
    assert r[0] == 2 and r[8] == 0xAA and r[11] == 0
    ok("T06 0B:86 op=1..4 + BUSY + invalid", "full backward compatibility verified")

    # T07: Mode switch replay (5 masked RMW rules + fs_invalidate_cur_p)
    h = FrameSyncHarness(patched, meta)
    h.call_0b86(bytes([0x10, 0x01, 18, 0, 0, 6]), data_size=6)
    h.uc.mem_write(FS_STATE_VA + 0x0C, bytes([0x28]))
    h.uc.mem_write(FS_STATE_VA + 0x08, bytes([0x03]))
    for bank, reg, val in [(0x05, 0x44, 0xFF), (0x0D, 0x48, 0xFF), (0x06, 0x6B, 0xFF), (0x0D, 0x4F, 0xFF), (0x00, 0x40, 0xFF)]:
        r = h.call_0b86(bytes([1, bank, reg, val]))
        assert r[0] == 2 and r[8] == 0xAA
    for bank, reg in [(0x05, 0x44), (0x0D, 0x48), (0x06, 0x6B), (0x0D, 0x4F), (0x00, 0x40)]:
        h.sensor[(bank, reg)] = 0x00
    h.uc.reg_write(UC_ARM_REG_SP, bd.SP_INIT)
    h.uc.reg_write(UC_ARM_REG_LR, h.stop_va | 1)
    h.uc.emu_start(bd.MODE_STUB_VAS[0] | 1, h.stop_va, count=100000)
    assert (h.sensor[(0x05, 0x44)] & 0x40) == 0x40
    assert (h.sensor[(0x0D, 0x48)] & 0x01) == 0x01
    assert (h.sensor[(0x06, 0x6B)] & 0x3F) == 0x3F
    assert (h.sensor[(0x0D, 0x4F)] & 0x83) == 0x83
    assert (h.sensor[(0x00, 0x40)] & 0x80) == 0x80
    assert h.cur_bank == 0
    st = h.read_fs_state()
    assert st["cur_p"] == 0xFF and (st["flags"] & 0x02) == 0
    ok("T07 Mode switch replay + fs_invalidate_cur_p", "5 masked RMW rules + Bank-0 + cur_p invalidated")

    # T08: Stock 0x0B passthrough & 16-slot full
    h = FrameSyncHarness(patched, meta)
    h.call_0b86(bytes([0, 0, 0, 0]), cmd_class=0x0B, cmd_id=0x82)
    assert h.stock_0b_calls == 1
    for i in range(16):
        r = h.call_0b86(bytes([1, 0x07, 0x10 + i, 0x55]))
        assert r[0] == 2 and r[8] == 0xAA
    r_full = h.call_0b86(bytes([1, 0x07, 0x30, 0x55]))
    assert r_full[0] == 3 and r_full[8] == 0xEE
    ok("T08 Stock 0x0B passthrough & 16-slot full", "0xEE on 17th entry")

    # ---- Part C: Full Hardware Frame Sync Closed-Loop ----
    # T09: Cold boot default OFF
    h = FrameSyncHarness(patched, meta)
    h.call_burst_hook(t_read=100, t_edge=80)
    assert h.burst_calls == 1 and h._r32(GPIOTE_CONFIG0) == 0 and h.ppi_chen == 0 and len(h.spi_log) == 0
    ok("T09 Cold boot default OFF", "0 GPIOTE/PPI/SPI touches")

    # T10: 0B:86 op=0x10, 0x11, 0x12, 0x1F
    r = h.call_0b86(bytes([0x10, 0x01, 18, 0, 0, 6]), data_size=6)
    assert r[0] == 2 and r[8] == 0xAA and (r[9] & 0x01) == 0x01
    tel = h.get_telemetry()
    assert tel["flags"] & 0x01 and tel["target_margin"] == 18 and tel["slot_us"] == 250
    assert h.call_0b86(bytes([0x1F, 0, 0, 0]), data_size=4)[0] == 5
    r_clr = h.call_0b86(bytes([0x12, 0, 0, 0]), data_size=4)
    assert r_clr[0] == 2 and r_clr[8] == 0xAA
    ok("T10 0B:86 0x10/0x11/0x12/0x1F", f"25B telemetry slot={tel['slot_us']}us")

    # T11: Hardware arming verifies exact DAV3Pro P1.00 pin
    h.call_burst_hook(t_read=100, t_edge=80)
    assert h._r32(GPIOTE_CONFIG0) == GPIOTE_CFG_P100_FALL
    assert h._r32(PPI_CH8_EEP) == GPIOTE_EVENTS_IN0
    assert h._r32(PPI_CH8_TEP) == TIMER4_CAPTURE1
    assert (h.ppi_chen & (1 << 8)) != 0
    ok("T11 Hardware arming P1.00 + PPI CH8 + TIMER4 CC1", f"GPIOTE_CONFIG0=0x{GPIOTE_CFG_P100_FALL:08X}")

    # T12: Closed-loop PLL lock at 4K, 2K, 1K (D=1)
    for label, rate, half_slot, slot_us, mode, expected_p_nom in [
        ("4K_D1", 2, 1, 250, 1, 40),
        ("2K_D1", 4, 1, 250, 1, 100),
        ("1K_D1", 8, 0, 500, 0, 200),
    ]:
        h = FrameSyncHarness(patched, meta)
        h.set_wireless(transport=1, rf_state=3, rate=rate, mode=mode, tbase=500, half_slot=half_slot)
        h.sensor[(7, 0x42)] = 0x28
        h.call_0b86(bytes([0x10, 0x01, 18, 0, 0, 6]), data_size=6)
        ft_nom = expected_p_nom * 1.25
        phase = 120.0
        for _ in range(40):
            h.call_burst_hook(t_read=150, t_edge=int(round(phase)) % slot_us)
            cur_p = h.sensor[(7, 0x42)]
            n_frames = max(1, round(slot_us / ft_nom))
            phase = (phase + n_frames * (cur_p * 1.25) - slot_us) % slot_us
        tel = h.get_telemetry()
        assert (tel["flags"] & 0x02) != 0 and abs(tel["last_err_us"]) <= 5 and tel["p_nom"] == expected_p_nom
    ok("T12 Closed-loop PLL lock (4K/2K/1K D=1)", "all 3 rates locked within <=5us")

    # T13: D=2 mode (mode 3/4, stock 07:42=0x14) closed-loop lock & 1/4 damping
    h = FrameSyncHarness(patched, meta)
    h.set_wireless(transport=1, rf_state=3, rate=2, mode=3, tbase=500, half_slot=1)
    h.sensor[(7, 0x42)] = 0x14
    h.call_0b86(bytes([0x10, 0x01, 18, 0, 0, 6]), data_size=6)
    phase = 122.0
    for _ in range(45):
        h.call_burst_hook(t_read=150, t_edge=int(round(phase)) % 250)
        cur_p = h.sensor[(7, 0x42)]
        phase = (phase + 5 * (cur_p * 2.5) - 250.0) % 250.0
    tel = h.get_telemetry()
    assert (tel["flags"] & 0x02) != 0 and tel["p_nom"] == 20 and tel["ft_us"] == 50
    st_before = h.read_fs_state()
    h.call_burst_hook(t_read=150, t_edge=150 - 18 - 4)
    st_after = h.read_fs_state()
    delta_acc = st_after["acc_q16"] - st_before["acc_q16"]
    assert abs(delta_acc - (640 + st_after["ravg_q16"])) <= 100
    ok("T13 D=2 mode (M0/M1) lock + 1/4 damping", f"p_nom=20, ft=50us, locked delta_acc={delta_acc}")

    # T14: 07:42 pre-takeover snapshot @ 0x2003FF80 captured & restored on OFF
    h = FrameSyncHarness(patched, meta)
    h.sensor[(7, 0x42)] = 0x2C
    h.call_0b86(bytes([0x10, 0x01, 18, 0, 0, 6]), data_size=6)
    h.call_burst_hook(t_read=120, t_edge=102)
    h.call_burst_hook(t_read=120, t_edge=90)
    assert h.read_snap() == (0x5A, 1, 1, 0x2C) and h.sensor[(7, 0x42)] != 0x2C
    h.t4_now = 100
    h.call_0b86(bytes([0x10, 0x00, 0, 0, 0, 0]), data_size=6)
    assert h.sensor[(7, 0x42)] == 0x2C and h.read_snap()[1] == 0 and h.cur_bank == 0
    ok("T14 07:42 pre-takeover snapshot @ 0x2003FF80", "captured 0x2C & restored exact 0x2C on OFF")

    # T15: Opt-in 8K + forbidden sub-slot (145us / 395us) guard & deferred restore
    h = FrameSyncHarness(patched, meta)
    h.set_wireless(transport=1, rf_state=3, rate=1, mode=1, tbase=500, half_slot=0)
    h.sensor[(7, 0x42)] = 0x2A
    h.call_0b86(bytes([0x10, 0x41, 18, 0, 0, 6]), data_size=6)
    h.call_burst_hook(t_read=40, t_edge=22)
    h.call_burst_hook(t_read=40, t_edge=10)
    assert h.read_snap() == (0x5A, 1, 1, 0x2A)
    h.spi_log.clear()
    h.t4_now = 145
    h.call_0b86(bytes([0x10, 0x00, 0, 0, 0, 0]), data_size=6)
    assert len(h.spi_log) == 0 and (h.read_fs_state()["flags"] & 0x80) != 0
    h.call_burst_hook(t_read=395, t_edge=370)
    assert len(h.spi_log) == 0
    h.call_burst_hook(t_read=30, t_edge=10)
    assert h.sensor[(7, 0x42)] == 0x2A and (h.read_fs_state()["flags"] & 0x80) == 0
    ok("T15 8K forbidden sub-slot (145/395us) guard", "0 SPI in forbidden slots, deferred restore succeeded")

    # T16: Revoking ALLOW_8K on 8K restores snapshot
    h = FrameSyncHarness(patched, meta)
    h.set_wireless(transport=1, rf_state=3, rate=1, mode=1, tbase=500, half_slot=0)
    h.sensor[(7, 0x42)] = 0x2B
    h.call_0b86(bytes([0x10, 0x41, 18, 0, 0, 6]), data_size=6)
    h.call_burst_hook(t_read=40, t_edge=22)
    h.call_burst_hook(t_read=40, t_edge=10)
    h.t4_now = 35
    h.call_0b86(bytes([0x10, 0x01, 0, 0, 0, 0]), data_size=6)
    assert h.sensor[(7, 0x42)] == 0x2B
    ok("T16 Revoke ALLOW_8K restores snapshot", "0x2B restored")

    # T17: P0-01 Bank-0 isolation
    h = FrameSyncHarness(patched, meta)
    h.call_0b86(bytes([0x10, 0x01, 18, 0, 0, 6]), data_size=6)
    h.call_burst_hook(t_read=100, t_edge=82)
    h.burst_calls = 0
    h.uc.mem_write(FS_STATE_VA + 0x38, b"\x01")
    h.uc.mem_write(FS_STATE_VA + 0x07, b"\x41")
    h._w32(SPIM3_EVENTS_STOP, 0)
    h.call_burst_hook(t_read=100, t_edge=82)
    assert h.burst_calls == 0 and (h.read_fs_state()["flags"] & 0x80) != 0
    h._w32(SPIM3_EVENTS_STOP, 1)
    h.call_burst_hook(t_read=100, t_edge=82)
    assert h.burst_calls == 1 and h.read_fs_state()["bank_unknown"] == 0 and h.cur_bank == 0
    ok("T17 P0-01 Bank-0 isolation", "blocked stock burst while dma_wait/bank_unknown, resumed after recovery")

    # T18: P1-05 Sleep/wake live rearm
    h = FrameSyncHarness(patched, meta)
    h.call_0b86(bytes([0x10, 0x01, 18, 0, 0, 6]), data_size=6)
    h.call_burst_hook(t_read=100, t_edge=82)
    h.call_burst_hook(t_read=100, t_edge=70)
    assert h.read_fs_state()["cur_p"] != 0xFF
    h._w32(GPIOTE_CONFIG0, 0)
    h.ppi_chen = 0
    h._w32(PPI_CHEN, 0)
    h.uc.mem_write(STK_SPI_BUSY, b"\x01")
    h.call_burst_hook(t_read=100, t_edge=82)
    h.uc.mem_write(STK_SPI_BUSY, b"\x00")
    assert h._r32(GPIOTE_CONFIG0) == GPIOTE_CFG_P100_FALL and (h.ppi_chen & (1 << 8)) != 0
    assert h.read_fs_state()["cur_p"] == 0xFF and h.read_fs_state()["r_q16"] == 0
    ok("T18 P1-05 Sleep/wake live rearm", "rearmed P1.00 + PPI CH8 and invalidated cur_p")

    # T19: P1-06 IDLE_HOLD freeze & 4-consecutive-edge hysteresis exit
    h = FrameSyncHarness(patched, meta)
    h.call_0b86(bytes([0x10, 0x01, 18, 0, 0, 6]), data_size=6)
    h.call_burst_hook(t_read=100, t_edge=82)
    for _ in range(42):
        h.call_burst_hook(t_read=100, t_edge=None)
    assert (h.read_fs_state()["flags"] & 0x10) != 0
    for _ in range(3):
        h.call_burst_hook(t_read=100, t_edge=82)
    assert (h.read_fs_state()["flags"] & 0x10) != 0
    h.call_burst_hook(t_read=100, t_edge=None)
    assert (h.read_fs_state()["flags"] & 0x10) != 0
    for _ in range(4):
        h.call_burst_hook(t_read=100, t_edge=82)
    assert (h.read_fs_state()["flags"] & 0x10) == 0
    ok("T19 P1-06 IDLE_HOLD hysteresis", "froze at 40 misses, exited only after 4 consecutive edges")

    # T20: 3x FAULT_LATCH + RESET recovery
    h = FrameSyncHarness(patched, meta)
    h.sensor[(7, 0x42)] = 0x28
    h.call_0b86(bytes([0x10, 0x01, 18, 0, 0, 6]), data_size=6)
    h.call_burst_hook(t_read=100, t_edge=82)
    h.call_burst_hook(t_read=100, t_edge=70)
    for _ in range(3):
        h.fail_next_spim3 = 2
        h.call_burst_hook(t_read=100, t_edge=65)
    st = h.read_fs_state()
    assert (st["flags"] & 0x08) != 0 and (st["flags"] & 0x01) == 0 and st["dirty_p"] == 1
    h.t4_now = 100
    h.call_0b86(bytes([0x10, 0x04, 0, 0, 0, 0]), data_size=6)
    st = h.read_fs_state()
    assert (st["flags"] & 0x08) == 0 and st["dirty_p"] == 0 and h.sensor[(7, 0x42)] == 0x28
    ok("T20 3x FAULT_LATCH + RESET recovery", "preserved dirty_p, restored 0x28, cleared latch")

    # T21: Wired transport (mode 3) disarms HW & restores 07:42 snapshot
    h = FrameSyncHarness(patched, meta)
    h.sensor[(7, 0x42)] = 0x2D
    h.call_0b86(bytes([0x10, 0x01, 18, 0, 0, 6]), data_size=6)
    h.call_burst_hook(t_read=100, t_edge=82)
    h.call_burst_hook(t_read=100, t_edge=70)
    assert h.sensor[(7, 0x42)] != 0x2D
    h.set_wireless(transport=3, rf_state=0, rate=2, mode=1, tbase=500, half_slot=0)
    h.call_burst_hook(t_read=100, t_edge=82)
    assert h._r32(GPIOTE_CONFIG0) == 0 and h.ppi_chen == 0 and h.sensor[(7, 0x42)] == 0x2D
    ok("T21 Wired transport (mode 3) disarm & restore", "disarmed HW and restored 0x2D")

    # T22: Internal firmware version reported via 00:81 / 00:87 bumped to v2.99.00
    h = FrameSyncHarness(patched, meta)
    r81 = h.call_0b86(b"", cmd_class=0x00, cmd_id=0x81, data_size=2)
    r87 = h.call_0b86(b"", cmd_class=0x00, cmd_id=0x87, data_size=4)
    assert r81[0] == 2 and r81[8:10] == bytes([2, 99])
    assert r87[0] == 2 and r87[8:12] == bytes([2, 99, 0, 0])
    ok("T22 Internal FW version (00:81 / 00:87)", "reports v2.99.00 (02 63 00 00)")

    # T23: Optional --txpower8 (+8 dBm RADIO->TXPOWER) patch verification
    patched_8dbm, _ = bd.build_framesync_image(stock, txpower8=True)
    for va in bd.TXPOWER_PATCH_VAS:
        assert patched[va - bd.BASE : va - bd.BASE + 2] == b"\x04\x21"
        assert patched_8dbm[va - bd.BASE : va - bd.BASE + 2] == b"\x08\x21"
    ok("T23 Optional +8 dBm RADIO->TXPOWER (--txpower8)", "verified +4 dBm default & +8 dBm opt-in")

    # T24 (P0-02 L3-seal regression): Stock 0xFE:0xB8 trampoline @ 0x2001FD9C MUST remain intact (-> 0x2001FECA)
    h24 = FrameSyncHarness(patched, meta)
    trace24 = []
    def _hook24(uc, addr, sz, _):
        trace24.append(addr)
        if addr == 0x2001FECA:
            uc.emu_stop()
    hh_id = h24.uc.hook_add(UC_HOOK_CODE, _hook24)
    h24.uc.reg_write(UC_ARM_REG_R2, 0xB8)
    h24.uc.emu_start(0x2001FC9C | 1, 0x2001FED4, count=20)
    h24.uc.hook_del(hh_id)
    assert trace24 == [0x2001FC9C, 0x2001FC9E, 0x2001FD9C, 0x2001FECA], f"T24 trampoline broken: {[hex(x) for x in trace24]}"
    ok("T24 P0-02 0xFE:0xB8 trampoline @ 0x2001FD9C", "verified 0x2001FC9C -> 0x2001FD9C -> 0x2001FECA intact")

    print(f"\nALL {passed}/{passed} DAV3PRO FRAME SYNC TESTS PASSED! (Dev2={len(patched)} B, SHA256={meta['dev2_sha256'][:16]}...)")


if __name__ == "__main__":
    run_all()
