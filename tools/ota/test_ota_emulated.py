"""Prove the OTA update without hardware (needs unicorn; node for the JS check).

Usage:  python tools/ota/test_ota_emulated.py

1. Runs the app's own OTA code from firmware/original-dump.bin (or shield-fix.bin) in Unicorn: the
   GATT write callback 0x1102F779 -> message handler 0x1102F560 -> erase, flash writes, acks, the
   CRC check and "OTAF" (0x1102F1B4), fed with exactly the writes tools/ota/ota_flash.py makes.
2. Runs the SLB bootloader (flash 0x5000, loaded to SRAM as the ROM does: scatter-load, then main):
   it finds "OTAF", checks and installs the staged image, then its boot loader checks the CRCs of
   the new boot table and copies the SRAM segments, up to the jump into the app.
3. Checks flash 0x00000-0x54FFF equals the target image byte for byte and the boot is CRC-valid.
4. Runs web/js/ota-protocol.js under node against the same emulated firmware and checks it sends
   byte-identical writes to ota_flash.py.
5. Failure paths: a corrupted frame (the SLB refuses, the old firmware keeps booting), a lost frame
   (resync), and power loss halfway through the SLB install (the next boot finishes it).

Stubbed, so not proven here: the ROM (memcpy, memset, strcmp, heap, timers), the flash controller
(erase/program are modelled as 4 KB erase to 0xFF and bitwise-AND program), the BLE stack (CCCD
state, notification transport), the radio and timing (erase time vs. link supervision timeout).
"""
import asyncio
import json
import os
import shutil
import struct
import subprocess
import sys

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_SP)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
import build_ota_image as B  # noqa: E402
import build_dumper as D  # noqa: E402
import ota_flash as F  # noqa: E402

XIP, RAM, PERI, HEAP, STACK, RET = 0x11000000, 0x1FFF0000, 0x40000000, 0x30000000, 0x31000000, 0x32000000
REGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)


class Stop(Exception):
    pass


class Machine:
    """Unicorn with flash at 0x11000000, SRAM, peripherals as plain RAM and Python stubs."""

    def __init__(self, flash, ram):
        self.mu = mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        for base, size in ((0, 0x20000), (XIP, 0x80000), (RAM, 0x10000), (PERI, 0x20000), (0xE000E000, 0x1000),
                           (HEAP, 0x10000), (STACK, 0x10000), (RET, 0x1000)):
            mu.mem_map(base, size)
        mu.mem_write(XIP, bytes(flash))
        mu.mem_write(RAM, bytes(ram))
        mu.mem_write(RET, b"\x00\xbf" * 8)
        self.stubs, self.heap, self.ops, self.budget, self.stop_reason = {}, HEAP, 0, None, None
        mu.hook_add(UC_HOOK_CODE, self._hook, begin=0, end=0x1FFFF)

    def stub(self, addr, fn):
        self.stubs[addr & ~1] = fn
        if addr >= 0x20000:
            self.mu.hook_add(UC_HOOK_CODE, self._hook, begin=addr & ~1, end=addr & ~1)

    def _hook(self, mu, addr, size, _):
        fn = self.stubs.get(addr)
        if fn is None:
            self.stop_reason = "unstubbed ROM call 0x%x from 0x%x" % (addr, mu.reg_read(UC_ARM_REG_LR))
            mu.emu_stop()
            return
        args = [mu.reg_read(r) for r in REGS]
        try:
            ret = fn(*args)
        except Stop as e:
            self.stop_reason = str(e)
            mu.emu_stop()
            return
        if ret is not None:
            mu.reg_write(UC_ARM_REG_R0, ret & 0xFFFFFFFF)
        mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR) | 1)

    def rd(self, a, n):
        return bytes(self.mu.mem_read(a, n))

    def flash(self):
        return self.rd(XIP, 0x80000)

    def _op(self):
        self.ops += 1
        if self.budget is not None and self.ops > self.budget:
            raise Stop("power cut")

    def erase(self, a):
        self._op()
        self.mu.mem_write(XIP + (a & 0x7F000), b"\xff" * 0x1000)

    def program(self, a, src, n):
        self._op()
        a = XIP + (a & 0x7FFFF)
        old, new = self.rd(a, n), self.rd(src, n)
        self.mu.mem_write(a, bytes(x & y for x, y in zip(old, new)))

    def memcpy(self, d, s, n, *_):
        if n:
            self.mu.mem_write(d, self.rd(s, n))
        return d

    def alloc(self, n, *_):
        p = self.heap
        self.heap += (n + 7) & ~7
        if self.heap > HEAP + 0x10000:
            self.heap = HEAP + 0x100
            p = HEAP
        return p

    def call(self, fn, *args, sp=STACK + 0xFF00, stack_args=(), count=50_000_000):
        mu = self.mu
        for r, v in zip(REGS, args):
            mu.reg_write(r, v)
        sp -= 4 * len(stack_args)
        for i, v in enumerate(stack_args):
            mu.mem_write(sp + 4 * i, struct.pack("<I", v))
        mu.reg_write(UC_ARM_REG_SP, sp)
        mu.reg_write(UC_ARM_REG_LR, RET | 1)
        self.stop_reason = None
        mu.emu_start(fn | 1, RET, count=count)
        if self.stop_reason and not self.stop_reason.startswith(("reset", "power", "boot", "jump")):
            raise AssertionError(self.stop_reason)
        return mu.reg_read(UC_ARM_REG_R0)


# ---------------------------------------------------------------- app side
def sram_image(img):
    ram = bytearray(0x10000)
    n = struct.unpack_from("<I", img, 0x3000)[0]
    for i in range(n):
        f, r, s, c = struct.unpack_from("<4I", img, 0x3010 + 16 * i)
        if r >= RAM:
            ram[r - RAM:r - RAM + s] = img[0x11000 + f:0x11000 + f + s]
    return ram


def app_ram(img):
    """The app's __scatterload (0x1FFF1F2C, table at 0x1FFF82CC) run in Unicorn."""
    m = Machine(img, sram_image(img))
    m.mu.reg_write(UC_ARM_REG_SP, STACK + 0xFF00)
    m.mu.emu_start(0x1FFF1F2C | 1, 0x1FFF1F44, count=10_000_000)
    return m.rd(RAM, 0x10000)


class AppDevice:
    """The remote's app with its OTA service, driven at the GATT write callback."""
    ATTR = {F.CH_WRITE: 4, F.CH_WRITE_NR: 9}            # attribute index in the table at 0x1FFF8D08

    def __init__(self, flash):
        self.m = m = Machine(flash, app_ram(flash))
        self.notes, self.reset, self.keepalive, self.writes, self.timers = [], False, 0, [], []
        m.stub(0x110200CC, m.memcpy)
        m.stub(0x1102021C, lambda d, v, n, *_: m.mu.mem_write(d, bytes([v & 0xFF]) * n) if n else None)
        m.stub(0x110202E8, m.alloc)
        m.stub(0x110202F4, lambda *a: 0)
        m.stub(0x11026F18, lambda *a: 0)                       # printf
        m.stub(0x110206C0, lambda *a: 0)                       # flash-ready check (0x1FFF4470)
        m.stub(0x110206CC, lambda a, *_: m.erase(a) or 0)      # sector erase (0x1FFF44E1)
        m.stub(0x11020558, self._program)                      # flash program (0x1FFF48CD)
        m.stub(0x11020390, self._reset)                        # NVIC reset (0x1FFF571D)
        m.stub(0x11023988, lambda *a: 1)                       # GATTServApp_ReadCharCfg: FED8 notify on
        m.stub(0x11023678, self._notify)                       # GATTServApp_ProcessCharCfg: send
        for a in (0x11031800, 0x11027198, 0x11031D08):         # OTA keep-alive hook 0x1102F630 callees
            m.stub(a, self._keep)
        for a in (0x152B2, 0x1520C, 0x14AC8):                   # ROM OSAL timer/event calls: no-ops
            m.stub(a, lambda *a: 0)
        m.stub(0x1528A, self._timer)                           # ROM osal_start_timerEx
        m.call(0x1102F504, 0x1FFF8C94)                         # OTA init as at 0x110250AC
        m.mu.mem_write(0x1FFF8CC4 + 0xC, struct.pack("<I", 0x1102F631))   # as 0x110250B2 does

    def _program(self, a, src, n, *_):
        assert a % 4 == 0 and n % 4 == 0, "unaligned flash write"
        self.writes.append((a, n))
        self.m.program(a, src, n)
        return 0

    def _reset(self, *_):
        self.reset = True
        raise Stop("reset")

    def _timer(self, task, event, ms, *_):
        if event == 1 and ms == 3000:                          # 0x1102F552: reset timer after 0x26
            self.timers.append(task)
        return 0

    def _keep(self, *_):
        self.keepalive += 1

    def _notify(self, *_):
        n = struct.unpack("<H", self.m.rd(0x1FFF8CF2, 2))[0]
        self.notes.append(self.m.rd(0x1FFFC428, n))
        return 0

    def write(self, uuid, data):
        """One ATT write; returns (notifications, reset)."""
        assert not self.reset and len(data) <= 20
        self.notes = []
        self.m.mu.mem_write(HEAP + 0xFF00, bytes(data))
        attr = 0x1FFF8D08 + 16 * self.ATTR[uuid]
        st = self.m.call(0x1102F779, 0, attr, HEAP + 0xFF00, len(data), stack_args=(0,))
        assert st == 0, "write callback status %d" % st
        if self.timers:                    # 3 s later the OTA task handler 0x110250C0 resets the chip
            self.m.call(0x110250C0, self.timers.pop(), 1)
        return self.notes, self.reset


# ---------------------------------------------------------------- SLB side
def slb_boot(flash, budget=None, protect_xip=False):
    """Run the SLB (scatter-load, then main 0x1FFF368E) up to the jump into the app.

    protect_xip models hardware faithfully for the XIP-only path: CPU stores to the 0x11xxxxxx flash
    window are ignored (only the flash-controller stubs change flash), so the loader's copy-from-0 of
    an XIP entry is a no-op as on silicon. The full-install path makes no CPU store to flash, so it
    leaves protect_xip off (default) and behaves exactly as before.
    """
    ram = bytearray(0x10000)
    for i in range(4):                                         # what the ROM loads, table at 0x2100
        f, s, r, c = struct.unpack_from("<4I", flash, 0x2100 + 16 * i)
        ram[r - RAM:r - RAM + s] = flash[f:f + s]
    m = Machine(flash, ram)
    if protect_xip:
        from unicorn import UC_HOOK_MEM_WRITE_PROT, UC_PROT_EXEC, UC_PROT_READ
        m.mu.mem_protect(XIP, 0x80000, UC_PROT_READ | UC_PROT_EXEC)
        m.mu.hook_add(UC_HOOK_MEM_WRITE_PROT, lambda *a: True)   # ignore CPU stores to flash
    m.budget = budget
    res = {}
    m.stub(0xED6, lambda a, b, *_: 0 if _cstr(m, a) == _cstr(m, b) else 1)   # ROM strcmp
    m.stub(0xE80, m.memcpy)                                                    # ROM memcpy
    m.stub(0xA974, lambda *a: None)                                            # ROM enter/exit critical
    m.stub(0xA99C, lambda *a: None)
    m.stub(0x1FFF23AC, lambda a, *_: m.erase(a) or 0)                          # SLB sector erase
    m.stub(0x1FFF26E4, lambda a, s, n, *_: m.program(a, s, n) or 0)            # SLB flash program
    m.stub(0x1FFFF4C4, lambda *a: 0)            # secure-boot check: off on this unit (plain CRCs boot)

    def fail(*_):
        raise Stop("boot CRC failure")
    m.stub(0x1FFFF4A0, fail)

    def jump(*_):
        res["entry"] = struct.unpack("<I", m.rd(0x1FFF183C, 4))[0]
        raise Stop("jump")
    m.stub(0x1FFFF714, jump)
    sp = struct.unpack_from("<I", flash, 0x5414)[0]             # SLB initial SP 0x1FFFFBA8
    m.mu.reg_write(UC_ARM_REG_SP, sp)
    m.mu.emu_start(0x1FFF1960 | 1, 0x1FFF1978, count=10_000_000)  # SLB __scatterload
    # clock/UART/flash-mode set-up in main (0x1FFF2F50-0x1FFF2F90) is skipped: hardware only
    m.mu.reg_write(UC_ARM_REG_SP, sp)
    m.mu.reg_write(UC_ARM_REG_LR, RET | 1)
    m.stop_reason = None
    m.mu.emu_start(0x1FFF368E | 1, RET, count=200_000_000)     # OTA install (0x1FFF35B4), then boot
    res["reason"] = m.stop_reason
    res["flash"] = m.flash()
    res["ram"] = m.rd(RAM, 0x10000)
    return res


def _cstr(m, a):
    return m.rd(a, 16).split(b"\0")[0]


def check_boot(res, target):
    assert res["reason"] == "jump", "SLB did not reach the app: %s" % res["reason"]
    assert res["flash"][:B.STAGE] == target[:B.STAGE], "flash differs from target below 0x55000"
    n = struct.unpack_from("<I", target, 0x3000)[0]
    for i in range(n):                         # every SRAM segment loaded and equal to the target's
        f, r, s, c = struct.unpack_from("<4I", target, 0x3010 + 16 * i)
        if r >= RAM:
            assert res["ram"][r - RAM:r - RAM + s] == target[0x11000 + f:0x11000 + f + s], "segment %x" % r
    assert res["entry"] == struct.unpack_from("<I", target, 0x11000 + 0x414 + 4)[0]


# ---------------------------------------------------------------- reader (dump) side
def reader_blob():
    """(reader_bytes, run_addr, dispatch_addr, g_notify_addr) from the committed install stream."""
    stream = open(os.path.join(ROOT, "firmware", "reader-ota.bin"), "rb").read()
    off, run, size, crc = struct.unpack_from("<4I", stream, 0x20)      # entry 1 in the staging head
    reader = stream[0x1000 + off:0x1000 + off + size]
    i = reader.index(b"RDR1")
    _ver, disp, pnot = struct.unpack_from("<3I", reader, i + 4)
    return reader, run, disp, pnot


class ReaderDevice:
    """The dump reader running from free flash (0x33000) over a given flash image.

    Drives the reader's actual compiled reader_dispatch() - the read path uses the XIP window and no
    ROM, so the dump is proven directly; the write-back path uses the real ROM spif_* addresses,
    stubbed to the emulated flash. BLE/RF is out of scope and not exercised.
    """

    def __init__(self, flash):
        reader, run, self.disp, self.pnot = reader_blob()
        self.m = m = Machine(flash, bytearray(0x10000))
        m.mu.mem_write(run, reader)                              # reader present at 0x11033000
        self.notes, self.reset = [], False
        STUB = 0x30000401
        m.stub(STUB, self._capture)                             # g_notify -> capture
        m.mu.mem_write(self.pnot, struct.pack("<I", STUB))
        m.stub(0x16FA9, lambda a, *_: m.erase(a) or 0)          # ROM spif_erase_sector
        m.stub(0x17395, lambda a, s, n, *_: m.program(a, s, n) or 0)   # ROM spif_write
        from unicorn import UC_HOOK_MEM_WRITE
        m.mu.hook_add(UC_HOOK_MEM_WRITE, self._scb, begin=0xE000ED0C, end=0xE000ED0F)

    def _capture(self, buf, ln, *_):
        self.notes.append(self.m.rd(buf, ln))
        return 0

    def _scb(self, mu, access, addr, size, value, _):
        if value == 0x05FA0004:                                 # SYSRESETREQ: the reader's reset
            self.reset = True
            mu.emu_stop()

    def write(self, pkt):
        """One GATT write (one frame). Returns (list of notify frames, reset flag)."""
        self.notes = []
        self.m.mu.mem_write(HEAP + 0xF000, bytes(pkt))
        self.m.call(self.disp, HEAP + 0xF000, len(pkt))
        return list(self.notes), self.reset


def reader_dump(flash, block=256):
    """Reconstruct the whole 512 KB by driving the reader's 0x2E over `flash`, as ota_dump.py does."""
    dev = ReaderDevice(flash)
    out = bytearray(0x80000)
    for a in range(0, 0x80000, block):
        notes, _ = dev.write(F.packet(F.CMD_READ, struct.pack("<IH", a, block)))
        out[a:a + block] = b"".join(n[4:] for n in notes)
    return bytes(out)


def build_patch(flash):
    """Run tools/patch/build_shield_patch.py on an image, as a PC would on a dump. Returns the bytes."""
    work = os.path.join(ROOT, ".work", "dump"); os.makedirs(work, exist_ok=True)
    i = os.path.join(work, "_in.bin"); o = os.path.join(work, "_out.bin")
    open(i, "wb").write(flash)
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "patch", "build_shield_patch.py"), i, o],
                       capture_output=True, text=True)
    assert r.returncode == 0, "build_shield_patch failed: " + r.stderr
    out = open(o, "rb").read(); os.remove(i); os.remove(o); return out


# ---------------------------------------------------------------- transports
async def run_python(dev, stream, entry, mangle=None):
    log = []
    holder = {}

    async def write(uuid, data, response):
        data = bytes(data)
        log.append((uuid, data, response))
        if mangle:
            data = mangle(data)
            if data is None:
                return
        notes, reset = dev.write(uuid, data)
        for n in notes:
            holder["c"].on_notify(n)
        if reset:
            holder["c"].on_disconnect()
    c = holder["c"] = F.OtaClient(write, log=lambda s: None, timeouts={"resync": 0.01, "done": 0.5, "gap": 0, "ack": 0.5})
    try:
        ok = await c.run(stream, entry)
    except F.OtaError as e:
        ok = e
    return ok, log


def run_js(dev, stream_path, key):
    node = shutil.which("node")
    if not node:
        return None
    p = subprocess.Popen([node, os.path.join(HERE, "ota_js_harness.mjs"), stream_path,
                          os.path.join(ROOT, "web", "firmware", "manifest.json"), key],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    log = []
    for line in p.stdout:
        msg = json.loads(line)
        if msg["op"] != "write":
            p.wait()
            return msg, log
        data = bytes.fromhex(msg["data"])
        uuid = msg["uuid"]
        log.append((uuid, data, msg["response"]))
        notes, reset = dev.write(uuid, data)
        p.stdin.write(json.dumps({"notify": [n.hex() for n in notes], "disconnect": reset}) + "\n")
        p.stdin.flush()
    raise AssertionError("node harness ended early")


# ---------------------------------------------------------------- tests
def main():
    orig = open(os.path.join(ROOT, "firmware", "original-dump.bin"), "rb").read()
    fix = open(os.path.join(ROOT, "firmware", "shield-fix.bin"), "rb").read()
    man = json.load(open(os.path.join(ROOT, "web", "firmware", "manifest.json")))
    streams = {k: open(os.path.join(ROOT, "web", "firmware", v["file"]), "rb").read() for k, v in man["images"].items()}

    bad = bytearray(fix)
    bad[0x11000 + 0x500] ^= 1                      # inside the 0x1FFF1838 segment
    assert slb_boot(bytes(bad))["reason"] == "boot CRC failure", "emulated boot loader does not check CRCs"
    print("control: a 1-bit error in an SRAM segment stops the emulated boot (CRC check is live)")

    ram = app_ram(orig)
    pnp = ram[0x1FFF8580 - RAM:0x1FFF8587 - RAM].hex()
    assert pnp == man["fingerprint"]["common"]["pnpId"], "PnP %s" % pnp
    assert ram[0x1FFF8DD8 - RAM:0x1FFF8DDD - RAM] == bytes([0x02, 0x08, 0x22, 0x04, 0x12]), "char properties"
    print("fingerprint: PnP %s, OTA char properties FED4..FED8 = 02 08 22 04 12" % pnp)

    wake = B.wake_image(ROOT, fix)
    for key, start, target in (("fix", orig, fix), ("original", fix, orig), ("wake", fix, wake),
                               ("wake", orig, wake), ("fix", wake, fix)):
        entry, stream = man["images"][key], streams[key]
        assert B.crc16_ccitt(stream) == entry["crc"] and len(stream) == entry["size"]
        dev = AppDevice(start)
        ok, pylog = asyncio.run(run_python(dev, stream, entry))
        assert ok is True or ok is None, ok
        assert dev.reset and dev.keepalive > 0
        f = dev.m.flash()
        assert f[B.STAGE:B.STAGE + 4] == b"OTAF" and f[B.STAGE + 4:B.STAGE + len(stream)] == stream[4:]
        assert f[:B.STAGE] == start[:B.STAGE], "app wrote outside the staging area"
        res = slb_boot(f)
        check_boot(res, target)
        assert res["flash"][B.STAGE:B.STAGE + 4] == b"\0\0\0\0", "OTAF not cleared"
        for a, b, what in B.PROTECTED:
            assert res["flash"][a:b] == start[a:b], what
        print("%-8s %s -> %s: %d writes, final reply %s; SLB install: flash 0x0-0x54FFF == target, boot CRCs ok, "
              "entry 0x%08x" % (key, {id(orig): "original", id(fix): "fixed"}.get(id(start), "wake"), entry["target"], len(pylog),
                                {True: "0x26 01", None: "none"}[ok], res["entry"]))
        again = slb_boot(res["flash"])            # second boot: no OTAF, plain boot
        check_boot(again, target)

        js = run_js(AppDevice(start), os.path.join(ROOT, "web", "firmware", entry["file"]), key)
        if js is None:
            print("         node not found: JS cross-check skipped")
        else:
            msg, jslog = js
            assert msg["op"] == "done", msg
            assert jslog == pylog, "JS and Python write streams differ"
            print("         ota-protocol.js under node: %d writes, byte-identical to ota_flash.py" % len(jslog))

    # corrupted frame: app CRC says 0, SLB refuses, old firmware boots
    entry, stream = man["images"]["fix"], streams["fix"]
    dev = AppDevice(orig)
    hit = {"n": 0}

    def corrupt(d):
        if d[1] == 0x2F:
            hit["n"] += 1
            if hit["n"] == 3000:
                return d[:10] + bytes([d[10] ^ 0x01]) + d[11:]
        return d
    ok, _ = asyncio.run(run_python(dev, stream, entry, corrupt))
    assert isinstance(ok, F.OtaError), "corruption not reported"
    res = slb_boot(dev.m.flash())
    check_boot(res, orig)
    assert res["flash"][B.STAGE:B.STAGE + 4] == b"\0\0\0\0"
    print("corrupted frame: client reports '%s'; SLB refuses, original firmware still boots" % ok)

    # lost frame: device reports, client resends from the device's offset
    dev = AppDevice(orig)
    hit = {"n": 0}

    def drop(d):
        if d[1] == 0x2F:
            hit["n"] += 1
            if hit["n"] == 777:
                return None
        return d
    ok, _ = asyncio.run(run_python(dev, stream, entry, drop))
    assert ok is True or ok is None, ok
    check_boot(slb_boot(dev.m.flash()), fix)
    print("lost frame: resync worked, result == shield-fix.bin")

    # lost LAST frame of a group (the remote sends nothing): client probes with that frame again.
    # Plus several frames lost in one group, as seen on hardware 2026-12-12.
    dev = AppDevice(orig)
    seen = {"last": 0, "n": 0}

    def drop2(d):
        if d[1] != 0x2F:
            return d
        seen["n"] += 1
        if d[2] == 0xFF:
            seen["last"] += 1
            if seen["last"] == 3:
                return None
        if seen["n"] in (2000, 2003, 2009, 2010):
            return None
        return d
    ok, _ = asyncio.run(run_python(dev, stream, entry, drop2))
    assert ok is True or ok is None, ok
    check_boot(slb_boot(dev.m.flash()), fix)
    print("lost last frame of a group + 4 lost frames: recovered, result == shield-fix.bin")

    # power cut in the middle of the SLB install, then a normal boot
    dev = AppDevice(orig)
    asyncio.run(run_python(dev, stream, entry))
    staged = dev.m.flash()
    full = slb_boot(staged)
    for cut in (1, 10, 25, 40):
        r = slb_boot(staged, budget=cut)
        assert r["reason"] == "power cut"
        check_boot(slb_boot(r["flash"]), fix)
    print("power cut after 1/10/25/40 flash operations of the install: next boot completes it")
    assert full["reason"] == "jump"

    # ---------------------------------------------------------- dump reader (firmware/reader-ota.bin)
    reader, run, disp, pnot = reader_blob()

    # (a) build_dumper's XIP-only install stream, run through the real SLB, must preserve the original.
    dstream, dinfo = D.build_install_stream(reader)
    dev = AppDevice(orig)
    de = {"size": len(dstream), "crc": B.crc16_ccitt(dstream), "version": 0x00020000, "imageType": 0, "otaFlag": 0}
    ok, _ = asyncio.run(run_python(dev, dstream, de))
    assert ok is True or ok is None, ok
    inst = slb_boot(dev.m.flash(), protect_xip=True)["flash"]
    assert inst[D.READER_FLASH:D.READER_FLASH + len(reader)] == reader, "reader not written to free flash"
    for a, b, what in D.PROTECTED:
        assert inst[a:b] == orig[a:b], "XIP-only install changed " + what
    assert inst[0x11000:0x33000] == orig[0x11000:0x33000], "original app (SRAM images + code) not preserved"
    hdr = struct.unpack_from("<4I", inst, 0x3000)
    ent = struct.unpack_from("<4I", inst, 0x3010)
    assert hdr == (1, 3, 0, 0xFFFFFFFF) and ent == (0, run, dinfo["reader_size"] + (-dinfo["reader_size"] % 4),
                                                     B.crc16_arc(reader + b"\xff" * (-len(reader) % 4))), (hdr, ent)
    jump = slb_boot(dev.m.flash(), protect_xip=True)["entry"]
    reader_reset = struct.unpack_from("<I", reader, 4)[0]
    boots = jump == reader_reset
    print("reader install (XIP-only): original 0x11000-0x32FFF + BT addr + SLB + pairing all preserved; "
          "reader at 0x%05X; boot table repointed {1,3,0,-1}" % D.READER_FLASH)
    print("  KNOWN LIMIT (not a test failure): SLB jump target 0x%08X, reader reset 0x%08X -> stock SLB "
          "%s hand control to a free-flash reader" % (jump, reader_reset, "DOES" if boots else "does NOT"))
    assert not boots, "unexpected: document says the stock SLB cannot boot the free-flash reader"

    # (b) the reader's protocol core: version, 0x2E reads, and the write-back staging path.
    rdev = ReaderDevice(orig)
    notes, _ = rdev.write(F.packet(F.CMD_VERSION, b"\x00"))
    assert int.from_bytes(notes[0][5:9], "little") == F.READER_VERSION, "reader version reply"
    for a in (0, 0x4000, 0x20000, 0x32000, 0x7FF00):
        notes, _ = rdev.write(F.packet(F.CMD_READ, struct.pack("<IH", a, 256)))
        assert b"".join(n[4:] for n in notes) == orig[a:a + 256], "0x2E read mismatch at 0x%05x" % a
    # reader_dump drives the reader over a flash image that already holds the reader at 0x33000 (as a
    # post-install device would), so the dump equals the original everywhere EXCEPT the reader's own
    # region. That proves the read core is faithful; it does NOT mean a dump is possible on hardware
    # (see the KNOWN LIMIT above: the stock SLB never runs the reader).
    reader_len = len(reader_blob()[0])
    dumped = reader_dump(orig)
    assert dumped[:D.READER_FLASH] == orig[:D.READER_FLASH], "reader dump differs below the reader region"
    assert dumped[D.READER_FLASH + reader_len:] == orig[D.READER_FLASH + reader_len:], "reader dump differs above the reader region"
    print("reader core: version 0x%08X; 0x2E reads match flash; dump faithful outside the reader's own region"
          % F.READER_VERSION)
    print("CONCLUSION: reader install + read logic are correct in emulation, but the stock SLB does not "
          "hand control to a free-flash reader, so an over-the-air dump is NOT viable (see docs/firmware-dump-ota.md).")

    # The reader's write-back and a full dump->patch->upload round trip are logic that can only run
    # AFTER the reader boots - which the stock SLB does not allow (above). They are not exercised as a
    # hardware pipeline here. What IS hardware-viable is ota_upload.py: flashing an arbitrary full image
    # over the stock OTA path. Prove that directly (dump -> patch is already covered by build_shield_patch).
    import ota_upload as U
    fixed = build_patch(orig)                       # same transform a PC does on a dump
    assert fixed == fix, "build_shield_patch(orig) != shield-fix.bin"
    ustream, uentry, uinfo = U.build_entry(fixed)
    dev = AppDevice(orig)
    ok, _ = asyncio.run(run_python(dev, ustream, uentry))
    assert ok is True or ok is None, ok
    check_boot(slb_boot(dev.m.flash()), fix)
    print("ota_upload: an arbitrary full image -> OTA stream -> SLB install == target (hardware-viable)")

    print("ALL TESTS PASS")


if __name__ == "__main__":
    main()
