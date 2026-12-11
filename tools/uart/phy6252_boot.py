"""Shared helpers for talking to the PHY6252 ROM UART bootloader (no TM pin, no RESET pin).

How entry works (see docs/hardware-and-flashing.md):
  * The host sends "UXTDWU" at 9600 baud over and over while the board is powered up by
    reconnecting GND. The ROM answers "cmd>>:" if the handshake lands in its boot window.
  * Contact bounce on a hand-held GND wire often resets the chip again a few ms later, so the
    handshake keeps going for 1.5 s after the first "cmd>>:".
  * After the handshake the ROM talks at 115200 baud. "rdrev+ " returns the chip/flash id.
"""
import time

import serial

HANDSHAKE = b"UXTDWU"
PROMPT = b"cmd>>:"
OK = b"#OK>>:"
FLASH_BASE = 0x11000000


def open_port(port):
    """Open the port at the 9600 baud handshake rate."""
    return serial.Serial(port, 9600, timeout=0.04)


def connect(ser, timeout=180, log=print):
    """Wait for the board to power up in ROM boot mode. Returns the 26-byte revision reply or None.

    Retries by itself: if the chip drops out after the handshake (bounce), it goes back to waiting.
    """
    log("waiting: disconnect GND for 3 s, then reconnect it firmly and hold (%d s window)" % timeout)
    end = time.time() + timeout
    while time.time() < end:
        if ser.baudrate != 9600:
            ser.baudrate = 9600
        ser.timeout = 0.04
        ser.write(HANDSHAKE)
        if ser.read(6) != PROMPT:
            continue
        log("handshake")
        t0 = time.time()
        while time.time() - t0 < 1.5:  # keep handshaking through contact bounce
            ser.write(HANDSHAKE)
            ser.read(6)
        time.sleep(0.05)
        ser.baudrate = 115200
        ser.timeout = 0.5
        ser.reset_input_buffer()
        ser.write(b"rdrev+ ")
        rev = ser.read(26)
        if len(rev) == 26 and rev[:2] == b"0x" and rev[20:26] == OK:
            log("connected, revision %s" % rev[:19].decode(errors="replace"))
            ser.timeout = 0.3
            return rev
        log("lost the chip after the handshake (bounce?): reconnect GND again")
    return None


def flash_size_from_rev(rev):
    """Flash size in bytes from the 'rdrev+' reply, e.g. b'0x0013600b 6222M005 #OK>>:' -> 512 KB."""
    flash_id = int(rev[2:11], 16)
    return 1 << ((flash_id >> 16) & 0xFF)


def read_word(ser, addr, tries=3):
    """Read one 32-bit word with the ROM 'rdreg' command. None if the chip stops answering."""
    for _ in range(tries):
        ser.reset_input_buffer()
        ser.write(b"rdreg%08x" % addr)
        r = ser.read(17)
        if len(r) == 17 and r[:3] == b"=0x" and r[11:] == OK:
            return int(r[1:11], 16)
    return None
