/* DeathAdder V3 Pro (00B6, v2.02.00_r2 Dev2) post-mode-tail persistent replay for compacted M1 cave.
 * Installed via 4-byte B.W at 0x20012CA2 (replacing stock tail-call b.w 0x20021af6 at end of 0x20012C98).
 * 1. Calls stock 0x20021AF7() first (DPI/bank0 latch).
 * 2. If PERSIST_RAM has valid double-magic and 0 < count <= 16, replays all (bank, reg, val) entries
 *    using Viper V3 Pro v1.16.00 r4 masked RMW rules for shared-bit registers:
 *      05:44 mask 0x40 (CPI downshift bit 6)
 *      0D:48 mask 0x01 (Motion Sync bit 0)
 *      06:6B mask 0x3F (Deadzone bits 0..5)
 *      0D:4F mask 0x83 (High-DPI bits 0,1,7)
 *      00:40 mask 0x80 (Sensor sleep bit 7)
 * 3. Always restores Bank 0 before returning.
 * Offline Unicorn simulation only. No hardware/flashing claims.
 */
#include <stdint.h>

#define PERSIST_RAM_BASE ((volatile uint32_t *)0x2003F000u)
#define PERSIST_MAGIC1   0x44335032u /* "D3P2" */
#define PERSIST_MAGIC2   0xBBCCAFCDu /* ~PERSIST_MAGIC1 */
#define PERSIST_MAX      16u

typedef uint32_t (*spi_read_fn)(uint32_t reg);
typedef void (*spi_write_fn)(uint32_t reg, uint32_t val);
typedef void (*void_fn)(void);

#define STOCK_TAIL_FN    ((void_fn)0x20021AF7u)
#define STOCK_SPI_READ   ((spi_read_fn)0x20022175u)
#define STOCK_SPI_WRITE  ((spi_write_fn)0x200221DDu)

void post_mode_tail(void) {
    /* Complete stock 0x20012C98 tail call first */
    STOCK_TAIL_FN();

    volatile uint32_t *ram = PERSIST_RAM_BASE;
    if (ram[0] != PERSIST_MAGIC1 || ram[1] != PERSIST_MAGIC2) {
        return;
    }
    uint32_t cnt = ram[2];
    if (cnt == 0u || cnt > PERSIST_MAX) {
        return;
    }

    for (uint32_t i = 0u; i < cnt; i++) {
        uint32_t entry = ram[3u + i];
        uint8_t bank = (uint8_t)((entry >> 16) & 0xFFu);
        uint8_t reg  = (uint8_t)((entry >> 8) & 0xFFu);
        uint8_t val  = (uint8_t)(entry & 0xFFu);

        if (bank > 0x18u || reg >= 0x7Fu) {
            continue;
        }
        if (bank != 0u) {
            STOCK_SPI_WRITE(0x7Fu, bank);
        }
        else {
            STOCK_SPI_WRITE(0x7Fu, 0u);
        }

        uint8_t mask = 0u;
        if (bank == 0x05u && reg == 0x44u) {
            mask = 0x40u;
        } else if (bank == 0x0Du && reg == 0x48u) {
            mask = 0x01u;
        } else if (bank == 0x06u && reg == 0x6Bu) {
            mask = 0x3Fu;
        } else if (bank == 0x0Du && reg == 0x4Fu) {
            mask = 0x83u;
        } else if (bank == 0x00u && reg == 0x40u) {
            mask = 0x80u;
        }

        if (mask != 0u) {
            uint8_t cur = (uint8_t)STOCK_SPI_READ(reg);
            uint8_t merged = (uint8_t)((cur & (uint8_t)(~mask)) | (val & mask));
            STOCK_SPI_WRITE(reg, merged);
        } else {
            STOCK_SPI_WRITE(reg, val);
        }

        if (bank != 0u) {
            STOCK_SPI_WRITE(0x7Fu, 0u);
        }
    }
}
