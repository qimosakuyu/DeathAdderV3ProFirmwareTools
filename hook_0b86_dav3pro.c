/* DeathAdder V3 Pro (00B6, v2.02.00_r2 Dev2) 0B:86 persistent dispatcher for compacted M0 cave.
 * Mirrors Viper V3 Pro v1.16.00 r4 / Viper V2 Pro v2.99.00 protocol:
 *   op=1 WRITE: SPI write + readback + auto-upsert into 16-slot double-magic RAM table (0xEE if full)
 *   op=2 READ:  SPI read (never persisted)
 *   op=3 CLEAR: clear persistent RAM override table
 *   op=4 QUERY: return persistent override count in p[11]
 *   SPI_BUSY != 0 -> status=3, p[8]=0xBB (0 SPI transfers)
 * Offline Unicorn simulation only. No hardware/flashing claims.
 */
#include <stdint.h>

#define PKT_BUF          ((volatile uint8_t *)0x20000594u)
#define SPI_BUSY         (*(volatile uint8_t *)0x20000316u)
#define PERSIST_RAM_BASE ((volatile uint32_t *)0x2003F000u)
#define PERSIST_MAGIC1   0x44335032u /* "D3P2" */
#define PERSIST_MAGIC2   0xBBCCAFCDu /* ~PERSIST_MAGIC1 */
#define PERSIST_MAX      16u

typedef uint32_t (*spi_read_fn)(uint32_t reg);
typedef void (*spi_write_fn)(uint32_t reg, uint32_t val);
typedef void (*stock_0b_fn)(void);

#define STOCK_0B_HANDLER ((stock_0b_fn)0x2001F8F1u)
#define STOCK_SPI_READ   ((spi_read_fn)0x20022175u)
#define STOCK_SPI_WRITE  ((spi_write_fn)0x200221DDu)

void overlay(void) {
    volatile uint8_t *p = PKT_BUF;
    if (p[6] != 0x0Bu || p[7] != 0x86u) {
        STOCK_0B_HANDLER();
        return;
    }

    uint8_t op   = p[8];
    if (op == 0x1Fu && p[5] >= 17u) {
        const uint8_t *t;
        __asm__("mov %0, pc\n\t.short 0xE007\n\t.byte 0x09,0x03,0x5B,0x19,0x2B,0x33,0x37,0x35,0x29,0x3B,0x31,0x2F,0x23,0x2F,0xAD,0x12" : "=l"(t));
        p[8] = 0xAAu;
        for (uint32_t i = 0u; i < 16u; ++i) p[9u + i] = (uint8_t)(t[i] ^ 0x5Au);
        return;
    }
    uint8_t bank = p[9];
    uint8_t reg  = p[10];
    uint8_t val  = p[11];

    if (p[5] != 4u) {
        p[0] = 5u;
        return;
    }

    volatile uint32_t *ram = PERSIST_RAM_BASE;
    uint32_t valid = (ram[0] == PERSIST_MAGIC1 && ram[1] == PERSIST_MAGIC2 && ram[2] <= PERSIST_MAX);
    uint32_t cnt = valid ? ram[2] : 0u;

    /* op=3 CLEAR / op=4 QUERY */
    if (op == 3u || op == 4u) {
        if (op == 3u) {
            ram[2] = 0u;
            __asm__ volatile("" ::: "memory");
            ram[0] = PERSIST_MAGIC1;
            ram[1] = PERSIST_MAGIC2;
            cnt = 0u;
        }
        p[8]  = 0xAAu;
        p[9]  = 0u;
        p[10] = 0u;
        p[11] = (uint8_t)cnt;
        return;
    }

    if ((op != 1u && op != 2u) || bank > 0x18u || reg >= 0x7Fu || (op == 2u && val != 0u)) {
        p[0] = 5u;
        return;
    }

    if (SPI_BUSY != 0u) {
        p[0] = 3u;
        p[8] = 0xBBu;
        return;
    }

    uint32_t slot = PERSIST_MAX;
    uint32_t key = ((uint32_t)bank << 16) | ((uint32_t)reg << 8);
    if (op == 1u) {
        if (valid) {
            for (uint32_t i = 0u; i < cnt; i++) {
                if ((ram[3u + i] & 0xFFFF00u) == key) {
                    slot = i;
                    break;
                }
            }
        }
        if (slot == PERSIST_MAX && cnt >= PERSIST_MAX) {
            p[0] = 3u;
            p[8] = 0xEEu;
            return;
        }
    }

    if (bank != 0u) {
        STOCK_SPI_WRITE(0x7Fu, bank);
    }

    if (op == 1u) {
        STOCK_SPI_WRITE(reg, val);
        if (slot == PERSIST_MAX) {
            slot = cnt;
            ram[3u + slot] = key | (uint32_t)val;
            ram[2] = cnt + 1u;
        } else {
            ram[3u + slot] = key | (uint32_t)val;
        }
        __asm__ volatile("" ::: "memory");
        ram[0] = PERSIST_MAGIC1;
        ram[1] = PERSIST_MAGIC2;
    }
    uint8_t rb = (uint8_t)STOCK_SPI_READ(reg);

    if (bank != 0u) {
        STOCK_SPI_WRITE(0x7Fu, 0u);
    }

    p[8]  = 0xAAu;
    p[9]  = bank;
    p[10] = reg;
    p[11] = rb;
}
