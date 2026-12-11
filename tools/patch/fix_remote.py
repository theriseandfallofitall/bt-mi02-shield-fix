"""One command to back up, patch and flash the remote (or put the original back).

Usage:
  python tools/patch/fix_remote.py all COM3          # backup -> patch -> flash -> verify (recommended)
  python tools/patch/fix_remote.py backup COM3       # read the whole flash to backups/<time>-original.bin
  python tools/patch/fix_remote.py patch BACKUP.bin  # make BACKUP-shield-fix.bin next to it
  python tools/patch/fix_remote.py flash COM3 IMAGE  # write the 4 patched sectors of IMAGE and verify
  python tools/patch/fix_remote.py restore COM3 BACKUP.bin   # write the same 4 sectors back from a backup
  python tools/patch/fix_remote.py quick COM3        # no backup: flash firmware/shield-fix.bin's 4 sectors

Every step asks you to power-cycle the board by reconnecting GND (see docs/hardware-and-flashing.md).
"all" keeps your own backup first (about 35 minutes), so your unit can always be restored exactly.
"quick" skips the backup. It is safe only for this firmware version: it reads the chip's code first
and refuses if it differs from the known original. The four sectors it writes contain only code and
the boot table, never your remote's address or pairings.
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UART = ROOT / "tools" / "uart"
PATCH = ROOT / "tools" / "patch" / "build_shield_patch.py"
FIXED = ROOT / "firmware" / "shield-fix.bin"
ORIGINAL = ROOT / "firmware" / "original-dump.bin"
SECTORS = ["0x3000", "0x24000", "0x2e000", "0x32000"]


def run(*cmd):
    print("\n>>", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run([sys.executable, *map(str, cmd)]).returncode


def backup(port):
    out = ROOT / "backups" / time.strftime("%Y%m%d-%H%M%S-original.bin")
    out.parent.mkdir(exist_ok=True)
    if run(UART / "dump_phy6252.py", port, out):
        sys.exit("backup failed")
    return out


def patch(backup_file):
    out = backup_file.with_name(backup_file.stem.replace("-original", "") + "-shield-fix.bin")
    if run(PATCH, backup_file, out):
        sys.exit("patch failed (see message above); nothing was flashed")
    return out


def flash(port, image):
    rc = run(UART / "flash_sectors_phy6252.py", port, image, *SECTORS)
    if rc == 2:  # write done, read-back interrupted by a GND drop-out
        rc = run(UART / "verify_phy6252.py", port, image, *SECTORS)
    if rc:
        sys.exit("flash/verify failed: run the same command again (the ROM bootloader cannot be damaged)")
    print("\nDone. Reconnect GND once more to boot the new firmware, then pair: hold the pairing keys "
          "(firmware key ids 7+5) for 5 s with the Shield on Settings > Remotes & Accessories > Add accessory.")


def quick(port):
    # Check the chip's code sectors match the known original (or are already patched) before writing.
    print("Checking the chip's firmware version first (read-only)...")
    rc_orig = run(UART / "verify_phy6252.py", port, ORIGINAL, *SECTORS)
    if rc_orig != 0:
        rc_fix = run(UART / "verify_phy6252.py", port, FIXED, *SECTORS)
        if rc_fix == 0:
            sys.exit("This remote already has the Shield fix.")
        sys.exit("The chip's firmware differs from the known version: use 'all' (backup + patch) instead.")
    flash(port, FIXED)


def main():
    a = sys.argv[1:]
    if len(a) >= 2 and a[0] == "all":
        b = backup(a[1])
        flash(a[1], patch(b))
        print("Your original firmware is kept at", b)
    elif len(a) == 2 and a[0] == "backup":
        print("Backup:", backup(a[1]))
    elif len(a) == 2 and a[0] == "patch":
        print("Patched image:", patch(Path(a[1])))
    elif len(a) == 3 and a[0] == "flash":
        flash(a[1], Path(a[2]))
    elif len(a) == 3 and a[0] == "restore":
        flash(a[1], Path(a[2]))
    elif len(a) == 2 and a[0] == "quick":
        quick(a[1])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
