/* Reader link map. Execute-in-place from free flash 0x33000 (XIP 0x11033000); RAM in SRAM.
 * No initialised .data (the reader keeps only zero-init state), so there is no load region to copy. */
MEMORY
{
  FLASH (rx) : ORIGIN = 0x11033000, LENGTH = 0x9000   /* free flash 0x33000-0x3BFFF, 36 KB */
  SRAM  (rw) : ORIGIN = 0x1FFF8000, LENGTH = 0x7000
}
ENTRY(reader_reset)
SECTIONS
{
  .text : {
    KEEP(*(.vectors))
    KEEP(*(.export))
    *(.text*)
    *(.rodata*)
  } > FLASH

  .bss (NOLOAD) : {
    . = ALIGN(4);
    __bss_start__ = .;
    *(.bss*)
    *(COMMON)
    . = ALIGN(4);
    __bss_end__ = .;
  } > SRAM

  /DISCARD/ : { *(.ARM.exidx*) *(.comment) *(.note*) }
  ASSERT(SIZEOF(.text) <= 0x9000, "reader does not fit in the free-flash region")
}
