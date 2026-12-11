"""Write selected 4 KB sectors of a full 512 KB image to a PHY6252 over UART, then verify them.

Usage:  python tools/uart/flash_sectors_phy6252.py COM3 firmware/shield-fix.bin 0x3000 0x24000 0x2e000 0x32000
Restore the original firmware the same way with firmware/original-dump.bin and the same sectors.

Reconnect GND when asked and hold it steady until the write finishes (about 10 s per sector).
Erasing and writing use pvvx's rdwr_phy62x2.py (beside this file). The connection step is this
repo's own (phy6252_boot.connect), because the upstream one does not cope with GND contact bounce or
with this chip's slow 'rdrev+' reply. Only the sectors named are erased. The ROM bootloader is in
mask ROM, so a failed write can always be repeated or reverted.

The read-back check after writing can drop out if GND bounces; if it does, run verify_phy6252.py.
"""
import importlib.util
import io
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from phy6252_boot import FLASH_BASE, connect, flash_size_from_rev, read_word  # noqa: E402

spec = importlib.util.spec_from_file_location("rdwr", HERE / "rdwr_phy62x2.py")
rdwr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rdwr)

if len(sys.argv) < 4:
    sys.exit(__doc__)
port, image = sys.argv[1], Path(sys.argv[2]).read_bytes()
sectors = [int(x, 0) for x in sys.argv[3:]]
assert len(image) == 0x80000, "expects a full 512 KB image"
assert all(s % 0x1000 == 0 and 0 <= s < 0x80000 for s in sectors), "sector offsets must be 4 KB aligned"

phy = rdwr.phyflasher(port, False)  # opens the port at 9600
p = phy._port
rev = connect(p)
if not rev:
    sys.exit("no bootloader connection")
phy.tg7100 = False
phy.chip = "PHY6222"
phy.flash_id = int(rev[2:11], 16)
phy.flash_size = flash_size_from_rev(rev)
assert phy.flash_size == 0x80000, "unexpected flash size %x" % phy.flash_size
if not phy.FlashUnlock():
    sys.exit("flash unlock failed")
for reg in (0x4000F054, 0x4000F140, 0x4000F144):  # same init as rdwr_phy62x2.Connect()
    if not phy.write_reg(reg, 0):
        sys.exit("init register write failed")
p.timeout = 0.2
if not (phy.SpifsInit() and phy.ExpFlashSize()):
    sys.exit("spifs init failed")
phy.SetAutoErase(True)
for s in sectors:
    if not phy.WriteBlockFlash(io.BytesIO(image[s:s + 0x1000]), s, 0x1000):
        sys.exit("WRITE FAILED at 0x%x: run this again (or restore firmware/original-dump.bin)" % s)
bad = 0
for s in sectors:
    for a in range(s, s + 0x1000, 4):
        v = read_word(p, FLASH_BASE + a)
        if v is None:
            print("read-back dropped at 0x%x: check with verify_phy6252.py" % a)
            sys.exit(2)
        if v.to_bytes(4, "little") != image[a:a + 4]:
            bad += 1
            print("verify mismatch at 0x%x" % a)
            break
print("VERIFY OK" if not bad else "VERIFY FAILED", flush=True)
sys.exit(1 if bad else 0)
