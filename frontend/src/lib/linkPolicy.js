// NVIDIA Xid Catalog, "XID 144-150 Decode" and "XID Parsing Policy".
// https://docs.nvidia.com/deploy/xid-errors/latest/analyzing-xid-catalog.html
// [Xid, low 10 IntrInfo bits before R575, low 7 bits from R575 on].
// The low 5 bits in the first encoding identify the NVLink subsystem.
const encodings = {
  SAW_MVB: [144, 0x021, 1],
  RLW_REMAP: [145, 0x082, 4],
  RLW_RSPCOL: [145, 0x0a2, 5],
  RLW_RXPIPE: [145, 0x0c2, 6],
  RLW_SRC_TRACK: [145, 0x0e2, 7],
  RLW_TAGSTATE: [145, 0x102, 8],
  TLW_CTRL: [146, 0x123, 9],
  TLW_RX: [146, 0x143, null],
  TLW_RX_PIPE0: [146, null, 10],
  TLW_RX_PIPE1: [146, null, 11],
  TLW_TX: [146, 0x163, null],
  TLW_TX_PIPE0: [146, null, 12],
  TLW_TX_PIPE1: [146, null, 13],
  NETIR: [149, 0x006, null],
  NETIR_INT: [149, null, 24],
  NETIR_LINK_EVT: [149, 0x1c6, null],
  NETIR_LINK_DOWN: [149, null, 17],
  NETIR_MFDE_EVENT: [149, 0x246, 20],
};

function decode(event, driver) {
  const code = Number(event.code);
  if (![144, 145, 146, 149].includes(code)) return { code };
  const raw = String(event.raw || '').toUpperCase();
  const name = raw.match(/\b(?:SAW_\w+|RLW_\w+|TLW_\w+|NETIR(?:_\w+)?)\b/)?.[0];
  if (encodings[name]?.[0] !== code) return null;
  const [, v1, v2] = encodings[name];
  // The first two registers in the tuple are IntrInfo and Error Status.
  const tuple = raw.match(/\(\s*(0X[A-F0-9]{1,8})[\s,]+(0X[A-F0-9]{1,8})(?=[\s,)])/);
  const intr = Number(tuple?.[1] ?? raw.match(/\bINTRINFO\s*[:=]\s*(0X[A-F0-9]{1,8})\b/)?.[1]);
  const status = Number(tuple?.[2] ?? raw.match(/\bERROR\s*STATUS\s*[:=]\s*(0X[A-F0-9]{1,8})\b/)?.[1]);
  if (!Number.isFinite(intr)) return null;
  const major = String(driver ?? '').match(/^R?(\d{3})(?:\.|$)/i)?.[1];
  const old = (intr & 0x3ff) === v1;
  const current = (intr & 0x7f) === v2;
  // Without a driver, require the text and register to identify a unique encoding.
  if (major ? !(Number(major) < 575 ? old : current) : old === current) return null;
  const reason = (intr >>> 20) & 0x3f;
  if (code !== 149 && reason !== 0) return null;
  const link = Number(raw.match(/\bLINK\s*[:=]?\s*(-?\d+)\b/)?.[1]);
  if (code === 149 && !(link >= -1 && link <= 35)) return null;
  return { code, name, link, reason, status, version: old ? 1 : 2 };
}

// Only expose a physical port when the packet encoding agrees with the driver.
export function decodedLink(event, driver) {
  const link = decode(event, driver)?.link;
  return Number.isInteger(link) && link >= 0 && link <= 35 ? link : null;
}

const rxPipe = d => d?.name === 'RLW_RXPIPE' && d.status === 8;
const sourceTimeout = d => d.name === 'RLW_SRC_TRACK' && [4, 8].includes(d.status);
const lookup = d => d.name === 'RLW_REMAP' && [1, 2, 4, 8, 16, 32, 0x400].includes(d.status);
export function isRxPipe(event, driver) {
  return rxPipe(decode(event, driver));
}

// Rules 27–29 use different combinations of status values, even for the same block.
const memoryStatus = {
  SAW_MVB: [[1, 2, 8, 16], [1, 8], [1, 8]],
  RLW_REMAP: [[0x40, 0x80]],
  RLW_RSPCOL: [[2]],
  RLW_SRC_TRACK: [[1, 16, 32], [4]],
  RLW_TAGSTATE: [[2, 0x20000, 0x100000]],
  TLW_CTRL: [[2, 4], [2], [2]],
  TLW_RX: [[2, 4], [2, 8], [2]],
  TLW_TX: [[2, 4], [2], [2]],
};

function memoryRule(rows, index) {
  const required = [48, 94, 95][index];
  const companion = d => memoryStatus[d.name?.replace(/_PIPE[01]$/, '')]?.[index]?.includes(d.status);
  return rows.some(d => d.code === required) && rows.some(companion) && rows.every(d =>
    d.code === required || companion(d) || (index === 0 && d.code === 172) ||
    (index === 1 && ([137, 45, 108].includes(d.code) || rxPipe(d))));
}

function netirRule(rows) {
  const netir = rows.filter(d => d.code === 149);
  // Link -1 can accompany a real link. MFDE and standalone NETIR_INT have
  // explicit exceptions where Link -1 itself is the primary observation.
  const primary = netir.filter(d => d.link >= 0 || d.name === 'NETIR_MFDE_EVENT');
  if (primary.length !== 1) return null;
  const [event] = primary;
  const { name, reason } = event;
  const companions = rows.filter(d => d.code !== 149);
  if (name === 'NETIR_MFDE_EVENT') {
    return !companions.length && [1, 4, 5, 7].includes(event.status) ? 42 : null;
  }
  const down = name === 'NETIR_LINK_EVT' || name === 'NETIR_LINK_DOWN';
  const peer = down && reason >= 0x20 && reason <= 0x25;
  const disruption = d => d.code === 45 || sourceTimeout(d);
  const interrupted = companions.some(disruption);
  if (!companions.every(d => disruption(d) || (peer && ([137, 94, 108].includes(d.code) || rxPipe(d))))) return null;
  if (down && [4, 10].includes(reason)) return interrupted ? 30 : 38;
  if (down && reason === 2) return interrupted ? 31 : 39;
  if (peer) return interrupted ? 32 : 40;
  if (name === 'NETIR_LINK_EVT' && reason === 0) return interrupted ? 33 : 41;
  if ([15, 16, 17, 18, 22, 40].includes(reason)) return interrupted ? 34 : 43;
  if ([0, 1, 21, 38, 42, 43, 44, 45].includes(reason)) return interrupted ? 35 : 44;
  return null;
}

// Given an already bounded group, require every event to be accounted for.
// This is deliberately stricter than assigning guidance to a single Xid in
// a mixed report. Unrelated events must not increase the inferred group size.
function strictRule(rows) {
  if (!rows.length || rows.includes(null)) return null;
  if (new Set(rows.map(d => d.version).filter(Boolean)).size > 1) return null;
  if (new Set(rows.map(d => d.link).filter(link => link >= 0)).size > 1) return null;
  const qualified = rows.filter(d => d.name);
  if (new Set(qualified.map(d => d.name + '/' + d.link)).size !== qualified.length) return null;
  for (let i = 0; i < 3; i++) if (memoryRule(rows, i)) return 27 + i;
  if (rows.some(d => d.code === 149)) {
    const [single] = rows;
    if (rows.length === 1 && single.name === 'NETIR_INT' && single.link === -1 && single.reason === 0) return 61;
    return netirRule(rows);
  }
  const core = rows.filter(d => d.code !== 45);
  if (core.length === 1 && sourceTimeout(core[0])) return 36;
  if (core.length === 1 && lookup(core[0])) return 37;
  if (rows.length === 1 && rows[0].code === 150) return 45;
  return null;
}

export function linkPolicy(steps, driver, { strict = true } = {}) {
  const rows = steps.filter(e => Number(e.code) !== 154).map(e => decode(e, driver));
  const exact = strictRule(rows);
  if (strict || exact !== null) return exact;

  // Rules with an empty Absent cell can classify a mixed burst, but cannot
  // establish a timeline involving the additional, unqualified messages.
  const valid = rows.filter(Boolean);
  const interrupted = valid.some(d => d.code === 45 || sourceTimeout(d));
  const netir = valid.filter(d => d.code === 149).map(d => netirRule([d]));
  if (interrupted && netir.includes(43)) return 34;
  if (interrupted && netir.includes(44)) return 35;
  if (valid.some(sourceTimeout)) return 36;
  if (valid.some(lookup)) return 37;
  for (const priority of [42, 43, 44]) if (netir.includes(priority)) return priority;
  if (valid.some(d => d.code === 150)) return 45;
  return null;
}
