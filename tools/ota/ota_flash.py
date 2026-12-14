"""Update the BT-MI02 remote over Bluetooth LE from a PC (needs bleak). Same protocol as web/js/ota-protocol.js.

Usage:
  python tools/ota/ota_flash.py scan [SECONDS]
  python tools/ota/ota_flash.py info ADDR
  python tools/ota/ota_flash.py flash ADDR fix|wake|original [--force]

Put the remote in pairing mode first (hold Home + Menu until the light blinks); a remote bonded to a
TV only advertises to that TV. `flash` reads the fingerprint, refuses unknown firmware (unless
--force), sends web/firmware/<image>-ota.bin after checking it against manifest.json, and waits for
the remote to restart. The remote installs the update while it restarts (about 2 s); then put it in
pairing mode again and run `info` to check. Protocol: docs/ota-protocol.md.
"""
import asyncio
import hashlib
import json
import os
import struct
import sys
import time

BASE = "0000%04x-0000-1000-8000-00805f9b34fb"
OTA_SERVICE, CH_READ, CH_WRITE, CH_INDICATE, CH_WRITE_NR, CH_NOTIFY = (BASE % u for u in (0xFEB3, 0xFED4, 0xFED5, 0xFED6, 0xFED7, 0xFED8))
GAP_NAME, GAP_APPEARANCE, DIS_FW_REV, DIS_PNP = (BASE % u for u in (0x2A00, 0x2A01, 0x2A26, 0x2A50))
CMD_VERSION, CMD_VERSION_REPLY, CMD_REQUEST, CMD_REQUEST_REPLY = 0x20, 0x21, 0x22, 0x23
CMD_REPORT, CMD_DONE, CMD_DONE_REPLY, CMD_DATA = 0x24, 0x25, 0x26, 0x2F
CMD_READ = 0x2E                 # reader-only: read flash (tools/ota/reader); not in the stock app
READER_VERSION = 0x00020000     # the 0x21 reply payload the dump reader sends (vs 0x00010000 app)
ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


class OtaError(Exception):
    pass


def packet(cmd, payload=b"", msgid=0, total=0, seq=0):
    """AIS-style frame: msgid|enc<<4|ver<<5, cmd, total_frames<<4|frame_seq, len, payload (0x1102F160)."""
    return bytes([msgid & 0xF, cmd, (total & 0xF) << 4 | (seq & 0xF), len(payload)]) + bytes(payload)


def request_payload(entry):
    """0x22 payload (parsed at 0x1102F3AC): type u8, version u32, size u32, crc16 u16, flag u8 = 12 bytes."""
    return struct.pack("<BIIHB", entry.get("imageType", 0), entry["version"], entry["size"], entry["crc"], entry.get("otaFlag", 0))


class OtaClient:
    """Transport-agnostic protocol engine.

    write(uuid, data, response) -> awaitable; notifications must be fed to self.on_notify(bytes);
    disconnects to self.on_disconnect(). ota_flash.py (bleak) and test_ota_emulated.py (Unicorn)
    both drive this class, so the packets they send are identical.
    """

    def __init__(self, write, log=print, progress=lambda f, t: None, timeouts=None):
        self.write, self.log, self.progress = write, log, progress
        self.queue = asyncio.Queue()
        self.disconnected = asyncio.Event()
        self.msgid = 0
        # gap: pause between data frames (the remote drops back-to-back frames; doubles after each loss).
        self.t = {"reply": 5.0, "request": 15.0, "request2": 20.0, "ack": 5.0, "done": 4.0, "resync": 0.5,
                  "gap": 0.008, "gap_max": 0.064}
        self.t.update(timeouts or {})

    def on_notify(self, data):
        self.queue.put_nowait(bytes(data))

    def on_disconnect(self):
        self.disconnected.set()

    def _next_msgid(self):
        m = self.msgid
        self.msgid = (self.msgid + 1) & 0xF
        return m

    async def _wait(self, cmd, timeout, what):
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise OtaError("The remote did not answer (%s)." % what)
            try:
                p = await asyncio.wait_for(self.queue.get(), left)
            except asyncio.TimeoutError:
                continue
            if len(p) >= 4 and p[1] == cmd:
                return p[4:4 + p[3]]

    async def _send(self, data, response, tries=3):
        for i in range(tries):
            try:
                return await self.write(CH_WRITE if response else CH_WRITE_NR, data, response)
            except Exception as e:  # noqa: BLE001 - transport errors vary by backend
                if i == tries - 1 or self.disconnected.is_set():
                    raise OtaError("Sending to the remote failed: %s" % e) from e
                await asyncio.sleep(0.2)

    async def version(self):
        await self._send(packet(CMD_VERSION, b"\x00", self._next_msgid()), True)
        return await self._wait(CMD_VERSION_REPLY, self.t["reply"], "version")

    async def read_flash(self, addr, count):
        """Read `count` bytes (<=256) from flash offset `addr` via the reader's 0x2E command."""
        if not (0 < count <= 256):
            raise OtaError("read block must be 1..256 bytes")
        await self._send(packet(CMD_READ, struct.pack("<IH", addr, count), self._next_msgid()), True)
        out = bytearray()
        for _ in range((count + 15) // 16):
            out += await self._wait(CMD_READ, self.t["reply"], "flash read 0x%05x" % addr)
        if len(out) < count:
            raise OtaError("short flash read at 0x%05x (%d/%d)" % (addr, len(out), count))
        return bytes(out[:count])

    async def run(self, stream, entry, frame=16, group=16):
        if len(stream) != entry["size"]:
            raise OtaError("Update file has the wrong size.")
        self.progress(0.0, "Preparing the remote")
        await self.version()
        await self._send(packet(CMD_REQUEST, request_payload(entry), self._next_msgid()), True)
        try:
            rep = await self._wait(CMD_REQUEST_REPLY, self.t["request"], "update request")
        except OtaError:
            if self.disconnected.is_set():
                raise
            self.log("no answer to the update request, asking again")  # 0x22 is safe to repeat
            await self._send(packet(CMD_REQUEST, request_payload(entry), self._next_msgid()), True)
            rep = await self._wait(CMD_REQUEST_REPLY, self.t["request2"], "update request")
        if not rep or rep[0] != 1:
            raise OtaError("The remote refused the update.")
        n = (len(stream) + frame - 1) // frame
        gap = self.t["gap"]
        for g0 in range(0, n, group):
            cnt = min(group, n - g0)
            start, end = g0 * frame, min(len(stream), (g0 + cnt) * frame)
            k, attempts = 0, 0
            while True:
                for seq in range(k, cnt):
                    off = start + seq * frame
                    await self._send(packet(CMD_DATA, stream[off:off + frame], 0, cnt - 1, seq), False)
                    if gap:
                        await asyncio.sleep(gap)
                try:
                    rep = await self._wait(CMD_REPORT, self.t["ack"], "data acknowledgement")
                except OtaError:
                    if self.disconnected.is_set():
                        raise
                    # last frame or its 0x24 lost: resending the last frame is always safe
                    self.log("no acknowledgement, resending the last frame of the group")
                    off = start + (cnt - 1) * frame
                    await self._send(packet(CMD_DATA, stream[off:off + frame], 0, cnt - 1, cnt - 1), False)
                    rep = await self._wait(CMD_REPORT, self.t["ack"], "data acknowledgement")
                got = struct.unpack_from("<I", rep, 1)[0]
                if got == end:
                    break
                attempts += 1
                if not (start <= got < end) or (got - start) % frame or attempts > 8:
                    raise OtaError("The remote lost data (at byte %d)." % got)
                gap = min(self.t["gap_max"], max(0.004, gap * 2))
                self.log("resync: remote has %d bytes, resending from frame %d (gap %d ms)"
                         % (got, (got - start) // frame, gap * 1000))
                await asyncio.sleep(self.t["resync"])
                while not self.queue.empty():
                    self.queue.get_nowait()
                k = (got - start) // frame
            self.progress(end / len(stream) * 0.99, "Sending update")
        self.progress(0.99, "Remote is checking and installing the update")
        await self._send(packet(CMD_DONE, b"\x01", self._next_msgid()), False, tries=1)
        waiter = asyncio.ensure_future(self._wait(CMD_DONE_REPLY, self.t["done"], "final check"))
        disc = asyncio.ensure_future(self.disconnected.wait())
        await asyncio.wait([waiter, disc], return_when=asyncio.FIRST_COMPLETED)
        ok = None
        if waiter.done() and not waiter.exception():
            ok = waiter.result()[:1] == b"\x01"
            if not ok:
                raise OtaError("The remote reported a damaged transfer; it restarts on its old software.")
        for t in (waiter, disc):
            t.cancel()
        self.progress(1.0, "Remote restarted")
        return ok


def load_manifest():
    return json.load(open(os.path.join(ROOT, "web", "firmware", "manifest.json")))


def verdict(fp, spec):
    """Same rules as readFingerprint() in web/js/ota-protocol.js."""
    c = spec["common"]
    if fp.get("otaVersion") != c["otaVersion"] or fp.get("firmwareRevision") != c["firmwareRevision"]:
        return "unknown"
    if fp.get("pnpId") is not None and fp["pnpId"][:10] != c["pnpId"][:10]:
        return "unknown"
    w = spec.get("wake")
    if w and fp.get("name") == w["name"]:   # the wake fix renames the remote
        return "wake" if fp.get("appearance") in (w["appearance"], None) else "unknown"
    if fp.get("name") is not None and fp["name"] != c["name"]:
        return "unknown"
    for v in ("original", "fixed"):
        if fp.get("appearance") == spec[v]["appearance"]:
            return v
    if fp.get("appearance") is None:
        return "compatible"  # Appearance hidden (iOS/macOS); fix is safe either way
    return "unknown"


async def read_fingerprint(cl, ota):
    fp = {}

    async def rd(u):
        try:
            return bytes(await cl.read_gatt_char(u))
        except Exception:  # noqa: BLE001 - absent or unreadable
            return None
    v = await rd(GAP_NAME)
    fp["name"] = v.split(b"\0")[0].decode(errors="replace") if v is not None else None
    v = await rd(GAP_APPEARANCE)
    fp["appearance"] = struct.unpack("<H", v[:2])[0] if v and len(v) >= 2 else None
    v = await rd(DIS_FW_REV)
    fp["firmwareRevision"] = v.split(b"\0")[0].decode(errors="replace") if v is not None else None
    v = await rd(DIS_PNP)
    fp["pnpId"] = v.hex() if v is not None else None
    try:
        fp["otaVersion"] = (await ota.version()).hex()
    except OtaError:
        fp["otaVersion"] = None
    fp["verdict"] = verdict(fp, load_manifest()["fingerprint"])
    return fp


async def connect(addr):
    from bleak import BleakClient
    holder = {}
    cl = BleakClient(addr, disconnected_callback=lambda c: holder["ota"].on_disconnect())

    async def write(uuid, data, response):
        await cl.write_gatt_char(uuid, data, response=response)

    def progress(f, t):
        print("\r%-50s %5.1f%%" % (t, f * 100), end="", flush=True)
    ota = holder["ota"] = OtaClient(write, log=lambda s: print("\n" + s), progress=progress)
    await cl.connect()
    await cl.start_notify(CH_NOTIFY, lambda _, d: ota.on_notify(d))   # CCCD 0x0001 on FED8: replies arrive here
    return cl, ota


async def main(argv):
    if len(argv) < 2 or argv[1] not in ("scan", "info", "flash"):
        sys.exit(__doc__)
    if argv[1] == "scan":
        from bleak import BleakScanner
        for d, adv in (await BleakScanner.discover(float(argv[2]) if len(argv) > 2 else 8.0, return_adv=True)).values():
            print("%s  %4d dBm  %s" % (d.address, adv.rssi, adv.local_name or d.name or ""))
        return
    cl, ota = await connect(argv[2])
    try:
        fp = await read_fingerprint(cl, ota)   # the 0x20 query also stops the remote's 10 s pairing timeout
        print(json.dumps(fp, indent=2))
        if argv[1] == "info":
            return
        which = argv[3]
        man = load_manifest()
        entry = man["images"][which]
        if fp["verdict"] == "unknown" and "--force" not in argv:
            sys.exit("Unknown firmware: refusing to flash (use --force only if you have a UART backup).")
        if fp["verdict"] == entry["target"]:
            print("The remote already runs the %s firmware; flashing it again anyway." % entry["target"])
        stream = open(os.path.join(ROOT, "web", "firmware", entry["file"]), "rb").read()
        if hashlib.sha256(stream).hexdigest() != entry["sha256"]:
            sys.exit("%s does not match manifest.json" % entry["file"])
        t0 = time.time()
        ok = await ota.run(stream, entry)
        print("\nSent %d bytes in %.0f s; final check %s." % (len(stream), time.time() - t0,
              {True: "passed", None: "not received (remote restarted first)"}[ok]))
        print("Put the remote in pairing mode again and run `info` to confirm.")
    except OtaError as e:
        sys.exit("\nFailed: %s" % e)
    finally:
        try:
            await cl.disconnect()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    asyncio.run(main(sys.argv))
