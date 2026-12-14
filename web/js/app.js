// Mi remote fixer: one-screen wizard. Plain English in the UI; tech details only in the log.

// From the firmware: Home = key id 5, Menu = key id 7 (docs/research/pairing-buttons-and-hosts.md).
const PAIR_BUTTONS_TEXT = 'Home + Menu (☰)';
const REPO = 'https://github.com/theriseandfallofitall/bt-mi02-shield-fix';
const MOCK = new URLSearchParams(location.search).get('mock');
import { reportUrl, reportBody } from './report.js';
const $ = (id) => document.getElementById(id);

// --- log ---------------------------------------------------------------
const logEl = $('log');
function log(text) {
  logEl.textContent += `[${new Date().toISOString().slice(11, 19)}] ${text}\n`;
  logEl.scrollTop = logEl.scrollHeight;
}
$('btn-copylog').onclick = async () => {
  const text = `UA: ${navigator.userAgent}\n${logEl.textContent}`;
  try { await navigator.clipboard.writeText(text); }
  catch { const r = document.createRange(); r.selectNodeContents(logEl); getSelection().removeAllRanges(); getSelection().addRange(r); document.execCommand?.('copy'); }
  $('copied').hidden = false; setTimeout(() => $('copied').hidden = true, 2000);
};
window.addEventListener('error', (e) => log('JS error: ' + e.message));
window.addEventListener('unhandledrejection', (e) => log('Unhandled: ' + (e.reason?.message || e.reason)));

// --- screens -----------------------------------------------------------
const SCREENS = ['s-browser', 's-ready', 's-busy', 's-fixable', 's-fixed', 's-wake', 's-unknown', 's-update', 's-error', 's-done'];
function show(id) {
  for (const s of SCREENS) $(s).hidden = s !== id;
  window.scrollTo({ top: 0 });
}
function showError(title, text) {
  $('err-title').textContent = title; $('err-text').textContent = text; show('s-error');
}
function busy(title, text) { $('busy-title').textContent = title; $('busy-text').textContent = text; show('s-busy'); }

// --- state -------------------------------------------------------------
let proto, manifest, device, server;
let mode = 'fix';            // 'fix' | 'wake' | 'original'
let lastFraction = 0;
let updating = false, wakeLock = null, abortCtl = null;

document.querySelectorAll('#pair-buttons, .pair-buttons-copy').forEach((e) => e.textContent = PAIR_BUTTONS_TEXT);
if (!/android/i.test(navigator.userAgent)) $('loc-note').hidden = true;

// --- browser check -----------------------------------------------------
function browserProblem() {
  if (MOCK || navigator.bluetooth) return null;
  const ua = navigator.userAgent;
  if (/iPhone|iPad|iPod/i.test(ua)) return `
    <p>iPhones and iPads cannot do this in Safari or Chrome.</p>
    <ol class="steps"><li>Install the free <b>Bluefy</b> browser from the App Store.</li>
    <li>Open <b>this same link</b> in Bluefy.</li></ol>
    <p class="hint">Link: <b>${location.href.split('?')[0]}</b></p>`;
  if (/Firefox|Safari/i.test(ua) && !/Chrome|Edg/i.test(ua)) return `
    <p>This browser cannot talk to Bluetooth devices.</p>
    <ol class="steps"><li>On an Android phone, open this link in <b>Google Chrome</b>.</li>
    <li>On a computer, use <b>Chrome</b> or <b>Edge</b>.</li></ol>`;
  return `
    <p>This browser cannot talk to Bluetooth devices (or the page is not opened with https).</p>
    <ol class="steps"><li>On an Android phone, open this link in <b>Google Chrome</b>.</li>
    <li>On a computer, use <b>Chrome</b> or <b>Edge</b>.</li>
    <li>On an iPhone, install the free <b>Bluefy</b> browser and open this link there.</li></ol>`;
}

// --- init --------------------------------------------------------------
async function loadModules() {
  proto = await import(MOCK ? './ota-protocol.mock.js' : './ota-protocol.js?v=2026-12-13a');
  log('Protocol version: ' + (proto.PROTOCOL_VERSION || 'old'));
  const url = MOCK ? 'firmware/manifest.mock.json' : 'firmware/manifest.json';
  const r = await fetch(url, { cache: 'no-cache' });
  if (!r.ok) throw new Error(`Could not load ${url} (${r.status})`);
  manifest = await r.json();
  $('manifest-info').textContent = 'Images: ' + Object.entries(manifest.images || {}).map(([k, v]) => `${k}=${v.file} (${v.size} bytes)`).join(', ');
  log('Modules and manifest loaded' + (MOCK ? ' (MOCK: ' + MOCK + ')' : ''));
}

async function init() {
  log('UA: ' + navigator.userAgent);
  if (MOCK) { $('mockbanner').hidden = false; $('mockbanner').textContent = 'Test mode: nothing real is happening (' + MOCK + ').'; }
  const problem = browserProblem();
  if (problem) { $('browser-help').innerHTML = problem; show('s-browser'); return; }
  try { await loadModules(); }
  catch (e) { log('init failed: ' + e.message); showError('Could not load the update', 'Check your internet connection and reload the page. (' + e.message + ')'); $('btn-again').onclick = () => location.reload(); return; }
  show('s-ready');
  if ('serviceWorker' in navigator && !MOCK && location.protocol === 'https:') navigator.serviceWorker.register('sw.js').catch((e) => log('sw: ' + e.message));
}

// --- find + check ------------------------------------------------------
async function findRemote() {
  busy('Looking for your remote', 'Choose it from the list your phone shows: "MI RC", "Xiaomi RC" or "SHIELD Remote".');
  try {
    if (MOCK) device = proto.mockRequestDevice();
    else device = await navigator.bluetooth.requestDevice({
      filters: [{ namePrefix: 'MI RC' }, { namePrefix: 'Xiaomi RC' }, { namePrefix: 'SHIELD Remote' }, { services: [proto.OTA_SERVICE] }],
      optionalServices: proto.OPTIONAL_SERVICES,
    });
  } catch (e) {
    log('requestDevice: ' + e.name + ': ' + e.message);
    if (e.name === 'NotFoundError') {
      showError('No remote chosen', 'Either the list was closed or no remote was found. Make sure the remote light is blinking (hold the buttons again), the TV box is unplugged, and Bluetooth and Location are on.');
    } else if (e.name === 'SecurityError' || e.name === 'NotAllowedError') {
      showError('Bluetooth is blocked', 'Allow Bluetooth for this page when asked, and make sure Bluetooth is on.');
    } else showError('Could not look for remotes', e.message);
    $('btn-again').onclick = () => show('s-ready');
    return;
  }
  log('Chosen: ' + (device.name || '?'));
  device.addEventListener?.('gattserverdisconnected', () => {
    log('Disconnected');
    // The remote restarts itself 3 s after the last step; a drop that late is the success path, not an error.
    if (updating && lastFraction < 0.99) onUpdateError(new Error('The connection to the remote dropped.'));
  });
  await connectAndCheck();
}

async function connectAndCheck() {
  busy('Connecting', 'Talking to your remote. This takes a few seconds.');
  try {
    server = await device.gatt.connect();
    log('Connected');
    busy('Checking your remote', 'Making sure it is the right one.');
    const fp = await proto.readFingerprint(server, manifest.fingerprint);
    log('Fingerprint: ' + JSON.stringify(fp));
    lastFp = fp;
    $('dev-name').textContent = fp.name || device.name || 'your remote';
    if (fp.verdict === 'original' || fp.verdict === 'compatible') { mode = 'fix'; show('s-fixable'); }
    else if (fp.verdict === 'fixed') show('s-fixed');
    else if (fp.verdict === 'wake') show('s-wake');
    else show('s-unknown');
  } catch (e) {
    log('connect/check failed: ' + e.name + ': ' + e.message);
    showError('Could not connect to the remote', 'Move the phone closer, make sure the remote light is still blinking (hold the buttons again if not), then try again.');
    $('btn-again').onclick = () => { try { device?.gatt?.disconnect(); } catch {} show('s-ready'); };
  }
}

// --- report ------------------------------------------------------------
let lastFp = null;
const reportArgs = () => [lastFp, proto?.PROTOCOL_VERSION || 'old', navigator.userAgent];
function copyText(text) {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
  return new Promise((res, rej) => {
    const ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy') ? res() : rej(new Error('copy failed')); } catch (e) { rej(e); } finally { ta.remove(); }
  });
}
function openReport() {
  log('Report opened');
  window.open(reportUrl(...reportArgs()), '_blank', 'noopener');
}
async function copyReport() {
  const msg = $('copy-msg');
  try { await copyText(reportBody(...reportArgs())); msg.textContent = 'Copied. Paste it into an email, a forum post or a GitHub issue.'; }
  catch (e) { log('copy failed: ' + e.message); msg.textContent = 'Could not copy. Copy the text from "Details for nerds" below instead.'; }
}
$('btn-report').onclick = openReport;
$('btn-copy-report').onclick = copyReport;
for (const b of document.querySelectorAll('.report-link')) b.onclick = openReport;

// --- update ------------------------------------------------------------
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');

function confirmDialog(title, text, ok, danger) {
  return new Promise((resolve) => {
    const d = $('dlg');
    $('dlg-title').textContent = title; $('dlg-text').textContent = text;
    $('dlg-ok').textContent = ok; $('dlg-ok').classList.toggle('danger', !!danger);
    d.returnValue = '';
    d.onclose = () => resolve(d.returnValue === 'ok');
    d.showModal();
  });
}

const fmtTime = (s) => s < 60 ? `${Math.max(1, Math.round(s))} sec` : `${Math.ceil(s / 60)} min`;
function estimateMinutes(entry) { return Math.max(1, Math.round((entry.size || 60000) / 1000 / 60 * (entry.secondsPerKB ? entry.secondsPerKB : 1.2))); }

async function lockScreen() {
  try { wakeLock = await navigator.wakeLock?.request('screen'); log('Wake lock on'); } catch (e) { log('Wake lock unavailable: ' + e.message); }
}
function unlockScreen() { try { wakeLock?.release(); } catch {} wakeLock = null; }
document.addEventListener('visibilitychange', () => {
  if (updating && document.visibilityState === 'visible' && !wakeLock) lockScreen();
  if (updating && document.visibilityState === 'hidden') log('Page hidden during update');
});
window.addEventListener('beforeunload', (e) => { if (updating) { e.preventDefault(); e.returnValue = ''; } });

async function startUpdate(which) {
  mode = which;
  const entry = manifest.images?.[which];
  if (!entry) { showError('Missing update file', 'This page has no "' + which + '" update. Please report this.'); return; }
  const mins = estimateMinutes(entry);
  const keep = `Keep the phone close to the remote and keep this page open. It takes about ${mins} minute${mins > 1 ? 's' : ''}. Do not press any buttons on the remote.`;
  const ok = which === 'fix'
    ? await confirmDialog(lastFp?.verdict === 'wake' ? 'Remove wake from sleep?' : 'Ready to fix your remote?', keep, 'Start')
    : which === 'wake'
    ? await confirmDialog('Fix it and add wake from sleep?', 'Experimental. The Shield disconnects remotes that are not NVIDIA\'s when it goes to sleep, so they cannot wake it. This renames your remote "SHIELD Remote" so the Shield keeps it connected and a button press wakes it. You will need to unpair the old remote on the Shield and pair it again. ' + keep, 'Start')
    : await confirmDialog('Put back the original software?', `This undoes the fix, so the remote will no longer work with NVIDIA Shield. Only do this if you really want that. Keep the phone close and this page open (about ${mins} minute${mins > 1 ? 's' : ''}) and do not press remote buttons.`, 'Yes, undo the fix', true);
  if (!ok) return;

  $('upd-title').textContent = { fix: 'Fixing your remote', wake: 'Adding wake from sleep', original: 'Putting back the original' }[which];
  setProgress(0, 'Getting the update ready...');
  show('s-update');
  let bytes;
  try {
    if (MOCK) bytes = new Uint8Array(entry.size || 65536); // no real image in mock mode
    else {
      const r = await fetch('firmware/' + entry.file, { cache: 'no-cache' });
      if (!r.ok) throw new Error(`download failed (${r.status})`);
      bytes = new Uint8Array(await r.arrayBuffer());
    }
    log(`Downloaded ${entry.file}: ${bytes.length} bytes`);
    if (entry.size && bytes.length !== entry.size) throw new Error(`size mismatch (${bytes.length} vs ${entry.size})`);
    if (!MOCK) {
      const got = hex(await crypto.subtle.digest('SHA-256', bytes));
      log('SHA-256 ' + got);
      if (got !== String(entry.sha256).toLowerCase()) throw new Error('checksum mismatch');
    } else log('Checksum skipped in mock mode');
  } catch (e) {
    log('prepare failed: ' + e.message);
    showError('The update file is damaged', 'It did not download correctly, so nothing was sent to the remote. Check your internet and try again. (' + e.message + ')');
    $('btn-again').onclick = () => startUpdate(which);
    return;
  }

  if (!server?.connected && !MOCK) {
    try { server = await device.gatt.connect(); } catch (e) { onUpdateError(e); return; }
  }
  lastFraction = 0; updating = true; abortCtl = new AbortController(); t0 = Date.now();
  await lockScreen();
  try {
    await proto.runOta(server, bytes, entry, {
      onProgress: (f, text) => { lastFraction = f; setProgress(f, text); }, log, signal: abortCtl.signal,
    });
    updating = false; unlockScreen();
    try { device.gatt.disconnect(); } catch {}
    log('Update finished');
    $('done-title').textContent = which === 'original' ? 'Original software restored. Pair it with your TV again' : 'Done! Now pair it with your TV';
    $('done-unpair-tv').hidden = which !== 'wake';
    show('s-done');
  } catch (e) { onUpdateError(e); }
}

let t0 = 0;
function setProgress(f, text) {
  f = Math.min(1, Math.max(0, f || 0));
  const pct = Math.floor(f * 100);
  $('bar').style.width = pct + '%';
  $('pct').textContent = pct + '%';
  document.querySelector('.progress').setAttribute('aria-valuenow', pct);
  if (text) $('upd-text').textContent = text;
  const el = (Date.now() - t0) / 1000;
  $('eta').textContent = f > 0.03 && f < 1 && t0 ? `about ${fmtTime(el / f * (1 - f))} left` : '';
}

function onUpdateError(e) {
  if (!updating && $('s-error').hidden === false) return;
  updating = false; unlockScreen();
  log('Update failed: ' + (e.name || '') + ' ' + (e.message || e));
  try { device?.gatt?.disconnect(); } catch {}
  showError('The update did not finish', 'Something interrupted it (' + (e.message || 'unknown') + '). Hold the pairing buttons until the light blinks again, keep the phone close, and try again.');
  $('btn-again').onclick = () => show('s-ready');
}

// --- wiring ------------------------------------------------------------
$('btn-find').onclick = findRemote;
$('btn-fix').onclick = () => startUpdate('fix');
$('btn-undo').onclick = () => startUpdate('original');
$('btn-wake').onclick = () => startUpdate('wake');
$('btn-wake-fixable').onclick = () => startUpdate('wake');
$('btn-unwake').onclick = () => startUpdate('fix');
$('btn-undo-wake').onclick = () => startUpdate('original');
$('btn-to-pair-wake').onclick = () => { $('done-title').textContent = 'Pair it with your TV'; $('done-unpair-tv').hidden = false; show('s-done'); };
$('btn-to-pair').onclick = () => { $('done-title').textContent = 'Pair it with your TV'; $('done-unpair-tv').hidden = true; show('s-done'); };
$('btn-cancel-fixable').onclick = () => { try { device?.gatt?.disconnect(); } catch {} show('s-ready'); };
$('btn-retry-unknown').onclick = () => { try { device?.gatt?.disconnect(); } catch {} show('s-ready'); };
$('btn-restart').onclick = () => show('s-ready');

init();
