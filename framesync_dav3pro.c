/*
 * Razer DeathAdder V3 Pro (00B7/00B6, nRF52840, PAW3950, v2.02.00_r2)
 * Full Hardware Frame Sync Engine + 0B:86 Persistent Livehook + Lossless Table Exec
 *
 * All hardware pins, SRAM addresses, and firmware function pointers are Ghidra-verified:
 *  - PAW3950 MOTION pin: P1.00 (0x20) -> GPIOTE CONFIG0 = 0x00022001 (Event, P1.00, HiToLo)
 *  - Free channels: GPIOTE CH0, PPI CH8, TIMER4 CC1/CC2 (1 MHz / 1 us per tick)
 *  - STK_TRANSPORT_MODE = 0x20000050 (1=2.4G wireless, 3=wired)
 *  - STK_SENSOR_MODE    = 0x20000305 (0=M3 D=1, 1=M2 D=1, 3=M0 D=2, 4=M1 D=2)
 *  - STK_SPI_BUSY       = 0x20000316
 *  - STK_POLL_INTERVAL  = 0x20001496 (1=8K, 2=4K, 4=2K, 8=1K)
 *  - STK_TBASE_US       = 0x200014CC (500 us nominal)
 *  - STK_HALF_SLOT      = 0x200014DE (1 in 2K/4K half-slot)
 *  - STK_RF_STATE       = 0x20001F38 (>=3 connected)
 *  - motion_burst_poll  = 0x200220A0 (sole caller BL @ 0x2001D5C2 via thunk 0x2002199C)
 *
 * L3 Hardening (100% feature parity with Viper V3 Pro v1.17.00-r3c):
 *  - P0-01: Bank-0 isolation (bank_unknown blocks stock motion_burst_poll until recovery)
 *  - P1-01..P1-04: Unified restore transaction (dirty_p, restore_pending, 8K safe slots)
 *  - P1-05: Sleep/wake live GPIOTE/PPI rearm invalidates cur_p & PLL state
 *  - P1-06: IDLE_HOLD exit hysteresis (4 consecutive valid edges)
 *  - 07:42 pre-takeover snapshot @ 0x2003FF80 + D=2 1/4 proportional damping
 */

#include <stdint.h>

/* ---- Hardware MMIO (nRF52840) ---- */
#define GPIOTE_EVENTS_IN0      (*(volatile uint32_t *)0x40006100U)
#define GPIOTE_CONFIG0         (*(volatile uint32_t *)0x40006510U)
#define GPIOTE_CFG_MOTION_FALL 0x00022001U /* Mode=1(Event), PSEL=0, PORT=1(P1.00=0x20), Pol=2(HiToLo) */

#define PPI_CHEN               (*(volatile uint32_t *)0x4001F500U)
#define PPI_CHENSET            (*(volatile uint32_t *)0x4001F504U)
#define PPI_CHENCLR            (*(volatile uint32_t *)0x4001F508U)
#define PPI_CH8_EEP            (*(volatile uint32_t *)0x4001F550U)
#define PPI_CH8_TEP            (*(volatile uint32_t *)0x4001F554U)
#define PPI_CH8_MASK           (1U << 8)

#define TIMER4_CAPTURE1        (*(volatile uint32_t *)0x4001B044U)
#define TIMER4_CAPTURE2        (*(volatile uint32_t *)0x4001B048U)
#define TIMER4_CC1             (*(volatile uint32_t *)0x4001B544U)
#define TIMER4_CC2             (*(volatile uint32_t *)0x4001B548U)

#define SPIM3_TASKS_START      (*(volatile uint32_t *)0x4002F010U)
#define SPIM3_TASKS_STOP       (*(volatile uint32_t *)0x4002F014U)
#define SPIM3_EVENTS_STOP      (*(volatile uint32_t *)0x4002F104U)
#define SPIM3_EVENTS_END       (*(volatile uint32_t *)0x4002F118U)
#define SPIM3_INTENSET         (*(volatile uint32_t *)0x4002F304U)
#define SPIM3_INTENCLR         (*(volatile uint32_t *)0x4002F308U)
#define SPIM3_RXD_PTR          (*(volatile uint32_t *)0x4002F534U)
#define SPIM3_RXD_MAXCNT       (*(volatile uint32_t *)0x4002F538U)
#define SPIM3_TXD_PTR          (*(volatile uint32_t *)0x4002F544U)
#define SPIM3_TXD_MAXCNT       (*(volatile uint32_t *)0x4002F548U)

#define NVIC_ICPR1             (*(volatile uint32_t *)0xE000E284U)

/* ---- Stock SRAM & Functions (Ghidra-verified DAV3Pro v2.02.00_r2) ---- */
#define STK_TRANSPORT_MODE     (*(volatile uint8_t  *)0x20000050U)
#define STK_SENSOR_MODE        (*(volatile uint8_t  *)0x20000305U)
#define STK_SPI_BUSY_ADDR      ((volatile uint8_t   *)0x20000316U)
#define PKT_BUF                ((volatile uint8_t   *)0x20000594U)
#define STK_POLL_INTERVAL      (*(volatile uint16_t *)0x20001496U)
#define STK_TBASE_US           (*(volatile uint16_t *)0x200014CCU)
#define STK_HALF_SLOT          (*(volatile uint8_t  *)0x200014DEU)
#define STK_RF_STATE           (*(volatile uint32_t *)0x20001F38U)
#define STK_SPI_TX_BUF         ((volatile uint8_t   *)0x2000F000U)
#define STK_SPI_RX_BUF         ((volatile uint8_t   *)0x2000F100U)

#define PERSIST_RAM_BASE       ((volatile uint32_t  *)0x2003F000U)
#define PERSIST_MAGIC1         0x44335032U /* "D3P2" */
#define PERSIST_MAGIC2         0xBBCCAFCDU /* ~PERSIST_MAGIC1 */
#define PERSIST_MAX            16U

#define TBL_BLOB_BASE          ((const uint8_t *)0x2001116CU)

typedef void (*fn_void_t)(void);
typedef void (*fn_u32_t)(uint32_t);
typedef uint32_t (*fn_spi_rd_t)(uint32_t);
typedef void (*fn_spi_wr_t)(uint32_t, uint32_t);

#define CALL_MOTION_BURST_POLL() ((fn_void_t)0x200220A1U)()
#define CALL_GPIO_OUTCLR(pin)    ((fn_u32_t)0x2001C52DU)(pin)
#define CALL_GPIO_OUTSET(pin)    ((fn_u32_t)0x2001C7F9U)(pin)
#define CALL_DELAY_US(us)        ((fn_u32_t)0x2001CDC5U)(us)
#define CALL_DELAY_MS(ms)        ((fn_u32_t)0x2001B6F1U)(ms)
#define CALL_MODE_SUB()          ((fn_void_t)0x20021A61U)()
#define CALL_STOCK_TAIL()        ((fn_void_t)0x20021AF7U)()
#define STOCK_0B_HANDLER()       ((fn_void_t)0x2001F8F1U)()
#define STOCK_SPI_READ(r)        ((fn_spi_rd_t)0x20022175U)(r)
#define STOCK_SPI_WRITE(r, v)    ((fn_spi_wr_t)0x200221DDU)((r), (v))

#define PIN_SPIM3_CSN            0x11U
#define STOCK_P_REG              0x28U

/* ---- Frame Sync State Struct at 0x2003FF40 (exact 64 bytes) ---- */
#define FS_STATE_VA              0x2003FF40U
#define FS_MAGIC1                0x4653594EU
#define FS_MAGIC2                0xA6D2U

#define FS_FLAG_ENABLE           (1U << 0)
#define FS_FLAG_LOCKED           (1U << 1)
#define FS_FLAG_HW_ARMED         (1U << 2)
#define FS_FLAG_FAULT_LATCH      (1U << 3)
#define FS_FLAG_IDLE_HOLD        (1U << 4)
#define FS_FLAG_MANUAL_P         (1U << 5)
#define FS_FLAG_ALLOW_8K         (1U << 6)
#define FS_FLAG_RESTORE_PENDING  (1U << 7)

#define FS_WR_FAULT              0U
#define FS_WR_OK                 1U
#define FS_WR_BUSY               2U

typedef struct {
    uint32_t magic1;          /* +0x00 */
    uint16_t magic2;          /* +0x04 */
    uint8_t  lost;            /* +0x06 */
    volatile uint8_t dma_wait;/* +0x07 */
    uint8_t  flags;           /* +0x08 */
    uint8_t  target_margin;   /* +0x09 */
    uint8_t  p_nom;           /* +0x0A */
    uint8_t  ft_us;           /* +0x0B */
    uint8_t  cur_p;           /* +0x0C */
    uint8_t  want_p;          /* +0x0D */
    uint8_t  p_min;           /* +0x0E */
    uint8_t  p_max;           /* +0x0F */
    uint8_t  lock_streak;     /* +0x10 */
    uint8_t  no_edge_cnt;     /* +0x11 */
    uint8_t  fault_cnt;       /* +0x12 */
    uint8_t  ojump;           /* +0x13 */
    volatile uint8_t busy;    /* +0x14 */
    uint8_t  active_rate;     /* +0x15 */
    uint8_t  p_span;          /* +0x16 */
    uint8_t  active_mode;     /* +0x17 */
    int32_t  r_q16;           /* +0x18 */
    int32_t  acc_q16;         /* +0x1C */
    int16_t  last_err_us;     /* +0x20 */
    int16_t  min_err_us;      /* +0x22 */
    int16_t  max_err_us;      /* +0x24 */
    uint16_t adjust_cnt;      /* +0x26 */
    uint16_t fault_total;     /* +0x28 */
    uint16_t last_edge_us;    /* +0x2A */
    uint16_t last_read_us;    /* +0x2C */
    uint8_t  misses[10];      /* +0x2E..37 */
    uint8_t  bank_unknown;    /* +0x38 */
    uint8_t  cursor;          /* +0x39 */
    uint8_t  dirty_p;         /* +0x3A */
    uint8_t  restore_pending; /* +0x3B */
    int32_t  ravg_q16;        /* +0x3C */
} fs_state_t;

_Static_assert(sizeof(fs_state_t) == 64, "fs_state_t must be 64 bytes");
#define FS ((fs_state_t *)FS_STATE_VA)

#define FS_SNAP_VA    (FS_STATE_VA + 64U)
#define FS_SNAP_MAGIC 0x5AU
typedef struct {
    uint8_t magic;
    uint8_t valid;
    uint8_t mode;
    uint8_t orig_p;
} fs_snap_t;
#define FS_SNAP ((volatile fs_snap_t *)FS_SNAP_VA)

/* ---- Inline Primitives ---- */
static inline uint32_t fs_irq_save(void) {
    uint32_t primask;
    __asm__ volatile ("mrs %0, primask\ncpsid i\n" : "=r"(primask) :: "memory");
    return primask;
}

static inline void fs_irq_restore(uint32_t primask) {
    __asm__ volatile ("msr primask, %0\n" :: "r"(primask) : "memory");
}

static inline uint32_t fs_is_d2_mode(uint8_t mode) {
    return (mode == 3U || mode == 4U) ? 1U : 0U;
}

__attribute__((section(".text.aux"), noinline))
static int fs_try_lock_spi(void) {
    uint32_t v, res;
    __asm__ volatile (
        "ldrexb %0, [%2]\n"
        "cmp    %0, #0\n"
        "bne    1f\n"
        "movs   %0, #1\n"
        "strexb %1, %0, [%2]\n"
        "b      2f\n"
        "1:\n"
        "clrex\n"
        "movs   %1, #1\n"
        "2:\n"
        : "=&r"(v), "=&r"(res)
        : "r"(STK_SPI_BUSY_ADDR)
        : "cc", "memory"
    );
    return (res == 0);
}

static inline void fs_unlock_spi(void) {
    if (FS->dma_wait) return;
    __asm__ volatile ("dmb" ::: "memory");
    *STK_SPI_BUSY_ADDR = 0;
}

static inline uint32_t fs_t4_now(void) {
    TIMER4_CAPTURE2 = 1U;
    return TIMER4_CC2;
}

__attribute__((section(".text.hot"), noinline))
static uint16_t fs_cur_slot(void) {
    uint16_t tbase = STK_TBASE_US;
    if (tbase < 450U || tbase > 550U) { tbase = 500U; }
    return STK_HALF_SLOT ? (uint16_t)(tbase - 250U) : tbase;
}

static uint32_t fs_is_safe_window(void);

__attribute__((section(".text.cmd"), noinline))
static void fs_update_p_bounds(fs_state_t *s) {
    uint8_t span = ((uint8_t)(s->p_span - 1U) <= 19U) ? s->p_span : 6U;
    s->p_min = (s->p_nom > span + 8U) ? (uint8_t)(s->p_nom - span) : 8U;
    s->p_max = (s->p_nom + span < 250U) ? (uint8_t)(s->p_nom + span) : 250U;
}

/* ---- Lossless Table Executor + Post-Mode Replay ---- */
__attribute__((section(".text.aux.entry"), noinline, used))
void dav3_table_exec(const uint8_t *p) {
    const uint8_t *end = 0;
    const uint8_t *ret = 0;
    uint8_t saved = 0U;
    for (;;) {
        if (end && p >= end) {
            p = ret;
            end = 0;
        }
        uint8_t op = *p++;
        if (op == 0xFFU) return;
        if (op == 0xFBU) {
            uint32_t off = (uint32_t)p[0] | ((uint32_t)p[1] << 8);
            const uint8_t *q = TBL_BLOB_BASE + off;
            end = q + p[2];
            ret = p + 3;
            p = q;
            continue;
        }
        if (op >= 0x80U && op < 0xA0U) {
            STOCK_SPI_WRITE(0x7FU, op & 0x1FU);
        } else if (op == 0xFCU) {
            saved = (uint8_t)STOCK_SPI_READ(0x40U);
        } else {
            uint8_t v = *p++;
            if (op == 0xFDU) {
                CALL_DELAY_MS(v);
            } else if (op == 0xFEU) {
                STOCK_SPI_WRITE(0x40U, (uint8_t)((saved & 0xFCU) | v));
            } else {
                STOCK_SPI_WRITE(op, v);
            }
        }
    }
}

__attribute__((section(".text.pll"), noinline))
void fs_invalidate_cur_p(void) {
    uint32_t pm = fs_irq_save();
    fs_state_t *s = FS;
    if (s->magic1 == FS_MAGIC1 && s->magic2 == FS_MAGIC2) {
        s->cur_p = 0xFFU;
        s->lock_streak = 0U;
        s->flags &= (uint8_t)~FS_FLAG_LOCKED;
    }
    fs_irq_restore(pm);
}

__attribute__((section(".text.pll"), noinline, used))
void dav3_mode_exec(const uint8_t *p) {
    dav3_table_exec(p);
    CALL_MODE_SUB();
    CALL_STOCK_TAIL();

    volatile uint32_t *ram = PERSIST_RAM_BASE;
    if (ram[0] == PERSIST_MAGIC1 && ram[1] == PERSIST_MAGIC2) {
        uint32_t cnt = ram[2];
        if (cnt > 0U && cnt <= PERSIST_MAX) {
            for (uint32_t i = 0U; i < cnt; i++) {
                uint32_t entry = ram[3U + i];
                uint8_t bank = (uint8_t)((entry >> 16) & 0xFFU);
                uint8_t reg  = (uint8_t)((entry >> 8) & 0xFFU);
                uint8_t val  = (uint8_t)(entry & 0xFFU);
                if (bank > 0x18U || reg >= 0x7FU) continue;
                if (bank != 0U) STOCK_SPI_WRITE(0x7FU, bank);
                static const uint8_t rmw[15] = {
                    0x05U, 0x44U, 0x40U,
                    0x0DU, 0x48U, 0x01U,
                    0x06U, 0x6BU, 0x3FU,
                    0x0DU, 0x4FU, 0x83U,
                    0x00U, 0x40U, 0x80U,
                };
                uint8_t mask = 0U;
                for (uint32_t j = 0U; j < 15U; j += 3U) {
                    if (bank == rmw[j] && reg == rmw[j + 1U]) { mask = rmw[j + 2U]; break; }
                }
                if (mask != 0U) {
                    uint8_t cur = (uint8_t)STOCK_SPI_READ(reg);
                    STOCK_SPI_WRITE(reg, (uint8_t)((cur & (uint8_t)~mask) | (val & mask)));
                } else {
                    STOCK_SPI_WRITE(reg, val);
                }
                if (bank != 0U) STOCK_SPI_WRITE(0x7FU, 0U);
            }
        }
    }
    fs_invalidate_cur_p();
}

/* ---- SPIM3 EasyDMA Atomic Primitives ---- */
__attribute__((section(".text.vec"), noinline))
static uint32_t fs_spim3_run_locked(uint32_t tx_len, uint32_t rx_len, uint32_t do_rd2) {
    uint32_t ok = 0U;
    uint32_t saved_inten = SPIM3_INTENSET & 0x40U;

    SPIM3_INTENCLR = 0x40U;
    SPIM3_EVENTS_END = 0U;
    SPIM3_EVENTS_STOP = 0U;

    SPIM3_TXD_PTR = (uint32_t)STK_SPI_TX_BUF;
    SPIM3_TXD_MAXCNT = tx_len;
    SPIM3_RXD_PTR = (uint32_t)STK_SPI_RX_BUF;
    SPIM3_RXD_MAXCNT = rx_len;

    CALL_GPIO_OUTCLR(PIN_SPIM3_CSN);
    SPIM3_TASKS_START = 1U;
    for (uint32_t spins = 600U; spins; spins--) {
        if (SPIM3_EVENTS_END) { ok = 1U; break; }
    }
    if (ok && do_rd2) {
        ok = 0U;
        CALL_DELAY_US(2U); /* t_SRAD */
        SPIM3_EVENTS_END = 0U;
        STK_SPI_TX_BUF[0] = 0xFFU;
        SPIM3_TXD_MAXCNT = 1U;
        SPIM3_RXD_MAXCNT = 1U;
        SPIM3_TASKS_START = 1U;
        for (uint32_t spins = 600U; spins; spins--) {
            if (SPIM3_EVENTS_END) { ok = 1U; break; }
        }
    }
    if (!ok) {
        uint32_t stopped = 0U;
        SPIM3_TASKS_STOP = 1U;
        for (uint32_t s2 = 200U; s2; s2--) {
            if (SPIM3_EVENTS_STOP) { stopped = 1U; break; }
        }
        if (!stopped) {
            FS->dma_wait = (uint8_t)(saved_inten | 1U);
            saved_inten = 0U;
            ok = 2U;
        }
    }

    SPIM3_EVENTS_END = 0U;
    (void)SPIM3_EVENTS_END;

    CALL_DELAY_US(1U);
    CALL_GPIO_OUTSET(PIN_SPIM3_CSN);
    CALL_DELAY_US(3U);

    NVIC_ICPR1 = (1U << 15);
    if (saved_inten) SPIM3_INTENSET = saved_inten;
    return ok;
}

__attribute__((section(".text.d3"), noinline))
static uint32_t fs_spi_wr2_locked(uint8_t reg, uint8_t val) {
    STK_SPI_TX_BUF[0] = (uint8_t)(reg | 0x80U);
    STK_SPI_TX_BUF[1] = val;
    return fs_spim3_run_locked(2U, 0U, 0U);
}

__attribute__((section(".text.spi"), noinline))
static uint32_t fs_restore_bank0_locked(fs_state_t *s) {
    uint32_t r_b0 = fs_spi_wr2_locked(0x7FU, 0x00U);
    if (r_b0 == 0U && fs_is_safe_window()) {
        r_b0 = fs_spi_wr2_locked(0x7FU, 0x00U);
    }
    s->bank_unknown = (r_b0 == 1U) ? 0U : 1U;
    return r_b0;
}

__attribute__((section(".text.d2"), noinline))
static uint32_t fs_recover_bank0_atomic(void) {
    fs_state_t *s = FS;
    if (!fs_is_safe_window()) return FS_WR_BUSY;
    if (s->dma_wait) {
        if (!SPIM3_EVENTS_STOP) return FS_WR_BUSY;
        SPIM3_EVENTS_END = 0U;
        NVIC_ICPR1 = 1U << 15;
        SPIM3_INTENSET = s->dma_wait & 0x40U;
        s->dma_wait = 0U;
    } else if (!fs_try_lock_spi()) {
        return FS_WR_BUSY;
    }
    uint32_t r_b0 = fs_restore_bank0_locked(s);
    fs_unlock_spi();
    return (r_b0 == 1U) ? FS_WR_OK : FS_WR_FAULT;
}

__attribute__((section(".text.spi")))
static uint32_t fs_spi_rd1_locked(uint8_t reg, uint8_t *out) {
    STK_SPI_TX_BUF[0] = (uint8_t)(reg & 0x7FU);
    uint32_t ok = fs_spim3_run_locked(1U, 0U, 1U);
    if (ok == 1U) *out = STK_SPI_RX_BUF[0];
    return ok;
}

__attribute__((section(".text.spi"), noinline))
uint32_t fs_write_p_atomic(uint8_t p_val, uint32_t is_restore) {
    fs_state_t *s = FS;
    uint32_t rc = FS_WR_FAULT;
    if (!fs_try_lock_spi()) return FS_WR_BUSY;
    s->bank_unknown = 1U;
    if (fs_spi_wr2_locked(0x7FU, 0x07U) == 1U) {
        if (!is_restore) {
            if (!s->dirty_p) {
                uint8_t orig = 0U;
                if (fs_spi_rd1_locked(0x42U, &orig) == 1U && orig >= 8U && orig <= 250U) {
                    FS_SNAP->magic = FS_SNAP_MAGIC;
                    FS_SNAP->mode = STK_SENSOR_MODE;
                    FS_SNAP->orig_p = orig;
                    FS_SNAP->valid = 1U;
                }
            }
            s->dirty_p = 1U;
        }
        uint32_t r_p = fs_spi_wr2_locked(0x42U, p_val);
        if ((r_p == 1U || (r_p == 0U && fs_is_safe_window())) && fs_restore_bank0_locked(s) == 1U && r_p == 1U) {
            rc = FS_WR_OK;
        }
    }
    fs_unlock_spi();
    return rc;
}

__attribute__((section(".text.d1"), noinline))
uint32_t fs_hw_arm(fs_state_t *s, uint32_t arm) {
    uint32_t cfg = GPIOTE_CFG_MOTION_FALL;
    uint32_t mask = PPI_CH8_MASK;
    uint32_t armed = (s->flags & FS_FLAG_HW_ARMED) ? 1U : 0U;
    if (arm) {
        if (!armed || GPIOTE_CONFIG0 != cfg || !(PPI_CHEN & mask)) {
            PPI_CHENCLR = mask;
            GPIOTE_CONFIG0 = cfg;
            GPIOTE_EVENTS_IN0 = 0U;
            PPI_CH8_EEP = (uint32_t)&GPIOTE_EVENTS_IN0;
            PPI_CH8_TEP = (uint32_t)&TIMER4_CAPTURE1;
            PPI_CHENSET = mask;
            s->flags |= FS_FLAG_HW_ARMED;
            return armed;
        }
    } else if (armed || GPIOTE_CONFIG0 == cfg || (PPI_CHEN & mask)) {
        PPI_CHENCLR = mask;
        GPIOTE_CONFIG0 = 0U;
        GPIOTE_EVENTS_IN0 = 0U;
        s->flags &= (uint8_t)~FS_FLAG_HW_ARMED;
    }
    return 0U;
}

__attribute__((section(".text.cmd"), noinline))
static void fs_init_defaults(fs_state_t *s) {
    uint32_t *p = (uint32_t *)s;
    for (uint32_t i = 16U; i; ) p[--i] = 0U;
    s->magic1 = FS_MAGIC1;
    s->magic2 = FS_MAGIC2;
    typedef uint16_t __attribute__((aligned(1), may_alias)) u16_ua;
    typedef uint32_t __attribute__((aligned(1), may_alias)) u32_ua;
    *(u32_ua *)&s->flags = 0x32281200U;
    *(u16_ua *)&s->cur_p = 0x28FFU;
    *(u16_ua *)&s->p_span = 0xFF06U;
    fs_update_p_bounds(s);
    *(u32_ua *)&s->min_err_us = 0x80007FFFU;
}

__attribute__((section(".text.spi"), noinline))
static uint32_t fs_is_safe_window(void) {
    if (STK_TRANSPORT_MODE != 1U || STK_RF_STATE < 3U) return 1U;
    uint32_t now_us = fs_t4_now();
    if (STK_POLL_INTERVAL == 1U) {
        return (now_us < 65U || (uint32_t)(now_us - 255U) < 30U);
    }
    return (now_us + 60U <= (uint32_t)fs_cur_slot()) ? 1U : 0U;
}

__attribute__((section(".text.spi"), noinline))
static void fs_stop_loop(fs_state_t *s) {
    s->flags &= (uint8_t)~(FS_FLAG_LOCKED | FS_FLAG_IDLE_HOLD);
    fs_hw_arm(s, 0U);
    s->cur_p = 0xFFU;
    s->active_rate = 0U;
    s->active_mode = 0xFFU;
    if (s->dirty_p || s->restore_pending || s->bank_unknown) {
        s->restore_pending = 1U;
        s->flags |= FS_FLAG_RESTORE_PENDING;
    }
}

__attribute__((section(".text.hot"), noinline))
static uint32_t fs_sync_pending_flag(void) {
    fs_state_t *s = FS;
    uint32_t p = (uint32_t)(s->restore_pending | s->bank_unknown);
    s->flags = (uint8_t)((s->flags & ~FS_FLAG_RESTORE_PENDING) | (p ? FS_FLAG_RESTORE_PENDING : 0U));
    return p;
}

__attribute__((section(".text.cmd"), noinline))
static void fs_clear_window(fs_state_t *s) {
    s->lost = s->cursor = 0U;
    for (unsigned i = 0; i < sizeof(s->misses); ++i) s->misses[i] = 0U;
}

__attribute__((section(".text.cmd"), noinline))
static void fs_reset_stats(fs_state_t *s, uint32_t full) {
    s->flags &= (uint8_t)~(FS_FLAG_LOCKED | FS_FLAG_IDLE_HOLD);
    typedef uint16_t __attribute__((aligned(1), may_alias)) u16_ua;
    typedef uint32_t __attribute__((aligned(1), may_alias)) u32_ua;
    *(u16_ua *)&s->lock_streak = 0U;
    fs_clear_window(s);
    s->r_q16 = 0;
    s->ravg_q16 = 0;
    s->acc_q16 = 0;
    if (full) {
        *(u16_ua *)&s->fault_cnt = 0U;
        s->last_err_us = 0;
        *(u32_ua *)&s->min_err_us = 0x80007FFFU;
        *(u32_ua *)&s->adjust_cnt = 0U;
    }
}

__attribute__((section(".text.aux"), noinline))
static void fs_note_fault(fs_state_t *s) {
    s->cur_p = 0xFFU;
    s->fault_total++;
    if (++s->fault_cnt >= 3U || s->dma_wait) {
        s->flags |= FS_FLAG_FAULT_LATCH;
        s->flags &= (uint8_t)~FS_FLAG_ENABLE;
        fs_stop_loop(s);
    }
}

__attribute__((section(".text.spi"), noinline))
static void fs_run_restore_step(fs_state_t *s) {
    if (!fs_is_safe_window()) return;
    if (s->bank_unknown) {
        fs_recover_bank0_atomic();
        if (s->bank_unknown) {
            s->flags |= FS_FLAG_RESTORE_PENDING;
            return;
        }
    }
    if (!s->restore_pending) {
        s->flags &= (uint8_t)~FS_FLAG_RESTORE_PENDING;
        return;
    }
    uint8_t mode = STK_SENSOR_MODE;
    uint8_t stock_p = (FS_SNAP->magic == FS_SNAP_MAGIC && FS_SNAP->valid && FS_SNAP->mode == mode)
        ? FS_SNAP->orig_p
        : (fs_is_d2_mode(mode) ? 0x14U : STOCK_P_REG);
    uint32_t rc = fs_write_p_atomic(stock_p, 1U);
    if (rc == FS_WR_OK) {
        FS_SNAP->valid = 0U;
        s->cur_p = 0xFFU;
        if (s->dirty_p == 2U) s->flags &= (uint8_t)~FS_FLAG_FAULT_LATCH;
        s->dirty_p = 0U;
        s->restore_pending = 0U;
        s->fault_cnt = 0U;
        s->flags &= (uint8_t)~FS_FLAG_RESTORE_PENDING;
    } else if (rc == FS_WR_FAULT) {
        fs_note_fault(s);
        s->flags |= FS_FLAG_RESTORE_PENDING;
    }
}

__attribute__((section(".text.pll")))
static int32_t fs_clamp64k(int32_t v) {
    return (v > 65536) ? 65536 : ((v < -65536) ? -65536 : v);
}

__attribute__((section(".text.pll"), noinline))
static uint32_t fs_step_pll(fs_state_t *s, uint32_t t_read, uint16_t slot, uint8_t shift_pack, uint8_t ft, uint32_t t_edge) {
    if ((uint8_t)(ft - 25U) > 225U) ft = 50U;
    uint8_t shift = shift_pack & 0x0FU;
    uint8_t d2 = shift_pack >> 4;
    uint8_t phold_thr = (uint8_t)(80U >> shift);
    int32_t up_q16 = 0;

    uint32_t missing = (t_edge == UINT32_MAX);
    if (s->flags & FS_FLAG_IDLE_HOLD) {
        if (missing) s->lock_streak = 0U;
        else if (++s->lock_streak == 4U) {
            s->flags &= (uint8_t)~FS_FLAG_IDLE_HOLD;
            s->lock_streak = 0U;
            fs_clear_window(s);
        }
        return 0U;
    }
    unsigned pos = s->cursor;
    uint8_t *byte = &s->misses[pos >> 3];
    uint8_t bit = 1U << (pos & 7U);
    if (++pos >= phold_thr) pos = 0U;
    s->cursor = (uint8_t)pos;
    if (!!(*byte & bit) != missing) {
        *byte ^= bit;
        s->lost += missing ? 1 : -1;
    }
    if (s->lost >= phold_thr / 2U) {
        s->flags = (s->flags & ~FS_FLAG_LOCKED) | FS_FLAG_IDLE_HOLD;
        s->lock_streak = 0U;
        return 0U;
    }
    if (missing) {
        if (++s->no_edge_cnt >= 4U) {
            s->lock_streak = 0U;
            s->flags &= (uint8_t)~FS_FLAG_LOCKED;
        }
    } else {
        s->last_edge_us = (uint16_t)t_edge;
        s->no_edge_cnt = 0U;

        int32_t edge = (int32_t)t_edge;
        if (edge > (int32_t)t_read + 16 && edge <= (int32_t)slot + 8) {
            edge -= (int32_t)slot;
        }

        int32_t max_tgt = (int32_t)ft - 12;
        int32_t tgt = (int32_t)s->target_margin;
        if (tgt > max_tgt) tgt = max_tgt;

        int32_t err = (int32_t)t_read - edge - tgt;
        int32_t ft_i = (int32_t)ft;
        int32_t half_ft = ft_i >> 1;
        if (err > half_ft || err < -half_ft) {
            err %= ft_i;
            if (err > half_ft) err -= ft_i;
            else if (err < -half_ft) err += ft_i;
        }

        int32_t abs_err = (err < 0) ? -err : err;
        int32_t lock_thr = d2 ? 8 : 5;
        int32_t jump_thr = (ft_i * 3) >> 3;
        if (jump_thr < 16) jump_thr = 16;

        if ((s->flags & FS_FLAG_LOCKED) && abs_err > jump_thr && !s->ojump) {
            s->ojump = 1U;
            return 0U;
        }
        s->ojump = 0U;
        s->last_err_us = (int16_t)err;

        if (err < s->min_err_us) s->min_err_us = (int16_t)err;
        if (err > s->max_err_us) s->max_err_us = (int16_t)err;

        if (abs_err <= lock_thr) {
            uint8_t ls = s->lock_streak;
            if (ls < 255U) s->lock_streak = ++ls;
            if (ls >= 8U) s->flags |= FS_FLAG_LOCKED;
        } else {
            s->lock_streak = 0U;
            s->flags &= (uint8_t)~FS_FLAG_LOCKED;
        }

        uint32_t locked = s->flags & FS_FLAG_LOCKED;
        if (abs_err > (int32_t)(d2 + 1U)) {
            s->r_q16 = fs_clamp64k(s->r_q16 + ((err * ((locked ? 12 : 48) << shift)) >> d2));
            up_q16 = (err * ((locked ? (d2 ? 320 : 1280) : 3200) << shift)) >> d2;
        }
        s->ravg_q16 += (s->r_q16 - s->ravg_q16) >> (4U + d2);
    }

    int32_t u_q16 = ((s->flags & FS_FLAG_LOCKED) ? s->ravg_q16 : s->r_q16) + up_q16;
    int32_t dp = 0;
    int32_t acc = s->acc_q16 + u_q16;
    if (acc >= 32768) { dp = 1; acc -= 65536; }
    else if (acc <= -32768) { dp = -1; acc += 65536; }
    s->acc_q16 = fs_clamp64k(acc);

    int32_t p_new = (int32_t)s->p_nom + dp;
    if (p_new < (int32_t)s->p_min) p_new = (int32_t)s->p_min;
    if (p_new > (int32_t)s->p_max) p_new = (int32_t)s->p_max;
    s->want_p = (uint8_t)p_new;
    return 1U;
}

__attribute__((section(".text.cmd")))
static uint8_t fs_calc_ft_us(uint8_t p_nom, uint32_t d2) {
    uint32_t sh = 2U - d2;
    uint32_t ft = ((uint32_t)p_nom * 5U + sh) >> sh;
    return (uint8_t)(ft < 25U ? 25U : (ft > 250U ? 250U : ft));
}

/* ---- .text.hot (SLOT_MAIN) ---- */
__attribute__((section(".text.hot.entry"), noinline, used))
void fs_post_burst_hook(void) {
    fs_state_t *s = FS;
    __asm__ volatile ("" : "+r"(s));
    uint32_t valid = (s->magic1 == FS_MAGIC1 && s->magic2 == FS_MAGIC2) ? 1U : 0U;

    if (valid && s->bank_unknown) {
        if (s->busy) return;
        s->busy = 1U;
        if (fs_recover_bank0_atomic() == FS_WR_FAULT) {
            fs_note_fault(s);
        }
        s->busy = 0U;
        if (s->bank_unknown) {
            s->flags |= FS_FLAG_RESTORE_PENDING;
            return;
        }
    }

    uint32_t t_read = 0U, captured = UINT32_MAX;
    if (valid && (s->flags & FS_FLAG_ENABLE)) {
        t_read = fs_t4_now();
        if (STK_POLL_INTERVAL == 1U && t_read >= 65U && (uint32_t)(t_read - 255U) >= 40U && !fs_is_safe_window()) {
            valid = 0U;
        } else if (GPIOTE_EVENTS_IN0) {
            captured = TIMER4_CC1;
            GPIOTE_EVENTS_IN0 = 0U;
        }
    }
    CALL_MOTION_BURST_POLL();

    if (!valid || s->busy) return;
    s->busy = 1U;
    __asm__ volatile ("" ::: "memory");

    if (s->restore_pending) {
        fs_stop_loop(s);
        fs_run_restore_step(s);
        goto out;
    }

    if (!(s->flags & FS_FLAG_ENABLE) || (s->flags & FS_FLAG_FAULT_LATCH)) {
        fs_hw_arm(s, 0U);
        goto out;
    }

    uint16_t rate = STK_POLL_INTERVAL;
    uint16_t min_rate = (s->flags & FS_FLAG_ALLOW_8K) ? 1U : 2U;
    if (STK_TRANSPORT_MODE != 1U || STK_RF_STATE < 3U || rate < min_rate || rate > 8U) {
        fs_stop_loop(s);
        fs_run_restore_step(s);
        goto out;
    }

    uint8_t mode = STK_SENSOR_MODE;
    uint32_t d2 = fs_is_d2_mode(mode);
    uint32_t rearmed = fs_hw_arm(s, 1U);
    if (s->active_rate != rate || s->active_mode != mode || rearmed) {
        uint8_t prev_mode = s->active_mode;
        s->active_rate = (uint8_t)rate;
        captured = UINT32_MAX;
        s->active_mode = mode;
        s->cur_p = 0xFFU;
        fs_reset_stats(s, 0U);
        if (!(s->flags & FS_FLAG_MANUAL_P)) {
            uint8_t p_d1 = (rate >= 8U) ? 200U : (rate >= 4U ? 100U : (rate >= 2U ? 40U : 50U));
            s->ft_us = fs_calc_ft_us(p_d1, 0U);
            s->p_nom = d2 ? (uint8_t)(p_d1 >> 1) : p_d1;
            fs_update_p_bounds(s);
        } else if (prev_mode != 0xFFU && fs_is_d2_mode(prev_mode) != d2) {
            s->ft_us = fs_calc_ft_us(s->p_nom, d2);
        }
    }

    uint16_t slot = fs_cur_slot();
    s->last_read_us = (uint16_t)t_read;

    uint8_t shift = ((rate >= 8U) ? 2U : (rate >= 4U ? 1U : 0U)) | (uint8_t)(d2 << 4);
    uint8_t ft = s->ft_us;

    if (fs_step_pll(s, t_read, slot, shift, ft, captured) && s->want_p != s->cur_p) {
        if (fs_is_safe_window()) {
            uint32_t rc = fs_write_p_atomic(s->want_p, 0U);
            if (rc == FS_WR_OK) {
                s->cur_p = s->want_p;
                s->fault_cnt = 0U;
                s->adjust_cnt++;
            } else if (rc == FS_WR_FAULT) {
                fs_note_fault(s);
            }
        }
    }

out:
    __asm__ volatile ("" ::: "memory");
    s->busy = 0U;
}

/* ---- .text.cmd (SLOT_MAIN) ---- */
__attribute__((section(".text.cmd.entry"), noinline, used))
uint32_t fs_cmd_handler(uint8_t *args) {
    fs_state_t *s = FS;
    uint8_t op = args[0];
    uint32_t try_sync_restore = 0U;

    uint32_t pm = fs_irq_save();
    if (s->magic1 != FS_MAGIC1 || s->magic2 != FS_MAGIC2) {
        fs_init_defaults(s);
    }

    if (op == 0x10U) {
        uint8_t req_flags = args[1];
        uint8_t old_flags = s->flags;
        uint16_t cur_rate = STK_POLL_INTERVAL;
        uint8_t cur_mode = STK_SENSOR_MODE;

        uint8_t need_rst = s->dirty_p | s->restore_pending | s->bank_unknown;
        if (req_flags & (1U << 2)) {
            fs_reset_stats(s, 1U);
            if (need_rst) {
                s->dirty_p = 2U;
                s->restore_pending = 1U;
                try_sync_restore = 1U;
            } else {
                s->flags &= (uint8_t)~FS_FLAG_FAULT_LATCH;
            }
        }
        if ((uint8_t)(args[2] - 6U) <= 54U) s->target_margin = args[2];
        if ((uint8_t)(args[5] - 1U) <= 19U) s->p_span = args[5];
        if ((uint8_t)(args[3] - 16U) <= 224U) {
            s->p_nom = args[3];
            s->flags |= FS_FLAG_MANUAL_P;
            s->cur_p = 0xFFU;
            if (args[4] == 0U) {
                s->ft_us = fs_calc_ft_us(args[3], fs_is_d2_mode(cur_mode));
            }
        } else if (req_flags & (1U << 3)) {
            s->flags &= (uint8_t)~FS_FLAG_MANUAL_P;
            s->active_rate = 0U;
        }
        fs_update_p_bounds(s);
        if ((uint8_t)(args[4] - 25U) <= 225U) s->ft_us = args[4];

        s->flags = (uint8_t)((s->flags & ~FS_FLAG_ALLOW_8K) | (req_flags & FS_FLAG_ALLOW_8K));
        if (!(req_flags & FS_FLAG_ALLOW_8K) && (old_flags & FS_FLAG_ALLOW_8K) && (s->active_rate == 1U || cur_rate == 1U)) {
            fs_stop_loop(s);
            try_sync_restore = 1U;
        }

        if (!(req_flags & FS_FLAG_ENABLE)) {
            if ((old_flags & FS_FLAG_ENABLE) || need_rst) s->dirty_p = (req_flags & 4U) ? 2U : 1U;
            s->flags &= (uint8_t)~FS_FLAG_ENABLE;
            fs_stop_loop(s);
            try_sync_restore = 1U;
        }
        uint32_t do_restore = 0U;
        if (try_sync_restore && !s->busy) {
            s->busy = 1U;
            do_restore = 1U;
        }
        fs_irq_restore(pm);

        if (do_restore) fs_run_restore_step(s);

        pm = fs_irq_save();
        if (do_restore) s->busy = 0U;
        if (!fs_sync_pending_flag()) {
            if (req_flags & (1U << 2)) s->flags &= (uint8_t)~FS_FLAG_FAULT_LATCH;
            if ((req_flags & FS_FLAG_ENABLE) && !(s->flags & FS_FLAG_FAULT_LATCH)) {
                s->flags |= FS_FLAG_ENABLE;
            }
        }
        typedef uint32_t __attribute__((aligned(1), may_alias)) u32_ua;
        *(u32_ua *)&args[1] = *(const u32_ua *)&s->flags;
        goto ok_ret;
    }

    if (op == 0x11U) {
        typedef uint16_t __attribute__((aligned(1), may_alias)) u16_ua;
        typedef uint32_t __attribute__((aligned(1), may_alias)) u32_ua;
        fs_sync_pending_flag();
        uint16_t p2p = (s->max_err_us >= s->min_err_us) ? (uint16_t)(s->max_err_us - s->min_err_us) : 0U;
        *(u16_ua *)&args[1]  = *(const u16_ua *)&s->flags;
        args[3]              = s->lock_streak;
        *(u16_ua *)&args[4]  = *(const u16_ua *)&s->cur_p;
        *(u16_ua *)&args[6]  = (uint16_t)s->last_err_us;
        *(u16_ua *)&args[8]  = p2p;
        *(u32_ua *)&args[10] = *(const u32_ua *)&s->adjust_cnt;
        *(u16_ua *)&args[14] = fs_cur_slot();
        *(u32_ua *)&args[16] = *(const u32_ua *)&s->last_edge_us;
        *(u16_ua *)&args[20] = *(const u16_ua *)&s->p_nom;
        *(u16_ua *)&args[22] = *(const u16_ua *)&s->active_rate;
        args[24]             = s->active_mode;
        goto ok_ret;
    }

    if (op == 0x12U) {
        typedef uint32_t __attribute__((aligned(1), may_alias)) u32_ua;
        *(u32_ua *)&s->min_err_us = 0x80007FFFU;
        *(u32_ua *)&s->adjust_cnt = 0U;
        goto ok_ret;
    }

    fs_irq_restore(pm);
    return 5U;

ok_ret:
    args[0] = 0xAAU;
    fs_irq_restore(pm);
    return 2U;
}

/* ---- 0B:86 Unified Persistent Livehook + Frame Sync Router ---- */
__attribute__((section(".text.aux"), noinline, used))
void dav3_0b86_overlay(void) {
    volatile uint8_t *pkt = PKT_BUF;
    if (pkt[6] != 0x0BU || pkt[7] != 0x86U) {
        STOCK_0B_HANDLER();
        return;
    }

    uint8_t op = pkt[8];
    if (op >= 0x10U) {
        uint32_t st = fs_cmd_handler((uint8_t *)&pkt[8]);
        if (st != 2U) pkt[0] = (uint8_t)st;
        return;
    }

    uint8_t data_size = pkt[5];
    uint8_t bank = pkt[9];
    uint8_t reg  = pkt[10];
    uint8_t val  = pkt[11];

    if (data_size != 4U || op < 1U || op > 4U) {
        pkt[0] = 5U;
        return;
    }

    volatile uint32_t *ram = PERSIST_RAM_BASE;
    uint32_t valid = (ram[0] == PERSIST_MAGIC1 && ram[1] == PERSIST_MAGIC2 && ram[2] <= PERSIST_MAX);
    uint32_t cnt = valid ? ram[2] : 0U;

    if (op == 3U || op == 4U) {
        if (op == 3U) {
            ram[0] = PERSIST_MAGIC1;
            ram[1] = PERSIST_MAGIC2;
            ram[2] = 0U;
            cnt = 0U;
        }
        bank = 0U;
        reg = 0U;
        val = (uint8_t)cnt;
        goto reply_ok;
    }

    if (bank > 0x18U || reg >= 0x7FU || (op == 2U && val != 0U)) {
        pkt[0] = 5U;
        return;
    }

    if (*STK_SPI_BUSY_ADDR != 0U) {
        pkt[0] = 3U;
        pkt[8] = 0xBBU;
        return;
    }

    uint32_t key = ((uint32_t)bank << 16) | ((uint32_t)reg << 8);
    uint32_t slot = cnt;
    if (op == 1U) {
        for (uint32_t i = 0U; i < cnt; i++) {
            if ((ram[3U + i] & 0xFFFF00U) == key) {
                slot = i;
                break;
            }
        }
        if (slot >= PERSIST_MAX) {
            pkt[0] = 3U;
            pkt[8] = 0xEEU;
            return;
        }
    }

    if (bank != 0U) STOCK_SPI_WRITE(0x7FU, bank);
    if (op == 1U) STOCK_SPI_WRITE(reg, val);
    uint8_t got = (uint8_t)STOCK_SPI_READ(reg);
    if (bank != 0U) STOCK_SPI_WRITE(0x7FU, 0U);

    if (op == 1U) {
        ram[0] = PERSIST_MAGIC1;
        ram[1] = PERSIST_MAGIC2;
        ram[3U + slot] = key | (uint32_t)val;
        if (slot == cnt) ram[2] = cnt + 1U;
    }
    val = got;
reply_ok:
    pkt[8] = 0xAAU;
    pkt[9] = bank;
    pkt[10] = reg;
    pkt[11] = val;
}
