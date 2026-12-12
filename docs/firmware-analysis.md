# Firmware analysis

Static analysis of `firmware/original-dump.bin`: Capstone disassembly of the execute-in-place code, with
the hook checked in the Unicorn emulator. The UART log and over-the-air scans confirm the findings. The
Shield problem and its fix are in [shield-pairing-fix.md](shield-pairing-fix.md); the tools are
described in [tools.md](tools.md).

## Firmware images

| File | What | SHA-256 |
|---|---|---|
| `firmware/original-dump.bin` | Full 512 KB flash, read over UART before any change | `7055186e1f816ab392030c26808cda77dea9e664d4ce3949847ecafc109d4ee1` |
| `firmware/shield-fix.bin` | The same with the Shield fix; differs only in sectors 0x3000, 0x24000, 0x2E000, 0x32000 | `dbb8b87a56b738dbc58d2e6369fcd6e33d98e6063a7ec445936dc11588ee1e60` |

`tools/patch/build_shield_patch.py` rebuilds `shield-fix.bin` from `original-dump.bin` byte for byte.

The dump contains this unit's Bluetooth address (0x4000) and an empty pairing store (0x3C000): it was
read before the remote was paired with anything. The address `55:66:55:1A:EE:CE` looks like a
factory default rather than an assigned one. Its first byte has the multicast bit set, so other units
of this remote probably share it.

## Identity

| Item | Value | Where |
|---|---|---|
| Model (label) | BT-MI02 | case label |
| Chip | PHY6252 (ROM reports `6222M005`, flash id 0x13600B = 512 KB) | `rdrev+` |
| SDK | PHY62xx SDK `03010303` | boot log |
| Build tag | `1617_0315` | boot log |
| Complete name (scan response) | `Xiaomi RC` | flash 0x180CC |
| Short name (advertising) | `MI RC` | advertising data |
| Profile | Copy of the Xiaomi Mi Box BLE voice remote | |
| USB-style ids (PnP / HID) | vendor 0x2717 (Xiaomi), product 0x32B9 | Shield log, Device Information service |
| Voice | Google ATV Voice service `AB5E0001-…` to `AB5E0004-…` (`get voice caps 0.4`), plus a Xiaomi vendor report | 0x32864 |
| GATT Appearance | 0x03C4 *gamepad* in the original, 0x0180 *remote control* after the fix | code 0x11024984 |
| IR | IR LED driver; `ir_app_init`, `NO IR LEARN` | boot log |

## Flash map

| Offset | Size | Contents |
|---|---|---|
| 0x00000 | 4 KB | Empty (0xFF) |
| 0x01000 | | Boot info words (`15 08 11 08 …`), data at 0x1800 |
| 0x02000 | | OTA bootloader ("SLB") partition table |
| 0x03000 | 4 KB | **App partition table**, with per-segment CRCs (below) |
| 0x04000 | | Device data: Bluetooth address (stored reversed: `ce ee 1a 55 66 55`) and small config values |
| 0x05000 | ~0x2A00 | SLB OTA bootloader code (has the `[Hard fault handler]` / `[OSAL]` strings) |
| 0x11000 | 0x7370 | Images of the SRAM segments (copied to 0x1FFF0000–0x1FFF878C at boot) |
| 0x20000 | 0x12D2C | **App code, executed in place** at 0x11020000–0x11032D2C |
| 0x32D30 | | Free (0xFF): the fix places its 88-byte hook here |
| 0x3C000 | 8 KB | Flash file system (pairing records, settings): two empty sector headers in the dump |
| 0x3E000 | to 0x80000 | Empty |

The app has an OTA GATT service (0xFEB3) that stages an image at 0x55000; the SLB bootloader at
0x5000 checks and installs it on the next boot. Protocol, image layout and fingerprint:
[ota-protocol.md](ota-protocol.md). UART stays the recovery path.

### App partition table and boot CRCs

Flash 0x3000: `u32 count` (8), then 16-byte entries `flash_addr, run_addr, size, crc16` from 0x3010.

| flash | run | size | CRC (original) |
|---|---|---|---|
| 0x11020000 | 0x11020000 | 0x4000 | 0x4BBB |
| 0x11024000 | 0x11024000 | 0x4000 | 0x15D4 (0xCB86 after the fix) |
| 0x11028000 | 0x11028000 | 0x4000 | 0xE219 |
| 0x1102C000 | 0x1102C000 | 0x4000 | 0xE9D4 (0xBCBF after the fix) |
| 0x11030000 | 0x11030000 | 0x2D2C | 0x4DCC |
| 0x00000000 | 0x1FFF0000 | 0x040C | 0xE157 |
| 0x00000414 | 0x1FFF1838 | 0x4000 | 0x5FC2 |
| 0x0000441C | 0x1FFF5838 | 0x2F54 | 0x3314 |

SRAM entries hold offsets from 0x11000. The CRC is **CRC-16/ARC** (polynomial 0x8005 reflected as
0xA001, initial value 0, no final XOR) over each segment. The boot code checks it: an image with a
stale CRC does not start. It doesn't respond and prints nothing on UART, which is exactly what the
first patch attempt did. `python tools/re/phy_re.py segments IMAGE` prints and checks the table.

## Advertising (original, as received over the air)

Windows BLE scan of the remote in pairing mode: public address `55:66:55:1A:EE:CE`, `ADV_IND`, RSSI
about −40 dBm at 1 m.

| AD type | Data | Meaning |
|---|---|---|
| 0x01 flags | `05` | LE **Limited** Discoverable, BR/EDR not supported |
| 0xFF manufacturer | `00 00` | company 0x0000, no payload |
| 0x08 short name | `MI RC` | |
| 0x02 UUID16, *incomplete* list | `12 18` | 0x1812 HID |
| 0x0D class of device | `04 05 00` | Peripheral / **Joystick** (a remote control is 0x0C) |
| 0x0A TX power | `00` | 0 dBm |
| scan response 0x09 | `Xiaomi RC` | complete name |

No Appearance (0x19) field. The data is 26 bytes (0x1A). The firmware builds it in a RAM buffer at
0x1FFF87B7 (0x1F bytes) and passes it to `GAPRole_SetParameter(0x307 GAPROLE_ADVERT_DATA, len, buf)`.
Three call sites do this: normal, pairing and directed modes (0x11024936, 0x1102EC92, 0x1102EDC4).
The scan response lives at 0x1FFF87D6.

## HID report map

At flash 0x32790, 0x7A (122) bytes.

| Report id | Usage page | Content |
|---|---|---|
| 0x01 | Consumer (0x0C) | Input: one 16-bit usage, 0–0x29C (Home, Back, Volume, media keys) |
| 0x08 | Vendor 0xFF01 | Input: 20 bytes (Xiaomi voice/audio) |
| 0x04 | Vendor 0xFF01 | Output: 1 byte |
| 0x0B | Keyboard (0x07) | Input: standard 8-byte boot-style keyboard report; Output: 5 LED bits |

## Security

Set through `GAPBondMgr_SetParameter` (function 0x11022778), mostly at 0x110249B8:

| Parameter | Value | Meaning |
|---|---|---|
| 0x400 pairing mode | 1 | Wait for the central's pairing request |
| 0x402 MITM | 0 | No MITM protection |
| 0x403 IO capabilities | 3 | NoInputNoOutput, so pairing is **Just Works** |
| 0x406 bonding | 1 | Bonding on |
| 0x408 passkey | 0 | |
| 0x40D auto-sync white list | 0 (set at run time at 0x11024346) | |
| LE Secure Connections | Not supported | Legacy pairing only (TI-derived stack) |

## Connection parameters requested

Set through `GAPRole_SetParameter` (function 0x11022BC4) at 0x110248E2:

| Parameter | Normal | Alternate (when 0x1FFF6ED5 returns non-zero) |
|---|---|---|
| Parameter update | enabled | enabled |
| Interval min / max | 10 / 10 → 12.5 ms | 12.5 ms |
| Slave latency | 99 | 0 |
| Supervision timeout | 1500 → 15 s | 100 → 1 s |

## Behaviour found in the code

- **Pairing:** the keys with firmware ids 7 + 5, held for about 5 s, start undirected advertising
  (`app_start_pair`, `pair_adv_init`). Otherwise a bonded remote only does directed advertising to
  its last host (`app_direct_adv`), so a new host can't see it.
- **Factory test dongle:** after bonding, the peer address is compared with `01:23:45:67:89:AB`
  (`bond MAC:` at 0x1102641C, referenced from 0x11026436). A match switches the remote into a test
  mode. It doesn't filter normal hosts.
- **Disconnects:** the handler at 0x110287B4 logs `[DISC].reason` and returns to advertising. There
  is no host-specific rejection anywhere.
- **Other strings worth knowing:** `clear dongle pair record` (0x24A30), `pair timeout` (0x25B96),
  `pair succ` (0x25D08). `python tools/re/phy_re.py strings IMAGE pair` lists them.

## Key functions

| Address | Function |
|---|---|
| 0x11022BC4 | `GAPRole_SetParameter` |
| 0x11022778 | `GAPBondMgr_SetParameter` |
| 0x110248E2 | Connection-parameter setup |
| 0x11024936 / 0x1102EC92 / 0x1102EDC4 | Advertising-data calls (redirected by the fix) |
| 0x11024980 | GATT Appearance setup (`movs r1,#0xC4` … `strb r5,[r0,#9]`) |
| 0x110287B4 | Disconnect handler |
| 0x11032D30 | Fix hook (free flash in the original) |

`python tools/re/phy_re.py params IMAGE` finds the two SetParameter functions by their parameter ids
and lists every call with its arguments.
