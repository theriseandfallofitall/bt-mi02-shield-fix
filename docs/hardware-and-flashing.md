# Hardware, wiring and flashing

How to read and write the remote's flash through the PHY6252's ROM UART bootloader when the board has
only VCC, GND, TX and RX: no TM pin and no reset pin.

## The board

| Item | Value |
|---|---|
| Model (label) | `BT-MI02` |
| PCB marking | `DF-5338B`, `1766 (GI) V1.1`, date code `202410`, batch `2537` |
| SoC | PHYPLUS **PHY6252** (BLE 5.2, Cortex-M0, 512 KB flash), **SSOP24** package |
| Crystal | 16 MHz (Y1) |
| Other parts | Microphone (MIC1), IR LED (DI1) with driver transistor Q1, PCB antenna |
| Power | 2 × AAA through the `B+` / `B-` pads (3 V) |
| UART test pads | `P9-TXD` (chip TX), `P10-RXD` (chip RX), `VBATA1` (battery +), `GND` |
| Keypad | Carbon-pad matrix; firmware key ids in the log (`down:7 5 0` etc.) |

The SSOP24 PHY6252 has **no TM pin**: the PHY6222's test-mode pin, normally held high at reset to
force the ROM bootloader, is not bonded out. Pin list from the PHY6252 datasheet v1.3, table 2.2.1.2:

| Pin | Name | Pin | Name |
|---|---|---|---|
| 1 | P31 | 13 | P15 / AIO_4 / micbias |
| 2 | P32 | 14 | XTAL16M_I |
| 3 | P33 | 15 | XTAL16M_O |
| 4 | P34 | 16 | P16 / XTAL32K_I |
| 5 | P0 | 17 | P17 / XTAL32K_O |
| 6 | P2 / SWD_IO | 18 | P18 / AIO_7 |
| 7 | P3 / SWD_CLK | 19 | P20 / AIO_9 |
| 8 | P7 | 20 | VDD3 (3.3 V) |
| 9 | P9 (UART TX) | 21 | VSS |
| 10 | P10 (UART RX) | 22 | RF |
| 11 | P11 / AIO_0 | 23 | P23 / AIO_1 |
| 12 | P14 / AIO_3 | 24 | P24 / AIO_2 |

SWD (pins 6/7) is an alternative way in with an SWD probe; it was not needed here.

## Wiring

USB-UART adapter set to **3.3 V logic**:

| Adapter | Board pad |
|---|---|
| RX | `P9-TXD` |
| TX | `P10-RXD` |
| GND | `GND` (`B-`) |
| 3.3 V | `VBATA1` / `B+` (or power from the batteries) |

Leave the batteries out if the adapter powers the board.

## Entering the ROM bootloader without TM or RESET

The ROM listens on P9/P10 for a moment after power-up. If it receives the handshake `UXTDWU` at
**9600 baud** inside that window, it answers `cmd>>:` and stays in the bootloader instead of starting
the app. So: send the handshake continuously, then power the chip up.

What works on this board, learned the hard way:

1. **Switch GND, not VBAT.** With VBAT switched, the adapter's TX line (idle high) back-powers the
   chip through P10's protection diode, so it never fully resets. Lifting GND cuts it off completely.
   (pvvx/THB2 discussion #82 reports the same for PHY6252 boards.)
2. **Keep handshaking for 1.5 s after the first `cmd>>:`.** A hand-held wire bounces. The first contact
   catches the bootloader, a bounce resets the chip, and without further handshakes it boots the app.
3. **Talk at 115200 after the handshake.** The bootloader then answers `rdrev+ ` with something like
   `0x0013600b 6222M005 #OK>>:`: flash id 0x13600B, so 2^0x13 = 512 KB.
4. **Wait at least 0.3 s for the `rdrev+` reply.** pvvx's `rdwr_phy62x2.py` waits 0.1 s and reports
   `Error read Revision!` on this chip.
5. **Expect the USB adapter to drop out.** The inrush when GND reconnects can brown out the adapter,
   and Windows briefly loses the COM port (`PermissionError(13, 'Access is denied.')`). The scripts here
   reopen the port or retry.
6. **Hold GND steady during long operations.** A drop-out mid-read stops the chip answering. Dump and
   verify resume after a reconnect; the flash script can simply be run again.

`tools/uart/phy6252_boot.py` implements all of this; every UART script uses it.

## Back up, flash, verify, restore

Easiest, all in one (keeps your own backup in `backups/`, which is git-ignored):

```sh
python tools/patch/fix_remote.py all COM3
```

The same steps one at a time:

```sh
# 1. full read-only backup: about 35 min at 115200, one 4-byte read per round trip
python tools/uart/dump_phy6252.py COM3 my-backup.bin

# 2. build the patched image from your backup (refuses if the code is not the known version)
python tools/patch/build_shield_patch.py my-backup.bin my-shield-fix.bin

# 3. write only the four changed sectors, then read them back
python tools/uart/flash_sectors_phy6252.py COM3 my-shield-fix.bin 0x3000 0x24000 0x2e000 0x32000

# 4. if the read-back dropped out, verify on its own (resumes after reconnects)
python tools/uart/verify_phy6252.py COM3 my-shield-fix.bin 0x3000 0x24000 0x2e000 0x32000

# restore: write the same sectors from the backup
python tools/uart/flash_sectors_phy6252.py COM3 my-backup.bin 0x3000 0x24000 0x2e000 0x32000
```

Without your own backup, `python tools/patch/fix_remote.py quick COM3` first reads the four sectors.
If they match the known original, it flashes `firmware/shield-fix.bin`'s versions of them. Those
sectors hold only code and the boot table, so your unit's own address (0x4000) and pairings (0x3C000)
are not touched. `firmware/original-dump.bin` restores the same four sectors.

How the write works: the flash script uses the ROM commands from pvvx's utility. It runs `spifs`,
`sfmod`, `cpnum`, then `era4k` for each sector, then `cpbin c<n> <addr> <len> <sram>` followed by the
raw data. The ROM answers `checksum is: 0x....`, the host echoes it back, and the ROM confirms with
`#OK>>:`. The write is therefore checksummed by the ROM itself, and the read-back with `rdreg` adds an
independent check. The mask-ROM bootloader can't be overwritten, so a failed or interrupted write can
always be repeated or reverted.

**Write the partition table sector (0x3000) along with the code.** It holds a CRC-16 for each code
segment, and the boot code refuses to start an image whose CRCs don't match. That shows up as a
remote that doesn't respond at all and prints nothing on UART. See
[firmware-analysis.md](firmware-analysis.md#app-partition-table-and-boot-crcs).

## The remote's UART log

The app prints a debug log on P9-TXD at **115200 8N1**:

```sh
python tools/uart/uart_log.py COM3 600
```

Typical lines:

```
1617_0315================================
SDK Version ID 03010303
g_system_reset_cause=0
key_app_init / ir_app_init / HidKbd_Init / keyboard_init / NO IR LEARN
[ble]-start
down:7 5 0                 key ids currently pressed
key hold long:7 5 0        long press detected
app_start_pair             pairing mode requested
app_pair_adv / pair_adv_init / [ble]-advertising
app_direct_adv             directed advertising to the bonded host (reconnect)
power off mode             going to sleep; any key wakes it
```

## Pairing mode

Hold the keys with firmware ids **7 and 5** together for about 5 seconds, until the log shows
`key hold long:7 5 0` → `app_start_pair` → `pair_adv_init`. Then let go: another key press stops
pairing advertising (`app_stop_adv`). Without a pairing request, a bonded remote only does directed
advertising to its last host (`app_direct_adv`), which other hosts can't see.

Other long-press combos also exist (for example `11+1` and `9+5` show up as `key hold long` without
starting pairing).
