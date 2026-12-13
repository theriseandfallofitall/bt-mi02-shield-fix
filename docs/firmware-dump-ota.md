# Reading firmware over Bluetooth: investigated, blocked

**Question:** can a remote's firmware be *read out* over Bluetooth first, so a BT-MI02 / PHY62xx remote
whose firmware build we don't have could be patched from its own firmware, with no soldering?

**Answer: no, not on the stock remote.** The read-out itself was designed, built and proven correct in
emulation, but the chip's boot design blocks the one step that makes it useful. The reasoning, the proof
and what *does* work are below. The write direction ([ota_upload.py](../tools/ota/ota_upload.py)) works.

## Why a phone can't read the firmware

The stock OTA service only **writes** (commands 0x20/0x22/0x2F/0x25, see [ota-protocol.md](ota-protocol.md)).
No stock Bluetooth command reads flash or RAM back out, and the one auth-style command returns a fixed
canned buffer, not anything that can be pointed at memory. So we can't simply ask a remote for its
firmware.

## The two-stage reader, and the wall it hits

The idea: install a tiny **reader** program into the remote's free flash over Bluetooth, let it run, and
have it stream the original firmware back (then patch on a PC and flash back with `ota_upload.py`). The
remote has ~200 KB of empty flash (`0x33000`–`0x3BFFF`, `0x40000`–`0x7FFFF`, all `0xFF`).

The SLB (second-stage bootloader) has two install paths (addresses in [ota-protocol.md](ota-protocol.md)):

- **Full install** (`0x1FFF344C`): sets the app's entry point from SRAM-segment entries, and **erases
  `0x11000`–`0x1FFFF`** — the images of the app's RAM segments.
- **XIP-only install** (`0x1FFF350C`): writes only flash-resident (XIP) entries, erases only the boot
  table (`0x3000`) and the sectors those entries cover, and **leaves `0x11000`–`0x1FFFF` and the app at
  `0x20000` intact.**

So we install the reader with the **XIP-only** path, into `0x33000`, preserving the whole original. That
part works — proven in [test_ota_emulated.py](../tools/ota/test_ota_emulated.py): after the install, the
original `0x11000`–`0x32FFF`, the Bluetooth address, the SLB and the pairing store are all untouched, and
the reader sits at `0x33000`.

**The wall:** the boot loader takes the entry point from the SRAM-segment table, not from a flash entry.
After the XIP-only install the boot table is repointed to the reader's single entry, but the jump still
lands on the original app's entry (`0x1FFF1945`), **not** the reader's reset vector (`0x11033022`). The
stock SLB never transfers control to a reader living in free flash, so the reader never runs and never
answers.

The only way to make the SLB run our code is the **full install** path — which erases `0x11000`–`0x1FFFF`,
the ~29 KB of RAM-segment images that a complete, bootable dump needs. Those bytes are not derivable from
the XIP app alone, and the reader can't copy them first because it only runs *after* the erase. Reading a
single 4 KB word to repoint the entry has the same problem: flash erases a whole sector, and there is no
read path to save it first.

**Net:** either the original survives but the reader can't run, or the reader runs but the original's
RAM-segment images are already gone. An over-the-air dump that reconstructs a bootable original is not
possible on the stock bootloader.

## What was proven in emulation

From [test_ota_emulated.py](../tools/ota/test_ota_emulated.py) (`ALL TESTS PASS`):

| Claim | Result |
|---|---|
| XIP-only install places the reader at `0x33000` and preserves `0x11000`–`0x32FFF`, BT address, SLB, pairing | proven |
| Stock SLB does **not** hand control to the free-flash reader (jumps to the original app) | proven — this is the blocker |
| The reader's own read logic (`0x2E`) returns the right flash bytes, and a full sweep reconstructs the image faithfully outside the reader's own region | proven *in isolation* (the reader cannot actually run on hardware) |
| `ota_upload.py`: an arbitrary full image → OTA stream → SLB install == target | proven (hardware-viable) |

RF/BLE bring-up in the reader was **not** validated (no radio in emulation) and is moot given the blocker.

## What works, and the recommendation

- **[ota_upload.py](../tools/ota/ota_upload.py)** flashes any full 512 KB image over the stock OTA path —
  the proven direction. Use it to restore a dumped-and-patched image or to flash the published images to a
  compatible remote.
- **To add support for a new firmware build:** take **one** wired (UART) dump of that build — see
  [hardware-and-flashing.md](hardware-and-flashing.md) — patch it with
  [build_shield_patch.py](../tools/patch/build_shield_patch.py), add it to the page's manifest. After that,
  every remote of that build updates from a phone with no wires. One wired dump per *build*, not per remote.

## The investigation artifacts (kept, not working)

Marked non-viable in their own headers. Kept as evidence for the finding above:

- [tools/ota/reader/](../tools/ota/reader/) — the reader's source (`start.c`, `reader_ota.c`,
  `reader_ble.c`, `rom.h`, `reader.ld`) and `build.py` (needs clang + ld.lld; produces
  `firmware/reader-ota.bin`, which is committed so the emulation test runs without a toolchain).
- [tools/ota/build_dumper.py](../tools/ota/build_dumper.py) — builds the XIP-only install stream.
- [tools/ota/ota_dump.py](../tools/ota/ota_dump.py) — the BLE driver that would read the firmware out *if*
  the reader could run.
- `firmware/reader-ota.bin` — the built install stream, used by the emulation test.
