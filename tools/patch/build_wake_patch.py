"""Build the Shield wake fix on top of the Shield pairing fix (standard library only).

Usage:  python tools/patch/build_wake_patch.py firmware/shield-fix.bin out.bin

Why: when the Shield goes to sleep, NVIDIA's Bluetooth manager disconnects every HID remote whose name is
not an NVIDIA one, so the BT-MI02 has no link left to wake it with. NVIDIA remotes are recognised by
name only ("SHIELD Remote" for an LE device). Full explanation: docs/research/shield-remote-firmware.md.

What it changes, on top of build_shield_patch.py's output:
  1. Two 8-byte hooks at 0x11032D88 / 0x11032D90 (blank flash after the pairing-fix hook). Each loads a
     pointer to a constant in flash and a length, then tail-calls GAPRole_SetParameter (0x11022BC4),
     which clears and copies the data into its own 31-byte buffers, so the RAM templates stay unused.
       advertising data (31 bytes): flags 06, Appearance 0x0180, complete name "SHIELD Remote",
                                    complete UUID16 list 0x1812, class of device 0x000C05 (TX power dropped)
       scan response   (15 bytes):  complete name "SHIELD Remote"
  2. The three advertising-data calls (0x11024936, 0x1102EC92, 0x1102EDC4) now call the advertising hook
     instead of the pairing-fix hook, and the three scan-response calls (0x11024944, 0x1102ECA0,
     0x1102EDD2) call the scan-response hook instead of GAPRole_SetParameter.
  3. The GAP Device Name constant at 0x11032554 (21 bytes, zero padded): "Xiaomi RC" -> "SHIELD Remote".
  4. The CRC-16/ARC of segment 0x11030000 in the partition table at 0x3000 is recomputed.
Only sectors 0x3000, 0x24000, 0x2E000 and 0x32000 differ from the original, as with the pairing fix.
"""
import hashlib
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_shield_patch import (FLASH_SECTORS, HOOK, PART_TABLE, REGION_SHA256_PATCHED, SET_PARAM, XIP,  # noqa: E402
                                bl, crc16_arc, region_hash, replace)

NAME = b"SHIELD Remote"
ADV_DATA = (bytes.fromhex("020106" "03198001") + bytes([len(NAME) + 1, 0x09]) + NAME
            + bytes.fromhex("03031218" "040d0c0500"))
SCAN_RSP = bytes([len(NAME) + 1, 0x09]) + NAME
assert len(ADV_DATA) == 31 and len(SCAN_RSP) == 15

BASE = 0x11032D88               # first blank word after the pairing-fix hook
ADV_HOOK, SCAN_HOOK = BASE, BASE + 8
ADV_CONST, SCAN_CONST = BASE + 0x1C, BASE + 0x3C
ADV_SITES = (0x11024936, 0x1102EC92, 0x1102EDC4)
SCAN_SITES = (0x11024944, 0x1102ECA0, 0x1102EDD2)
DEVICE_NAME = 0x11032554
GAP_DEVICE_NAME_LEN = 21

# Thumb (Cortex-M0):
#   adv:  ldr r2,[pc,#12] (=ADV_CONST); movs r1,#31; ldr r3,[pc,#16] (=SET_PARAM|1); bx r3
#   scan: ldr r2,[pc,#8]  (=SCAN_CONST); movs r1,#15; ldr r3,[pc,#8]  (=SET_PARAM|1); bx r3
CODE = (struct.pack("<8H", 0x4A03, 0x211F, 0x4B04, 0x4718, 0x4A02, 0x210F, 0x4B02, 0x4718)
        + struct.pack("<3I", ADV_CONST, SCAN_CONST, SET_PARAM | 1)
        + ADV_DATA + b"\x00" + SCAN_RSP)
assert BASE + len(CODE) == SCAN_CONST + len(SCAN_RSP)

REGION_SHA256_WAKE = "ed1dce343ea01154b32f9d41fa1997e3e28bf06af42896aeaeb0b85aae64ef4d"


def apply(img):
    replace(img, BASE, b"\xff" * len(CODE), CODE)
    for site in ADV_SITES:
        replace(img, site, bl(site, HOOK), bl(site, ADV_HOOK))
    for site in SCAN_SITES:
        replace(img, site, bl(site, SET_PARAM), bl(site, SCAN_HOOK))
    old = b"Xiaomi RC".ljust(GAP_DEVICE_NAME_LEN, b"\x00")
    replace(img, DEVICE_NAME, old, NAME.ljust(GAP_DEVICE_NAME_LEN, b"\x00"))
    count = struct.unpack_from("<I", img, PART_TABLE)[0]
    for i in range(count):
        e = PART_TABLE + 0x10 + i * 16
        flash, run, size, crc = struct.unpack_from("<4I", img, e)
        if flash >= XIP:
            new = crc16_arc(img[flash - XIP:flash - XIP + size])
            if new != crc:
                print("segment 0x%08x size 0x%x: CRC %04x -> %04x" % (flash, size, crc, new))
                struct.pack_into("<I", img, e + 12, new)


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    img = bytearray(src.read_bytes())
    if len(img) != 0x80000:
        sys.exit("expected a full 512 KB image")
    rh = region_hash(img)
    if REGION_SHA256_WAKE and rh == REGION_SHA256_WAKE:
        sys.exit("this image already has the wake fix")
    if rh != REGION_SHA256_PATCHED:
        sys.exit("input must be the Shield pairing fix (build it with build_shield_patch.py first)")
    apply(img)
    rh = region_hash(img)
    if REGION_SHA256_WAKE and rh != REGION_SHA256_WAKE:
        sys.exit("patched code does not match the tested wake fix; nothing written")
    dst.write_bytes(img)
    print("wrote %s  sha256 %s  region %s" % (dst, hashlib.sha256(img).hexdigest(), rh))
    print("sectors to flash: %s" % " ".join("0x%x" % s for s in FLASH_SECTORS))


if __name__ == "__main__":
    main()
