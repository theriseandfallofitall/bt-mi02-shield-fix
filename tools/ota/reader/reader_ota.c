/* Reader OTA protocol core - the deterministic heart of the flash dumper.
 *
 * Same framing as the stock OTA service (docs/ota-protocol.md): byte0 msgid|enc|ver, byte1 cmd,
 * byte2 (last_frame<<4)|frame_seq, byte3 payload_len, then payload. The reader answers on the same
 * notify characteristic. It adds ONE command, 0x2E "read flash", and also implements the stock
 * write-back commands (0x20/0x22/0x2F/0x25) so a full image can be flashed back while the reader
 * runs - the owner is never stranded on a non-app image.
 *
 * This file touches NO BLE and NO ROM for the read path: reads come straight from the XIP window, so
 * reader_dispatch() runs unchanged in the Unicorn test (tools/ota/test_ota_emulated.py), which proves
 * the framing and the dumped bytes against original-dump.bin. reader_ble.c wires GATT writes to
 * reader_dispatch() and g_notify to a real notification; that wiring is unvalidated on hardware.
 */
#include <stdint.h>
#include "rom.h"

#define CMD_VERSION       0x20
#define CMD_VERSION_REPLY 0x21
#define CMD_REQUEST       0x22
#define CMD_REQUEST_REPLY 0x23
#define CMD_REPORT        0x24
#define CMD_DONE          0x25
#define CMD_DONE_REPLY    0x26
#define CMD_READ          0x2E   /* reader-only: read flash */
#define CMD_DATA          0x2F

#define READER_VERSION    0x00020000u   /* 0x21 reply payload; distinguishes the reader from the app */
#define STAGE_ADDR        0x00055000u   /* write-back staging area (same as the stock app)            */
#define STAGE_MAX         0x0002B000u
#define FRAME             16
#define MAX_READ          256           /* bytes per 0x2E request (16 notify frames)                  */

/* Set by reader_ble.c to the real GATT-notify sender; the test points it at a capture stub.
 * Signature: send(buf, len). Lives in SRAM so the test can install its own. */
void (*g_notify)(const uint8_t *buf, uint32_t len);

/* Write-back state. */
static uint32_t wb_size, wb_recv, wb_crc_expected;

static void put32(uint8_t *p, uint32_t v) {
    p[0] = v; p[1] = v >> 8; p[2] = v >> 16; p[3] = v >> 24;
}
static uint32_t get32(const uint8_t *p) {
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

/* handle_done() computes CRC-16/CCITT-FALSE over the staged stream inline - the same check the
 * SLB's app-side 0x1102F0B4 uses, so a reader-staged image is validated like an app-staged one. */

/* --- flash primitives ------------------------------------------------------------------------- */
/* Read is a plain copy from the XIP window: provable in emulation, needs no working ROM map. */
static void fl_read(uint8_t *dst, uint32_t off, uint32_t n) {
    const volatile uint8_t *s = (const volatile uint8_t *)(XIP_BASE + off);
    while (n--) *dst++ = *s++;
}
/* Write-back uses the ROM SPI-flash controller (unvalidated). Weak so the test can override. */
__attribute__((weak)) int fl_erase(uint32_t off) { return ROM_spif_erase_sector(off); }
__attribute__((weak)) int fl_program(uint32_t off, uint8_t *src, uint32_t n) { return ROM_spif_write(off, src, n); }
__attribute__((weak)) void fl_reset(void) { rom_soft_reset(); }

static void send(const uint8_t *buf, uint32_t len) {
    if (g_notify) g_notify(buf, len);
}

/* --- command handlers ------------------------------------------------------------------------- */
static void reply(uint8_t cmd, uint8_t msgid, uint8_t last, uint8_t seq, const uint8_t *p, uint8_t n) {
    uint8_t f[4 + FRAME];
    f[0] = msgid & 0x0F;
    f[1] = cmd;
    f[2] = (uint8_t)((last & 0x0F) << 4 | (seq & 0x0F));
    f[3] = n;
    for (uint8_t i = 0; i < n; i++) f[4 + i] = p[i];
    send(f, 4u + n);
}

/* 0x2E: payload = u32 flash_offset, u16 count (<=256). Replies with ceil(count/16) frames of data. */
static void handle_read(uint8_t msgid, const uint8_t *pl, uint8_t pn) {
    if (pn < 6) return;
    uint32_t off = get32(pl);
    uint32_t count = (uint32_t)pl[4] | (uint32_t)pl[5] << 8;
    if (count == 0 || count > MAX_READ) return;
    if (off >= 0x80000u || off + count > 0x80000u) return;
    uint8_t nframes = (uint8_t)((count + FRAME - 1) / FRAME);
    uint8_t buf[FRAME];
    for (uint8_t i = 0; i < nframes; i++) {
        uint32_t take = count - (uint32_t)i * FRAME;
        if (take > FRAME) take = FRAME;
        fl_read(buf, off + (uint32_t)i * FRAME, take);
        reply(CMD_READ, msgid, (uint8_t)(nframes - 1), i, buf, (uint8_t)take);
    }
}

/* 0x20: version query. 0x22/0x2F/0x25: the stock write-back path, staging to 0x55000 then reset. */
static void handle_version(uint8_t msgid) {
    uint8_t p[5];
    p[0] = 0;
    put32(p + 1, READER_VERSION);
    reply(CMD_VERSION_REPLY, msgid, 0, 0, p, 5);
}

static void handle_request(uint8_t msgid, const uint8_t *pl, uint8_t pn) {
    uint8_t ok = 0;
    if (pn >= 11) {
        wb_size = get32(pl + 5);
        wb_crc_expected = (uint16_t)(pl[9] | pl[10] << 8);
        wb_recv = 0;
        if (wb_size && wb_size <= STAGE_MAX) {
            for (uint32_t a = 0; a < wb_size; a += 0x1000) fl_erase(STAGE_ADDR + a);
            ok = 1;
        }
    }
    uint8_t p[6];
    p[0] = ok;
    put32(p + 1, 0);
    p[5] = 0x0F;
    reply(CMD_REQUEST_REPLY, msgid, 0, 0, p, 6);
}

static void handle_data(const uint8_t *pl, uint8_t pn, uint8_t last, uint8_t seq) {
    if (wb_recv + pn <= wb_size && (wb_recv & 3) == 0) {
        fl_program(STAGE_ADDR + wb_recv, (uint8_t *)pl, pn);
        wb_recv += pn;
    }
    if (seq == last) {
        uint8_t p[5];
        p[0] = (uint8_t)((last << 4) | seq);
        put32(p + 1, wb_recv);
        reply(CMD_REPORT, 0, 0, 0, p, 5);
    }
}

static void handle_done(uint8_t msgid) {
    uint8_t buf[FRAME];
    uint16_t c = 0xFFFF;
    for (uint32_t a = 0; a < wb_size; a += FRAME) {
        uint32_t take = wb_size - a;
        if (take > FRAME) take = FRAME;
        fl_read(buf, STAGE_ADDR + a, take);
        /* streaming CRC-16/CCITT-FALSE */
        for (uint32_t i = 0; i < take; i++) {
            c ^= (uint16_t)buf[i] << 8;
            for (int b = 0; b < 8; b++)
                c = (c & 0x8000) ? (uint16_t)((c << 1) ^ 0x1021) : (uint16_t)(c << 1);
        }
    }
    uint8_t ok = (c == (uint16_t)wb_crc_expected);
    uint8_t marker[4] = {'O', 'T', 'A', 'F'};
    if (ok) fl_program(STAGE_ADDR, marker, 4);   /* hand the staged image to the SLB on reset */
    uint8_t p = ok;
    reply(CMD_DONE_REPLY, msgid, 0, 0, &p, 1);
    if (ok) fl_reset();
}

/* Entry point. pkt/len is one GATT write (one frame). Returns 0 on a frame it accepted. */
int reader_dispatch(const uint8_t *pkt, int len) {
    if (len < 4 || (uint32_t)len < 4u + pkt[3]) return 1;
    uint8_t msgid = pkt[0] & 0x0F;
    uint8_t cmd = pkt[1];
    uint8_t last = pkt[2] >> 4, seq = pkt[2] & 0x0F;
    const uint8_t *pl = pkt + 4;
    uint8_t pn = pkt[3];
    switch (cmd) {
        case CMD_VERSION: handle_version(msgid); break;
        case CMD_READ:    handle_read(msgid, pl, pn); break;
        case CMD_REQUEST: handle_request(msgid, pl, pn); break;
        case CMD_DATA:    handle_data(pl, pn, last, seq); break;
        case CMD_DONE:    handle_done(msgid); break;
        default: return 1;
    }
    return 0;
}
