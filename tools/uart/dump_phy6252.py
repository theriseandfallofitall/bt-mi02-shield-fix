"""Read the whole flash of a PHY6252 through the ROM UART bootloader (read-only).

Usage:  python tools/uart/dump_phy6252.py COM3 dump.bin
        python tools/uart/dump_phy6252.py /dev/ttyUSB0 dump.bin --size 0x80000

Reconnect GND when asked. If the chip drops out mid-read, reconnect GND again: the read resumes
where it stopped. 512 KB takes about 35 minutes at 115200 baud (one 4-byte read per round trip).
Nothing is written to the chip.
"""
import argparse
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phy6252_boot import FLASH_BASE, connect, flash_size_from_rev, open_port, read_word  # noqa: E402

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("port")
ap.add_argument("out", type=Path)
ap.add_argument("--size", type=lambda x: int(x, 0), help="bytes to read (default: flash size reported by the chip)")
args = ap.parse_args()
if args.out.exists():
    sys.exit("%s exists; choose another name" % args.out)

ser = open_port(args.port)
rev = connect(ser)
if not rev:
    sys.exit("no bootloader connection")
size = args.size or flash_size_from_rev(rev)
data = bytearray()
t0 = time.time()
while len(data) < size:
    v = read_word(ser, FLASH_BASE + len(data))
    if v is None:
        print("dropped at 0x%05x" % len(data), flush=True)
        if not connect(ser):
            Path(str(args.out) + ".partial").write_bytes(data)
            sys.exit("no reconnection; partial data saved to %s.partial" % args.out)
        continue
    data += struct.pack("<I", v)
    if len(data) % 0x8000 == 0:
        print("%3d%%  0x%05x  %.0fs" % (len(data) * 100 // size, len(data), time.time() - t0), flush=True)
args.out.write_bytes(data)
print("DONE %d bytes -> %s" % (len(data), args.out))
