// A snapshot is for inventory display only. Never rewrite the raw report or
// pass the current card into historical fault attribution.
export function inventoryDevice(gpu) {
  const current = gpu?.identityHistory?.current;
  if (!current?.procLine || !current.smiLine || !current.uuid) return gpu;
  const fields = { ...gpu.fields };
  const select = (key, value) => (fields[key] || []).filter(row =>
    String(row.value).toLowerCase() === value.toLowerCase());
  fields.uuid = select('uuid', current.uuid);
  if (current.sn) fields.serial = select('serial', current.sn);
  return { ...gpu, fields, uuid: current.uuid.replace(/^gpu-/, 'GPU-'), sn: current.sn || '' };
}

export function eventIdentity(gpu, event) {
  const history = gpu?.identityHistory;
  if (!history || !event) return null;
  const lines = new Set([event.line, ...(event.mirrors || []).map(e => e.line)]);
  const rows = history.alarms.filter(r => lines.has(r.eventLine) && r.code === event.code);
  if (!rows.length || new Set(rows.map(r => r.uuid)).size !== 1 ||
      new Set(rows.map(r => r.sn).filter(Boolean)).size > 1) return null;
  return rows.find(row => row.sn) || rows[0];
}
