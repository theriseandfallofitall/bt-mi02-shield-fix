/* Reader startup: vector table + reset handler + a self-describing export table.
 *
 * The reader is an execute-in-place image based at flash 0x33000 (XIP 0x11033000). Its vector table
 * sits at the base; the SLB's loader jumps through a vector's reset entry. The export table lets
 * tools/ota/test_ota_emulated.py find reader_dispatch() and g_notify by scanning for the magic,
 * without a separate symbol file, so the committed firmware/reader-ota.bin is self-sufficient.
 */
#include <stdint.h>
#include "rom.h"

extern uint32_t __bss_start__, __bss_end__;
extern int reader_dispatch(const uint8_t *pkt, int len);
extern void (*g_notify)(const uint8_t *buf, uint32_t len);
void reader_main(void);
void reader_reset(void);

#define STACK_TOP 0x1FFFFF00u

/* Minimal Cortex-M0 vector table. Only SP and Reset matter for the SLB hand-off. */
__attribute__((section(".vectors"), used))
const uint32_t g_vectors[] = {
    STACK_TOP,
    (uint32_t)reader_reset + 1,   /* Thumb */
    (uint32_t)reader_reset + 1,   /* NMI        -> spin via reset path */
    (uint32_t)reader_reset + 1,   /* HardFault */
};

/* Found by the test harness: magic "RDR1", version, &reader_dispatch, &g_notify. */
struct reader_export {
    char magic[4];
    uint32_t version;
    uint32_t dispatch;
    uint32_t p_notify;
};
__attribute__((section(".export"), used))
const struct reader_export g_export = {
    {'R', 'D', 'R', '1'},
    0x00020000u,
    (uint32_t)&reader_dispatch,
    (uint32_t)&g_notify,
};

void reader_reset(void) {
    uint32_t *b = &__bss_start__;
    while (b < &__bss_end__) *b++ = 0;
    __asm volatile("msr msp, %0" : : "r"(STACK_TOP));
    reader_main();
    rom_soft_reset();
}
