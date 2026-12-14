// OTA protocol for the BT-MI02 remote over Web Bluetooth. No dependencies.
// Same packets, in the same order, as tools/ota/ota_flash.py (checked by tools/ota/test_ota_emulated.py).
// Protocol and firmware addresses: docs/ota-protocol.md.

const uuid16 = (u) => `0000${u.toString(16).padStart(4, '0')}-0000-1000-8000-00805f9b34fb`;

// Bump on every change; app.js logs it so a bug report shows which code ran.
export const PROTOCOL_VERSION = '2026-12-13a';

export const OTA_SERVICE = uuid16(0xfeb3);
export const OPTIONAL_SERVICES = [uuid16(0x1800), uuid16(0x180a), OTA_SERVICE];

const CH_WRITE = uuid16(0xfed5);     // write with response
const CH_WRITE_NR = uuid16(0xfed7);  // write without response
const CH_NOTIFY = uuid16(0xfed8);    // notify: every reply arrives here (CCCD must be on)
const CMD = { VERSION: 0x20, VERSION_REPLY: 0x21, REQUEST: 0x22, REQUEST_REPLY: 0x23, REPORT: 0x24, DONE: 0x25, DONE_REPLY: 0x26, DATA: 0x2f };
const FRAME = 16;
const GROUP = 16;
// gap: pause between data frames. Sent back-to-back, the remote drops frames (seen on hardware
// 2026-12-12); the gap doubles after each loss, up to gapMax.
const T = { reply: 5000, request: 15000, request2: 20000, ack: 5000, done: 4000, resync: 500, gap: 8, gapMax: 64 };
const MAX_RESYNC = 8;

const hex = (u8) => Array.from(u8, (b) => b.toString(16).padStart(2, '0')).join('');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export function packet(cmd, payload = new Uint8Array(0), msgid = 0, total = 0, seq = 0) {
  const p = new Uint8Array(4 + payload.length);
  p[0] = msgid & 0xf; p[1] = cmd; p[2] = ((total & 0xf) << 4) | (seq & 0xf); p[3] = payload.length;
  p.set(payload, 4);
  return p;
}

function requestPayload(entry) {
  const b = new Uint8Array(12), v = new DataView(b.buffer);
  v.setUint8(0, entry.imageType || 0); v.setUint32(1, entry.version >>> 0, true);
  v.setUint32(5, entry.size >>> 0, true); v.setUint16(9, entry.crc & 0xffff, true); v.setUint8(11, entry.otaFlag || 0);
  return b;
}

class Link {
  constructor(server, log, signal) {
    this.server = server; this.log = log; this.signal = signal;
    this.queue = []; this.waiters = []; this.msgid = 0; this.disconnected = false;
    this.onValue = (ev) => this.push(new Uint8Array(ev.target.value.buffer.slice(ev.target.value.byteOffset, ev.target.value.byteOffset + ev.target.value.byteLength)));
    this.onDisc = () => { this.disconnected = true; this.waiters.splice(0).forEach((w) => w()); };
  }
  async open() {
    const svc = await this.server.getPrimaryService(OTA_SERVICE);
    this.w = await svc.getCharacteristic(CH_WRITE);
    this.wnr = await svc.getCharacteristic(CH_WRITE_NR);
    this.n = await svc.getCharacteristic(CH_NOTIFY);
    this.n.addEventListener('characteristicvaluechanged', this.onValue);
    await this.n.startNotifications();
    this.server.device?.addEventListener?.('gattserverdisconnected', this.onDisc);
  }
  close() {
    try { this.n?.removeEventListener('characteristicvaluechanged', this.onValue); } catch {}
    try { this.server.device?.removeEventListener?.('gattserverdisconnected', this.onDisc); } catch {}
  }
  push(p) { this.queue.push(p); this.waiters.splice(0).forEach((w) => w()); }
  nextMsgid() { const m = this.msgid; this.msgid = (this.msgid + 1) & 0xf; return m; }
  checkAbort() { if (this.signal?.aborted) throw new Error('The update was cancelled.'); }
  async wait(cmd, ms, what) {
    const end = Date.now() + ms;
    for (;;) {
      this.checkAbort();
      while (this.queue.length) {
        const p = this.queue.shift();
        if (p.length >= 4 && p[1] === cmd) return p.slice(4, 4 + p[3]);
      }
      if (this.disconnected) throw new Error(`The remote disconnected (${what}).`);
      const left = end - Date.now();
      if (left <= 0) throw new Error(`The remote did not answer (${what}).`);
      await new Promise((r) => { const t = setTimeout(r, left); this.waiters.push(() => { clearTimeout(t); r(); }); });
    }
  }
  async send(data, response, tries = 3) {
    for (let i = 0; ; i++) {
      this.checkAbort();
      try {
        if (response) return await this.w.writeValueWithResponse(data);
        if (this.wnr.writeValueWithoutResponse) return await this.wnr.writeValueWithoutResponse(data);
        return await this.wnr.writeValue(data);
      } catch (e) {
        if (i >= tries - 1 || this.disconnected) throw new Error(`Sending to the remote failed: ${e.message || e}`);
        await sleep(200);
      }
    }
  }
  async version() {
    await this.send(packet(CMD.VERSION, new Uint8Array([0]), this.nextMsgid()), true);
    return this.wait(CMD.VERSION_REPLY, T.reply, 'version');
  }
}

async function readChar(server, svc, ch) {
  try {
    const s = await server.getPrimaryService(uuid16(svc));
    const c = await s.getCharacteristic(uuid16(ch));
    const v = await c.readValue();
    return new Uint8Array(v.buffer.slice(v.byteOffset, v.byteOffset + v.byteLength));
  } catch { return null; }
}

const cstr = (u8) => { if (!u8) return null; const i = u8.indexOf(0); return new TextDecoder().decode(i < 0 ? u8 : u8.slice(0, i)); };

// Verdict rules are mirrored in verdict() in tools/ota/ota_flash.py.
export function verdictOf(fp, spec) {
  const c = spec?.common;
  if (!c) return 'unknown';
  if (fp.otaVersion !== c.otaVersion || fp.firmwareRevision !== c.firmwareRevision) return 'unknown';
  if (fp.pnp != null && fp.pnp.slice(0, 10) !== c.pnpId.slice(0, 10)) return 'unknown';
  // The wake fix renames the remote "SHIELD Remote"; every other check above still applies to it.
  const w = spec.wake;
  if (w?.name && fp.name === w.name) return fp.appearance === w.appearance || fp.appearance == null ? 'wake' : 'unknown';
  if (fp.name != null && fp.name !== c.name) return 'unknown';
  if (fp.appearance === spec.original?.appearance) return 'original';
  if (fp.appearance === spec.fixed?.appearance) return 'fixed';
  // iOS and macOS hide the GAP service, so Appearance reads null. Everything else matched this firmware
  // family; installing the fix on an already-fixed remote writes the same bytes, so the fix is safe.
  if (fp.appearance == null) return 'compatible';
  return 'unknown';
}

export async function readFingerprint(server, spec) {
  const raw = {
    name: await readChar(server, 0x1800, 0x2a00),
    appearance: await readChar(server, 0x1800, 0x2a01),
    firmwareRevision: await readChar(server, 0x180a, 0x2a26),
    pnp: await readChar(server, 0x180a, 0x2a50),
  };
  const fp = {
    name: cstr(raw.name),
    appearance: raw.appearance && raw.appearance.length >= 2 ? raw.appearance[0] | (raw.appearance[1] << 8) : null,
    firmwareRevision: cstr(raw.firmwareRevision),
    pnp: raw.pnp ? hex(raw.pnp) : null,
    otaVersion: null,
  };
  // The 0x20 query also stops the remote's 10 s "pair timeout" disconnect timer (0x11031800).
  const link = new Link(server, () => {}, null);
  try { await link.open(); fp.otaVersion = hex(await link.version()); } catch { fp.otaVersion = null; } finally { link.close(); }
  fp.raw = Object.fromEntries(Object.entries(raw).map(([k, v]) => [k, v ? hex(v) : null]));
  fp.verdict = verdictOf(fp, spec);
  return fp;
}

export async function runOta(server, imageBytes, entry, { onProgress = () => {}, log = () => {}, signal } = {}) {
  if (!(imageBytes instanceof Uint8Array) || imageBytes.length !== entry.size) throw new Error('The update file has the wrong size.');
  const frame = entry.framePayload || FRAME, group = Math.min(16, entry.framesPerGroup || GROUP);
  const link = new Link(server, log, signal);
  try {
    onProgress(0, 'Preparing the remote');
    await link.open();
    log('OTA version ' + hex(await link.version()));
    log('Erasing the staging area');
    await link.send(packet(CMD.REQUEST, requestPayload(entry), link.nextMsgid()), true);
    let rep;
    try { rep = await link.wait(CMD.REQUEST_REPLY, T.request, 'update request'); } catch (e) {
      if (link.disconnected || signal?.aborted) throw e;
      // 0x22 is safe to repeat: it erases again and resets the remote's counters.
      log('No answer to the update request, asking again');
      await link.send(packet(CMD.REQUEST, requestPayload(entry), link.nextMsgid()), true);
      rep = await link.wait(CMD.REQUEST_REPLY, T.request2, 'update request');
    }
    if (!rep.length || rep[0] !== 1) throw new Error('The remote refused the update.');
    const n = Math.ceil(imageBytes.length / frame);
    let gap = entry.frameGapMs ?? T.gap;
    for (let g0 = 0; g0 < n; g0 += group) {
      const cnt = Math.min(group, n - g0);
      const start = g0 * frame, end = Math.min(imageBytes.length, (g0 + cnt) * frame);
      let k = 0, attempts = 0;
      for (;;) {
        for (let seq = k; seq < cnt; seq++) {
          const off = start + seq * frame;
          await link.send(packet(CMD.DATA, imageBytes.subarray(off, off + frame), 0, cnt - 1, seq), false);
          if (gap) await sleep(gap);
        }
        let r;
        try { r = await link.wait(CMD.REPORT, T.ack, 'data acknowledgement'); } catch (e) {
          if (link.disconnected || signal?.aborted) throw e;
          // Silence: the group's last frame or its 0x24 was lost. Resending the last frame is always
          // safe: accepted if it was the one missing, otherwise answered with the remote's position.
          log('No acknowledgement, resending the last frame of the group');
          const off = start + (cnt - 1) * frame;
          await link.send(packet(CMD.DATA, imageBytes.subarray(off, off + frame), 0, cnt - 1, cnt - 1), false);
          r = await link.wait(CMD.REPORT, T.ack, 'data acknowledgement');
        }
        const got = new DataView(r.buffer, r.byteOffset).getUint32(1, true);
        if (got === end) break;
        attempts++;
        if (got < start || got >= end || (got - start) % frame || attempts > MAX_RESYNC) throw new Error(`The remote lost data (at byte ${got}).`);
        gap = Math.min(T.gapMax, Math.max(4, gap * 2));
        log(`resync: remote has ${got} bytes, resending from frame ${(got - start) / frame} (gap ${gap} ms)`);
        await sleep(T.resync);
        link.queue.length = 0;
        k = (got - start) / frame;
      }
      onProgress((end / imageBytes.length) * 0.99, 'Sending update');
    }
    onProgress(0.99, 'Remote is checking and installing the update');
    await link.send(packet(CMD.DONE, new Uint8Array([1]), link.nextMsgid()), false, 1);
    // The remote replies 0x26 and resets straight away (0x1102F1B4); the reply may never arrive.
    let ok = null;
    try {
      const d = await link.wait(CMD.DONE_REPLY, T.done, 'final check');
      ok = d[0] === 1;
    } catch (e) { if (signal?.aborted) throw e; }
    if (ok === false) throw new Error('The remote reported a damaged transfer; it restarts on its old software.');
    log('Final check: ' + (ok ? 'passed' : 'no reply (remote restarted first)'));
    onProgress(1, 'Remote restarted');
    return { crcOk: ok };
  } finally { link.close(); }
}
