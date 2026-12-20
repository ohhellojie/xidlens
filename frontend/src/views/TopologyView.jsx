import ModulePosition from '../components/ModulePosition';
import { inventoryDevice } from '../lib/deviceHistory';
import { portInventory } from '../lib/faultLocation';
import { DeviceIdentity } from '../components/Identity';
import ChoiceMenu from '../components/ChoiceMenu';
import React, { useMemo, useState } from 'react';
import {
  buildPathDiagram,
  describeRelation,
  eventCodeLabel,
  formatLink,
  isLinkDegraded,
  formatTopoLabel,
} from '../lib/analysis';
import { Icon } from '../lib/icons';
import './devices.css';
import './topology.css';

const PCIE_SCALE = ['PIX', 'PXB', 'PHB', 'NODE', 'SYS'];

function gpuPaths(report) {
  const diag = report.diagnostics || {};
  const nodes = report.nodes || {};
  const edges = new Map((diag.topology || []).map(edge => [edge.address, edge]));
  const sockets = new Map();
  for (const row of diag.cpuRows || []) {
    if (!/^\d+$/.test(row?.NODE) || !/^\d+$/.test(row?.SOCKET)) continue;
    if (!sockets.has(row.NODE)) sockets.set(row.NODE, new Map());
    const bySocket = sockets.get(row.NODE);
    if (!bySocket.has(row.SOCKET)) bySocket.set(row.SOCKET, row.evidence);
  }

  const groups = new Map();
  const byId = new Map();
  for (const gpu of report.gpus || []) {
    const seen = new Set([gpu.pci]);
    const parents = [];
    const proof = new Map();
    function add(ev) { if (ev?.line > 0) proof.set(ev.line, ev); }
    let edge = edges.get(gpu.pci);
    while (edge?.parent && !edge.ambiguous && !seen.has(edge.parent)) {
      seen.add(edge.parent);
      parents.unshift(edge.parent);
      edge.evidence?.forEach(add);
      edge = edges.get(edge.parent);
    }
    const ambiguous = edge?.ambiguous || (edge?.parent && seen.has(edge.parent));
    if (!parents.length && !ambiguous && gpu.hostPosition?.upstream && gpu.hostPosition.downstream) {
      const h = gpu.hostPosition;
      parents.push(h.upstream, h.downstream);
      add({ line: h.refs.downstream });
      add({ line: h.refs.upstream });
    }
    const numaField = [gpu.pciFields, ...[...seen].map(addr => nodes[addr]?.fields)]
      .find(fields => fields?.numa?.length)?.numa;
    const numa = numaField?.length === 1 ? numaField[0].value : numaField ? '' : gpu.numa;
    const candidates = sockets.get(numa);
    const socket = candidates?.size === 1 ? candidates.keys().next().value : null;
    const socketLabel = socket != null ? 'CPU ' + socket : /^\d+$/.test(numa) ? 'NUMA ' + numa : '';
    const group = socketLabel || (parents.length ? '已识别上游路径' : '独立设备');
    if (!groups.has(group)) groups.set(group, new Map());
    const branches = groups.get(group);
    const branch = parents.at(-1) || (ambiguous ? '存在歧义' : '路径未知');
    if (!branches.has(branch)) branches.set(branch, []);
    if (numaField?.length === 1) add(numaField[0].evidence);
    if (socket != null) add(candidates.get(socket));
    const addressRef = gpu.fields?.index?.[0]?.evidence || gpu.pciEvidence || gpu.fields?.pci?.[0]?.evidence;
    const item = { gpu, group, socketLabel, branch, parents, ambiguous, proof: [...proof.values()],
      addressRef, events: new Map(), count: 0 };
    byId.set(gpu.id, item);
    branches.get(branch).push(item);
  }
  for (const event of report.events || []) {
    const item = byId.get(event.gpu);
    if (!item || event.deviceNamespace === 'nvswitch') continue;
    const label = event.historicalIdentity
      ? eventCodeLabel(event) + ' · 历史 ' + event.address.replace(/^0000:/, '')
      : eventCodeLabel(event);
    const group = item.events.get(label) || { label, count: 0, line: event.line };
    const n = Number(event.occurrenceCount) > 0 ? Number(event.occurrenceCount) : 1;
    group.count += n;
    item.count += n;
    item.events.set(label, group);
  }
  return { groups, items: [...byId.values()] };
}

function PathGroups({ paths, selected, onNotify, onSelectAddress, onOpenLine, onOpenDevice, onJumpGpuErrors }) {
  const { gpu, parents, ambiguous, proof, addressRef, count, events, socketLabel } = selected;
  return <div className="hw-split">
    <div>
      {[...paths.groups].map(([label, branches]) => <section className="topo-group" key={label}>
        <h3><Icon name="topology"/>{label}</h3>
        {[...branches].map(([branch, rows]) => <div className="topo-branch" key={branch}>
          <b title={branch}>{branch.replace(/^0000:/,'')}</b>
          <div>{rows.map(item => <button key={item.gpu.id} className="topo-leaf"
            aria-pressed={item === selected} onClick={() => onSelectAddress(item.gpu.pci)}
            onDoubleClick={() => onOpenDevice(item.gpu.id)}>
            <b>{item.gpu.label}</b><code>{item.gpu.pci}</code>
            <span className={item.count ? 'hw-accent' : 'muted'}>{item.count} 条</span>
          </button>)}</div>
        </div>)}
      </section>)}
    </div>
    <aside key={gpu.id} aria-label="拓扑详情">
      <div className="hw-unit">
        <h2>{gpu.label}</h2>
        <ModulePosition gpu={gpu} onOpenLine={onOpenLine} />
        <DeviceIdentity gpu={inventoryDevice(gpu)} onNotify={onNotify} />
        {parents.length > 0 && <p>{[socketLabel, ...parents, gpu.label].filter(Boolean).join(' → ')}</p>}
        {ambiguous && !parents.length && <p>上游路径存在歧义</p>}
        {ambiguous && parents.length > 0 && <p>更上游的路径存在歧义。</p>}
        {proof.length > 0 ? <>
          <button className="link-btn" onClick={() => onOpenLine(proof[0].line)}>
            {parents.length ? '核对路径来源' : '核对节点归属'}
          </button>
          {proof.length > 1 && <details className="topo-proof"><summary>全部依据（{proof.length}）</summary>
            {proof.map(ev => <button className="link-btn" title={ev.text} key={ev.line}
              onClick={() => onOpenLine(ev.line)}>第 {ev.line} 行</button>)}
          </details>}
        </> : addressRef?.line > 0 && <button className="link-btn" onClick={() => onOpenLine(addressRef.line)}>核对地址来源</button>}
      </div>
      <div className="hw-unit">
        <h3>关联事件</h3>
        {[...events.values()].map(e => <div key={e.label} className="hw-line">
          <button className="link-btn" title="查看首条原文" onClick={() => onOpenLine(e.line)}>{e.label}</button>{e.count} 条
        </div>)}
        {!count && <p>本次未检出关联事件。</p>}
      </div>
      <div className="hw-unit hw-actions">
        <button className="btn" onClick={() => onOpenDevice(gpu.id)}><Icon name="devices"/>设备详情</button>
        {count > 0 && onJumpGpuErrors && <button className="btn" onClick={() => onJumpGpuErrors(gpu.id)}>
          <Icon name="errors"/>关联事件 {count}</button>}
      </div>
    </aside>
  </div>;
}

function SubnetMap({ devices, ports, selectedAddress, onSelectAddress, onOpenLine }) {
  const [link, setLink] = useState(0);
  const selected = ports.has(selectedAddress) ? selectedAddress : ports.keys().next().value;
  const rows = ports.get(selected);
  const current = rows.find(r => link === r.link) || rows[0];
  const { card, proof } = current;
  const unbound = !!current.nodeGuid && !card;
  const source = { measured: '连接表', cache: '缓存推算', history: '历史连接' };
  const jump = (n, label) => n && <button className="link-btn" title={'查看第 ' + n + ' 行'} onClick={() => onOpenLine(n)}>{label}</button>;
  const groups = new Map();
  for (const row of rows) groups.set(row.switch, (groups.get(row.switch) || 0) + 1);
  const caption = items => items.every(r => r.kind === 'history') ? '已断开' :
    items.some(r => r.kind === 'history') ? '部分断开' : items.length + ' 条';
  const name = id => [...groups.keys()].filter(x => x.slice(-4) === id.slice(-4)).length === 1 ? '…' + id.slice(-4) : id;
  return <div className="nv-map subnet-map">
    <section className="topo-group">
      <h3><Icon name="devices"/>GPU · {ports.size}</h3>
      {[...ports].map(([address, items]) => <button key={address} className="topo-leaf"
        title={address} aria-pressed={address === selected} onClick={() => onSelectAddress(address)}>
        <code>{items[0].card ? (items[0].card.source === 'module' ? '模块 ' : 'SXM') + items[0].card.slot + ' · ' + address.replace(/^0000:/, '') : items[0].nodeGuid ? address.slice(0, 8) + '…' + address.slice(-4) : address}</code><span>{caption(items)}</span>
      </button>)}
    </section>
    <section>
      <div className="hw-line"><h2>{unbound ? 'GPU ' + selected : selected + ' · NVLink'}</h2>{jump(current.identityLine, '设备身份')}</div>
      {(!card || card.source === 'module') && <ModulePosition gpu={devices.get(selected)} onOpenLine={onOpenLine} />}
      {card && card.source !== 'module' && <div className="slot-identity">
        <strong>SXM{card.slot} · 物理槽位推算</strong>
        <code>{card.nodeGuid}</code>
        <details key={selected}>
          <summary>核对设备身份</summary>
          <p>主板将此地址标为 SXM{card.slot}。按该机型的物理槽位推算为 FM 模块 {card.slot - 1}，对应设备编号 {card.slot}。这份报告缺少直接的 PCI 与 GUID 对照。</p>
          <div className="hw-actions">{jump(card.slotLine, '主板槽位')}{jump(card.busLine, '总线地址')}
            {jump(card.moduleLine, '模块与 GUID')}{jump(card.missingLine, '离线设备')}</div>
        </details>
      </div>}
      {unbound && <p>仅能确认历史节点 GUID，无法核实当时的 PCI 地址。保留缓存中的原始端口号。</p>}
      <div className="hw-actions">{[...groups].map(([guid, count]) =>
        <span key={guid} title={guid}>NVSwitch {name(guid)} · {count} 条</span>)}</div>
      <div className="subnet-proof">
        <div className="hw-line"><b>{unbound ? '端口 ' + (current.link + 1) : 'Link ' + current.link} → 端口 {current.port}</b>
          <code>{current.switch}</code></div>
        {proof && <p>历史连接 · {card.when.slice(-8)}.{proof.micros} 记录断开</p>}
        {!proof && current.kind === 'history' && <p>这条连接已断开。对端来自历史邻居缓存。</p>}
        {current.kind === 'cache' && <p>两端处于活动状态，配对来自邻居缓存，需核对当前连接表。</p>}
        <div className="hw-actions">{jump(current.line, '连接表')}{jump(current.localLine, '本地状态')}
          {jump(current.switchLine, '交换机端口')}{jump(current.cacheLine, '邻居缓存')}
          {jump(current.reverseLine, '反向记录')}
          {proof ? jump(proof.downLine, '端口断开') : <>{jump(current.missingLine, '设备离线')}{jump(current.stateLine, '失活端口')}</>}</div>
        {proof && <details key={selected + current.link}>
          <summary>核对端口 · LID 0x{proof.lid.toString(16)}</summary>
          <div className="hw-actions">{jump(proof.fmLine, 'FM 端口 ' + (current.link + 1))}
            {jump(proof.lidLine, '端口与 LID')}{jump(proof.removedLine, '移除记录')}{jump(current.stateLine, '交换机状态')}</div>
        </details>}
      </div>
      <div className="nv-scroll"><table aria-label="NVLSM 端口映射">
        <thead><tr><th>{unbound ? '本地端口' : '本地 Link'}</th><th>交换机 GUID</th><th>远端口</th><th>依据</th></tr></thead>
        <tbody>{rows.map(r => <tr key={r.link} className={current === r ? 'is-active' : ''}>
          <td><button className="link-btn" aria-pressed={current === r} onClick={() => setLink(r.link)}>{unbound ? r.link + 1 : 'Link ' + r.link}</button></td>
          <td><code title={r.switch}>{name(r.switch)}</code></td><td>{r.port}</td>
          <td>{r.card ? '历史推算' : jump(r.line || r.cacheLine, source[r.kind])}</td>
        </tr>)}</tbody>
      </table></div>
    </section>
  </div>;
}

function PortMap({ ports, selectedAddress, onSelectAddress, onOpenLine, report }) {
  const devices = new Map(report.gpus.map(gpu => [gpu.pci, gpu]));
  const selected = ports.has(selectedAddress) ? selectedAddress : ports.keys().next().value;
  const rows = ports.get(selected);
  const first = rows[0];
  if (first.switch) return <SubnetMap {...{ devices, ports, selectedAddress, onSelectAddress, onOpenLine }}/>;
  const measured = !!first.line;
  const bridge = first.remoteSlot != null;
  const partial = bridge && first.statusCount > rows.length;
  const sparse = partial || (!bridge && (first.profile === 'A800' || !!first.statusLine));
  const proof = (line, label) => <button className="link-btn" onClick={() => onOpenLine(line)}>{label}</button>;
  return <div className="nv-map">
    <section className="topo-group">
      <h3><Icon name="devices"/>GPU · {ports.size}</h3>
      {[...ports].map(([local, items]) =>
        <button className="topo-leaf" key={local} aria-pressed={selected === local}
          onClick={() => onSelectAddress(local)}>
          <b>{devices.get(local)?.label || 'GPU'}</b><code>{local}</code><span>{items.length} 条</span>
        </button>)}
    </section>
    <section>
      <div className="hw-line">
        <h2>{devices.get(selected)?.label || selected} · {measured ? '实测端口' : bridge ? '桥接候选' : '推算端口'}</h2>
        {!measured && !bridge && <div className="hw-actions">
          {proof(first.topologyLine, '布线依据')}
          {first.statusLine && proof(first.statusLine, '未激活链路')}
          {first.moduleLine !== first.gpuLine && proof(first.gpuLine, '设备地址')}
          {proof(first.moduleLine, '物理模块 ' + first.module)}
        </div>}
      </div>
      {bridge && <>
        <div className="hw-actions">
          {proof(first.slotLine, '本地槽位 ' + first.slot)}
          <span aria-hidden="true">↔</span>
          {proof(first.peerLine, '对端槽位 ' + first.remoteSlot)}
          <button className="link-btn" onClick={() => onSelectAddress(first.remote)}>切换到对端</button>
        </div>
        <p>{partial && '两端各有 ' + rows.length + ' / ' + first.statusCount + ' 条链路激活。'}
          相邻槽位和活动链路支持这组配对。端口号按同型号样本推算，待实测确认。</p>
      </>}
      {sparse && <p>本地编号按可用链路排列，物理 Link 保留原始布线编号。</p>}
      <div className="nv-scroll">
        <table aria-label="NVLink 端口映射">
          <thead><tr><th>本地 Link</th>{sparse && <th>物理 Link</th>}<th>远端 PCI 地址</th>
            <th>远端 Link</th><th>{measured ? '映射原文' : bridge ? '链路状态' : '交换机记录'}</th></tr></thead>
          <tbody>{rows.map(row => {
            const line = row.line || row.switchLine;
            return <tr key={row.link}>
              <td>{row.link}</td>{sparse && <td>{row.physicalLink ?? row.activeIndex}</td>}
              <td><code>{row.remote}</code></td><td>{row.remoteLink}</td>
              <td>{bridge ? <div className="hw-actions">{proof(row.statusLine, '本地')}{proof(row.peerStatusLine, '对端')}</div>
                : proof(line, '第 ' + line + ' 行')}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
    </section>
  </div>;
}

export default function TopologyView(props) {
  const { report, selectedAddress } = props;
  const paths = useMemo(() => report && gpuPaths(report), [report]);
  const ports = useMemo(() => report && portInventory(report), [report]);
  const [requested, setMode] = useState(() => report?.gpus?.length ? 'paths' :
    report?.diagnostics?.matrices?.length ? 'matrix' : 'tree');
  if (!report) return <div className="empty-state">请先导入日志</div>;
  const mode = requested === 'ports' && !ports.size ? 'paths' : requested;
  const selected = paths.items.find(item => item.gpu.pci === selectedAddress) || paths.items[0];
  const anyParents = paths.items.some(item => item.parents.length);
  return <div className="hw-page topology-view">
    <header className="hw-head">
      <div><h1>连接拓扑</h1>
        <p>{mode === 'paths' ? (anyParents ? '按 PCIe 上游路径分组' : '仅显示已知设备地址') :
          mode === 'ports' ? (report.subnetRoutes?.length ? '选择本地端口，核对 NVLSM 连接记录' : report.nvlinkPorts?.length ? '来自 nvidia-smi 远端查询' : report.bridgeRoutes?.length ? '按物理槽位和链路状态推算' : '按 Fabric Manager 初始化记录推算，需实测确认') :
          mode === 'tree' ? '查看全部设备及其上游节点' : '核对设备间的连接类型与路径'}</p>
      </div>
      <div className="hw-actions">
        <div className="segmented" role="group" aria-label="拓扑视图">
          {[['paths','GPU 路径'], ['tree','PCIe 连接树'], ['matrix','互联矩阵'],
            ...(ports.size ? [['ports','NVLink 端口']] : [])].map(([id,name]) =>
            <button key={id} disabled={id === 'paths' && !selected} className={mode === id ? 'is-active' : ''}
              aria-pressed={mode === id} onClick={() => setMode(id)}>{name}</button>)}
        </div>
      </div>
    </header>
    {mode === 'ports' ? <PortMap {...props} ports={ports}/> :
      mode === 'paths' && selected ? <PathGroups {...props} paths={paths} selected={selected}/> :
      <TopologyExplorer {...props} viewMode={mode}/>}
  </div>;
}

function TopologyExplorer({
  viewMode,
  onNotify,
  report,
  selectedAddress,
  onSelectAddress,
  onOpenLine,
  onOpenDevice,
}) {
  const diag = report?.diagnostics;
  const smiMatrices = diag?.matrices || [];
  const derivedMatrix = diag?.derivedMatrix || null;
  const [sourceChoice, setSourceChoice] = useState(() => (smiMatrices.length ? 'smi' : 'lspci'));
  const [scope, setScope] = useState('gpu');
  const [cell, setCell] = useState(['', '']);

  const nodes = report?.nodes || {};
  const gpus = report?.gpus || [];
  const edges = diag?.topology || [];

  const sources = [
    ...(derivedMatrix ? [{ value: 'lspci', label: 'lspci · PCIe 拓扑' }] : []),
    ...smiMatrices.map((matrix, index) => ({
      value: index ? 'smi-' + index : 'smi',
      label: (matrix.mode === 'unknown' ? '日志矩阵' : 'nvidia-smi topo -' + matrix.mode)
        + (matrix.evidence?.line > 0 ? ' · 第 ' + matrix.evidence.line + ' 行' : ''),
    })),
  ];
  const activeSource = sourceChoice;
  const activeMatrix = activeSource === 'lspci' ? derivedMatrix :
    smiMatrices[Number(sourceChoice.split('-')[1]) || 0];
  // Build tree structure from diagnostics.topology
  const treeData = useMemo(() => {
    const parentMap = new Map(edges.map((e) => [e.address, e.parent]));
    const addresses = [...new Set([...edges.map((e) => e.address), ...Object.keys(nodes), ...gpus.map((g) => g.pci)])].filter(Boolean).sort();
    const addrSet = new Set(addresses);
    const children = new Map();
    for (const a of addresses) {
      const p = parentMap.get(a);
      if (p && addrSet.has(p) && p !== a) {
        if (!children.has(p)) children.set(p, []);
        children.get(p).push(a);
      }
    }
    const roots = addresses.filter((a) => !addrSet.has(parentMap.get(a)) || parentMap.get(a) === a);
    return { addresses, parentMap, children, roots };
  }, [edges, nodes, gpus]);

  if (!report) {
    return <div className="empty-state">请先导入日志</div>;
  }

  const gpuByPci = new Map(gpus.map((g) => [g.pci, g]));
  const nicCount = Object.values(nodes).filter((n) => n.kind === 'nic' && !n.physicalFunction).length;

  // Matrix labels & lookup
  const matrixLabels = activeMatrix?.labels || [];
  const gpuLabels = matrixLabels.filter((l) => l.startsWith('GPU'));
  const nicLabels = matrixLabels.filter((l) => l.startsWith('NIC'));
  const effectiveScope = scope === 'nic' && nicLabels.length ? 'nic' : 'gpu';
  const rowLabels = gpuLabels.length ? gpuLabels : matrixLabels;
  const colLabels = effectiveScope === 'nic' ? nicLabels : rowLabels;
  const rowMap = new Map((activeMatrix?.rows || []).map((row) => [row.label, row]));
  const colIndex = new Map(matrixLabels.map((l, i) => [l, i]));

  let [selA, selB] = cell;
  if (!rowLabels.includes(selA)) selA = rowLabels.find(label => selectedAddress && activeMatrix.mapping?.[label] === selectedAddress) || rowLabels[0] || '';
  if (!colLabels.includes(selB)) selB = colLabels.find((l) => l !== selA) || colLabels[0] || '';

  const cellVal = (a, b) => {
    const row = rowMap.get(a);
    const idx = colIndex.get(b);
    return row && idx !== undefined ? (row.cells[idx] || '') : '';
  };

  const activeRel = selA && selB ? cellVal(selA, selB) : '';
  const relInfo = describeRelation(activeRel);
  // Match on the mapped PCI address only. A derived label can be a local ordinal.
  const derivedByAddress = new Map((derivedMatrix?.rows || []).map(row => [derivedMatrix.mapping?.[row.label], row]));
  const derivedRowMap = new Map();
  for (const label of matrixLabels) {
    const addr = activeMatrix.mapping?.[label];
    if (addr && derivedByAddress.has(addr)) derivedRowMap.set(label, { ...derivedByAddress.get(addr), label });
  }

  const nicDisplay = (label) => {
    const names = activeMatrix?.nicNames?.[label];
    if (names?.length) return names[0].name;
    return formatTopoLabel(label);
  };

  const presentCodes = useMemo(() => {
    if (!activeMatrix) return [];
    const set = new Set();
    for (const a of rowLabels) {
      for (const b of colLabels) {
        const v = cellVal(a, b);
        if (v && v !== 'X') set.add(v);
      }
    }
    return [...set];
  }, [activeMatrix, rowLabels, colLabels]);

  // Tree selected node
  const treeNodeAddr = selectedAddress && (nodes[selectedAddress] || gpuByPci.get(selectedAddress))
    ? selectedAddress
    : (gpus[0]?.pci || treeData.roots[0] || '');
  const linkChecks = new Map();
  for (const check of diag?.checks || []) {
    if (check.rule !== 'pcie-link' && check.rule !== 'smi-link') continue;
    if (!linkChecks.has(check.address)) linkChecks.set(check.address, []);
    linkChecks.get(check.address).push(check);
  }
  const treeNode = nodes[treeNodeAddr];
  const treeGpu = gpuByPci.get(treeNodeAddr);
  const treeEdge = edges.find((e) => e.address === treeNodeAddr);

  function renderTreeBranch(addr, depth = 0, seen = new Set()) {
    if (seen.has(addr)) return null;
    seen.add(addr);
    const n = nodes[addr];
    const g = gpuByPci.get(addr);
    const kids = (treeData.children.get(addr) || []).filter((c) => !seen.has(c));
    const kind = g ? g.label : ({ bridge: 'PCIe 桥', nic: '网卡', nvme: 'NVMe', vf: 'VF' }[n?.kind] || '设备');
    const link = g?.link || n?.fields?.link?.[0]?.value || '';
    const linkWarning = isLinkDegraded(g || { pci: addr, link, linkMax: n?.fields?.link_max?.[0]?.value }, linkChecks.get(addr));

    return (
      <li key={addr}>
        <button
          className={`tree-row ${treeNodeAddr === addr ? 'is-selected' : ''}`}
          aria-pressed={treeNodeAddr === addr}
          onClick={() => onSelectAddress(addr)}
        >
          <span className="tree-kind">{kind}</span>
          <span className="mono" style={{ fontWeight: 500 }}>{addr}</span>
          <span className="muted trunc" style={{ flex: 1 }}>{g?.model || n?.description || ''}</span>
          {link && <span className={`mono ${linkWarning ? 'fault-text' : 'muted'}`}>{formatLink(link)}</span>}
        </button>
        {kids.length > 0 && (
          <ul>{kids.map((c) => renderTreeBranch(c, depth + 1, seen))}</ul>
        )}
      </li>
    );
  }

  function renderEndpointCard(label) {
    const addr = activeMatrix?.mapping?.[label] || '';
    const gpu = addr ? gpuByPci.get(addr) : null;
    const node = addr ? nodes[addr] : null;
    const dRow = derivedRowMap.get(label);
    const numa = dRow?.numa || gpu?.numa || node?.fields?.numa?.[0]?.value || '';
    const edge = edges.find(item => item.address === addr);
    const bridge = dRow?.path?.length > 1 ? dRow.path[dRow.path.length - 2] :
      edge?.ambiguous ? '' : edge?.parent || '';
    const link = gpu?.link || node?.fields?.link?.[0]?.value || '';
    const line = activeMatrix.mappingEvidence?.[label]?.[0]?.line || gpu?.pciEvidence?.line || node?.evidence?.line || 0;

    return (
      <div key={label} style={{ paddingBottom: 12, borderBottom: '1px solid var(--line)', display: 'flex', flexDirection: 'column', gap: 3 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span style={{ fontWeight: 500 }}>{label.startsWith('NIC') ? nicDisplay(label) : formatTopoLabel(label)}</span>
          {line > 0 && <button className="link-btn" onClick={() => onOpenLine(line)}>第 {line} 行</button>}
        </div>
        <div className="mono muted">
          {addr || '—'}{link ? ` · ${formatLink(link)}` : ''}
        </div>
        <div className="muted">
          {[numa !== '' ? `NUMA ${numa}` : '', bridge ? `上游桥 ${bridge}` : ''].filter(Boolean).join(' · ') || '—'}
        </div>
      </div>
    );
  }

  return (
    <div className="topo-explorer">
      <div className="split">
        <section className="split-main">
          <div className="toolbar">
            <div className="toolbar-group">
              {viewMode === 'matrix' && activeMatrix && nicLabels.length > 0 && (
                <div className="segmented">
                  <button aria-pressed={effectiveScope === 'gpu'} className={effectiveScope === 'gpu' ? 'is-active' : ''} onClick={() => setScope('gpu')}>GPU ↔ GPU</button>
                  <button aria-pressed={effectiveScope === 'nic'} className={effectiveScope === 'nic' ? 'is-active' : ''} onClick={() => setScope('nic')}>GPU ↔ 网卡</button>
                </div>
              )}
            </div>

            {viewMode === 'matrix' && activeMatrix ? (
              <div className="toolbar-group">
                {sources.length === 1 ? <span className="muted">{sources[0].label}</span> :
                  <ChoiceMenu label="拓扑来源" value={activeSource} options={sources}
                    onChange={value => { setSourceChoice(value); setCell(['', '']); }} />}
                <span
                  className="info-badge"
                  title={activeSource === 'lspci' ? '由 lspci 桥结构与 NUMA 节点推导（仅 PCIe 路径，不含 NVLink）' : '来自日志中的矩阵记录，-mp 只显示 PCIe 路径'}
                >
                  i
                </span>
              </div>
            ) : (
              <span className="muted" style={{ fontSize: 12 }}>
                {gpus.length} 张 GPU{nicCount ? ` · ${nicCount} 张网卡` : ''}
              </span>
            )}
          </div>

          {viewMode === 'matrix' && activeMatrix?.complete === false && <p className="topo-notice">矩阵记录不完整，请核对原文。</p>}
          <div className="topo-panel">
            {viewMode === 'matrix' ? (
              activeMatrix ? (
                <>
                  <div style={{ flex: 1, overflow: 'auto' }}>
                    <table className="matrix-table">
                      <thead>
                        <tr>
                          <th>设备</th>
                          {colLabels.map((c) => (
                            <th key={c} style={c === selB ? { color: 'var(--accent)' } : undefined} title={activeMatrix.mapping?.[c] || c}>
                              {c.startsWith('NIC') ? nicDisplay(c) : formatTopoLabel(c)}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {rowLabels.map((rLabel) => {
                          const dRow = derivedRowMap.get(rLabel);
                          const numa = dRow?.numa || rowMap.get(rLabel)?.affinityValues?.['NUMA Affinity'] || '';
                          return (
                            <tr key={rLabel}>
                              <td style={rLabel === selA ? { color: 'var(--accent)', fontWeight: 600 } : undefined}>
                                {formatTopoLabel(rLabel)}
                                {numa !== '' && <span className="muted" style={{ marginLeft: 4 }}>N{numa}</span>}
                              </td>
                              {colLabels.map((cLabel) => {
                                const v = cellVal(rLabel, cLabel);
                                const isSelf = v === 'X';
                                const isSel = rLabel === selA && cLabel === selB;
                                const isCross = rLabel === selA || cLabel === selB;
                                const isBest = v === 'PIX' || /^NV\d+$/.test(v);
                                const info = describeRelation(v);
                                return (
                                  <td
                                    key={cLabel}
                                    title={`${formatTopoLabel(rLabel)} ↔ ${formatTopoLabel(cLabel)} · ${info.title}`}
                                    className={`matrix-cell ${isSel ? 'is-active' : (isCross ? 'is-cross' : '')} ${isSelf || !v ? 'muted' : ''}`}
                                    style={isBest ? { fontWeight: 600 } : undefined}
                                  >
                                    <button aria-pressed={isSel} onClick={() => setCell([rLabel, cLabel])}
                                      aria-label={`${formatTopoLabel(rLabel)} ↔ ${formatTopoLabel(cLabel)} · ${info.title}`}>
                                      {isSelf || !v ? '—' : v}
                                    </button>
                                  </td>
                                );
                              })}
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>

                  <div className="matrix-legend">
                    {presentCodes.map((c) => (
                      <span key={c} title={describeRelation(c).title}>
                        <strong className="mono" style={{ color: 'var(--text)' }}>{c}</strong> {describeRelation(c).short}
                      </span>
                    ))}
                    <span><strong className="mono" style={{ color: 'var(--text)' }}>—</strong> 自身 / 未确认</span>
                  </div>
                </>
              ) : (
                <div className="empty-state">
                  <h2>未生成互联矩阵</h2>
                  <div style={{ fontSize: 12 }}>可补充 nvidia-smi topo -m 输出。仅查看 PCIe 路径时，可采集 nvidia-smi topo -mp。</div>
                </div>
              )
            ) : treeData.addresses.length ? (
              <ul className="tree-list">
                {treeData.roots.map((root) => renderTreeBranch(root, 0, new Set()))}
              </ul>
            ) : (
              <div className="empty-state">未识别到 PCIe 路径。可补充 lspci -Dnnvv 输出。</div>
            )}
          </div>
        </section>

        {(viewMode === 'matrix' ? Boolean(activeMatrix) : treeData.addresses.length > 0) && (
          <aside className="inspector" aria-label="拓扑详情">
          {viewMode === 'matrix' && activeMatrix && selA && selB ? (
            <>
              <div className="inspector-head">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                  <h2>
                    {formatTopoLabel(selA)} ↔ {selB.startsWith('NIC') ? nicDisplay(selB) : formatTopoLabel(selB)}
                  </h2>
                  <span className="mono" style={{ color: 'var(--accent)', fontWeight: 600 }}>
                    {activeRel === 'X' || !activeRel ? '—' : activeRel}
                  </span>
                </div>
                <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>{relInfo.title}</div>
                {rowMap.get(selA)?.evidence?.line > 0 && <button className="link-btn" onClick={() => onOpenLine(rowMap.get(selA).evidence.line)}>
                  核对矩阵原文 · 第 {rowMap.get(selA).evidence.line} 行</button>}
              </div>

              <div className="inspector-body">
                {PCIE_SCALE.includes(activeRel) && (
                  <div className="scale-grid">
                    {PCIE_SCALE.map((code) => (
                      <div
                        key={code}
                        title={describeRelation(code).title}
                        className={`scale-item ${code === activeRel ? 'is-active' : ''}`}
                      >
                        {code}
                      </div>
                    ))}
                  </div>
                )}

                <div>
                  <div className="section-title" style={{ marginBottom: 6 }}>路径</div>
                  <pre className="code-box">
                    {buildPathDiagram(
                      derivedRowMap.get(selA) || { label: selA, address: activeMatrix.mapping?.[selA], path: [activeMatrix.mapping?.[selA]].filter(Boolean) },
                      derivedRowMap.get(selB) || { label: selB, address: activeMatrix.mapping?.[selB], path: [activeMatrix.mapping?.[selB]].filter(Boolean) },
                      activeRel,
                      nodes
                    )}
                  </pre>
                </div>

                <div className="section-block">
                  {renderEndpointCard(selA)}
                  {selB !== selA && renderEndpointCard(selB)}
                </div>
              </div>
            </>
          ) : viewMode === 'tree' && (treeNode || treeGpu) ? (
            <>
              <div className="inspector-head">
                <h2>{treeGpu?.label || treeNode?.kind || 'PCIe 设备'}</h2>
                <div className="mono muted" style={{ fontSize: 12, marginTop: 3 }}>{treeNodeAddr}</div>
                {treeGpu && <ModulePosition gpu={treeGpu} onOpenLine={onOpenLine} />}
                {treeGpu && <DeviceIdentity gpu={treeGpu} onNotify={onNotify} />}
              </div>
              <div className="inspector-body">
                <div className="kv-list">
                  <div className="kv-row"><span>设备名称</span><span>{treeGpu?.model || treeNode?.description || '—'}</span></div>
                  <div className="kv-row"><span>上游节点</span><span className="mono">{treeEdge?.ambiguous ? '有歧义' : (treeEdge?.parent || '—')}</span></div>
                  <div className="kv-row"><span>NUMA</span><span className="mono">{treeGpu?.numa || treeNode?.fields?.numa?.[0]?.value || '—'}</span></div>
                  <div className="kv-row"><span>当前链路</span><span className="mono">{formatLink(treeGpu?.link || treeNode?.fields?.link?.[0]?.value)}</span></div>
                  <div className="kv-row"><span>驱动绑定</span><span className="mono">{treeNode?.fields?.driver?.[0]?.value || '—'}</span></div>
                </div>
                <div style={{ display: 'flex', gap: 14 }}>
                  {treeGpu && (
                    <button className="link-btn" onClick={() => onOpenDevice(treeGpu.id)}>设备详情</button>
                  )}
                  {(treeNode?.evidence?.line || treeGpu?.pciEvidence?.line) > 0 && (
                    <button className="link-btn" onClick={() => onOpenLine(treeNode?.evidence?.line || treeGpu?.pciEvidence?.line)}>
                      第 {treeNode?.evidence?.line || treeGpu?.pciEvidence?.line} 行
                    </button>
                  )}
                </div>
              </div>
            </>
          ) : (
            <div className="empty-state">选择左侧节点或矩阵单元格，核对连接路径</div>
          )}
          </aside>
        )}
      </div>
    </div>
  );
}
