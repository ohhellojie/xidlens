// Cross-device hints are separate from the catalog's 61 per-device classifications.
// NVIDIA Xid catalog: WORKFLOW_INVESTIGATE_POISON_SOURCE, Xids 137 and 178.
// Fabric Manager: Runtime NVSwitch and GPU Errors. See docs/catalog.md.
const memory = new Set(['48', '94', '95', '140', '171', '172']);
const translation = new Set(['137', '178']);

function family(e) {
  if (e.kind === 'sxid') return e.structured?.severity === 'fatal' ? 'fabric' : null;
  if (e.kind !== 'xid') return null;
  if (memory.has(e.code)) return 'memory';
  if (translation.has(e.code)) return 'translation';
  if (e.code === '74') return 'fabric';
  return null;
}

function memoryGroup(rows, byEvent, channels) {
  const errors = rows.filter(e => e.code === '48');
  if (errors.length !== 1) return null;
  const source = errors[0];
  const local = byEvent.get(source);
  // Reject competing hardware signals and local NVLink explanations.
  if (!local || local.priority === 27 || rows.some(e => e.code === '140' || e.code === '178' ||
      (['171', '172'].includes(e.code) && !local.steps.includes(e)))) return null;
  const peers = rows.filter(e => ['94', '95'].includes(e.code) && e.gpu !== source.gpu);
  if (!peers.length || new Set(peers.map(e => e.gpu)).size !== peers.length) return null;
  // #23 is local impact without its own identified source. A #7/#28/etc.
  // already has local evidence; don't reassign it to a different GPU.
  // A local 137 + containment (#58) is a competing explanation. Only
  // present it as a candidate, retaining the local classification and 137.
  const remote = peers.some(e => byEvent.get(e)?.priority === 58);
  if (peers.some(e => ![23, 58].includes(byEvent.get(e)?.priority) || e.line < source.line)) return null;
  if (remote && (peers.length < 2 || !local.steps.some(s => ['94', '95'].includes(s.code)) ||
      peers.some(e => !channels.has(e)) || !local.steps.some(e => ['63', '64', '171', '172'].includes(e.code)) ||
      peers.some(e => byEvent.get(e).priority === 58 &&
        !byEvent.get(e).steps.every(s => s.line > source.line && ['137', '94', '154'].includes(s.code))))) return null;
  return {
    anchors: [source, ...peers], basis: '疑似跨卡内存错误',
    explanation: remote
      ? '一张卡报告 ECC 错误，其他卡随后报告错误影响。部分卡也有 Xid 137 远端访问异常，可能另有原因，无法确定传播方向。'
      : '一张卡报告不可纠正 ECC 错误，其他卡随后报告错误影响。按 NVIDIA 的内存错误溯源流程，系统内存或其他节点也可能是来源。',
  };
}

function translationGroup(rows, byEvent) {
  // The catalog explicitly pairs 178 with 137 on another GPU. Log order
  // alone cannot identify a faulty board. Do not choose among multiple pairs.
  if (rows.length !== 2 || rows[0].gpu === rows[1].gpu) return null;
  const remote = rows.find(e => e.code === '178');
  const access = rows.find(e => e.code === '137');
  if (!remote || byEvent.get(access)?.priority !== 59) return null;
  return {
    anchors: rows, basis: '跨卡地址转换异常',
    explanation: 'NVIDIA 在 Xid 178 的说明中指出，另一张 GPU 会同时报告 Xid 137。两张卡的记录可相互印证，不能仅凭顺序判定哪张卡损坏。',
  };
}

function fabricHints(rows, hints) {
  const switches = rows.filter(e => e.kind === 'sxid');
  const peers = rows.filter(e => e.kind === 'xid');
  if (switches.length !== 1 || !peers.length) return;
  const sw = switches[0];
  if (sw.truncated || !sw.address || !Number.isInteger(sw.structured.link) || sw.structured.link < 0) return;
  // Timing is only a lead without FM port-to-GPU routing. Do not combine
  // incidents, equate switch/GPU link numbers, or infer a hardware culprit.
  hints.set(sw, peers);
  for (const peer of peers) hints.set(peer, [sw]);
}

export function findPeerSignals(rows, byEvent, valid, adjacent, channels) {
  const groups = [], hints = new Map();
  const buckets = new Map();
  const flush = key => {
    const batch = buckets.get(key);
    buckets.delete(key);
    if (!batch || batch.length < 2 || !adjacent(batch[0], batch.at(-1))) return;
    if (batch.some(e => e.kind === 'xid' && !valid.has(e))) return;
    if (key === 'fabric') return fabricHints(batch, hints);
    const match = key === 'memory' ? memoryGroup(batch, byEvent, channels) : translationGroup(batch, byEvent);
    if (match) groups.push(match);
  };
  for (const event of rows) {
    if (event.kind === 'xid' && event.code === '178') {
      // Check the competing explanation regardless of log order.
      const memoryBatch = buckets.get('memory');
      if (memoryBatch && !adjacent(memoryBatch.at(-1), event)) flush('memory');
      if (!buckets.has('memory')) buckets.set('memory', []);
      buckets.get('memory').push(event);
    }
    if (event.kind === 'driver_load' || event.kind === 'reset') {
      for (const key of buckets.keys()) flush(key);
      continue;
    }
    const key = family(event);
    if (!key) continue;
    // A new ECC on the same GPU after a completed repair/impact starts
    // another round. Competing sources on different GPUs remain ambiguous.
    if (event.code === '48' && key === 'memory') {
      const batch = buckets.get(key);
      const prior = batch?.[0];
      if (prior?.code === '48' && prior.gpu === event.gpu &&
          byEvent.get(prior)?.steps.some(s => ['63', '64', '154'].includes(s.code)) &&
          batch.some(s => s.gpu !== prior.gpu && ['94', '95'].includes(s.code)) &&
          batch.at(-1).time !== event.time) flush(key);
    }
    const last = buckets.get(key)?.at(-1);
    if (last && !adjacent(last, event)) flush(key);
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push(event);
  }
  for (const key of buckets.keys()) flush(key);
  return { groups, hints };
}
