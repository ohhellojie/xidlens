// Fleet Intelligence closes a burst after >3 minutes of silence. Apply that
// upper bound per GPU here. A policy match is still required to link records.
const MAX_SILENCE_US = 180_000_000n;
const months = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');
export function clock(event) {
  const raw = String(event.timeInfo?.raw || event.time || '');
  const uptime = /^(\d{1,10})(?:\.(\d{1,9}))?$/.exec(raw);
  if (uptime && event.timeInfo?.kind === 'uptime_seconds') {
    return { domain: 'uptime', us: BigInt(uptime[1]) * 1000000n + BigInt((uptime[2] || '').padEnd(6, '0').slice(0, 6)),
      precise: uptime[2]?.length >= 3, label: '启动后 ' + raw + ' 秒' };
  }
  // Syslog carries no year or zone. Only compare times within the same day.
  const sys = /^([A-Z][a-z]{2}|\d{1,2}月)\s+(\d\d?) (\d\d):(\d\d):(\d\d)$/.exec(raw);
  const month = sys?.[1].endsWith('月') ? parseInt(sys[1], 10) : months.indexOf(sys?.[1]) + 1;
  if (sys && month >= 1 && month <= 12 && +sys[2] >= 1 && +sys[2] <= 31 && +sys[3] < 24 && +sys[4] < 60 && +sys[5] < 60) {
    const day = month + ' 月 ' + Number(sys[2]) + ' 日';
    return { domain: day, us: BigInt(+sys[3] * 3600 + +sys[4] * 60 + +sys[5]) * 1000000n,
      label: day + ' ' + raw.slice(-8) };
  }
  const iso = /^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:?\d\d)?$/.exec(raw);
  if (iso) {
    const ms = Date.parse(iso[1] + 'T' + iso[2] + (iso[4] || 'Z'));
    if (Number.isFinite(ms)) return {
      domain: iso[4] ? 'zoned' : 'local', precise: iso[3]?.length >= 3, label: raw,
      us: BigInt(ms) * 1000n + BigInt((iso[3] || '').padEnd(6, '0').slice(0, 6)),
    };
  }
  return null;
}

export function adjacent(start, end) {
  if (!start || !end || start.source !== end.source || start.section !== end.section ||
      (start.boot ?? start.timeInfo?.boot ?? null) !== (end.boot ?? end.timeInfo?.boot ?? null) ||
      !(start.line > 0 && end.line > start.line)) return null;
  const host = e => e.timeInfo?.host ?? e.raw?.match(/(?:\d\d:\d\d:\d\d\S*)\s+(\S+)\s+(?:kernel(?:\[\d+\])?:|NVRM:|nvidia-nvswitch\d+:)/i)?.[1];
  if (host(start) !== host(end)) return null;
  const a = clock(start), b = clock(end);
  if (!a || a.domain !== b?.domain) return null;
  return b.us >= a.us && b.us - a.us <= MAX_SILENCE_US;
}
