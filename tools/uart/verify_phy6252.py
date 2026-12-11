"""Compare flash sectors on a PHY6252 with an image file (read-only, resumes after drop-outs).

Usage:  python tools/uart/verify_phy6252.py COM3 firmware/shield-fix.bin 0x3000 0x24000 0x2e000 0x32000

Reconnect GND when asked, and again whenever it reports a drop. Prints every mismatching word as it
is found, then VERIFY OK or VERIFY FAILED.
"""
import argparse
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phy6252_boot import FLASH_BASE, connect, open_port, read_word  # noqa: E402

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("port")
ap.add_argument("image", type=Path)
ap.add_argument("sectors", nargs="+", type=lambda x: int(x, 0), help="4 KB sector offsets")
args = ap.parse_args()
img = args.image.read_bytes()

ser = open_port(args.port)
if not connect(ser):
    sys.exit("no bootloader connection")
todo = [a for s in args.sectors for a in range(s, s + 0x1000, 4)]
bad, i = [], 0
while i < len(todo):
    v = read_word(ser, FLASH_BASE + todo[i])
    if v is None:
        print("dropped at 0x%05x (%d/%d words checked)" % (todo[i], i, len(todo)), flush=True)
        if not connect(ser):
            sys.exit("no reconnection")
        continue
    if struct.pack("<I", v) != img[todo[i]:todo[i] + 4]:
        bad.append(todo[i])
        print("MISMATCH at 0x%05x: chip %08x" % (todo[i], v), flush=True)
    i += 1
    if i % 256 == 0:
        print("%d/%d" % (i, len(todo)), flush=True)
print("VERIFY OK" if not bad else "VERIFY FAILED (%d words)" % len(bad))
sys.exit(1 if bad else 0)
