/* Linker script for DeathAdder V3 Pro (00B7/00B6, v2.02.00_r2) Full Frame Sync + 0B:86 + Lossless Table Exec.
 * RAM image total length 85,712 B (0x20010000..0x20024ED0) unchanged.
 *   SLOT_MAIN : 0x200120B0..0x20012C98 (3,048 B) — M0..M3 lossless compressed cave (4x 8B stubs @ 0x20012090..0x200120B0)
 *   SLOT_INIT : 0x200114B4..0x20011754 (  672 B) — Init table lossless compressed cave (12B stub + 840B blob @ 0x20011160..0x200114B4)
 *   SLOT_VEC  : 0x20010100..0x20010200 (  256 B) — Post-vector-table zero gap (after IRQ47 SPIM3)
 *   SLOT_D1   : 0x2001FDA0..0x2001FE42 (  162 B) — 0x2001FD7E..0x2001FE42 duplicate 11-write SPI block cave
 *   SLOT_D2   : 0x2001B014..0x2001B098 (  132 B) — 0x2001AFEA..0x2001B098 14-pin GPIO init loop cave
 */
MEMORY
{
    SLOT_MAIN (rwx) : ORIGIN = 0x200120B0, LENGTH = 3048
    SLOT_INIT (rwx) : ORIGIN = 0x200114B4, LENGTH = 672
    SLOT_VEC  (rwx) : ORIGIN = 0x20010100, LENGTH = 256
    SLOT_D1   (rwx) : ORIGIN = 0x2001FDA0, LENGTH = 162
    SLOT_D2   (rwx) : ORIGIN = 0x2001B014, LENGTH = 132
    SLOT_D3   (rwx) : ORIGIN = 0x2001AF70, LENGTH = 24
}

SECTIONS
{
    .text.main : ALIGN(4)
    {
        KEEP(*(.text.hot.entry))
        KEEP(*(.text.cmd.entry))
        KEEP(*(.text.hot))
        KEEP(*(.text.cmd))
        KEEP(*(.text.spi))
        KEEP(*(.text.pll))
        *(.rodata*)
    } > SLOT_MAIN

    .text.init : ALIGN(4)
    {
        KEEP(*(.text.aux.entry))
        KEEP(*(.text.aux))
    } > SLOT_INIT

    .text.vec : ALIGN(4)
    {
        KEEP(*(.text.vec))
    } > SLOT_VEC

    .text.d1 : ALIGN(4)
    {
        KEEP(*(.text.d1))
    } > SLOT_D1

    .text.d2 : ALIGN(4)
    {
        KEEP(*(.text.d2))
    } > SLOT_D2

    .text.d3 : ALIGN(4)
    {
        KEEP(*(.text.d3))
    } > SLOT_D3

    /DISCARD/ :
    {
        *(.ARM.exidx*)
        *(.ARM.attributes*)
        *(.comment*)
    }
}
