"""Build the XIP-only OTA stream that installs the dump reader into free flash (standard library only).

!! NOT VIABLE ON THE STOCK REMOTE (proven in tools/ota/test_ota_emulated.py). The reader installs
and its read logic is correct, but the stock SLB never hands control to a reader in free flash, so
it never runs and never answers. Kept as a documented investigation; see docs/firmware-dump-ota.md.
For flashing a KNOWN image back, use tools/ota/ota_upload.py, which works. !!

Usage:
  python tools/ota/build_dumper.py                 # from firmware/reader-ota.bin? no - see below
  python tools/ota/build_dumper.py READER.bin OUT   # wrap a raw reader image into an install stream

Normally driven by tools/ota/reader/build.py (which compiles the reader) and tools/ota/ota_dump.py
(which sends the stream). The stream is the same staging format build_ota_image.py produces, so it is
sent over the stock OTA service with the proven 0x22/0x2F/0x25 path; the difference is the entries.

All entries are XIP (run 0x11xxxxxx) in free flash 0x33000-0x3BFFF, which makes the SLB take the
XIP-only install path (0x1FFF350C): it erases ONLY the boot table at 0x3000 and the reader's own
free-flash sectors, writes the reader, and repoints the boot table at it. It never touches the
Bluetooth address (0x4000), the pairing store (0x3C000), the SLB (0x5000-0x7FFF) or the original app
(0x11000-0x32FFF) - so the original firmware stays physically intact for the reader to copy out.

IMPORTANT: on the stock SLB the XIP-only path does not actually transfer control to a free-flash
reader (the loader's jump is fixed and no SRAM vector is created). This is proven in emulation and
documented in docs/firmware-dump-ota.md "Risks". This builder still produces the exact, verified
install stream; the boot step is the unvalidated part.
"""
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
import build_ota_image as B  # noqa: E402  (crc16_arc / crc16_ccitt, STAGE)

READER_FLASH = 0x33000                 # free region 0x33000-0x3BFFF (36 KB, all 0xFF in the dump)
READER_RUN = 0x11000000 + READER_FLASH
READER_REGION_END = 0x3C000
ENTRY_MAX = 0x4000                     # SLB per-entry limit is 0x4010; keep 4 KB-aligned chunks
STAGE_DATA = 0x56000
# Regions the install must leave byte-for-byte unchanged (everything except 0x3000 and the reader).
PROTECTED = [(0x0000, 0x3000, "boot info / SLB table"), (0x4000, 0x5000, "BT address"),
             (0x5000, 0x8000, "SLB code"), (0x8000, READER_FLASH, "free / original app"),
             (READER_REGION_END, B.STAGE, "pairing FS / IR learn / free")]


def build_install_stream(reader):
    """Return (stream, info) - the staged bytes and a description. reader = raw reader image bytes."""
    if len(reader) > READER_REGION_END - READER_FLASH:
        raise SystemExit("reader does not fit in free flash 0x33000-0x3BFFF")
    # Split into <=16 KB XIP chunks, each 4 KB-aligned so the SLB erases exactly the reader's sectors.
    chunks = []
    off = 0
    while off < len(reader):
        n = min(ENTRY_MAX, len(reader) - off)
        chunks.append((off, reader[off:off + n]))
        off += n
    # No dummy SRAM entries: every entry is XIP, which is what selects the XIP-only install path.
    blobs, doff, table = [], 0, []
    for coff, data in chunks:
        pad = data + b"\xff" * (-len(data) % 4)
        table.append((doff, READER_RUN + coff, len(pad), B.crc16_arc(pad)))
        blobs.append(pad)
        doff += len(pad)
    n = len(table) + 1                      # + entry 0 (the marker)
    if not (2 <= n <= 32):
        raise SystemExit("reader needs %d entries; SLB allows 2..32" % n)
    head = bytearray(b"\xff" * (STAGE_DATA - B.STAGE))
    struct.pack_into("<I", head, 4, n)
    struct.pack_into("<4I", head, 0x10, 0, 0xFFFFFFFF, 0, 0xFFFFFFFF)   # entry 0 marker
    for i, e in enumerate(table):
        struct.pack_into("<4I", head, 0x20 + 16 * i, *e)
    stream = bytes(head) + b"".join(blobs)
    stream += b"\xff" * (-len(stream) % 16)
    info = {"entries": n, "reader_flash": READER_FLASH, "reader_size": len(reader),
            "size": len(stream), "crc": B.crc16_ccitt(stream), "version": 0x00020000,
            "imageType": 0, "otaFlag": 0}
    return stream, info


def model_xip_only_install(flash, stream):
    """Pure-Python model of the SLB XIP-only install (0x1FFF350C): returns the resulting flash.

    Mirrors the real path: erase sector 0x3000; for each XIP entry erase its sectors and write the
    data at run; write the boot-table header {1,3,0,-1} and entry[0]={flash=0,run,size,crc} at 0x3000;
    clear the OTAF marker. The Unicorn test runs the real SLB code; this model is the builder's check.
    """
    f = bytearray(flash)
    f[B.STAGE:B.STAGE + len(stream)] = bytes(a & b for a, b in zip(f[B.STAGE:B.STAGE + len(stream)], stream))
    f[B.STAGE:B.STAGE + 4] = bytes(a & b for a, b in zip(f[B.STAGE:B.STAGE + 4], b"OTAF"))

    def erase(a):
        a &= 0x7F000
        f[a:a + 0x1000] = b"\xff" * 0x1000

    def program(a, d):
        a &= 0x7FFFF
        f[a:a + len(d)] = bytes(x & y for x, y in zip(f[a:a + len(d)], d))

    n = struct.unpack_from("<I", f, B.STAGE + 4)[0]
    ents = [struct.unpack_from("<4I", f, B.STAGE + 0x10 + 16 * i) for i in range(n)]
    erase(0x3000)
    first = None
    for i, (o, run, size, crc) in enumerate(ents):
        if i == 0:
            continue
        data = bytes(f[STAGE_DATA + o:STAGE_DATA + o + size])
        if run >> 24 == 0x11:
            a = run & ~0xFFF
            while a < run + size:
                erase(a)
                a += 0x1000
            program(run, data)
        if i == 1:
            first = (0, run, size, crc)
    program(0x3000, struct.pack("<4I", 1, 3, 0, 0xFFFFFFFF))
    if first:
        program(0x3010, struct.pack("<4I", *first))
    program(B.STAGE, b"\x00" * 4)
    return bytes(f)


def main():
    if len(sys.argv) == 3:
        reader = open(sys.argv[1], "rb").read()
        stream, info = build_install_stream(reader)
        orig = os.path.join(ROOT, "firmware", "original-dump.bin")
        if os.path.exists(orig):
            base = open(orig, "rb").read()
            out = model_xip_only_install(base, stream)
            assert out[READER_FLASH:READER_FLASH + len(reader)] == reader, "reader not installed"
            for a, b, what in PROTECTED:
                assert out[a:b] == base[a:b], "install would change " + what
        open(sys.argv[2], "wb").write(stream)
        print("%s: %d bytes, %d entries, reader -> flash 0x%05X, crc 0x%04X"
              % (sys.argv[2], len(stream), info["entries"], READER_FLASH, info["crc"]))
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    main()
