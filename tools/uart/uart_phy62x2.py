import argparse
import subprocess
import sys
import time
from pathlib import Path

parser = argparse.ArgumentParser(description="UART monitor, command repeater and PHY62x2 firmware backup.")
parser.add_argument("port", help="COM3 or /dev/ttyUSB0")
parser.add_argument("command", nargs="?", help="UART command to repeat")
parser.add_argument("--baud", type=int, default=115200)
parser.add_argument("--interval", type=float, default=0.1)
parser.add_argument("--ending", choices=["none", "lf", "cr", "crlf"], default="crlf")
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--dump", metavar="FILE", type=Path, help="Back up all flash")
mode.add_argument("--info", action="store_true", help="Read chip information")
parser.add_argument("--tm", action="store_true", help="TM held high during reset")
parser.add_argument("--tool", type=Path, default=Path(__file__).with_name("rdwr_phy62x2.py"),
                    help="Path to pvvx's THB2 rdwr_phy62x2.py")
args = parser.parse_args()

if args.interval <= 0:
    parser.error("--interval must be positive")

# Let the upstream tool own the UART during bootloader operations.
if args.dump is not None or args.info:
    if args.command is not None:
        parser.error("Do not supply a UART command with --dump or --info")
    if not args.tool.is_file():
        parser.error("Download rdwr_phy62x2.py from https://github.com/pvvx/THB2 and place it beside this script, or use --tool")
    if args.dump is not None and args.dump.exists():
        parser.error("Backup file already exists; choose another filename")

    cmd = [sys.executable, str(args.tool.resolve()), "-p", args.port, "-b", str(args.baud)]
    if args.tm:
        cmd.append("-t")
    cmd += ["rf", str(args.dump.resolve())] if args.dump is not None else ["i"]

    # No erase or firmware-writing options are passed.
    try:
        result = subprocess.run(cmd)
    except KeyboardInterrupt:
        sys.exit("Stopped. Any partial backup is not verified.")
    if result.returncode:
        sys.exit("Chip operation failed. Any partial backup is not verified.")
    if args.dump is not None:
        if not args.dump.is_file() or args.dump.stat().st_size == 0:
            sys.exit("No firmware data was saved.")
        print(f"Backup file: {args.dump} ({args.dump.stat().st_size} bytes)")
    sys.exit(0)

if args.tm:
    parser.error("--tm requires --dump or --info")

import serial

endings = {"none": b"", "lf": b"\n", "cr": b"\r", "crlf": b"\r\n"}
payload = args.command.encode() + endings[args.ending] if args.command is not None else None

try:
    with serial.Serial(args.port, args.baud, timeout=0.01, write_timeout=1) as ser:
        print("Connected. Press Ctrl+C to stop.")
        next_send = time.monotonic()
        while True:
            if payload is not None and time.monotonic() >= next_send:
                ser.write(payload)
                next_send = time.monotonic() + args.interval

            data = ser.read(ser.in_waiting or 1)
            if data:
                print(data.decode(errors="replace"), end="", flush=True)
except KeyboardInterrupt:
    print("\nStopped.")
except serial.SerialException as e:
    sys.exit(f"Serial error: {e}")
