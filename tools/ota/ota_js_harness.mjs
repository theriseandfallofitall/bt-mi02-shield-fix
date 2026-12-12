// Test helper for tools/ota/test_ota_emulated.py: runs web/js/ota-protocol.js under node with a mocked
// Web Bluetooth GATT server. Every GATT write goes to stdout as a JSON line; the test (which feeds the
// write to the emulated firmware) answers with one JSON line {"notify": [hex...], "disconnect": bool}.
// Usage: node tools/ota/ota_js_harness.mjs STREAM.bin MANIFEST.json KEY   (then speak the line protocol)
import { readFileSync } from 'node:fs';
import { createInterface } from 'node:readline';

const [stream, manifestPath, key] = process.argv.slice(2);
const proto = await import(new URL('../../web/js/ota-protocol.js', import.meta.url));
const lines = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
const out = (o) => process.stdout.write(JSON.stringify(o) + '\n');

const listeners = { disc: [], notify: [] };
const device = { addEventListener: (t, f) => t === 'gattserverdisconnected' && listeners.disc.push(f), removeEventListener() {} };
async function exchange(uuid, data, response) {
  out({ op: 'write', uuid, data: Buffer.from(data).toString('hex'), response });
  const reply = JSON.parse((await lines.next()).value);
  setTimeout(() => {
    for (const h of reply.notify || []) {
      const b = Buffer.from(h, 'hex');
      const value = new DataView(b.buffer, b.byteOffset, b.length);
      listeners.notify.forEach((f) => f({ target: { value } }));
    }
    if (reply.disconnect) listeners.disc.forEach((f) => f());
  }, 0);
}
const ch = (uuid) => ({
  writeValueWithResponse: (d) => exchange(uuid, d, true),
  writeValueWithoutResponse: (d) => exchange(uuid, d, false),
  startNotifications: async () => {},
  addEventListener: (t, f) => listeners.notify.push(f),
  removeEventListener: (t, f) => { listeners.notify = listeners.notify.filter((g) => g !== f); },
});
const server = { device, connected: true, getPrimaryService: async () => ({ getCharacteristic: async (u) => ch(u) }) };

const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));
try {
  const r = await proto.runOta(server, new Uint8Array(readFileSync(stream)), { ...manifest.images[key], frameGapMs: 0 }, { log: () => {} });
  out({ op: 'done', result: r });
} catch (e) { out({ op: 'error', message: e.message }); }
process.exit(0);
