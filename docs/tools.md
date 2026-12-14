# Tools

Every script, by folder. Run them from the repo root. Python 3.8 or later.

| Dependency | Needed by | Install |
|---|---|---|
| pyserial | everything in `tools/uart/`, `tools/patch/fix_remote.py` | `pip install -r requirements.txt` |
| bleak | `tools/ble/ble_scan.py`, `tools/ota/ota_flash.py` | `pip install bleak` |
| capstone | `tools/re/phy_re.py` | `pip install capstone` |
| unicorn | `tools/patch/test_hook_emulated.py`, `tools/patch/test_wake_emulated.py`, `tools/ota/test_ota_emulated.py` | `pip install unicorn` |
| node (optional) | `tools/ota/test_ota_emulated.py` (JS cross-check) | nodejs.org |

`tools/patch/build_shield_patch.py` and `tools/ota/build_ota_image.py` need only the standard library.

## `tools/patch/`: the fix

| Script | What it does |
|---|---|
| `tools/patch/fix_remote.py` | One command for the whole job. `all PORT`: backup, patch, flash, verify. `quick PORT`: check the chip has the known firmware, then flash `firmware/shield-fix.bin`'s four sectors, no backup. `backup PORT`, `patch FILE`, `flash PORT IMAGE`, `restore PORT BACKUP` run the steps one at a time. Backups go to `backups/` (git-ignored). |
| `tools/patch/build_shield_patch.py` | `IN OUT`: applies the fix described in [shield-pairing-fix.md](shield-pairing-fix.md) to any full dump of this firmware version. It checks the code regions and every replaced byte, so it refuses unknown or already-patched firmware. Leaves the unit's own address and pairings as they are. |
| `tools/patch/test_hook_emulated.py` | `IMAGE`: runs the hook in Unicorn on the original advertising data. Checks the output, idempotence, no writes past the buffer, and unchanged call arguments. Prints `ALL TESTS PASS`. |
| `tools/patch/build_wake_patch.py` | `SHIELD_FIX OUT`: adds the Shield wake fix (remote named `SHIELD Remote` in advert, scan response and GAP Device Name) on top of `firmware/shield-fix.bin`; same four sectors. Refuses anything else. Why and how: [research/shield-remote-firmware.md](research/shield-remote-firmware.md). |
| `tools/patch/test_wake_emulated.py` | `IMAGE`: decodes the six redirected calls, runs both wake hooks in Unicorn, checks the data and length handed to `GAPRole_SetParameter`, the device name and the boot CRCs. Prints `ALL TESTS PASS`. |

## `tools/uart/`: the ROM bootloader

| Script | What it does |
|---|---|
| `tools/uart/phy6252_boot.py` | Shared module. Handles the 9600-baud `UXTDWU` handshake through GND contact bounce, the switch to 115200, `rdrev+`, and `rdreg` word reads with retries. See [hardware-and-flashing.md](hardware-and-flashing.md#entering-the-rom-bootloader-without-tm-or-reset). |
| `tools/uart/dump_phy6252.py` | `PORT OUT [--size N]`: reads the whole flash (512 KB in about 35 min). Read-only; resumes after drop-outs. |
| `tools/uart/flash_sectors_phy6252.py` | `PORT IMAGE SECTOR…`: erases and writes the named 4 KB sectors from a full image, then reads them back. Exit code 2 means the write finished but the read-back dropped out (then run the verify script). |
| `tools/uart/verify_phy6252.py` | `PORT IMAGE SECTOR…`: compares the chip's sectors with an image. Read-only; resumes after drop-outs. |
| `tools/uart/uart_log.py` | `PORT [SECONDS] [--save FILE]`: shows the remote's own debug log at 115200 and reopens the port when the USB adapter drops. |
| `tools/uart/rdwr_phy62x2.py` | pvvx's PHY62x2 utility (from [pvvx/THB2](https://github.com/pvvx/THB2), version 08.02.25, unmodified). The flash script uses its erase/write commands. License: `tools/uart/THB2-LICENSE.txt`. |
| `tools/uart/uart_phy62x2.py` | The original wrapper around pvvx's utility (monitor, command repeater, backup for boards with TM/RESET). Kept for boards that have those pins; see [uart-wrapper.md](uart-wrapper.md). |

## `tools/ota/`: update over the air

Protocol and image layout: [ota-protocol.md](ota-protocol.md).

| Script | What it does |
|---|---|
| `tools/ota/build_ota_image.py` | No arguments: builds `web/firmware/fix-ota.bin`, `web/firmware/wake-ota.bin` (the wake fix, built in memory from `firmware/shield-fix.bin` with `tools/patch/build_wake_patch.py`) and `web/firmware/original-ota.bin`, plus `web/firmware/manifest.json` (size, SHA-256, CRC, version, expected fingerprint). `TARGET OUT`: one stream from any full image of this firmware. Checks the result against a model of the SLB install. |
| `tools/ota/ota_flash.py` | PC equivalent of the phone page (bleak). `scan [SECONDS]`, `info ADDR` (fingerprint: original, fixed, wake or unknown), `flash ADDR fix\|wake\|original [--force]`. Remote in pairing mode (Home + Menu). |
| `tools/ota/ota_upload.py` | Flash **any** full 512 KB image over the OTA path (bleak): `scan`, `flash ADDR IMAGE.bin [--force]`. The other direction of `ota_dump.py`; use it to restore a dumped-and-patched image. |
| `tools/ota/test_ota_emulated.py` | Runs the remote's OTA service code and the SLB bootloader in Unicorn on the streams, from both starting firmwares; checks the result equals the target image, the boot CRCs, the failure paths (corrupt frame, lost frame, power cut during install) and that `web/js/ota-protocol.js` (under node) sends the same bytes as `ota_flash.py`. Prints `ALL TESTS PASS`. |
| `tools/ota/ota_js_harness.mjs` | Helper for the test: runs `web/js/ota-protocol.js` under node with a mocked Web Bluetooth GATT server. |

## `tools/ble/`: radio

| Script | What it does |
|---|---|
| `tools/ble/ble_scan.py` | `[SECONDS] [--addr MAC] [--name TEXT]`: active BLE scan that prints the raw advertising and scan-response sections (type:hex) for the remote. Raw sections need Windows (the WinRT backend of bleak). |

## `tools/re/`: reverse engineering

| Script | What it does |
|---|---|
| `tools/re/phy_re.py` | `segments IMAGE`: the partition table with a CRC check. `disasm IMAGE START END`: Thumb disassembly. `params IMAGE`: finds the GAPRole/GAPBondMgr SetParameter functions and their calls. `xref IMAGE TEXT`: code that references a string. `strings IMAGE [REGEX]`: printable strings. |

## `tools/ota/` firmware read-out (investigated, not viable)

Over-the-air firmware **reading** does not work on the stock remote; the stock bootloader will not run a
reader placed in free flash. Kept as a documented investigation — see
[firmware-dump-ota.md](firmware-dump-ota.md). Do not expect these to work on hardware.

| Script | What it does |
|---|---|
| `tools/ota/build_dumper.py` | Builds the XIP-only OTA stream that installs the reader into free flash (standard library). |
| `tools/ota/ota_dump.py` | BLE driver that would read the firmware out if the reader could run (bleak). |
| `tools/ota/reader/` | The reader's source and `build.py` (clang + ld.lld) producing `firmware/reader-ota.bin`. |
