/* Reader BLE bring-up - UNVALIDATED SCAFFOLD.
 *
 * This is the one part of the reader that is NOT provable here: the radio cannot be emulated, and
 * (confirmed from the PHY62xx ROM map) the BLE HOST stack - GAP, GATT, GAPRole, L2CAP, ATT, SM - is
 * NOT in mask ROM. Only the controller (LL/HCI), OSAL, RF calibration and the flash controller are.
 * So a standalone reader that advertises and serves GATT must link the PHYPLUS phy62xx SDK host
 * stack and its global_config / jump_table, exactly as pvvx's THB2 firmware does. That port is not
 * done here and has not been run on a chip.
 *
 * What IS decided and provable lives in reader_ota.c (the protocol core) and is independent of this
 * file. This file only has to do three things once the host stack is linked in:
 *   1. bring up the stack (ROM osal/LL/HCI + SDK gap/gatt + rf_init/rf_calibrate),
 *   2. register service 0xFEB3 with the stock characteristics and advertise as "MI RC",
 *   3. point g_notify at the notify characteristic and call reader_dispatch() on each GATT write.
 * Steps 1-2 need the SDK and are stubbed; step 3's wiring is shown so the shape is unambiguous.
 *
 * Do not ship this as a working BLE image. See docs/firmware-dump-ota.md.
 */
#include <stdint.h>
#include "rom.h"

extern int reader_dispatch(const uint8_t *pkt, int len);
extern void (*g_notify)(const uint8_t *buf, uint32_t len);

/* The advertising/scan-response payload: short name "MI RC", flags, 0x1812 HID, so the existing
 * scanner and the phone wizard recognise it exactly as they do the stock remote. */
const uint8_t reader_adv[] = {
    0x02, 0x01, 0x06,
    0x06, 0x08, 'M', 'I', ' ', 'R', 'C',
    0x03, 0x03, 0x12, 0x18,
};

/* Provided by the SDK host stack once linked (NOT in ROM). Weak stubs so this file compiles alone;
 * a real build resolves them to the SDK. */
__attribute__((weak)) void sdk_stack_init(void) {}
__attribute__((weak)) void sdk_register_feb3(int (*on_write)(const uint8_t *, int),
                                             void (**notify)(const uint8_t *, uint32_t)) {
    (void)on_write; (void)notify;
}
__attribute__((weak)) void sdk_set_adv(const uint8_t *data, uint32_t len) { (void)data; (void)len; }
__attribute__((weak)) void sdk_start_advertising(void) {}

void reader_main(void) {
    /* 1. ROM-side controller + RF (real ROM addresses; unvalidated ordering/args). */
    ROM_clk_init(0);
    ROM_drv_irq_init();
    ROM_osal_init_system();
    ROM_LL_Init(0);
    ROM_HCI_Init(0);
    ROM_rf_init();
    ROM_rf_calibrate();

    /* 2-3. SDK host stack: register 0xFEB3, wire writes to the core and g_notify to notifications. */
    sdk_stack_init();
    sdk_register_feb3(reader_dispatch, &g_notify);
    sdk_set_adv(reader_adv, sizeof reader_adv);
    sdk_start_advertising();

    ROM_osal_start_system();   /* does not return; dispatches OSAL events incl. GATT writes */
}
