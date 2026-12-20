// Prefer the chapter that explains the code over chapters that only mention it.
export function primaryTopic(topics, code) {
  const detail = topics.find(t => t.extracts?.includes(code));
  if (detail) return detail;
  return topics.find(t => ['fabric', 'pci', 'gsp', '48', '13'].includes(t.id) && t.related?.includes(code));
}

export function manualMatches(t, query, data, peer) {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const codes = [...new Set([...(t.related || []), ...(t.extracts || []), ...((t.branches || []).map((b) => b.code))])];
  const haystack = JSON.stringify([
    t,
    peer,
    codes.map((k) => `xid ${k}`),
    codes.map((k) => data?.cn?.codes?.[k]),
    codes.map((k) => data?.en?.codes?.[k]),
  ]).toLowerCase();
  return haystack.includes(q);
}
