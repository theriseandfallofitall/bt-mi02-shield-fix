"""Flash a full 512 KB firmware image to a BT-MI02 / PHY62xx remote over Bluetooth (needs bleak).

The other direction of tools/ota/ota_dump.py: send any full flash image back over the OTA path (the
proven 0x22/0x2F/0x25 staging + SLB install, same protocol as tools/ota/ota_flash.py). Use it to
restore a dumped-and-patched image, or to flash the published images to any compatible remote.

Usage:
  python tools/ota/ota_upload.py scan [SECONDS]
  python tools/ota/ota_upload.py flash ADDR IMAGE.bin [--force]

IMAGE.bin must be a full 512 KB flash image with a valid boot table and segment CRCs (a dump patched
by tools/patch/build_shield_patch.py qualifies; so do firmware/original-dump.bin and
firmware/shield-fix.bin). The upload rewrites only the app regions the SLB install touches - the boot
table (0x3000), the SRAM-image area (0x11000-0x1FFFF) and the app code (0x20000-0x32FFF). It does NOT
write the Bluetooth address (0x4000), the pairing store (0x3C000) or the SLB (0x5000-0x7FFF), so those
stay as they are on the target. Device-unique bytes in IMAGE.bin are therefore ignored.

Works against the stock app's OTA service or the dump reader (same commands). UART recovery always
exists if an upload is interrupted (the SLB installs only a CRC-valid staged image).
"""
import asyncio
import hashlib
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ota_flash as F  # noqa: E402
import build_ota_image as B  # noqa: E402


def build_entry(img):
    """Validate IMAGE.bin and build the staging stream + the 0x22 request fields."""
    stream, info = B.build_stream(img)      # raises if the image is not a sane, CRC-valid full image
    entry = {"size": len(stream), "crc": B.crc16_ccitt(stream), "version": 0x00010001,
             "imageType": 0, "otaFlag": 0, "framePayload": 16, "framesPerGroup": 16}
    return stream, entry, info


async def main(argv):
    if len(argv) < 2 or argv[1] not in ("scan", "flash"):
        sys.exit(__doc__)
    if argv[1] == "scan":
        from bleak import BleakScanner
        found = await BleakScanner.discover(float(argv[2]) if len(argv) > 2 else 8.0, return_adv=True)
        for d, adv in found.values():
            print("%s  %4d dBm  %s" % (d.address, adv.rssi, adv.local_name or d.name or ""))
        return
    addr, path = argv[2], argv[3]
    img = open(path, "rb").read()
    if len(img) != 0x80000:
        sys.exit("image must be exactly 512 KB (0x80000 bytes)")
    stream, entry, info = build_entry(img)
    print("%s: sha256 %s" % (path, hashlib.sha256(img).hexdigest()))
    print("upload stream: %d bytes, %d SLB entries, crc 0x%04X" % (len(stream), info["entries"], entry["crc"]))
    from bleak import BleakClient
    holder = {}
    cl = BleakClient(addr, disconnected_callback=lambda c: holder["ota"].on_disconnect())

    def progress(f, t):
        print("\r%-46s %5.1f%%" % (t, f * 100), end="", flush=True)
    ota = holder["ota"] = F.OtaClient(lambda u, d, r: cl.write_gatt_char(u, d, response=r),
                                      log=lambda s: print("\n" + s), progress=progress)
    await cl.connect()
    await cl.start_notify(F.CH_NOTIFY, lambda _, d: ota.on_notify(d))
    try:
        ver = int.from_bytes((await ota.version())[1:5], "little")
        print("target OTA version 0x%08x (%s)" % (ver, "reader" if ver == F.READER_VERSION else "app"))
        t0 = time.time()
        ok = await ota.run(stream, entry)
        print("\nSent in %.0f s; final check %s. The remote reboots into the flashed image."
              % (time.time() - t0, {True: "passed", None: "not received (remote reset first)"}[ok]))
    except F.OtaError as e:
        sys.exit("\nFailed: %s" % e)
    finally:
        try:
            await cl.disconnect()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    asyncio.run(main(sys.argv))
