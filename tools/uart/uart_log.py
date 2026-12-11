"""Print the remote's own debug log (115200 8N1 on P9-TXD) and survive USB adapter resets.

Usage:  python tools/uart/uart_log.py COM3 [seconds] [--save log.txt]

Reconnecting the board's GND/VBAT often browns out the USB-UART adapter, which drops the COM port
for a moment; this logger reopens it automatically. The firmware prints key presses
("down:7 5 0", "key hold long:7 5 0"), pairing ("app_start_pair", "pair_adv_init"), BLE state
("[ble]-advertising", "[ble]-connect") and bonding results.
"""
import argparse
import time

import serial

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("port")
ap.add_argument("seconds", nargs="?", type=float, default=600)
ap.add_argument("--save", help="also append raw bytes to this file")
args = ap.parse_args()

out = open(args.save, "ab") if args.save else None
end, s = time.time() + args.seconds, None
while time.time() < end:
    try:
        if s is None:
            s = serial.Serial(args.port, 115200, timeout=0.1)
            print("[port open]", flush=True)
        d = s.read(512)
        if d:
            if out:
                out.write(d)
                out.flush()
            print(d.decode(errors="replace"), end="", flush=True)
    except (serial.SerialException, OSError):
        print("\n[port lost, reopening]", flush=True)
        try:
            s.close()
        except Exception:
            pass
        s = None
        time.sleep(0.2)
