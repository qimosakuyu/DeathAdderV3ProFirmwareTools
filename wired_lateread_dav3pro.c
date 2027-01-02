/*
 * Razer DeathAdder V3 Pro (00B7/00B6, nRF52840, PAW3950, v2.02.00_r2)
 * Tail-Region Wired USB 1 kHz SOF Adaptive Late-Read Engine (0x20025000+)
 *
 * Capstone/binary-verified stock wired path (STK_TRANSPORT_MODE == 3):
 *   - 0x2001A74C sets wired TIMER3 CC0=700 us (0x2BC), CC1=740 us (0x2E4), CC2=500 us (0x1F4)
 *   - TIMER3.CC[1] (740 us) -> SWI5 -> 0x2001D5C2 -> motion_burst_poll (0x200220A0) -> HID EPIN[1]
 *
 * Zero edits to framesync_dav3pro.c or framesync_dav3pro.ld:
 *   - 0x2001D5C2 -> BL wl_wired_burst_hook
 *       * Wireless (STK_TRANSPORT_MODE != 3 || STK_RF_STATE >= 3):
 *           disarms wired PPI/TIMER0 if armed, tail-calls fs_post_burst_hook.
 *       * Wired (STK_TRANSPORT_MODE == 3 && STK_RF_STATE < 3):
 *           calls motion_burst_poll immediately, then runs hardware-PPI adaptive
 *           SOF late-read (PPI CH9/10/11 -> TIMER0 CC0/1/2) tuning TIMER3.CC[1].
 *   - 0x2001F5C8 -> BL wl_0b86_router
 *       * Intercepts 0B:86 op 0x13 (config), 0x14 (telemetry), 0x15 (reset).
 *       * All other packets tail-call dav3_0b86_overlay untouched.
 */

#include <stdint.h>

#ifndef FN_FS_BURST_HOOK
#error "FN_FS_BURST_HOOK must be defined at compile time"
#endif
#ifndef FN_DAV3_0B86
#error "FN_DAV3_0B86 must be defined at compile time"
#endif

/* ---- nRF52840 Hardware MMIO (Nordic nRF52840 PS v1.11 verified) ---- */
#define TIMER0_TASKS_START      (*(volatile uint32_t *)0x40008000U)
#define TIMER0_TASKS_STOP       (*(volatile uint32_t *)0x40008004U)
#define TIMER0_TASKS_CLEAR      (*(volatile uint32_t *)0x4000800CU)
#define TIMER0_CAPTURE0         (*(volatile uint32_t *)0x40008040U)
#define TIMER0_CAPTURE1         (*(volatile uint32_t *)0x40008044U)
#define TIMER0_CAPTURE2         (*(volatile uint32_t *)0x40008048U)
#define TIMER0_SHORTS           (*(volatile uint32_t *)0x40008200U)
#define TIMER0_INTENCLR         (*(volatile uint32_t *)0x40008308U)
#define TIMER0_MODE             (*(volatile uint32_t *)0x40008504U)
#define TIMER0_BITMODE          (*(volatile uint32_t *)0x40008508U)
#define TIMER0_PRESCALER        (*(volatile uint32_t *)0x40008510U)
#define TIMER0_CC0              (*(volatile uint32_t *)0x40008540U)
#define TIMER0_CC1              (*(volatile uint32_t *)0x40008544U)
#define TIMER0_CC2              (*(volatile uint32_t *)0x40008548U)

#define TIMER3_CC1              (*(volatile uint32_t *)0x4001A544U)

#define PPI_CHEN                (*(volatile uint32_t *)0x4001F500U)
#define PPI_CHENSET             (*(volatile uint32_t *)0x4001F504U)
#define PPI_CHENCLR             (*(volatile uint32_t *)0x4001F508U)
#define PPI_CH9_EEP             (*(volatile uint32_t *)0x4001F558U)
#define PPI_CH9_TEP             (*(volatile uint32_t *)0x4001F55CU)
#define PPI_CH10_EEP            (*(volatile uint32_t *)0x4001F560U)
#define PPI_CH10_TEP            (*(volatile uint32_t *)0x4001F564U)
#define PPI_CH11_EEP            (*(volatile uint32_t *)0x4001F568U)
#define PPI_CH11_TEP            (*(volatile uint32_t *)0x4001F56CU)
#define PPI_WL_MASK             ((1U << 9) | (1U << 10) | (1U << 11))

#define USBD_EVENTS_ENDEPIN1    (*(volatile uint32_t *)0x4002710CU)
#define USBD_EVENTS_SOF         (*(volatile uint32_t *)0x40027154U)
#define USBD_EVENTS_EPDATA      (*(volatile uint32_t *)0x40027160U)
#define USBD_ENABLE             (*(volatile uint32_t *)0x40027500U)
#define USBD_LOWPOWER           (*(volatile uint32_t *)0x4002752CU)

/* ---- Stock DeathAdder V3 Pro (v2.02.00_r2) SRAM & Functions ---- */
#define STK_TRANSPORT_MODE      (*(volatile uint8_t  *)0x20000050U) /* 1=2.4G wireless, 3=wired */
#define PKT_BUF                 ((volatile uint8_t   *)0x20000594U)
#define STK_RF_STATE            (*(volatile uint32_t *)0x20001F38U) /* 0=wired/idle, >=3 connected */

typedef void (*fn_void_t)(void);
#define CALL_MOTION_BURST_POLL() ((fn_void_t)0x200220A1U)()
#define CALL_FS_BURST_HOOK()     ((fn_void_t)((uint32_t)(FN_FS_BURST_HOOK) | 1U))()
#define CALL_DAV3_0B86()         ((fn_void_t)((uint32_t)(FN_DAV3_0B86) | 1U))()

/* ---- Wired Late-Read State @ 0x2003FF90 (48 B, above FS_SNAP 0x2003FF80..84) ---- */
#define WL_STATE_VA             0x2003FF90U
#define WL_MAGIC1               0x574C5231U /* "WLR1" */
#define WL_MAGIC2               0xA8B3ACCEU /* ~WL_MAGIC1 */

#define WL_FLAG_ENABLE          (1U << 0)
#define WL_FLAG_HW_ARMED        (1U << 1)
#define WL_FLAG_LOCKED          (1U << 2)
#define WL_FLAG_MANUAL          (1U << 3)

#define WL_STOCK_CC1_US         740U        /* Verified @ 0x2001A76A: mov.w r3, #0x2e4 */
#define WL_MIN_DELAY_HARD       100U
#define WL_MAX_DELAY_HARD       920U

typedef struct {
    uint32_t magic1;            /* +0x00 */
    uint32_t magic2;            /* +0x04 */
    uint8_t  flags;             /* +0x08 */
    uint8_t  step_down_us;      /* +0x09 */
    uint8_t  step_up_us;        /* +0x0A */
    uint8_t  margin_us;         /* +0x0B */
    uint16_t delay_us;          /* +0x0C */
    uint16_t min_delay_us;      /* +0x0E */
    uint16_t max_delay_us;      /* +0x10 */
    uint16_t streak_target;     /* +0x12 */
    uint16_t on_time_streak;    /* +0x14 */
    uint16_t last_load_rel_us;  /* +0x16 */
    uint16_t last_wait_us;      /* +0x18 */
    uint16_t min_wait_us;       /* +0x1A */
    uint16_t max_wait_us;       /* +0x1C */
    uint16_t miss_cnt;          /* +0x1E */
    uint32_t hit_cnt;           /* +0x20 */
    uint32_t prev_t_sof;        /* +0x24 */
    uint32_t prev_t_load;       /* +0x28 */
    uint32_t prev_t_ack;        /* +0x2C */
} wl_state_t;

_Static_assert(sizeof(wl_state_t) == 48U, "wl_state_t must be 48 bytes");
#define WL ((wl_state_t *)WL_STATE_VA)

static inline uint32_t wl_irq_save(void) {
    uint32_t primask;
    __asm__ volatile ("mrs %0, primask\ncpsid i\n" : "=r"(primask) :: "memory");
    return primask;
}

static inline void wl_irq_restore(uint32_t primask) {
    __asm__ volatile ("msr primask, %0\n" :: "r"(primask) : "memory");
}

__attribute__((section(".text.wl"), noinline))
static uint32_t wl_hw_arm(wl_state_t *w, uint32_t arm) {
    uint32_t armed = (w->flags & WL_FLAG_HW_ARMED) ? 1U : 0U;
    if (arm) {
        if (!armed || ((PPI_CHEN & PPI_WL_MASK) != PPI_WL_MASK)) {
            PPI_CHENCLR = PPI_WL_MASK;
            TIMER0_TASKS_STOP = 1U;
            TIMER0_INTENCLR = 0x003F0000U;
            TIMER0_SHORTS = 0U;
            TIMER0_MODE = 0U;
            TIMER0_BITMODE = 3U;
            TIMER0_PRESCALER = 4U;
            TIMER0_TASKS_CLEAR = 1U;
            TIMER0_TASKS_START = 1U;
            PPI_CH9_EEP  = (uint32_t)&USBD_EVENTS_SOF;
            PPI_CH9_TEP  = (uint32_t)&TIMER0_CAPTURE0;
            PPI_CH10_EEP = (uint32_t)&USBD_EVENTS_ENDEPIN1;
            PPI_CH10_TEP = (uint32_t)&TIMER0_CAPTURE1;
            PPI_CH11_EEP = (uint32_t)&USBD_EVENTS_EPDATA;
            PPI_CH11_TEP = (uint32_t)&TIMER0_CAPTURE2;
            PPI_CHENSET = PPI_WL_MASK;
            w->flags |= WL_FLAG_HW_ARMED;
            return 1U;
        }
        return 0U;
    }
    if (armed || (PPI_CHEN & PPI_WL_MASK)) {
        PPI_CHENCLR = PPI_WL_MASK;
        TIMER0_TASKS_STOP = 1U;
        TIMER0_TASKS_CLEAR = 1U;
        TIMER3_CC1 = WL_STOCK_CC1_US;
        w->flags &= (uint8_t)~(WL_FLAG_HW_ARMED | WL_FLAG_LOCKED);
    }
    return 0U;
}

__attribute__((section(".text.wl.entry"), noinline, used))
void wl_wired_burst_hook(void) {
    wl_state_t *w = WL;
    __asm__ volatile ("" : "+r"(w));
    uint32_t valid = (w->magic1 == WL_MAGIC1 && w->magic2 == WL_MAGIC2) ? 1U : 0U;

    if (STK_TRANSPORT_MODE != 3U || STK_RF_STATE >= 3U) {
        if (valid) {
            wl_hw_arm(w, 0U);
        }
        CALL_FS_BURST_HOOK();
        return;
    }

    CALL_MOTION_BURST_POLL();

    if (!valid) {
        return;
    }
    if (!(w->flags & WL_FLAG_ENABLE)) {
        wl_hw_arm(w, 0U);
        return;
    }
    if (!(USBD_ENABLE & 1U) || (USBD_LOWPOWER & 1U)) {
        return;
    }

    if (wl_hw_arm(w, 1U)) {
        w->prev_t_sof = TIMER0_CC0;
        w->prev_t_load = TIMER0_CC1;
        w->prev_t_ack = TIMER0_CC2;
        uint32_t d0 = w->delay_us;
        if (d0 < WL_MIN_DELAY_HARD) d0 = WL_MIN_DELAY_HARD;
        if (d0 > WL_MAX_DELAY_HARD) d0 = WL_MAX_DELAY_HARD;
        TIMER3_CC1 = d0;
        return;
    }

    uint32_t t_sof = TIMER0_CC0;
    uint32_t t_load = TIMER0_CC1;
    uint32_t t_ack = TIMER0_CC2;
    uint32_t sof_dt = t_sof - w->prev_t_sof;

    if (t_sof != w->prev_t_sof) {
        if (sof_dt >= 850U && sof_dt <= 1150U) {
            if (t_load != w->prev_t_load) {
                uint32_t load_rel = t_load - w->prev_t_sof;
                uint32_t late_after_sof = ((int32_t)(t_load - t_sof) >= 0) ? 1U : 0U;
                uint32_t too_close = (load_rel + (uint32_t)w->margin_us > sof_dt) ? 1U : 0U;
                w->last_load_rel_us = (load_rel > 0xFFFFU) ? 0xFFFFU : (uint16_t)load_rel;

                if (t_ack != w->prev_t_ack) {
                    int32_t wt = (int32_t)(t_ack - t_load);
                    if (wt >= 0 && wt <= 2000) {
                        uint16_t wu = (uint16_t)wt;
                        w->last_wait_us = wu;
                        if (wu < w->min_wait_us) w->min_wait_us = wu;
                        if (wu > w->max_wait_us) w->max_wait_us = wu;
                    }
                    w->prev_t_ack = t_ack;
                }

                if (!(w->flags & WL_FLAG_MANUAL)) {
                    if (late_after_sof || too_close) {
                        w->miss_cnt++;
                        w->on_time_streak = 0U;
                        w->flags &= (uint8_t)~WL_FLAG_LOCKED;
                        uint32_t d = w->delay_us;
                        uint32_t floor_d = w->min_delay_us;
                        d = (d > floor_d + w->step_down_us) ? (d - w->step_down_us) : floor_d;
                        w->delay_us = (uint16_t)d;
                    } else {
                        w->hit_cnt++;
                        uint16_t st = (uint16_t)(w->on_time_streak + 1U);
                        if (st >= w->streak_target) {
                            w->flags |= WL_FLAG_LOCKED;
                            uint32_t d = (uint32_t)w->delay_us + w->step_up_us;
                            if (d > w->max_delay_us) d = w->max_delay_us;
                            w->delay_us = (uint16_t)d;
                            st = 0U;
                        }
                        w->on_time_streak = st;
                    }
                }
                w->prev_t_load = t_load;
            }
            w->prev_t_sof = t_sof;
        } else {
            w->prev_t_sof = t_sof;
            w->prev_t_load = t_load;
            w->prev_t_ack = t_ack;
        }
    }

    uint32_t d_apply = w->delay_us;
    if (d_apply < WL_MIN_DELAY_HARD) d_apply = WL_MIN_DELAY_HARD;
    if (d_apply > WL_MAX_DELAY_HARD) d_apply = WL_MAX_DELAY_HARD;
    TIMER3_CC1 = d_apply;
}

__attribute__((section(".text.wlcmd"), noinline))
static void wl_init_defaults(wl_state_t *w) {
    uint32_t *p = (uint32_t *)w;
    for (uint32_t i = sizeof(wl_state_t) / 4U; i; ) {
        p[--i] = 0U;
    }
    w->magic1 = WL_MAGIC1;
    w->magic2 = WL_MAGIC2;
    w->step_down_us = 10U;
    w->step_up_us = 5U;
    w->margin_us = 40U;
    w->delay_us = WL_STOCK_CC1_US;
    w->min_delay_us = 500U;
    w->max_delay_us = 900U;
    w->streak_target = 100U;
    w->last_wait_us = 0xFFFFU;
    w->min_wait_us = 0xFFFFU;
}

__attribute__((section(".text.wlcmd"), noinline, used))
uint32_t wl_cmd_handler(uint8_t *args) {
    typedef uint16_t __attribute__((aligned(1), may_alias)) u16_ua;
    typedef uint32_t __attribute__((aligned(1), may_alias)) u32_ua;
    uint32_t pm = wl_irq_save();
    wl_state_t *w = WL;
    uint8_t op = args[0];

    if (w->magic1 != WL_MAGIC1 || w->magic2 != WL_MAGIC2) {
        wl_init_defaults(w);
    }

    if (op == 0x13U) {
        uint8_t req_flags = args[1];
        if (req_flags & (1U << 2)) {
            w->on_time_streak = 0U;
            w->miss_cnt = 0U;
            w->hit_cnt = 0U;
            w->last_wait_us = 0xFFFFU;
            w->min_wait_us = 0xFFFFU;
            w->max_wait_us = 0U;
            w->flags &= (uint8_t)~WL_FLAG_LOCKED;
        }
        uint16_t req_max = *(const u16_ua *)&args[4];
        if (req_max >= WL_MIN_DELAY_HARD && req_max <= WL_MAX_DELAY_HARD) {
            w->max_delay_us = req_max;
        }
        uint16_t req_min = *(const u16_ua *)&args[6];
        if (req_min >= WL_MIN_DELAY_HARD && req_min <= w->max_delay_us) {
            w->min_delay_us = req_min;
        }
        uint16_t req_d = *(const u16_ua *)&args[2];
        if (req_d >= WL_MIN_DELAY_HARD && req_d <= WL_MAX_DELAY_HARD) {
            w->delay_us = req_d;
        }
        if (w->delay_us < w->min_delay_us) w->delay_us = w->min_delay_us;
        if (w->delay_us > w->max_delay_us) w->delay_us = w->max_delay_us;

        if (args[8] >= 10U && args[8] <= 200U) w->margin_us = args[8];
        if (args[9] >= 1U && args[9] <= 50U) w->step_down_us = args[9];
        if (args[10] >= 1U && args[10] <= 20U) w->step_up_us = args[10];
        if (args[11] >= 10U && args[11] <= 250U) w->streak_target = args[11];

        w->flags = (uint8_t)((w->flags & ~(WL_FLAG_ENABLE | WL_FLAG_MANUAL)) |
                             (req_flags & (WL_FLAG_ENABLE | WL_FLAG_MANUAL)));
        if (!(w->flags & WL_FLAG_ENABLE)) {
            wl_hw_arm(w, 0U);
        }
        args[1] = w->flags;
        *(u16_ua *)&args[2] = w->delay_us;
        *(u16_ua *)&args[4] = w->max_delay_us;
        *(u16_ua *)&args[6] = w->min_delay_us;
        args[0] = 0xAAU;
        wl_irq_restore(pm);
        return 2U;
    }

    if (op == 0x14U) {
        args[1] = w->flags;
        *(u16_ua *)&args[2]  = w->delay_us;
        *(u16_ua *)&args[4]  = w->last_load_rel_us;
        *(u16_ua *)&args[6]  = w->last_wait_us;
        *(u16_ua *)&args[8]  = w->min_wait_us;
        *(u16_ua *)&args[10] = w->max_wait_us;
        *(u16_ua *)&args[12] = w->miss_cnt;
        *(u32_ua *)&args[14] = w->hit_cnt;
        *(u16_ua *)&args[18] = w->on_time_streak;
        *(u16_ua *)&args[20] = w->min_delay_us;
        *(u16_ua *)&args[22] = w->max_delay_us;
        args[0] = 0xAAU;
        wl_irq_restore(pm);
        return 2U;
    }

    if (op == 0x15U) {
        w->on_time_streak = 0U;
        w->miss_cnt = 0U;
        w->hit_cnt = 0U;
        w->last_wait_us = 0xFFFFU;
        w->min_wait_us = 0xFFFFU;
        w->max_wait_us = 0U;
        args[0] = 0xAAU;
        wl_irq_restore(pm);
        return 2U;
    }

    wl_irq_restore(pm);
    return 5U;
}

__attribute__((section(".text.wlcmd.entry"), noinline, used))
void wl_0b86_router(void) {
    volatile uint8_t *pkt = PKT_BUF;
    if (pkt[6] == 0x0BU && pkt[7] == 0x86U && pkt[8] >= 0x13U && pkt[8] <= 0x15U) {
        uint32_t st = wl_cmd_handler((uint8_t *)&pkt[8]);
        if (st != 2U) {
            pkt[0] = (uint8_t)st;
        }
        return;
    }
    CALL_DAV3_0B86();
}
