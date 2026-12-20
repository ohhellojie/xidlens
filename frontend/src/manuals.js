// Prefer the dedicated memory and application chapters over general triage.
export function primaryTopic(topics, code) {
  const preferred = ['48', '13', 'xid-working', 'triage-xid', 'xid-catalog'];
  if (code === '154') preferred.unshift('reset');
  for (const id of preferred) {
    const topic = topics.find(t => t.id === id && (t.extracts?.includes(code) ||
      (['48', '13', 'reset'].includes(id) && t.related?.includes(code))));
    if (topic) return topic;
  }
  return topics.find(t => t.extracts?.includes(code));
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
