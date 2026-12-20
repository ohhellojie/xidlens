import { adjacent } from './eventTime.js';

// Count explicit adapter failures. A burst supplies context, never a new
// incident or a reason to discard another occurrence of the same Xid.
function tick(event) {
  const match = /(?:^|kernel(?:\[\d+\])?:\s*)\[\s*(\d{1,11})\.(\d{3,9})\]\s*(?:kernel:\s*)?NVRM:/.exec(event.raw);
  if (!match) return null;
  return BigInt(match[1]) * 1000000n + BigInt(match[2].padEnd(6, '0').slice(0, 6));
}

function follows(a, b) {
  return a.address === b.address && (a.gpu == null || b.gpu == null || a.gpu === b.gpu) &&
    b.line - a.line <= 4 && adjacent(a, b);
}

function message(e) {
  return e.raw.slice(e.raw.indexOf('NVRM:'));
}

export function initializationRetries(report) {
  const attempts = [];
  const loads = new Map();
  let xidCount = 0;
  const events = report?.events || [];
  if (report?.complete === false || !events.some(e => e.kind === 'xid' && e.code === '140')) {
    return { attempts, sections: [], xidCount };
  }
  const rows = [...events, ...(report.lifecycleEvents || [])].sort((a, b) => a.line - b.line);
  let start, previous, load = null, run = [];
  for (const e of rows) {
    if (load && (e.source !== load.source || e.section !== load.section || e.boot !== load.boot)) load = null;
    if (e.kind === 'driver_load') load = e;
    if (e.kind === 'reset') load = null;
    const xid = e.kind === 'xid' && e.code === '140';
    const init = e.kind === 'init' && /RmInitAdapter failed\b/i.test(e.raw);
    if ((!xid && !init) || !e.address || e.truncated || e.structured || (e.occurrenceCount ?? 1) !== 1) {
      run = [];
      continue;
    }
    const now = tick(e);
    if (now === null) {
      run = [];
      continue;
    }
    // Conservative local limits for repeated messages within one attempt.
    // Check the kernel tick as well as source order, host and boot.
    if (run.length && (!follows(run.at(-1), e) || now < previous || now - previous > 1500000n)) run = [];
    if (xid) {
      if (!run.length) start = now;
      run.push(e);
      previous = now;
      continue;
    }
    if (run.length >= 2 && now - start <= 5000000n && now - previous <= 10000n &&
        run.every(x => x.gpu === run[0].gpu && message(x) === message(run[0]))) {
      const attempt = { xids: run, init: e, load };
      attempts.push(attempt);
      xidCount += run.length;
      if (load) {
        if (!loads.has(load)) loads.set(load, { load, attempts: [] });
        loads.get(load).attempts.push(attempt);
      }
    }
    run = [];
  }
  return { attempts, sections: [...loads.values()], xidCount };
}
