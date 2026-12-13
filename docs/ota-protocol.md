# Over-the-air update protocol

How the BT-MI02 firmware updates itself over Bluetooth LE, worked out from `firmware/original-dump.bin`
(the OTA code is the same in `firmware/shield-fix.bin`). The phone page (`web/js/ota-protocol.js`) and
the PC tool (`tools/ota/ota_flash.py`) implement it; `tools/ota/build_ota_image.py` builds the images;
`tools/ota/test_ota_emulated.py` runs the remote's own code on them. Flash map and boot table:
[firmware-analysis.md](firmware-analysis.md). Commands and setup: [tools.md](tools.md).

**Proven** below means read from the disassembly and, where marked *(emulated)*, run in Unicorn by
`test_ota_emulated.py` on the real firmware bytes. **Inferred** means read from the code but not run,
or depending on hardware (radio, flash timing) that nothing here can exercise. No step has been tried
on a real remote yet.

## Summary

1. Put the remote in pairing mode (Home + Menu, see
   [research/pairing-buttons-and-hosts.md](research/pairing-buttons-and-hosts.md)) and keep the TV it is
   bonded to off. Connect. No pairing or encryption is needed.
2. Turn on notifications on 0xFED8, then within 10 s send any OTA command (the page sends 0x20).
3. Send 0x22 with the stream size and CRC. The remote erases its staging area and replies 0x23.
4. Send the stream in 16-byte frames (command 0x2F), 16 frames per group. The remote acks each group
   with 0x24.
5. Send 0x25. The remote checks the stream CRC, marks it `OTAF`, replies 0x26 and resets 3 s later.
6. On that reset the SLB bootloader checks every segment CRC, installs, clears the mark and boots the
   new firmware (about a second, no radio). Bonds and the Bluetooth address are untouched.

## GATT layout

Service 0xFEB3 (Alibaba "AIS" UUIDs), 13 attributes, registered at boot by 0x1102F65C
(`GATTServApp_RegisterService` 0x110239A4, table at RAM 0x1FFF8D08, callbacks 0x11032A88). The table
is initialised data (decompressed by the app's scatter-load at 0x1FFF1F2C, values checked *(emulated)*).

| Handle order | UUID | Properties (0x1FFF8DD8) | Permissions | Use |
|---|---|---|---|---|
| 0 | 0x2800 | | read | Service 0xFEB3 |
| 1-2 | 0xFED4 | 0x02 read | read, write | Readable buffer 0x1FFFC02C; not used by the update |
| 3-4 | 0xFED5 | 0x08 write | read, write | **Commands** (write with response) |
| 5-7 | 0xFED6 + CCCD | 0x22 read, indicate | read, write | Indications; the OTA code never sends on it |
| 8-9 | 0xFED7 | 0x04 write without response | read, write | **Data frames** (and 0x25) |
| 10-12 | 0xFED8 + CCCD | 0x12 read, notify | read, write | **Every reply**: enable notifications (CCCD `01 00`) |

- Permissions are plain read/write (0x01/0x03): no encryption, authentication or authorisation, so
  the phone needs **no bonding** *(proven: table bytes; the write callback 0x1102F779 only refuses
  attributes with the authorise bit, which none have)*.
- The write callback copies the value and calls the message handler 0x1102F560 for a write to any of
  FED4-FED8 (it ignores which one). The PC and phone tools use FED5 for commands and FED7 for data.
- Replies go out through 0x1102F8A4 with type 4 = notify on FED8. It sends nothing unless that CCCD is
  set to notifications (`GATTServApp_ReadCharCfg` == 1 at 0x1102F90E). Indication (type 2) is never used.
- Writes are at most 20 bytes (default ATT MTU 23) in both tools; nothing relies on a larger MTU or on
  long (prepared) writes.
- The Web Bluetooth blocklist blocks none of 0x1800, 0x180A, 0xFEB3 or their characteristics; CCCD
  writes are blocked for pages, but `startNotifications()` sets it.

## Frame format

Every write and every reply (packet builder 0x1102F160):

| Byte | Bits | Meaning |
|---|---|---|
| 0 | 0-3 | Message id. Replies 0x21/0x23/0x11/0x13 echo the request's id; 0x24 and 0x26 use 0. Never checked. |
| 0 | 4 | Encrypted flag. Always 0. With 1 the length checks change to 16 but nothing decrypts: there is no AES or key in the app. |
| 0 | 5-7 | Version, 0 |
| 1 | | Command |
| 2 | 4-7 / 0-3 | Last frame index of the group / this frame's index. Must satisfy last >= index (0x1102F14E). |
| 3 | | Payload length (the handler uses this, not the ATT length) |
| 4.. | | Payload |

Validity check 0x1102F0E4: at least 4 bytes, command in the list at 0x11032A5C (21 entries: `02 04 03 05
06 10 11 12 13 14 15 20 21 22 23 2F 24 25 26 FE FF`), last >= index. A rejected frame gets no reply.
Before each accepted message the handler calls the keep-alive hook 0x1102F630 *(emulated)*, which stops
the 10 s "pair timeout" timer (0x11031800) and turns off slave latency (0x11027198, inferred).

## Commands

| Cmd | Direction | Payload | Handler | Reply |
|---|---|---|---|---|
| 0x20 | phone | 1 byte (0) | 0x1102F5D6, needs length 1 | 0x21 |
| 0x21 | remote | `type` (0, or FF if the request byte was non-zero), u32 LE **0x00010000** (`00 00 01 00`), hard-coded | 0x1102F064 | |
| 0x22 | phone | 12 bytes, LE: `u8 image_type, u32 version, u32 size, u16 crc, u8 flag` | 0x1102F3AC, needs length 12 | 0x23 |
| 0x23 | remote | `01, u32 0, 0F`: accepted, resume offset 0, 15 | 0x1102EFAC | |
| 0x2F | phone | up to 255 bytes of stream (tools: 16) | 0x1102F2C4 | 0x24 at the end of each group |
| 0x24 | remote | `u8 (last<<4 \| index), u32 LE bytes received` | 0x1102EF50 | |
| 0x25 | phone | 1 byte (any), needs length 1 | 0x1102F1B4 | 0x26, then reset |
| 0x26 | remote | `01` CRC matched, `00` it did not | 0x1102EF0C | |
| 0x10 | phone | any | 0x1102F314 | 0x11 with 16 bytes of whatever is in the reply buffer: the AIS authentication is a stub |
| 0x12 | phone | 1 byte | 0x1102F00C | 0x13 with that byte; sets a flag nothing reads |

0x22 details (proven): `version` is stored at 0x1FFF8C94 and never read; `size` at 0x1FFF8C9C; `crc` at
0x1FFF8CC6; `image_type` and `flag` are ignored. If `size` > 0x2B000 (176 KB) or the flash-ready check
0x110206C0 fails, the remote **does not reply** (the tools time out after 30 s). Otherwise it erases
ceil(size / 4096) sectors from 0x55000 (0x1102F456 loop, `hal_flash_erase` 0x110206CC) **inside the
write callback**, then replies. The image here is 111 KB, so 28 sectors.

0x2F details (proven *(emulated)*): the remote keeps `received` (bytes) and `expected` (frame index).
A frame whose index equals `expected` is written to flash 0x55000 + `received`, which must be 4-byte
aligned (0x1102F4E8), and `received` grows by the frame's length. When index == last it replies 0x24
and `expected` goes back to 0. A frame with the wrong index is dropped and answered with a 0x24 giving
`received`, so the sender can resend from there. Write errors are ignored by the handler.

0x25 details (proven *(emulated)*): CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF, 0x1102F0B4) over
`size` bytes at flash 0x55000; writes `OTAF` at 0x55000 **whether or not the CRC matched**; replies
0x26; then calls the completion handler 0x1102F540 (pointer at 0x1FFF8CC0), which starts a 3 s OSAL
timer. Its expiry (event 1 of the OTA task, 0x110250C0) prints `slb ota over to reset` and resets
(0x11020390). So the 0x26 reply has 3 s to reach the phone (inferred: radio timing).

## Sequence the tools use

1. Connect; get 0xFEB3; enable notifications on FED8.
2. `00 20 00 01 00` on FED5 → expect 0x21 `00 00 00 01 00`. This must come within 10 s of connecting:
   on connect the app starts a 10 s timer (0x11025DA4, event 8) that disconnects (`pair timeout`,
   0x11025B68 → 0x11022E40, which disconnects with reason 0x13: name inferred) unless pairing completes or an OTA message
   stops it.
3. `01 22 00 0C` + 12-byte payload on FED5 → wait up to 15 s for 0x23 with first byte 1; if nothing, send 0x22
   once more (it is safe to repeat: it erases again and resets the counters) and wait 20 s.
4. Frames `00 2F (last<<4|i) 10` + 16 bytes on FED7, groups of 16 frames (last = 15, the final group
   shorter). After each group wait up to 5 s for 0x24 whose `received` equals the group's end. If it is
   lower but inside the group, wait 0.5 s, drop queued replies and resend from that frame (8 tries).
   Frames are paced 8 ms apart, doubling after each loss up to 64 ms: on hardware (2026-12-12, Android
   Chrome) back-to-back frames were dropped every few groups. If no 0x24 comes within 5 s, the
   group's last frame (or the 0x24) was lost: resend the last frame once. That is always safe: it is
   accepted if it was the missing one, otherwise the remote answers with its position.
5. `02 25 00 01 01` on FED7 → wait up to 4 s for 0x26 or a disconnect. `00` = failure (the SLB will
   refuse the stream too, see below); `01` or nothing = done.

Message ids: 0 for 0x20, 1 for 0x22, 2 for 0x25, 0 for data. `ota-protocol.js` and `ota_flash.py`
produce byte-identical writes for both images *(emulated: 6940 and 6934 writes)*. With write-without-
response at one or two frames per 12.5 ms connection event, the transfer should take about 1-2 minutes
(inferred).

## The stream and the staging area

The stream is written verbatim from flash 0x55000 (the app limits it to 0x55000-0x7FFFF). The SLB reads:

| Stream offset | Content |
|---|---|
| 0x0000 | `FF FF FF FF`; the app writes `OTAF` over it at the end (flash writes only clear bits) |
| 0x0004 | u32 N = number of entries, 2 to 32 (0x1FFF35EE) |
| 0x0010 | Entry 0, a marker: second word's top half must be 0xFFFF (0x1FFF3600). Ours: `0, FFFFFFFF, 0, FFFFFFFF` |
| 0x0020 + 16·(i-1) | Entry i: `u32 offset (from 0x56000), u32 run address, u32 size (≤ 0x4010), u32 CRC-16/ARC of the data` |
| 0x1000 | Entry data (flash 0x56000 + offset) |

Run address 0x11xxxxxx = "XIP" entry: the SLB erases the 4 KB sectors it covers and writes the data
there. Any other run address = "SRAM" entry: its data goes to 0x11011000 + a running offset and it
gets a row in the new boot table.

### What the SLB does with it (0x1FFF35B4, run on every boot before the app; proven *(emulated)*)

1. No `OTAF` at 0x55000 → normal boot.
2. N out of range or bad marker → write `00000000` over `OTAF`, normal boot.
3. **Check pass** 0x1FFF3360: for entries 1..N-1, size ≤ 0x4010 and CRC-16/ARC (0x1FFFF4D4, nibble
   table at 0x1FFFF774) of the staged data == the entry's CRC. Any failure → clear `OTAF`, boot the old
   firmware, nothing erased. (The secure-boot variants behind 0x1FFFF4C4 are off on this unit: the
   plain-CRC fix boots on hardware.)
4. **Install** 0x1FFF344C (taken when any entry runs at 0x1FFFxxxx): erase 0x3000 and 0x11000-0x1FFFF;
   for each entry in order, XIP → erase its sectors and write it; SRAM → write to 0x11011000 + offset
   and, from entry 1, add `{offset, run, size, crc}` at 0x3010 + 16·k. Then write the table header
   `{k, 1, 0, FFFFFFFF}` at 0x3000 and clear `OTAF`. (The other path, 0x1FFF350C for XIP-only streams,
   would leave a one-entry table and lose the SRAM segments: never use it.)
5. The boot loader (0x1FFFF55E) reads the table at 0x3000, checks the CRC of every entry, copies the
   SRAM segments and jumps through 0x1FFF183C.

### How our streams use it

`build_ota_image.py` makes the install reproduce the target image exactly, so a remote updated over the
air is byte-identical (flash 0x00000-0x54FFF) to one flashed over UART, and the UART tools keep working:

- 8 dummy SRAM entries (run 0x1FFF0000, size 0, CRC 0) select the install path and make the SLB's final
  header write `{8, 1, 0, FFFFFFFF}` land on our own header `{8, 0, 0, 0}` with no change.
- XIP entries, after the dummies, rewrite: the boot table sector 0x3000 (0x90 bytes), the SRAM-image
  area 0x11000-0x1837F, and the app 0x20000-0x32D8F in 16 KB pieces. Each piece reaches into its last
  sector, so every app sector 0x20000-0x32FFF is erased and rewritten.
- 17 entries; `fix-ota.bin` 110992 bytes, `wake-ota.bin` 111072 bytes, `original-ota.bin` 110896 bytes (sizes, SHA-256 and CRC in
  `web/firmware/manifest.json`).
- Never written: 0x0000-0x2FFF (boot info, SLB table), 0x4000 (Bluetooth address), 0x5000-0x7FFF (SLB),
  0x3C000-0x3DFFF (pairing store), 0x3F000 (IR-learn data, written by 0x1102D138). Checked by the builder
  and the test.

Proven *(emulated)*, from both starting firmwares: after the SLB run, flash 0x00000-0x54FFF equals
`shield-fix.bin` (or `original-dump.bin`) byte for byte, `OTAF` is cleared, the boot loader's CRC checks
pass and every SRAM segment lands in RAM as from the target; a second boot is a plain boot.

## Failure and power loss

| When | What happens | Status |
|---|---|---|
| Link drops before 0x25 | Only the staging area changed; the remote keeps its firmware. Start again: 0x22 erases and resets the counters. | proven (code) |
| A frame corrupted on the way | The 0x26 reply says `00`; the app still writes `OTAF` and resets; the SLB's check pass fails, clears `OTAF`, old firmware boots | proven *(emulated)* |
| A frame lost | 0x24 reports the remote's position; the tools resend from there | proven *(emulated)* |
| Power lost after `OTAF`, during the install | `OTAF` is cleared only at the very end and the staged data is never erased by the SLB, so the next boot checks and installs again | proven *(emulated, cut after 1, 10, 25 and 40 flash operations)* |
| Stream with valid CRCs but wrong content | Installed and booted. Only a bug in our builder could cause it; the test compares the result with the target. | - |
| Long erase in 0x22 | The 28-sector erase blocks the remote inside the write; if it outlasts the link's supervision timeout the link drops before any data is sent. Retry. | inferred |

The ROM UART bootloader is in mask ROM, so a remote that does not boot can always be recovered with
`tools/patch/fix_remote.py` and a backup (or the published images) over UART.

## Fingerprint over BLE

What a phone can read without bonding, all plain-read attributes:

| Value | Where | Original | Fixed |
|---|---|---|---|
| GAP Appearance 0x2A01 | set by `GGS_SetParameter(1, 2, …)` at 0x11024994 | `C4 03` (0x03C4) | `80 01` (0x0180) |
| GAP Device Name 0x2A00 | 21-byte buffer from 0x11032554 | `Xiaomi RC` (may be followed by NULs) | same |
| DIS Firmware Revision 0x2A26 | 0x110324BB | `1766_HRM2199_240614P` | same |
| DIS PnP ID 0x2A50 | RAM 0x1FFF8580 (scatter-loaded, checked *(emulated)*) | `01 17 27 B9 32 4C 4A` (SIG source, vendor 0x2717, product 0x32B9, version 0x4A4C) | same |
| OTA 0x20 → 0x21 payload | 0x1102F064 | `00 00 00 01 00` | same |

The fix changes the Appearance **characteristic** (code at 0x11024984/0x1102498C), not just the
advertisement. Verdict (`readFingerprint`, mirrored in `ota_flash.py`): firmware revision and OTA reply
must match; PnP vendor/product must match if readable; name `SHIELD Remote` with Appearance 0x0180 (or unreadable)
= wake (the wake fix, [research/shield-remote-firmware.md](research/shield-remote-firmware.md)); otherwise the name must be
`Xiaomi RC` if readable, then Appearance 0x03C4 = original, 0x0180 = fixed, unreadable = compatible, anything else = unknown. The DIS strings other than 0x2A26 are the TI
defaults (`Model Number`, …). The values come from the firmware image; none has been read from a live
remote over the air yet (the PnP and name values were seen in the Shield's log). Expected values are in
`web/firmware/manifest.json` (`fingerprint`).

## Hardware results

2026-12-12, Samsung S25 Ultra, Chrome 158 (Android), one BT-MI02 previously fixed over UART:

| Run | Result |
|---|---|
| Fingerprint, fixed unit | Appearance `80 01`, revision `1766_HRM2199_240614P`, PnP `01 17 27 B9 32 4C 4A`, 0x21 `00 00 00 01 00`: verdict *fixed* |
| fixed → original | 0x23 in under 1 s; one lost frame, one resync; 0x26 `01`; about 2 min |
| Fingerprint after reboot | Appearance `C4 03`: verdict *original* (the install worked) |
| original → fixed | one resync; 0x26 `01`; about 2.5 min |

Back-to-back frames (first version, no gap) lost data every few groups and stalled; the paced sender
above fixed it.

## What blocks or limits a phone-only update

- **The remote must be reachable.** A bonded remote only advertises to its host; put it in pairing mode
  (Home + Menu) and keep the TV off or out of range so it does not reconnect first. After the update the
  remote reboots and goes back to directed advertising to its TV; to read the fingerprint again, pair
  mode again.
- **10 s after connecting** the remote disconnects unless an OTA command (or pairing) has arrived.
- **Platforms:** Web Bluetooth works in Chrome on Android, Windows, ChromeOS and Linux. Not in Safari or
  any iOS browser except Bluefy-style apps; macOS hides the GAP service, so Appearance is unreadable there
  and the verdict is "unknown".
- **Bonding/encryption:** not needed and not asked for (pairing mode 1 = wait for the central).
- Seen on hardware (see Hardware results): about 2 min per update, the 28-sector erase did not drop the
  link, and 0x26 reached the phone before the reset. Only one unit and one phone tested.
