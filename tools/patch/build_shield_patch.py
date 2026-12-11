"""Build the NVIDIA Shield pairing fix from the original dump (standard library only).

Usage:  python tools/patch/build_shield_patch.py firmware/original-dump.bin out.bin

What it changes (full explanation in docs/shield-pairing-fix.md):
  1. A small Thumb hook routine at 0x11032D30 (unused flash just past the last app segment). It walks
     the advertising-data buffer and rewrites it in place, then calls the original
     GAPRole_SetParameter (0x11022BC4):
        flags 0x05 -> 0x06              (general discoverable instead of limited)
        CoD   04 05 00 -> 0C 05 00      (peripheral/remote control instead of joystick)
        UUID list type 0x02 -> 0x03     (complete 16-bit UUID list: Android infers "HID" from it)
        03 FF 00 00 -> 03 19 80 01      (empty manufacturer field -> Appearance 0x0180 remote control)
  2. The three calls that set advertising data are redirected to the hook
     (0x11024936, 0x1102EC92, 0x1102EDC4).
  3. The GATT Appearance characteristic value 0x03C4 (gamepad) -> 0x0180 (remote control).
  4. The per-segment CRC-16/ARC values in the app partition table at flash 0x3000 are recomputed,
     or the boot code refuses the image.
The input can be anyone's dump of this remote: only the regions the patch touches (the partition
table sector 0x3000 and the app code 0x20000-0x33000) must match the known firmware. Each unit's own
data (its Bluetooth address at 0x4000, pairing records at 0x3C000) is left as it is, and the flash
step writes only the four changed sectors anyway. Every original byte replaced is checked too.
"""
import hashlib
import struct
import sys
from pathlib import Path

# SHA-256 of sector 0x3000 + app code 0x20000-0x33000, before and after patching
REGION_SHA256_ORIGINAL = "441b6d8263d59447827f8482174377c648e1fde3ff11d90aeb4e549aba90bf29"
REGION_SHA256_PATCHED = "e2412bdfba4365cdf84e1feb7360b682a2e7caedee44eb32588265c496cde73e"
FLASH_SECTORS = (0x3000, 0x24000, 0x2E000, 0x32000)  # the only sectors that differ
XIP = 0x11000000
SET_PARAM = 0x11022BC4          # GAPRole_SetParameter
HOOK = 0x11032D30
CALL_SITES = (0x11024936, 0x1102EC92, 0x1102EDC4)
PART_TABLE = 0x3000             # app partition table: u32 count, then 16-byte entries
# Assembled hook (Thumb, Cortex-M0). Source in docs/shield-pairing-fix.md.
HOOK_CODE = bytes.fromhex(
    "70b500238b4224d2d45c002c21d05d1c565d012e03d106260135565516e00d2e03d10c260135565510e0"
    "022e02d1032656550be0ff2e09d1032c07d1192656550135802656550135012656551b190133d8e7"
    "eff71fff70bd")


def bl(at, target):
    """Encode a Thumb-2 BL instruction at address `at` calling `target`."""
    off = target - (at + 4)
    assert off % 2 == 0 and -(1 << 24) <= off < (1 << 24)
    s = (off >> 24) & 1
    i1, i2 = (off >> 23) & 1, (off >> 22) & 1
    j1, j2 = (1 - i1) ^ s, (1 - i2) ^ s
    imm10, imm11 = (off >> 12) & 0x3FF, (off >> 1) & 0x7FF
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = 0xD000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


def crc16_arc(data):
    c = 0
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def region_hash(img):
    return hashlib.sha256(bytes(img[0x3000:0x4000]) + bytes(img[0x20000:0x33000])).hexdigest()


def replace(img, addr, old, new):
    off = addr - XIP if addr >= XIP else addr
    assert img[off:off + len(old)] == old, "unexpected bytes at 0x%x: %s" % (addr, img[off:off + len(old)].hex())
    img[off:off + len(new)] = new


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    img = bytearray(src.read_bytes())
    if len(img) != 0x80000:
        sys.exit("expected a full 512 KB dump")
    rh = region_hash(img)
    if rh == REGION_SHA256_PATCHED:
        sys.exit("this dump already has the Shield fix")
    if rh != REGION_SHA256_ORIGINAL:
        sys.exit("the code in this dump is not the known firmware version; the patch would not apply safely")

    replace(img, HOOK, b"\xff" * len(HOOK_CODE), HOOK_CODE)
    for site in CALL_SITES:
        replace(img, site, bl(site, SET_PARAM), bl(site, HOOK))
    replace(img, 0x11024984, b"\xc4\x21", b"\x80\x21")   # movs r1,#0xC4 -> #0x80 (appearance low byte)
    replace(img, 0x1102498C, b"\x45\x72", b"\x46\x72")   # strb r5,[r0,#9] -> strb r6 (high byte 3 -> 1)

    count = struct.unpack_from("<I", img, PART_TABLE)[0]
    for i in range(count):
        e = PART_TABLE + 0x10 + i * 16
        flash, run, size, crc = struct.unpack_from("<4I", img, e)
        if flash >= XIP:  # execute-in-place segments live in this image; SRAM ones are untouched
            off = flash - XIP
            new = crc16_arc(img[off:off + size])
            if new != crc:
                print("segment 0x%08x size 0x%x: CRC %04x -> %04x" % (flash, size, crc, new))
                struct.pack_into("<I", img, e + 12, new)

    if region_hash(img) != REGION_SHA256_PATCHED:
        sys.exit("patched code does not match the tested fix; nothing written")
    dst.write_bytes(img)
    print("wrote %s  sha256 %s" % (dst, hashlib.sha256(img).hexdigest()))
    print("patched code matches the tested fix; sectors to flash: %s" % " ".join("0x%x" % s for s in FLASH_SECTORS))


if __name__ == "__main__":
    main()
