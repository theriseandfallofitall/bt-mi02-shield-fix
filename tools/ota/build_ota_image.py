"""Build the over-the-air update streams for the BT-MI02 remote (standard library only).

Usage:
  python tools/ota/build_ota_image.py                      # writes web/firmware/{fix,wake,original}-ota.bin + manifest.json
  python tools/ota/build_ota_image.py TARGET.bin OUT.bin    # one stream from any full 512 KB image of this firmware

The stream is exactly what the phone writes, in order, into the staging area at flash 0x55000 with
OTA command 0x2F. Its layout is the one the SLB bootloader (flash 0x5000) installs from; see
docs/ota-protocol.md. The stream is built so that, after the SLB has installed it, flash
0x00000-0x54FFF equals TARGET byte for byte: it rewrites the boot table (0x3000), the SRAM-image
area (0x11000-0x1FFFF) and the app (0x20000-0x32FFF). It never writes the unit's Bluetooth address
(0x4000), its pairing store (0x3C000), IR-learn data (0x3F000) or the bootloaders (0x0000-0x2FFF,
0x5000-0x7FFF).
"""
import hashlib
import json
import os
import struct
import sys

STAGE = 0x55000            # app writes the stream here (0x1102F2F2), "OTAF" at +0 on completion (0x1102F1EC)
STAGE_DATA = 0x56000       # SLB reads entry data from here (literal 0x1FFF343C)
STAGE_MAX = 0x2B000        # app refuses a bigger image (0x1102F434) and only writes below 0x80000
ENTRY_MAX = 0x4010         # SLB rejects a bigger entry (0x1FFF338E)
MAX_ENTRIES = 32           # SLB: 2 <= N <= 32 (0x1FFF35EE)
PNP_ID = "011727b9324c4a"   # vendor source 1 (SIG), vendor 0x2717, product 0x32B9, version 0x4A4C
FRAME = 16                 # payload bytes per 0x2F frame (20-byte ATT write at the default MTU)
TABLE, SRAM_IMG, SRAM_END, APP, APP_END, FS = 0x3000, 0x11000, 0x20000, 0x20000, 0x33000, 0x3C000
PROTECTED = [(0x0000, 0x3000, "boot info / SLB table"), (0x4000, 0x5000, "BT address"),
             (0x5000, 0x8000, "SLB code"), (0x3C000, 0x55000, "pairing FS / IR learn")]


def crc16_arc(data):
    """CRC-16/ARC (poly 0xA001 reflected, init 0): SLB 0x1FFFF4D4 and the boot table at 0x3000."""
    c = 0
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def crc16_ccitt(data, c=0xFFFF):
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF): the app's whole-stream check, 0x1102F0B4."""
    for b in data:
        c ^= b << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
    return c


def _sectors_used(img, start, end):
    """Last byte + 1 that is not 0xFF in img[start:end] (start if all blank)."""
    seg = img[start:end].rstrip(b"\xff")
    return start + len(seg)


def plan_entries(img):
    """XIP-style entries (run address 0x11xxxxxx): the SLB erases the sectors they cover, then writes.

    (flash offset, size) pairs, at most 0x4000 each, trailing 0xFF trimmed to a FRAME multiple:
    the boot table sector; the used part of the SRAM-image area (the SLB erases all of
    0x11000-0x1FFFF first, 0x1FFF2FB4); the whole app area 0x20000-0x32FFF, each entry still
    reaching into the last sector of its chunk so that every app sector is erased and rewritten.
    """
    r16 = lambda v: (v + FRAME - 1) // FRAME * FRAME
    out = [(TABLE, max(FRAME, r16(_sectors_used(img, TABLE, TABLE + 0x1000) - TABLE)))]
    end = r16(_sectors_used(img, SRAM_IMG, SRAM_END))
    for a in range(SRAM_IMG, end, 0x4000):
        out.append((a, min(0x4000, end - a)))
    for a in range(APP, APP_END, 0x4000):
        size = min(0x4000, APP_END - a)
        used = r16(_sectors_used(img, a, a + size) - a)
        out.append((a, max(used, size - 0x1000 + FRAME)))
    return out


def check_target(img):
    if len(img) != 0x80000:
        raise SystemExit("target must be a full 512 KB flash image")
    count, mode, w2, w3 = struct.unpack_from("<4I", img, TABLE)
    if not (1 <= count <= 31 and mode in (0, 1) and w2 == 0):
        raise SystemExit("target boot table at 0x3000 has an unexpected header %r" % ((count, mode, w2, w3),))
    for i in range(count):
        f, r, s, c = struct.unpack_from("<4I", img, TABLE + 16 + 16 * i)
        data = img[f - 0x11000000:f - 0x11000000 + s] if f >= 0x11000000 else img[SRAM_IMG + f:SRAM_IMG + f + s]
        if crc16_arc(data) != c:
            raise SystemExit("target boot table entry %d has a bad CRC: the target would not boot" % i)
    if img[APP_END:FS] != b"\xff" * (FS - APP_END):
        raise SystemExit("target has data outside the areas the stream rewrites")
    return count


def build_stream(img):
    """Return (stream bytes, info dict) for a full target image."""
    count = check_target(img)
    xip = plan_entries(img)
    # Dummy non-XIP entries (run 0x1FFF0000, size 0) select the SLB's full-install path (0x1FFF344C)
    # and make its final boot-table header write {n_dummies, 1, 0, -1} at 0x3000 a no-op on top of the
    # target's own header {count, 0/1, 0, x} (flash writes only clear bits): n_dummies = count.
    entries = [(0, 0x1FFF0000, 0, 0)] * count
    blobs, off = [], 0
    for addr, size in xip:
        data = img[addr:addr + size]
        entries.append((off, 0x11000000 + addr, size, crc16_arc(data)))
        blobs.append(data)
        off += size
    n = len(entries) + 1
    assert 2 <= n <= MAX_ENTRIES and all(e[2] <= ENTRY_MAX for e in entries)
    head = bytearray(b"\xff" * (STAGE_DATA - STAGE))
    struct.pack_into("<I", head, 4, n)
    struct.pack_into("<4I", head, 0x10, 0, 0xFFFFFFFF, 0, 0xFFFFFFFF)   # entry 0: header marker, no data
    for i, e in enumerate(entries):
        struct.pack_into("<4I", head, 0x20 + 16 * i, *e)
    stream = bytes(head) + b"".join(blobs)
    stream += b"\xff" * (-len(stream) % FRAME)
    assert len(stream) <= STAGE_MAX
    info = {"entries": n, "segments": [{"flash": "0x%05X" % (e[1] - 0x11000000), "size": e[2], "crc16": "0x%04X" % e[3]}
                                       for e in entries if e[1] >> 24 == 0x11]}
    return stream, info


def simulate_slb(flash, stream):
    """Pure-Python model of the SLB install (0x1FFF35B4 -> 0x1FFF3360 -> 0x1FFF344C). Returns new flash.

    Used as a builder self-check; the real SLB code is run in Unicorn by test_ota_emulated.py.
    """
    f = bytearray(flash)
    f[STAGE:STAGE + len(stream)] = bytes(a & b for a, b in zip(f[STAGE:STAGE + len(stream)], stream))
    f[STAGE:STAGE + 4] = bytes(a & b for a, b in zip(f[STAGE:STAGE + 4], b"OTAF"))

    def erase(a):
        a &= 0x7F000
        f[a:a + 0x1000] = b"\xff" * 0x1000

    def write(a, d):
        a &= 0x7FFFF
        f[a:a + len(d)] = bytes(x & y for x, y in zip(f[a:a + len(d)], d))

    n = struct.unpack_from("<I", f, STAGE + 4)[0]
    ents = [struct.unpack_from("<4I", f, STAGE + 0x10 + 16 * i) for i in range(n)]
    for o, r, s, c in ents[1:]:
        if s > ENTRY_MAX or crc16_arc(f[STAGE_DATA + o:STAGE_DATA + o + s]) != c:
            write(STAGE, b"\0" * 4)
            return bytes(f)
    erase(TABLE)
    for a in range(0x11000, 0x20000, 0x1000):
        erase(a)
    r5 = r6 = 0
    for i, (o, r, s, c) in enumerate(ents):
        d = bytes(f[STAGE_DATA + o:STAGE_DATA + o + s])
        if r >> 24 == 0x11:
            a = r & ~0xFFF
            while a < r + s:
                erase(a)
                a += 0x1000
            write(r, d)
            continue
        write(0x11011000 + r5, d)
        if i > 0:
            write(0x11003010 + 16 * r6, struct.pack("<4I", r5, r, s, c))
            r6 += 1
        r5 = (r5 + 4 + s) & ~3
    write(0x11003000, struct.pack("<4I", r6, 1, 0, 0xFFFFFFFF))
    write(STAGE, b"\0" * 4)
    return bytes(f)


def fingerprint(img):
    """GATT values a phone can read without bonding, taken from the image itself."""
    movs = img[0x24984:0x24986]          # movs r1,#lo  (GGS appearance low byte)
    strb = img[0x2498C:0x2498E]          # strb r5,[r0,#9] (r5=3) or strb r6,[r0,#9] (r6=1)
    if movs[1] != 0x21 or strb not in (b"\x45\x72", b"\x46\x72"):
        raise SystemExit("appearance setup at 0x11024984 not recognised")
    appearance = movs[0] | ((3 if strb == b"\x45\x72" else 1) << 8)
    name = img[0x32554:0x32554 + 21].split(b"\0")[0].decode()
    fw_rev = img[0x324BB:0x324D0].split(b"\0")[0].decode()
    # DIS PnP ID: RAM 0x1FFF8580 after the app's scatter-load, which decompresses it from the SRAM
    # image (compressed copy at flash 0x1800F). test_ota_emulated.py runs the scatter-load and checks it.
    if img.find(bytes.fromhex(PNP_ID), 0x11000, 0x20000) < 0:
        raise SystemExit("PnP ID not found in the SRAM image")
    return {"appearance": appearance, "name": name, "firmwareRevision": fw_rev, "pnpId": PNP_ID}


def describe(stream, info, version, target, filename):
    return {"file": filename, "size": len(stream), "sha256": hashlib.sha256(stream).hexdigest(),
            "crc": crc16_ccitt(stream), "crcAlgorithm": "CRC-16/CCITT-FALSE over the whole stream",
            "version": version, "imageType": 0, "otaFlag": 0, "framePayload": FRAME,
            "framesPerGroup": 16, "stageAddress": "0x%05X" % STAGE, "target": target, "layout": info}


def wake_image(root, fix):
    """The Shield wake fix, built in memory from shield-fix.bin by tools/patch/build_wake_patch.py."""
    sys.path.insert(0, os.path.join(root, "tools", "patch"))
    import build_wake_patch as W
    img = bytearray(fix)
    W.apply(img)
    if W.region_hash(img) != W.REGION_SHA256_WAKE:
        raise SystemExit("wake fix does not match the tested build")
    return bytes(img)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.normpath(os.path.join(here, "..", ".."))
    if len(sys.argv) == 3:
        img = open(sys.argv[1], "rb").read()
        stream, info = build_stream(img)
        assert simulate_slb(img, stream)[:STAGE] == img[:STAGE]
        open(sys.argv[2], "wb").write(stream)
        print("%s: %d bytes, %d entries, crc 0x%04X" % (sys.argv[2], len(stream), info["entries"], crc16_ccitt(stream)))
        return
    if len(sys.argv) != 1:
        sys.exit(__doc__)
    orig = open(os.path.join(root, "firmware", "original-dump.bin"), "rb").read()
    fix = open(os.path.join(root, "firmware", "shield-fix.bin"), "rb").read()
    wake = wake_image(root, fix)
    out = os.path.join(root, "web", "firmware")
    os.makedirs(out, exist_ok=True)
    manifest = {"images": {}, "fingerprint": {}}
    for key, img, version, target, fname in (("fix", fix, 0x00010001, "fixed", "fix-ota.bin"),
                                             ("wake", wake, 0x00010002, "wake", "wake-ota.bin"),
                                             ("original", orig, 0x00010000, "original", "original-ota.bin")):
        stream, info = build_stream(img)
        # self-check: from either known firmware, the modelled install gives exactly the target
        for start in (orig, fix, wake):
            got = simulate_slb(start, stream)
            assert got[:STAGE] == img[:STAGE], "SLB model: result differs from target"
            for a, b, what in PROTECTED:
                assert got[a:b] == start[a:b], "stream would change " + what
        open(os.path.join(out, fname), "wb").write(stream)
        manifest["images"][key] = describe(stream, info, version, target, fname)
        print("%-24s %6d bytes  crc 0x%04X  %d entries" % (fname, len(stream), crc16_ccitt(stream), info["entries"]))
    fo, ff, fw = fingerprint(orig), fingerprint(fix), fingerprint(wake)
    common = {k: fo[k] for k in ("name", "firmwareRevision", "pnpId")}
    assert all(ff[k] == v for k, v in common.items())
    assert all(fw[k] == common[k] for k in ("firmwareRevision", "pnpId"))
    common["otaVersion"] = "0000000100"   # 0x21 reply payload, hard-coded at 0x1102F064
    manifest["fingerprint"] = {"common": common, "original": {"appearance": fo["appearance"]},
                               "fixed": {"appearance": ff["appearance"]},
                               # wake fix: same firmware family, renamed (docs/research/shield-remote-firmware.md)
                               "wake": {"appearance": fw["appearance"], "name": fw["name"]}}
    json.dump(manifest, open(os.path.join(out, "manifest.json"), "w"), indent=2)
    print("manifest.json: original appearance 0x%04X, fixed 0x%04X, wake 0x%04X %r"
          % (fo["appearance"], ff["appearance"], fw["appearance"], fw["name"]))


if __name__ == "__main__":
    main()
