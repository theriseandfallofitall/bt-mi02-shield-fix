# The original UART wrapper (`tools/uart/uart_phy62x2.py`)

This work started from a small read-only wrapper around pvvx's `tools/uart/rdwr_phy62x2.py`. It
works on PHY62x2 boards that expose **TM** and **RESET** (for example THB2-style sensors), but not
on this remote. The reasons and the replacements are below.

## Its original instructions

1. Install the dependency: `python -m pip install -r requirements.txt`
2. List serial ports: `python -m serial.tools.list_ports`
3. Use it (replace `COM3` with your port):

| Task | Command |
|---|---|
| Monitor | `python tools/uart/uart_phy62x2.py COM3` |
| Identify | `python tools/uart/uart_phy62x2.py COM3 --info` |
| Full backup | `python tools/uart/uart_phy62x2.py COM3 --dump firmware.bin` |
| TM high | `python tools/uart/uart_phy62x2.py COM3 --tm --dump firmware.bin` |
| Repeat the handshake | `python tools/uart/uart_phy62x2.py COM3 UXTDWU --baud 9600 --ending none --interval 0.01` |

Wiring: TX to RX, RX to TX, GND to GND. Connect RTS to RSTN and DTR to TM if those pins are
reachable. Check the logic voltage. Without RTS, reset the board by hand when prompted. Close other
serial monitors first. The wrapper exposes no erase or write commands, and a partial or failed
backup is not a verified backup.

## Why it fails on this remote

- **No TM pin, no RESET pin.** The SSOP24 PHY6252 doesn't bond out TM, and the board has no reset pad.
  The ROM bootloader can only be caught by handshaking during power-up.
- **Wrong handshake rate.** The handshake must go at 9600 baud; the bootloader only switches to
  115200 afterwards.
- **Power-cycling with VBAT doesn't reset the chip.** The adapter's TX line back-powers it. Switch GND.
- **Contact bounce.** The first contact catches the bootloader, then a bounce reboots the chip into the
  app. Handshaking has to continue for about 1.5 s.
- **The revision reply is slower than the upstream tool's 0.1 s timeout** (`Error read Revision!`).

`tools/uart/phy6252_boot.py` handles all of these, and `tools/uart/dump_phy6252.py`,
`tools/uart/flash_sectors_phy6252.py` and `tools/uart/verify_phy6252.py` use it. Details are in
[hardware-and-flashing.md](hardware-and-flashing.md).

Upstream utility: pvvx, THB2 repository, version 08.02.25,
<https://github.com/pvvx/THB2/blob/master/rdwr_phy62x2.py>, license `tools/uart/THB2-LICENSE.txt`.
