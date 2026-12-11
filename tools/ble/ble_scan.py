"""Scan for the remote and print its raw advertising data, field by field (Windows, needs bleak).

Usage:  python tools/ble/ble_scan.py [seconds] [--addr 55:66:55:1A:EE:CE] [--name "Xiaomi RC"]

Each line shows the advertising (ADV_IND) and scan-response sections as "type:data" in hex, e.g.
"01:06" flags, "19:8001" appearance 0x0180, "03:1218" complete UUID list with 0x1812 (HID).
Raw sections come from the WinRT backend of bleak; on other platforms only the parsed fields print.
"""
import argparse
import asyncio
import time

from bleak import BleakScanner

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("seconds", nargs="?", type=float, default=60)
ap.add_argument("--addr", default="55:66:55:1A:EE:CE")
ap.add_argument("--name", default="xiaomi")
args = ap.parse_args()
seen = set()


def raw_sections(ad):
    out = []
    try:
        rad = ad.platform_data[1]
        for kind in ("adv", "scan"):
            a = getattr(rad, kind, None)
            if a is None:
                continue
            out.append("%s(type=%s)" % (kind, a.advertisement_type))
            for sec in a.advertisement.data_sections:
                out.append("%02x:%s" % (sec.data_type, bytes(sec.data).hex()))
    except Exception:
        pass
    return out


def cb(dev, ad):
    name = ad.local_name or dev.name or ""
    if dev.address.upper() != args.addr.upper() and args.name.lower() not in name.lower():
        return
    raw = raw_sections(ad)
    key = (dev.address, tuple(raw), name)
    if key in seen:
        return
    seen.add(key)
    print(time.strftime("%X"), dev.address, repr(name), "rssi", ad.rssi, "uuids", ad.service_uuids,
          "raw", raw, flush=True)


async def main():
    async with BleakScanner(cb, scanning_mode="active"):
        await asyncio.sleep(args.seconds)

asyncio.run(main())
