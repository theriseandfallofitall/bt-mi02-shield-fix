# BT-MI02 (PHY6252) voice remote: firmware backup, analysis and NVIDIA Shield pairing fix

A generic Bluetooth LE voice remote, model **BT-MI02** on its label (PCB **DF-5338B**, "1766 (GI) V1.1", PHY6252 SoC in SSOP24, sold as a
Xiaomi Mi Box style remote; it advertises as `Xiaomi RC`) paired with phones but never appeared in an
**NVIDIA SHIELD Android TV**'s *Add accessory* list. This repo has everything used to fix it with only four
wires (VCC, GND, TX, RX) and no TM or reset pin:

- reading and writing the flash through the chip's ROM UART bootloader, by switching GND to power-cycle,
- the original firmware dump and a disassembly-based analysis of it,
- the root cause, found in the Shield's own Bluetooth log: Android gave the remote no device class
  (`cod is 0x000000`), so Settings filtered it out,
- a 62-byte firmware patch that fixes the advertisement (Appearance 0x0180 *remote control*, complete
  HID UUID list, general-discoverable flag), with the boot CRCs updated. After flashing it, the Shield
  lists, bonds and uses the remote.

## Fix it from your phone (no wires)

The remote has a built-in Bluetooth update feature, so the fix can be installed from a phone:

1. On an Android phone, open **https://theriseandfallofitall.github.io/bt-mi02-shield-fix/** in Chrome
   (iPhone: install the free *Bluefy* browser and open the link there).
2. Turn the TV box off, hold **Home + Menu** on the remote for 5 seconds, tap *Find remote*.
3. Tap *Fix my remote* and wait a minute or two. The page then tells you how to pair it with your TV.

The page checks it is the right remote before changing anything, and has an undo. It also offers an
extra that lets the remote wake a sleeping Shield (confirmed working on a Shield): it renames the remote
*SHIELD Remote*, because the Shield disconnects other remotes when it sleeps ([why](docs/research/shield-remote-firmware.md)). How it works:
[docs/ota-protocol.md](docs/ota-protocol.md). The problem is probably not Shield-only: any Android TV /
Google TV box using the standard *Add accessory* screen likely hides this remote
([research](docs/research/pairing-buttons-and-hosts.md); only the Shield has been tested).

## Run (wired, over UART)

```sh
python -m pip install -r requirements.txt

# easiest: back up your remote, patch your own backup, flash and verify (reconnect GND when asked)
python tools/patch/fix_remote.py all COM3

# faster, no backup: checks the chip has the known firmware, then flashes the published fix
python tools/patch/fix_remote.py quick COM3

# rebuild the fixed image from the original dump (standard library only)
python tools/patch/build_shield_patch.py firmware/original-dump.bin shield-fix.bin

# flash only the 4 changed sectors; reconnect the board's GND when asked
python tools/uart/flash_sectors_phy6252.py COM3 firmware/shield-fix.bin 0x3000 0x24000 0x2e000 0x32000

# back to the original firmware
python tools/uart/flash_sectors_phy6252.py COM3 firmware/original-dump.bin 0x3000 0x24000 0x2e000 0x32000
```

Wiring, the GND power-cycle trick, backups and verification are in
[docs/hardware-and-flashing.md](docs/hardware-and-flashing.md). The firmware is a dump of a commercial
product, published for interoperability research; its rights belong to its owners. Flash at your own risk.
The bootloader is in mask ROM, so a bad write can always be reverted over UART.

## Repo map

- `firmware/`: the original 512 KB flash dump and the patched image (hashes in [docs/firmware-analysis.md](docs/firmware-analysis.md)); `reader-ota.bin` belongs to the read-out investigation in [docs/firmware-dump-ota.md](docs/firmware-dump-ota.md).
- `tools/`: scripts, by group: `uart/` (ROM bootloader dump, flash, verify, log), `patch/` (build and emulator-test the fix), `ble/` (advertisement scanner), `ota/` (over-the-air update images, PC tool and emulator test), `re/` (disassembly helpers). Every script is listed in [docs/tools.md](docs/tools.md).
- `web/`: the phone page that applies the fix over Bluetooth; `web/js/ota-protocol.js` speaks the remote's update protocol, `web/firmware/` holds the update images built by `tools/ota/build_ota_image.py`.
- `docs/`: one document per topic (index below).
- `.github/`: the workflow that publishes `web/` to GitHub Pages.
- `.githooks/`: the pre-commit layout check (turn it on in a fresh clone with `git config core.hooksPath .githooks`).

## Docs

| Doc | What it covers |
|---|---|
| [docs/hardware-and-flashing.md](docs/hardware-and-flashing.md) | Board, wiring, entering the ROM bootloader without TM/RESET, dump/flash/verify/restore, the remote's UART log and pairing combo |
| [docs/firmware-analysis.md](docs/firmware-analysis.md) | Flash map, partition tables and CRCs, BLE identity, advertising, HID report map, GATT, security, connection parameters, firmware images and hashes |
| [docs/shield-pairing-fix.md](docs/shield-pairing-fix.md) | The Shield problem, how it was traced, root cause, the patch byte by byte (hook source included), verification and results |
| [docs/research/pairing-buttons-and-hosts.md](docs/research/pairing-buttons-and-hosts.md) | Which buttons start pairing (key-id to HID usage table) and whether the Shield problem affects other Android TV hosts |
| [docs/research/shield-remote-firmware.md](docs/research/shield-remote-firmware.md) | Original 2019 SHIELD remote ("Friday") firmware, why the stock BT-MI02 cannot wake a sleeping Shield, and the rename fix that lets it |
| [docs/ota-protocol.md](docs/ota-protocol.md) | The remote's over-the-air update service and bootloader: GATT layout, commands, image layout, failure handling, BLE fingerprint |
| [docs/firmware-dump-ota.md](docs/firmware-dump-ota.md) | Reading firmware out over Bluetooth: designed, built, and why it is blocked on the stock remote; what works instead (upload) |
| [docs/tools.md](docs/tools.md) | Every script: what it does, usage, dependencies |
| [docs/uart-wrapper.md](docs/uart-wrapper.md) | The original `uart_phy62x2.py` wrapper this work started from, and why it needed replacing for this board |
| [docs/moves.md](docs/moves.md) | Files moved or renamed, old path → new path |

## License

Scripts written for this repo: MIT ([LICENSE](LICENSE)). `tools/uart/rdwr_phy62x2.py` is pvvx's
utility from [pvvx/THB2](https://github.com/pvvx/THB2), under its own permissive source license
(`tools/uart/THB2-LICENSE.txt`). The firmware images are not covered by either license.
