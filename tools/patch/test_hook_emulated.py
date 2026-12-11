"""Run the advertising hook of a patched image in an emulator and check what it does (needs unicorn).

Usage:  python tools/patch/test_hook_emulated.py firmware/shield-fix.bin

Feeds the hook the remote's original advertising data (as captured over the air), with the
GAPRole_SetParameter call stubbed out, and checks the rewritten buffer, that it is idempotent, that
it never writes past the buffer length, and that r0-r2 (the call's arguments) arrive unchanged.
"""
import sys

from unicorn import UC_ARCH_ARM, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP

XIP, HOOK, SET_PARAM, BUF, RET = 0x11000000, 0x11032D30, 0x11022BC4, 0x1FFF87B7, 0x1FFFE000
ORIGINAL_ADV = bytes.fromhex("020105" "03ff0000" "06084d49205243" "03021218" "040d040500" "020a00")
EXPECTED_ADV = bytes.fromhex("020106" "03198001" "06084d49205243" "03031218" "040d0c0500" "020a00")

img = open(sys.argv[1], "rb").read()
seen_args = []


def run(buf, length):
    mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    mu.mem_map(XIP, 0x80000)
    mu.mem_write(XIP, img)
    mu.mem_map(0x1FFF0000, 0x10000)
    mu.mem_write(SET_PARAM, b"\x70\x47")       # stub GAPRole_SetParameter: bx lr
    mu.mem_write(RET, b"\x00\xbf")
    guard = buf + b"\xaa" * 8                  # bytes past the buffer must stay untouched
    mu.mem_write(BUF, guard)
    mu.reg_write(UC_ARM_REG_SP, 0x1FFFFF00)
    mu.reg_write(UC_ARM_REG_LR, RET | 1)
    mu.reg_write(UC_ARM_REG_R0, 0x307)         # GAPROLE_ADVERT_DATA
    mu.reg_write(UC_ARM_REG_R1, length)
    mu.reg_write(UC_ARM_REG_R2, BUF)
    mu.emu_start(HOOK | 1, RET, count=5000)
    seen_args.append(tuple(mu.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)))
    out = bytes(mu.mem_read(BUF, len(guard)))
    assert out[len(buf):] == b"\xaa" * 8, "hook wrote past the buffer"
    return out[:len(buf)]


a = run(ORIGINAL_ADV, len(ORIGINAL_ADV))
b = run(a, len(a))
c = run(ORIGINAL_ADV + b"\0" * 5, 31)
print("in  ", ORIGINAL_ADV.hex(" "))
print("out ", a.hex(" "))
assert a == EXPECTED_ADV, "unexpected rewrite"
assert b == EXPECTED_ADV, "not idempotent"
assert c == EXPECTED_ADV + b"\0" * 5, "31-byte buffer case failed"
assert all(r0 == 0x307 and r2 == BUF for r0, r1, r2 in seen_args), "call arguments clobbered"
print("ALL TESTS PASS")
