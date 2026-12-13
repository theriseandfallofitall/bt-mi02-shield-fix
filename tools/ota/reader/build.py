"""Reproducibly build the PHY6252 dump reader and wrap it into the installable OTA stream.

Usage:  python tools/ota/reader/build.py

Needs clang (armv6m) and ld.lld; produces firmware/reader-ota.bin (the XIP-only install stream that
tools/ota/ota_dump.py sends). Intermediates go to .work/dump/ (git-ignored). The committed
firmware/reader-ota.bin lets ota_dump.py and the emulation test run without a toolchain.

See docs/firmware-dump-ota.md. The BLE bring-up in reader_ble.c is an unvalidated scaffold.
"""
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
WORK = os.path.join(ROOT, ".work", "dump")
FLASH_ORIGIN = 0x11033000
CFLAGS = ["--target=armv6m-none-eabi", "-mcpu=cortex-m0", "-mthumb", "-Os", "-ffreestanding",
          "-fno-builtin", "-fomit-frame-pointer", "-fno-pic", "-Wall", "-Wextra", "-std=c11"]
SOURCES = ["start.c", "reader_ota.c", "reader_ble.c"]


def elf_flash_image(path):
    """Flatten the allocated PROGBITS sections of an ELF32 LE that live in the FLASH region."""
    d = open(path, "rb").read()
    assert d[:4] == b"\x7fELF" and d[4] == 1 and d[5] == 1, "not an ELF32 LE"
    e_shoff, = struct.unpack_from("<I", d, 0x20)
    e_shentsize, e_shnum = struct.unpack_from("<HH", d, 0x2E)
    parts = []
    for i in range(e_shnum):
        sh_type, sh_flags, sh_addr, sh_offset, sh_size = \
            struct.unpack_from("<5I", d, e_shoff + i * e_shentsize + 4)
        if sh_type == 1 and (sh_flags & 2) and FLASH_ORIGIN <= sh_addr < FLASH_ORIGIN + 0x9000:
            parts.append((sh_addr, d[sh_offset:sh_offset + sh_size]))
    assert parts, "no loadable FLASH sections"
    parts.sort()
    base = parts[0][0]
    assert base == FLASH_ORIGIN, "first FLASH section at 0x%08x, expected 0x%08x" % (base, FLASH_ORIGIN)
    out = bytearray()
    for addr, blob in parts:
        out += b"\xff" * (addr - base - len(out))
        out += blob
    return bytes(out)


def build_reader():
    os.makedirs(WORK, exist_ok=True)
    objs = []
    for s in SOURCES:
        o = os.path.join(WORK, s[:-2] + ".o")
        subprocess.run(["clang", *CFLAGS, "-I", HERE, "-c", os.path.join(HERE, s), "-o", o], check=True)
        objs.append(o)
    elf = os.path.join(WORK, "reader.elf")
    subprocess.run(["ld.lld", "-T", os.path.join(HERE, "reader.ld"), "--no-gc-sections",
                    "-o", elf, *objs], check=True)
    return elf_flash_image(elf)


def main():
    try:
        reader = build_reader()
    except FileNotFoundError as e:
        sys.exit("need clang and ld.lld on PATH: %s" % e)
    sys.path.insert(0, os.path.join(ROOT, "tools", "ota"))
    import build_dumper
    stream, info = build_dumper.build_install_stream(reader)
    out = os.path.join(ROOT, "firmware", "reader-ota.bin")
    open(out, "wb").write(stream)
    print("reader: %d bytes, run 0x%08x" % (len(reader), FLASH_ORIGIN))
    print("firmware/reader-ota.bin: %d bytes, installs reader to flash 0x%05X (XIP-only), %d entries"
          % (len(stream), info["reader_flash"], info["entries"]))


if __name__ == "__main__":
    main()
