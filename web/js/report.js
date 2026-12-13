// Builds the "report this remote" text and GitHub issue link from the device fingerprint.
// Only fields the fingerprint already exposes are used. No MAC address, no personal data.
export const ISSUE_BASE = 'https://github.com/theriseandfallofitall/bt-mi02-shield-fix/issues/new';
const U = 'unknown';
const val = (v) => (v === null || v === undefined || v === '' ? U : v);

export function reportFields(fp, protoVersion, userAgent) {
  fp = fp || {};
  const ap = Number.isInteger(fp.appearance) ? fp.appearance : null;
  const apHex = (fp.raw && fp.raw.appearance) || (ap === null ? null : [ap & 255, ap >> 8].map((b) => b.toString(16).padStart(2, '0')).join(''));
  return {
    name: val(fp.name),
    appearance: val(ap),
    appearanceHex: val(apHex),
    firmwareRevision: val(fp.firmwareRevision),
    pnp: val(fp.pnp),
    otaVersion: val(fp.otaVersion),
    verdict: val(fp.verdict),
    protocolVersion: val(protoVersion),
    userAgent: val(userAgent),
  };
}

export function reportTitle(fp) {
  return 'Unsupported remote report: ' + val(fp && fp.name);
}

export function reportBody(fp, protoVersion, userAgent) {
  const f = reportFields(fp, protoVersion, userAgent);
  const { protocolVersion, userAgent: ua, ...device } = f;
  return [
    'This remote was reported from the Mi remote fixer page. Details read from the remote:',
    '',
    '```json',
    JSON.stringify(device, null, 2),
    '```',
    '',
    'Page protocol version: ' + protocolVersion,
    'Browser: ' + ua,
    '',
    'What remote is this / where is it from?',
    '',
    '',
    'What TV box will not pair it?',
    '',
    '',
  ].join('\n');
}

export function reportUrl(fp, protoVersion, userAgent) {
  return ISSUE_BASE + '?title=' + encodeURIComponent(reportTitle(fp)) +
    '&body=' + encodeURIComponent(reportBody(fp, protoVersion, userAgent)) + '&labels=remote-report';
}
