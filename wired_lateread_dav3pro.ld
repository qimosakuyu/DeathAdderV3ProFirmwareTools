/* Tail-Region Linker Script for DeathAdder V3 Pro (00B7/00B6, v2.02.00_r2)
 * Wired USB 1 kHz SOF Adaptive Late-Read Engine.
 *
 * Verified SRAM Image Map (nRF52840, 256 KB SRAM 0x20000000..0x20040000):
 *   0x20000000..0x2000FFFF (64 KB)    : Stock .data/.bss, stack (SP=0x20004800), SPI DMA buffers
 *   0x20010000..0x20024ED0 (85,712 B) : Stock + FrameSync Dev2 RAM image (untouched)
 *   0x20025000..0x2003EFFF (104 KB)   : Verified free SRAM tail safe zone
 *   0x2003F000..0x2003FFFF (4 KB)     : PERSIST_RAM (0x2003F000), FS_STATE (0x2003FF40), WL_STATE (0x2003FF90)
 */
MEMORY
{
    TAIL_REGION (rwx) : ORIGIN = 0x20025000, LENGTH = 8192
}

SECTIONS
{
    .text.wl_tail : ALIGN(4)
    {
        KEEP(*(.text.wl.entry))
        KEEP(*(.text.wlcmd.entry))
        KEEP(*(.text.wl))
        KEEP(*(.text.wlcmd))
        *(.text*)
        *(.rodata*)
    } > TAIL_REGION

    /DISCARD/ :
    {
        *(.ARM.exidx*)
        *(.ARM.attributes*)
        *(.comment*)
    }
}
