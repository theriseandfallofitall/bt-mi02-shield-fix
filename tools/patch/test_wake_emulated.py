"""Run the wake-fix hooks of a patched image in an emulator and check what they pass on (needs unicorn).

Usage:  python tools/patch/test_wake_emulated.py IMAGE

For each of the six redirected call sites (three advertising data, three scan response) it decodes the
BL target, runs the hook from there with GAPRole_SetParameter replaced by a stub that records r0-r2,
and checks: r0 (the parameter id) unchanged, r1/r2 = the expected length and constant, the data read
through r2, the return to the caller, and that the boot CRCs and GAP Device Name are right.
"""
import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_shield_patch import PART_TABLE, SET_PARAM, XIP, crc16_arc  # noqa: E402
from build_wake_patch import (ADV_DATA, ADV_HOOK, ADV_SITES, DEVICE_NAME, NAME, SCAN_HOOK, SCAN_RSP,  # noqa: E402
                              SCAN_SITES)

RET = 0x1FFFE000
img = open(sys.argv[1], "rb").read()


def bl_target(at):
    hw1, hw2 = struct.unpack_from("<HH", img, at - XIP)
    assert hw1 & 0xF800 == 0xF000 and hw2 & 0xD000 == 0xD000, "no BL at 0x%x" % at
    s = (hw1 >> 10) & 1
    i1, i2 = 1 - (((hw2 >> 13) & 1) ^ s), 1 - (((hw2 >> 11) & 1) ^ s)
    off = (s << 24) | (i1 << 23) | (i2 << 22) | ((hw1 & 0x3FF) << 12) | ((hw2 & 0x7FF) << 1)
    if s:
        off -= 1 << 25
    return at + 4 + off


def run(entry, r0):
    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    mu.mem_map(XIP, 0x80000)
    mu.mem_write(XIP, img)
    mu.mem_map(0x1FFF0000, 0x10000)
    mu.mem_write(SET_PARAM, b"\x70\x47")       # stub: bx lr
    mu.mem_write(RET, b"\x00\xbf")
    mu.reg_write(UC_ARM_REG_SP, 0x1FFFFF00)
    mu.reg_write(UC_ARM_REG_LR, RET | 1)
    mu.reg_write(UC_ARM_REG_R0, r0)
    mu.reg_write(UC_ARM_REG_R1, 0xEE)
    mu.reg_write(UC_ARM_REG_R2, 0x1FFF87B7)
    seen = []
    mu.hook_add(1 << 2, lambda uc, addr, size, _: seen.append(
        tuple(uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))) if addr == SET_PARAM else None)
    mu.emu_start(entry | 1, RET, count=100)
    assert mu.reg_read(UC_ARM_REG_PC) == RET, "did not return to the caller"
    assert len(seen) == 1, "GAPRole_SetParameter called %d times" % len(seen)
    r0o, r1, r2 = seen[0]
    return r0o, r1, bytes(mu.mem_read(r2, r1))


for sites, hook, r0, want in ((ADV_SITES, ADV_HOOK, 0x307, ADV_DATA), (SCAN_SITES, SCAN_HOOK, 0x308, SCAN_RSP)):
    for site in sites:
        t = bl_target(site)
        assert t == hook, "call at 0x%x goes to 0x%x, expected 0x%x" % (site, t, hook)
        r0o, r1, data = run(t, r0)
        assert r0o == r0, "parameter id clobbered"
        assert r1 == len(want) and data == want, "0x%x: got %d bytes %s" % (site, r1, data.hex(" "))
        print("0x%08x -> 0x%08x  id 0x%x  %2d bytes  %s" % (site, t, r0, r1, data.hex(" ")))

name = img[DEVICE_NAME - XIP:DEVICE_NAME - XIP + 21]
assert name == NAME.ljust(21, b"\x00"), "GAP Device Name is %r" % name
count = struct.unpack_from("<I", img, PART_TABLE)[0]
for i in range(count):
    flash, run_, size, crc = struct.unpack_from("<4I", img, PART_TABLE + 0x10 + i * 16)
    if flash >= XIP:
        assert crc16_arc(img[flash - XIP:flash - XIP + size]) == crc, "CRC wrong for segment 0x%x" % flash
print("GAP Device Name %r, boot CRCs ok" % name.rstrip(b"\x00").decode())
print("ALL TESTS PASS")
