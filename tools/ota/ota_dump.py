"""Read a BT-MI02 / PHY62xx remote's firmware out over Bluetooth, no soldering (needs bleak).

!! NOT VIABLE ON THE STOCK REMOTE (proven in tools/ota/test_ota_emulated.py). The reader installs
and its read logic is correct, but the stock SLB never hands control to a reader in free flash, so
it never runs and never answers. Kept as a documented investigation; see docs/firmware-dump-ota.md.
For flashing a KNOWN image back, use tools/ota/ota_upload.py, which works. !!

EXPERT TOOL. Use it when you do NOT already have a remote's firmware build and cannot flash the
published image blind. It installs the dump reader (firmware/reader-ota.bin) over the stock OTA
service, then reads all 512 KB of flash back with the reader's 0x2E command and reconstructs the
image on the PC. Then patch it (tools/patch/build_shield_patch.py) and flash it back with
tools/ota/ota_upload.py.

Usage:
  python tools/ota/ota_dump.py scan [SECONDS]
  python tools/ota/ota_dump.py dump ADDR OUT.bin [--install] [--keep-reader]

Put the remote in pairing mode first (hold Home + Menu until the light blinks). `--install` sends the
reader first (only needed once); without it the tool expects the reader to be running already.

READ THE RISKS in docs/firmware-dump-ota.md before using --install on a remote you cannot recover
over UART. On the stock SLB the reader install rewrites the boot table at 0x3000 and, in emulation,
does not hand control to the free-flash reader; the recovery path if the reader does not come up is
UART (the soldering this tool tries to avoid). The read/reconstruct logic itself is proven in
emulation (tools/ota/test_ota_emulated.py).
"""
import asyncio
import hashlib
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ota_flash as F  # noqa: E402
import build_dumper as D  # noqa: E402

FLASH_SIZE = 0x80000
BLOCK = 256


async def ensure_reader(cl, ota, install):
    ver = int.from_bytes((await ota.version())[1:5], "little")
    if ver == F.READER_VERSION:
        return "reader"
    if not install:
        raise F.OtaError("the dump reader is not running (version 0x%08x); pass --install" % ver)
    stream = open(os.path.join(F.ROOT, "firmware", "reader-ota.bin"), "rb").read()
    import build_ota_image as B
    entry = {"size": len(stream), "crc": B.crc16_ccitt(stream), "version": 0x00020000, "imageType": 0, "otaFlag": 0}
    print("Installing the reader (%d bytes); the remote will reset..." % len(stream))
    await ota.run(stream, entry)
    raise F.OtaError("reader install sent and the remote reset; reconnect in pairing mode and run "
                     "`dump` without --install. If it does not advertise as MI RC, recover over UART.")


async def dump(cl, ota, start, out, keep):
    buf = bytearray(b"\xff" * FLASH_SIZE)
    for a in range(start, FLASH_SIZE, BLOCK):
        buf[a:a + BLOCK] = await ota.read_flash(a, min(BLOCK, FLASH_SIZE - a))
        if a % 0x8000 == 0:
            print("\r  read 0x%05x / 0x%05x" % (a, FLASH_SIZE), end="", flush=True)
    print("\r  read 0x%05x / 0x%05x" % (FLASH_SIZE, FLASH_SIZE))
    # verify: re-read a few spots and compare
    for a in (0x0, 0x4000, 0x20000, 0x32000, 0x7F000):
        if bytes(buf[a:a + BLOCK]) != await ota.read_flash(a, BLOCK):
            raise F.OtaError("verify mismatch at 0x%05x (reads are not stable)" % a)
    if not keep:
        # the reader's own image sits in free flash 0x33000; blank it so the dump looks like the app's
        buf[D.READER_FLASH:D.READER_REGION_END] = b"\xff" * (D.READER_REGION_END - D.READER_FLASH)
    open(out, "wb").write(buf)
    print("Wrote %s (%d bytes, sha256 %s)" % (out, len(buf), hashlib.sha256(buf).hexdigest()))
    _sanity(buf)


def _sanity(buf):
    count = struct.unpack_from("<I", buf, 0x3000)[0]
    if 1 <= count <= 31:
        print("Boot table at 0x3000 looks sane: %d segments." % count)
    else:
        print("WARNING: boot table at 0x3000 is 0x%08x - the reader install may have rewritten it; "
              "this dump may not be directly re-flashable. See docs/firmware-dump-ota.md." % count)
    if buf[0x4000:0x4006] != b"\xff" * 6:
        print("Bluetooth address bytes present at 0x4000: %s" % buf[0x4000:0x4006].hex(":"))


async def main(argv):
    if len(argv) < 2 or argv[1] not in ("scan", "dump"):
        sys.exit(__doc__)
    if argv[1] == "scan":
        from bleak import BleakScanner
        found = await BleakScanner.discover(float(argv[2]) if len(argv) > 2 else 8.0, return_adv=True)
        for d, adv in found.values():
            print("%s  %4d dBm  %s" % (d.address, adv.rssi, adv.local_name or d.name or ""))
        return
    addr, out = argv[2], argv[3]
    cl, ota = await _connect(addr)
    try:
        await ensure_reader(cl, ota, "--install" in argv)
        await dump(cl, ota, 0, out, "--keep-reader" in argv)
    except F.OtaError as e:
        sys.exit("\nFailed: %s" % e)
    finally:
        try:
            await cl.disconnect()
        except Exception:  # noqa: BLE001
            pass


async def _connect(addr):
    from bleak import BleakClient
    holder = {}
    cl = BleakClient(addr, disconnected_callback=lambda c: holder["ota"].on_disconnect())
    ota = holder["ota"] = F.OtaClient(lambda u, d, r: cl.write_gatt_char(u, d, response=r),
                                      log=lambda s: print("\n" + s))
    await cl.connect()
    await cl.start_notify(F.CH_NOTIFY, lambda _, d: ota.on_notify(d))
    return cl, ota


if __name__ == "__main__":
    asyncio.run(main(sys.argv))
