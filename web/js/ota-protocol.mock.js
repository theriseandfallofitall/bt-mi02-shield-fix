// Simulated device for UI development. Same exports as ota-protocol.js.
// Scenario via ?mock=original|fixed|wake|unknown|fail  (also: ?mock=connectfail)
export const PROTOCOL_VERSION = 'mock';

export const OTA_SERVICE = '0000feb3-0000-1000-8000-00805f9b34fb';
export const OPTIONAL_SERVICES = [OTA_SERVICE];
const scenario = new URLSearchParams(location.search).get('mock') || 'original';
const sleep = (ms, signal) => new Promise((res, rej) => {
  const t = setTimeout(res, ms);
  signal?.addEventListener('abort', () => { clearTimeout(t); rej(new DOMException('Aborted', 'AbortError')); });
});

// Mock-only helper used by app.js in place of navigator.bluetooth.
export function mockRequestDevice() {
  if (scenario === 'connectfail') {
    return { name: 'MI RC', gatt: { connected: false, async connect() { await sleep(600); throw new Error('GATT Server is disconnected (mock)'); } } };
  }
  const server = { connected: true, mock: true, disconnect() { this.connected = false; } };
  return { name: 'MI RC', gatt: { connected: true, async connect() { await sleep(800); return server; }, disconnect() {} }, addEventListener() {} };
}

export async function readFingerprint(server, spec) {
  await sleep(700);
  const verdict = ['original', 'fixed', 'wake', 'unknown'].includes(scenario) ? scenario : 'original';
  return { verdict, appearance: 0x0180, name: 'MI RC', mock: true };
}

export async function runOta(server, imageBytes, entry, { onProgress = () => {}, log = () => {}, signal } = {}) {
  log('[mock] starting simulated update, ' + imageBytes.length + ' bytes');
  const steps = 50;
  for (let i = 0; i <= steps; i++) {
    await sleep(120, signal);
    if (scenario === 'fail' && i === 30) throw new Error('Simulated failure at 60%');
    onProgress(i / steps, i < steps ? 'Sending update...' : 'Finishing...');
  }
  log('[mock] done');
}
