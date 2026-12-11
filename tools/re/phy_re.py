"""Small reverse-engineering helpers for PHY62x2 flash dumps (needs capstone).

Usage:
  python tools/re/phy_re.py segments IMAGE            # app partition table at 0x3000, with CRC check
  python tools/re/phy_re.py disasm IMAGE START END    # disassemble XIP code (addresses 0x110xxxxx)
  python tools/re/phy_re.py params IMAGE              # call sites of GAPRole/GAPBond SetParameter
  python tools/re/phy_re.py xref IMAGE "text"         # code that references a string (ldr or adr)
  python tools/re/phy_re.py strings IMAGE [regex]     # printable strings with flash offsets

The app code runs in place from flash at 0x11020000 (file offset 0x20000). Functions in SRAM are
reached through veneers; their images are listed by `segments` but not disassembled here.
"""
import re
import struct
import sys

import capstone

XIP = 0x11000000


def load(path):
    return open(path, "rb").read()


def segments(img):
    n = struct.unpack_from("<I", img, 0x3000)[0]
    print("app partition table @0x3000: %d entries (flash, run, size, crc16)" % n)
    for i in range(n):
        f, r, s, c = struct.unpack_from("<4I", img, 0x3010 + i * 16)
        note = ""
        if f >= XIP:
            calc = crc16_arc(img[f - XIP:f - XIP + s])
            note = "crc %s" % ("ok" if calc == c else "MISMATCH (calc %04x)" % calc)
        print("  flash %08x  run %08x  size %6x  crc %04x  %s" % (f, r, s, c, note))


def crc16_arc(data):
    c = 0
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def disasm_all(img, start=0x11020000, end=0x11033000):
    md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    out, addr = [], start
    while addr < end:
        got = False
        for i in md.disasm(img[addr - XIP:end - XIP], addr):
            out.append(i)
            addr = i.address + i.size
            got = True
        if not got or addr < end:
            addr += 2
    return out


def rd32(img, a):
    return struct.unpack_from("<I", img, a - XIP)[0] if XIP <= a < XIP + len(img) - 4 else None


def imm(op):
    m = re.search(r"#(-?0x[0-9a-f]+|-?\d+)", op)
    return int(m.group(1), 0) if m else None


def params(img):
    """Track simple constants in r0..r2 before each bl; list targets called with 0x3xx/0x4xx ids."""
    calls, regs = {}, {}
    for i in disasm_all(img):
        ops = [x.strip() for x in i.op_str.split(",")]
        mn = i.mnemonic
        if mn in ("movs", "mov") and len(ops) == 2 and ops[1].startswith("#"):
            regs[ops[0]] = imm(i.op_str)
        elif mn == "lsls" and len(ops) == 3 and ops[0] in regs and ops[1] == ops[0]:
            regs[ops[0]] = (regs[ops[0]] << imm(ops[2])) & 0xFFFFFFFF
        elif mn in ("adds", "add") and len(ops) == 2 and ops[0] in regs and ops[1].startswith("#"):
            regs[ops[0]] += imm(i.op_str)
        elif mn == "ldr" and "[pc" in i.op_str:
            regs[ops[0]] = rd32(img, ((i.address + 4) & ~3) + (imm(i.op_str.split("[pc")[1]) or 0))
        elif mn == "bl":
            calls.setdefault(int(ops[0].lstrip("#"), 0), []).append((i.address, regs.get("r0"), regs.get("r1"), regs.get("r2")))
            regs = {}
        elif mn.startswith("b") or mn in ("pop",):
            regs = {}
        elif ops and ops[0] in regs:
            regs.pop(ops[0], None)
    for t, cl in sorted(calls.items()):
        ids = [c[1] for c in cl if c[1] is not None]
        if sum(0x300 <= x <= 0x33F for x in ids) >= 3 or sum(0x400 <= x <= 0x41F for x in ids) >= 3:
            print("function %08x (%d calls)" % (t, len(cl)))
            for a, r0, r1, r2 in cl:
                f = lambda v: "-" if v is None else hex(v)
                print("   at %08x  r0=%s r1=%s r2=%s" % (a, f(r0), f(r1), f(r2)))


def xref(img, text):
    sa = XIP + img.find(text.encode())
    if sa == XIP - 1:
        sys.exit("string not found")
    print("string @%08x" % sa)
    for i in disasm_all(img):
        if i.mnemonic == "adr" or (i.mnemonic == "add" and ", pc, #" in i.op_str):
            if ((i.address + 4) & ~3) + imm(i.op_str.split(",")[-1]) == sa:
                print("  adr at %08x" % i.address)
        elif i.mnemonic == "ldr" and "[pc" in i.op_str:
            if rd32(img, ((i.address + 4) & ~3) + (imm(i.op_str.split("[pc")[1]) or 0)) == sa:
                print("  ldr at %08x" % i.address)


def strings(img, pattern=None):
    for m in re.finditer(rb"[\x20-\x7e]{5,}", img):
        s = m.group().decode()
        if not pattern or re.search(pattern, s, re.I):
            print("%05x  %s" % (m.start(), s))


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    cmd, img = sys.argv[1], load(sys.argv[2])
    if cmd == "segments":
        segments(img)
    elif cmd == "disasm":
        s, e = int(sys.argv[3], 16), int(sys.argv[4], 16)
        for i in disasm_all(img, s, e):
            print("%08x  %-6s %s" % (i.address, i.mnemonic, i.op_str))
    elif cmd == "params":
        params(img)
    elif cmd == "xref":
        xref(img, sys.argv[3])
    elif cmd == "strings":
        strings(img, sys.argv[3] if len(sys.argv) > 3 else None)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
