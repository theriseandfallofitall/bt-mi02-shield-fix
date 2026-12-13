/* PHY6252 mask-ROM entry points used by the reader.
 *
 * These addresses live in the chip's mask ROM (the SoC reports "6222M005"), so they are the SAME
 * across every application firmware build - that is what lets one reader support an unknown build.
 * Sourced from pvvx's PHY62xx work: bthome_phy6222/SDK/misc/bb_rom_sym_m0.gcc. Two of them,
 * osal_memcpy (0x14ce9) and osal_memset (0x14d15), are the exact targets of this firmware's own ROM
 * veneers (file 0x200cc and 0x2021c), which independently confirms the map matches this chip.
 * Addresses are odd because they carry the Thumb bit, so they are used directly as function pointers.
 *
 * The flash-READ path of the reader (the dump direction) uses NONE of these: it reads the
 * execute-in-place window directly, so the dump core is provable without a working ROM map. The
 * write-back staging (spif_*) and BLE bring-up DO use ROM/SDK code and are UNVALIDATED on hardware.
 * See docs/firmware-dump-ota.md "Risks and what is unproven".
 */
#ifndef READER_ROM_H
#define READER_ROM_H
#include <stdint.h>

#define XIP_BASE 0x11000000u   /* flash offset A is readable at 0x11000000 + A (no ROM call) */

/* OSAL (ROM). osal_memcpy/osal_memset verified against this firmware's veneers. */
typedef void (*osal_init_fn)(void);
typedef uint8_t (*osal_run_fn)(uint8_t task);
#define ROM_osal_init_system  ((void (*)(void))0x00014aedu)
#define ROM_osal_start_system ((void (*)(void))0x00015285u)   /* does not return */
#define ROM_osal_memcpy       ((void *(*)(void *, const void *, uint32_t))0x00014ce9u)
#define ROM_osal_memset       ((void *(*)(void *, int, uint32_t))0x00014d15u)
#define ROM_osal_pwrmgr_init  ((void (*)(void))0x00014fb1u)

/* Controller + RF (ROM). */
#define ROM_LL_Init      ((void (*)(uint8_t))0x00004eb1u)
#define ROM_HCI_Init     ((void (*)(uint8_t))0x0000183du)
#define ROM_rf_init      ((void (*)(void))0x00015dedu)
#define ROM_rf_calibrate ((void (*)(void))0x00015d75u)
#define ROM_clk_init     ((void (*)(int))0x0000a5edu)
#define ROM_drv_irq_init ((void (*)(void))0x0000a9c9u)
#define ROM_rom_board_init ((void (*)(void))0x00016a09u)

/* SPI-flash controller (ROM). addr is a flash offset (0..0x7ffff), NOT an XIP address. */
typedef int (*spif_erase_fn)(uint32_t addr);
typedef int (*spif_rw_fn)(uint32_t addr, uint8_t *data, uint32_t size);
#define ROM_spif_erase_sector ((spif_erase_fn)0x00016fa9u)
#define ROM_spif_write        ((spif_rw_fn)0x00017395u)
#define ROM_spif_read         ((spif_rw_fn)0x00017165u)

/* Soft reset: SCB->AIRCR = SYSRESETREQ, same warm reset the stock app uses on OTA completion. */
static inline void rom_soft_reset(void) {
    *(volatile uint32_t *)0xE000ED0Cu = 0x05FA0004u;
    for (;;) {
    }
}

#endif
