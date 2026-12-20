import { isRxPipe, linkPolicy } from './linkPolicy.js';

// NVIDIA XID Parsing Policy, December 2026. Numbers mirror the priority column.
// Classification describes the messages, never authorizes a recovery action.
const titles = {
  1: '驱动内部指针错误', 2: 'MMU 与 PBDMA 异常', 3: '疑似非法内存访问', 4: '图形引擎权限异常',
  5: '可纠正 ECC 错误计数过高', 6: '修复信息记录成功',
  7: '不可纠正 ECC 错误，修复信息记录成功', 8: '不可纠正 ECC 错误，修复信息记录成功',
  9: '不可纠正 ECC 错误，修复信息记录失败', 10: '不可纠正 ECC 错误，修复信息记录失败',
  11: '显存通道退役成功', 12: '显存通道退役成功', 13: '行重映射与显存通道修复失败', 14: '行重映射与显存通道修复失败',
  15: 'L2 缓存分区修复成功', 16: 'L2 缓存分区修复成功', 17: 'L2 缓存分区修复失败', 18: 'L2 缓存分区修复失败',
  19: '不可纠正 ECC 错误与影响范围', 20: '不可纠正 ECC 错误',
  21: '显存存储区待重映射', 22: '显存存储区待重映射', 23: '本地受到内存错误影响，来源待核实',
  24: '修复信息记录成功与错误影响范围', 25: '修复信息记录失败与错误影响范围',
  26: 'NVLink 链路异常', 27: 'ECC 错误伴随 NVLink 异常', 28: 'NVLink 异常与受限内存错误', 29: 'NVLink 异常与未受限内存错误',
  30: 'NVLink 信号完整性异常', 31: 'NVLink 信号完整性异常', 32: 'NVLink 对端异常',
  33: 'NVLink 链路升速异常', 34: 'NVLink 链路因指令断开', 35: 'NVLink NETIR 异常',
  36: 'NVLink 源端超时', 37: 'NVLink 页表查询异常', 38: 'NVLink 信号完整性提示', 39: 'NVLink 信号完整性提示',
  40: 'NVLink 对端状态提示', 41: 'NVLink 链路升速提示', 42: 'NVLink MFDE 异常',
  43: 'NVLink 链路因指令断开', 44: 'NVLink NETIR 提示', 45: 'NVLink MSE 固件异常',
  46: 'GPU 总线掉线', 47: '上下文切换超时', 48: 'GSP 堆分配失败与 PMU 停止',
  49: 'GSP 堆分配失败，伴随超时或异常', 50: 'GSP 堆分配失败与清理或恢复通知',
  51: 'PMU 停止运行', 52: 'GSP 超时与异常', 53: 'GSP RPC 超时', 54: 'GSP 异常',
  55: '功率平滑功能因超时退出', 56: '功率平滑功能退出', 57: '不可纠正 ECC 错误',
  58: '权限异常伴随内存访问错误', 59: '权限访问异常', 60: 'GPU 初始化失败', 61: 'NETIR 通知，未指定物理链路',
};

const notices = new Set([5, 6, 38, 39, 40, 41, 43, 44, 55, 56, 61]);
const repairRules = [
  // First priority with impact (94 or 95), required records, optional location, qualifier.
  [7, [63], 171], [9, [64], 171], [11, [160], 171, 'channel'], [13, [64, 161], 171, 'channel'],
  [15, [160], 172, 'lts'], [17, [161], 172, 'lts'], [19, [], 172], [21, [177], 171],
];

export function record64(event) {
  if (/internal pointer error/i.test(event.raw)) return 'internal';
  if (/already pending remapping/i.test(event.raw)) return 'pending';
  return 'failure';
}

function match(steps, driver, strict) {
  const codes = new Set(steps.map(e => Number(e.code)));
  const has = c => codes.has(c);
  const all = (...required) => required.every(has);
  const any = (...choices) => choices.some(has);
  // An empty Absent cell permits additional evidence for classification. That
  // does not by itself justify attaching unrelated records to a timeline.
  const only = (...allowed) => steps.every(e => allowed.includes(Number(e.code)));
  const open = (...allowed) => !strict || only(...allowed);
  const qualifiers = c => steps.filter(e => +e.code === c);
  const memory = qualifiers(64).map(record64);
  const internal = memory.includes('internal');
  const pending = memory.includes('pending');
  const failed = memory.includes('failure');
  if (internal && only(64, 154) && !pending && !failed) return 1;
  if (all(31, 32) && only(31, 32, 45)) return 2;
  const rx = !has(145) || qualifiers(145).every(e => isRxPipe(e, driver));
  // The explicit GR triad is more specific than 13 alone in the partial set.
  const gr = all(94, 137, 13) && !any(31, 43);
  if (!gr && any(31, 13, 43) && only(31, 13, 43, 154, 45, 137, 94, 108, 145) && rx) return 3;
  if (gr && open(94, 137, 13, 154)) return 4;
  if (has(92) && only(92)) return 5;
  if (has(63) && only(63, 154)) return 6;
  const impact = any(94, 95);
  if (strict && (internal || all(94, 95) || all(171, 172))) return null;
  if (has(48) && !internal) {
    for (const [id, required, location, qualifier] of repairRules) {
      if (!all(...required)) continue;
      if (qualifier) {
        const raw = qualifiers(required.at(-1))[0].raw || '';
        const channel = /\bChannel\b/i.test(raw), lts = /\bLTS\b/i.test(raw);
        if (channel === lts || channel !== (qualifier === 'channel')) continue;
      }
      const extras = impact && id !== 21 ? [119, 120, 45] : [];
      if (id === 7 && impact && pending && !failed) extras.push(64);
      if (required.includes(64) && (!failed || pending)) continue;
      if (only(48, ...required, location, 154, 94, 95, ...extras)) return impact ? id : id + 1;
    }
  }
  if (impact && only(94, 95, 154, 119, 120, 45)) return 23;
  if (impact && has(63) && only(63, 94, 95, 48, ...(pending && !failed && !internal ? [64] : []))) return 24;
  if (impact && failed && !pending && !internal && only(64, 94, 95, 48)) return 25;
  if (has(74) && open(74, 154)) return 26;
  const link = any(144, 145, 146, 149, 150) ? linkPolicy(steps, driver, { strict }) : null;
  if (link && link !== 61) return link;
  if (has(79) && open(79, 154)) return 46;
  if (has(109) && open(109, 154)) return 47;
  if (has(183)) {
    if (has(62) && only(183, 62, 31, 45, 119, 120, 154)) return 48;
    if (any(119, 120) && only(183, 119, 120, 45, 154)) return 49;
    if (any(45, 154) && only(183, 45, 154)) return 50;
  }
  if (has(62) && open(62, 154)) return 51;
  if (all(119, 120) && open(119, 120, 154)) return 52;
  if (has(119) && open(119, 154)) return 53;
  if (has(120) && open(120, 154)) return 54;
  if (has(163) && only(163, 162)) return /timeout event/i.test(qualifiers(163)[0].raw) ? 55 : 56;
  if (has(48) && open(48, 154, 172, 171, 13)) return 57;
  if (has(137) && any(94, 108, 145) && rx && only(137, 94, 108, 145, 45, 154)) return 58;
  if (has(137) && only(137, 45, 154)) return 59;
  if (has(143) && open(143)) return 60;
  return link;
}

export function classifyXids(steps, driver = '', { strict = false } = {}) {
  if (!steps.length || steps.some(e => !/^\d+$/.test(e.code))) return null;
  const priority = match(steps, driver, strict);
  if (!priority) return null;
  let basis = titles[priority];
  if (priority === 57 && steps.some(e => e.code === '171')) basis = 'DRAM 不可纠正 ECC 错误';
  if ([19, 20].includes(priority) && steps.some(e => e.code === '172')) basis = 'SRAM 不可纠正 ECC 错误';
  if ([55, 56].includes(priority) && steps.some(e => e.code === '162')) basis += '，随后重新启用';
  return { priority, basis, notice: notices.has(priority) };
}
