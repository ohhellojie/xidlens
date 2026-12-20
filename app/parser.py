"""本地日志解析适配层。设备与事件适配层；字段保留原文证据。"""
from __future__ import annotations
import csv, hashlib, json, os, re, sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
import gpu_summary_core as core
import diagnostics
from fabric_topology import FabricTopology
from identity_history import IdentityHistory, valid_id
from nvlsm import Subnet
import module_slots
import host_topology
import slot_calibration
from subnet_history import SlotHistory, bind_history
from bridge_candidates import bridge_candidates
import structured_events
from report_data import PCI_CONFLICT, has_device_conflict, pci_description
BaseParser = core.Parser
APP_HOME = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else ROOT
from catalog import initial_catalog
CATALOG, CATALOG_WARNING = initial_catalog(ROOT, APP_HOME)
PCI_HEADER = re.compile(r'^((?:[\da-fA-F]{4,8}:)?[\da-fA-F]{2}:[\da-fA-F]{2}\.[0-7])\s+(.+)')
STRUCTURED_TEXT = re.compile(r'nvidia-nvswitch|nvidia-smi\s+event-log|GPU Operational Events?',re.I)
FM_PORT = re.compile(
    r'NVSwitch port connected to GPU (?:fid \d+|\d+ on NodeId \d+) index \d+ '
    r'pci bus id\s+([\da-f]{4,8}:[\da-f]{2}:[\da-f]{2}\.[0-7]) (?:target )?'
    r'experienced an NVLink fatal error\b', re.I)
FM_SWITCH = re.compile(
    r'detected NVSwitch fatal error (\d{1,8}) on (?:fid|NodeId) \d+ on NVSwitch pci bus id '
    r'([\da-f]{4,8}:[\da-f]{2}:[\da-f]{2}\.[0-7]) physical id \d+ port (\d{1,5})\b', re.I)
FM_DATE = re.compile(r'^\[([A-Z][a-z]{2})\s+(\d{1,2}) (\d{4}) (\d\d:\d\d:\d\d)\] \[ERROR\]')
MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()


def fabric_port(line, number, section, boot, *, switch=False):
    """Keep switch-side port numbers separate from explicit GPU PCI addresses."""
    match = (FM_SWITCH if switch else FM_PORT).search(line)
    if not match:
        return None
    date = FM_DATE.match(line)
    host = None
    if date and date[1] in MONTHS:
        time = f'{date[3]}-{MONTHS.index(date[1])+1:02}-{int(date[2]):02}T{date[4]}'
    else:
        prefix = re.search(r'\d\d:\d\d:\d\d\S*\s+(\S+?)\s*nv-fabricmanager(?:\[\d+\])?:\s*$', line[:match.start()])
        if not prefix:
            return None
        host = prefix[1]
        time = core.timestamp(line)['raw']
    if time:
        row = dict(line=number, time=time, host=host, section=section, boot=boot)
        if switch:
            return dict(row, address=core.bdf(match[2]), code=match[1], link=int(match[3]))
        return dict(row, address=core.bdf(match[1]))

# Only unambiguous message prefixes. In particular, [12] can be a PCI tree
# root, and a timestamp followed by " - INFO - " can wrap a topology table.
# Timestamped system messages cannot themselves be inventory rows.
# They can still contain faults, identities, CSV headers and commands.
SYSTEM_ROW = re.compile(
    r'^(?:(?:[A-Z][a-z]{2}|\d{1,2}月) {1,2}\d{1,2} \d\d:\d\d:\d\d [\w.:-]+ |'
    r'\[[A-Z][a-z]{2} {1,2}\d\d? \d{4} \d\d:\d\d:\d\d\] \[(?:INFO|ERROR|WARNING|DEBUG)\] |'
    r'\[ *\d+\.\d+\] |'
    r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[.,\d]*[+-]\d\d:\d\d )', re.ASCII)
LOG_MESSAGE = re.compile(
    r'^(?:\[\s*\d+\.\d+\] |[A-Z][a-z]{2}\s+\d{1,2} \d\d:\d\d:\d\d |'
    r'\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d[.\d+Z:-]* \w[\w.:-]* kernel: |kernel: )'
)
# Unanchored rules in the core, structured imports and topology collector
# must always see candidate lines, even when embedded in ordinary messages.
MESSAGE_HINTS = ('nvrm', 'nvidia', 'gpu', 'aer:', 'pcie bus error:', 'soft lockup', 'dmi:',
                 'nvswitch', 'nv-fabricmanager', 'device handle', 'no devices', 'cpu', '\x1b', ',', '$', '#')
UNAVAILABLE = {'', '—', 'n/a', 'na', 'none', 'unknown', 'not specified', 'not available', 'not supported', 'to be filled by o.e.m.', 'default string', '0'}

# Frequent traces can account for gigabytes of a report. Match complete
# payloads, not arbitrary messages from the same device or process.
_VERSION = (
    r'(?:has the version [\d.]+, but this kernel module has|'
    r'the version [\d.]+ +Please make sure that this|kernel module and all NVIDIA driver components|'
    r'have the same version\.)')
_REGISTER = (
    r'gpuHandleSanityCheckRegReadError_\w+: Possible bad register read: addr: 0x[\da-fA-F]+,'
    r' +regvalue: 0x[\da-fA-F]+, +error code: (?:Unknown )?\w+')
_LINK = (
    r'(?:knvlinkUpdatePostRxDetectLinkMask_\w+: Failed to update Rx Detect Link mask!|'
    r"knvlinkDiscoverPostRxDetLinks_\w+: Getting peer\d+'s postRxDetLinkMask failed!)")
_MISMATCH = r"API mismatch: the client '[\w. -]+' \(pid \d+\)"
DRIVER_TRACE = re.compile('|'.join((
    _VERSION, _LINK, _MISMATCH,
    r'gpuHandleSanityCheckRegReadError_\w+: Possible bad register read: addr: 0x[\da-fA-F]+,'
    r'\s+regvalue: 0x[\da-fA-F]+,\s+error code: \w+',
    r'_issueRpcLarge: rpcSendMessage failed with status 0x[\da-fA-F]+ for fn \d+!',
    r'nvAssertFailedNoLog: Assertion failed: 0 @ rpc\.c:\d+',
    r'GPU [\da-fA-F:.]+: rm_init_adapter failed, device minor number \d+',
)))
INIT_LINE = re.compile(r'GPU (' + core.BDF + r'): RmInitAdapter failed! (\([0-9a-fA-Fx:]+\))')
NETIR_ROW = re.compile(r'0x[0-9a-fA-F]{8}(?: +0x[0-9a-fA-F]{8}){1,3} *')

# The byte matcher stops before any partial row, unknown suffix, control
# character or non-ASCII data other than the explicit UTF-8 month marker.
# Keep each alternative line-local (no dot wildcards or \s).
_KERNEL_PREFIX = (
    r'(?:(?:(?:[A-Z][a-z]{2}|\d{1,2}月) +\d{1,2} \d\d:\d\d:\d\d|'
    r'\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d[.\d+Z:-]{0,20}) [\w.-]{1,80} kernel: '
    r'(?:\[ *\d+\.\d+\] )?|\[ *\d+\.\d+\] |'
    r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d,\d{1,9}[+-]\d\d:\d\d )NVRM: ')
_TRACE_BODY = '|'.join((
    r"API mismatch: the client '[\w.-]+' \(pid \d+\)", _REGISTER, _LINK,
    r'GPU\d{1,5} pmaAllocatePages: Localized contig allocation size is too large',
    r'--- last print repeated \d{1,12} times ---',
    r'nvGpuOpsReportFatalError: uvm encountered global fatal error 0x[\da-fA-F]+, requiring os reboot to recover\.',
    r'_issueRpcAndWait: rpcSendMessage failed with status 0x[\da-fA-F]+ for fn \d+ sequence \d+!',
    r'_intrServiceStallCommonCheckBegin: Failed GPU reg read : 0x[\da-fA-F]+\. Check whether GPU is present on the bus',
    r'nvAssertOkFailedNoLog: Assertion failed: GPU lost from the bus \[NV_ERR_GPU_IS_LOST\] '
    r'\(0x[\da-fA-F]+\) returned from _intrServiceStallCommonCheckBegin\(pGpu, pIntr, &pOldContext\) @ intr\.c:\d+',
))
_PLAIN_ROW = '|'.join((
    NETIR_ROW.pattern,
    r'entries\[\d+\] smPortNum \d+ portLID 0x[0-9a-fA-F]+',
    r'\*{12,}(?: HEAVY SWEEP (?:START|END) \*+)?',
    r'[0-9a-fA-F]{2,3}:(?: [0-9a-fA-F]{2}){16}',
    r'(?!(?:lscpu|lspci)\b)[a-zA-Z0-9+/]{76}',
    r'\[ *\d+\.\d+\] \(--\) NVIDIA\(GPU-\d+\): *(?:(?:DFP|CRT)-\d+: '
    r'(?:disconnected|connected|Internal (?:DisplayPort|TMDS)|[\d.]+ MHz maximum pixel clock))?',
    r' *NVRM: ' + _VERSION,  # Untimestamped continuations of one API mismatch.
    _KERNEL_PREFIX + '(?:' + _TRACE_BODY + ')',
))
_PLAIN_BLOCK = re.compile((r'(?:(?=[^\n]{1,511}\n)(?:' + _PLAIN_ROW + r')\r?\n)+').encode())
# Fixed-width register dumps need neither a separate length scan nor
# attempts to match the other line grammars on every register.
_NETIR_BLOCK = re.compile(rb'(?:0x[0-9a-fA-F]{8}(?: 0x[0-9a-fA-F]{8}){1,3} ?\r?\n)+')
_PLAIN_TEXT = re.compile(_PLAIN_ROW, re.ASCII)


# These grammars cover only complete, fixed-format telemetry lines inside
# text reports. No free-form message tails, identity or port response headers.
_UID = rb'\( UID: 0x[\da-fA-F]{16} \)'
_GPU_UUID = rb'GPU-[\da-fA-F]{8}(?:-[\da-fA-F]{4}){3}-[\da-fA-F]{12}'
_FM_INFO = rb'\[[A-Z][a-z]{2} {1,2}\d\d? \d{4} \d\d:\d\d:\d\d\] \[INFO\] \[tid \d{1,12}\] '
# These two records are NOT background. Both collectors need every
# observation, including conflicting identities in a repeated probe cycle.
_FM_OBSERVATION = re.compile((
    _FM_INFO + rb'fid: \d{1,4}  Physical ID: \d{1,4}  Index: \d{1,10}  Handle: [\da-fA-F]{1,16}'
    rb'  PCI Bus ID: [\da-fA-F]{4,8}:[\da-fA-F]{2}:[\da-fA-F]{2}\.[0-7]'
    rb'  Discovered Link Mask: [\da-fA-F]{1,8}  Enabled Link Mask: [\da-fA-F]{1,8}  UUID: ' + _GPU_UUID +
    rb'|Message payload details: Probe request: Pci Info:[\da-fA-F]{1,8} Module Id:\d{1,2} Uuid:' + _GPU_UUID +
    rb' Discovered LinkMask:[\da-fA-F]{1,8} Enabled LinkMask:[\da-fA-F]{1,8} Cap Mask:[\da-fA-F]{1,16}'
).decode('ascii'), re.ASCII)
_FM = (
    _FM_INFO + rb'(?:'
    rb'sent (?:Hello Message \(0-entry Remap\)|(?:class port|general(?: port)?) info request message)'
    rb' to ' + _UID + rb', port LID {1,2}0x[\da-fA-F]{1,4}\.'
    rb'|received class port info response message status: 0 from: ' + _UID +
    rb'|' + _UID + rb' received general info response message: ?'
    rb'|Unicast remap update completed for Partition \d{1,10} GPU ' + _UID +
    rb'|deleted GPU with UUID ' + _GPU_UUID + rb'\.'
    rb'|added GPU with UUID ' + _GPU_UUID + rb' based on NVLink Inband GPU probe request\.'
    rb'|multicast group [\da-fA-F]{1,16} is (?:allocated|freed)\.'
    rb'|successfully (?:setup multicast team for request id|released multicast team with handle) [\da-fA-F]{1,16}\.'
    rb'|(?:Received an inband message|Sending inband response message):  Message header details: magic Id:[\da-fA-F]{1,8} '
    rb'request Id:[\da-fA-F]{1,16} status:0 type:[\da-fA-F]{1,8} length:[\da-fA-F]{1,8}'
    rb'|Processing Topology Update|Events from topology update  ID: \d{1,12}'
    rb'|Successfully modified unicast routing for partition \d{1,10}\. There were 0 unresponsive GPUs\.'
    rb'|Enable routing operation, notified (\d{1,3})/\1 GPUs in Partition \d{1,10}\. '
    rb'0 GPUs were missing 0 GPUs were unresponsive'
    rb'|subnet manager call to lift CnD (?:sent|responded)\.'
    rb'|Completed processing topology events - ID: 0x[\da-fA-F]{1,16}, Events: \d{1,5}, '
    rb'Start Time: [A-Z][a-z]{2} [A-Z][a-z]{2} {1,2}\d\d? \d\d:\d\d:\d\d \d{4})'
    rb'|\[[A-Z][a-z]{2} {1,2}\d\d? \d{4} \d\d:\d\d:\d\d\] (?:'
    rb'\[ERROR\] \[tid \d{1,12}\] (?:fabric manager request with subnet manager to clear contain and drain'
    rb' of links failed with error \d{1,6} \(\)|Could not lift CnD links on gpus sent to partition \d{1,10})'
    rb'|\[WARNING\] \[tid \d{1,12}\] Could not lift contain and drain for reset GPUs on partition \d{1,10})'
    rb'|\[[A-Z][a-z]{2} {1,2}\d\d? \d{4} \d\d:\d\d:\d\d\] \[WARNING\] \[tid \d{1,12}\] '
    rb'Could not get the parsed topology to evaluate miswired trunk links\.'
    rb'|Reset GPU - ' + _UID + rb' ?'
    rb'|Message payload details: Probe response: Handle:[\da-fA-F]{1,16} GfId:\d{1,4} FM Caps:[\da-fA-F]{1,16}'
    rb' Fabric Partition Id:[\da-fA-F]{1,8} GPA Address:[\da-fA-F]{1,16} GPA Address Range:[\da-fA-F]{1,16}'
    rb' FLA Address:[\da-fA-F]{1,16} FLA Address Range:[\da-fA-F]{1,16}'
    rb'|Message payload details:Team release request: Team Handle:[\da-fA-F]{1,16} Flags:[\da-fA-F]{1,8}'
    rb'|Message payload details:Team setup (?:response: Team Handle:[\da-fA-F]{1,16} Flags:[\da-fA-F]{1,8}'
    rb' Address Base:[\da-fA-F]{1,16} Address Size:[\da-fA-F]{1,16}'
    rb'|request(?: v\d{1,2})?: Allocation Size:[\da-fA-F]{1,16} Flags:[\da-fA-F]{1,8} Number of GPUs:\d{1,3}'
    rb' (?:Number of Keys:\d{1,3} )?GPU Handles:(?:[\da-fA-F]{1,16} ){1,16})'
    rb'|baseVer \d{1,3}, classVersion \d{1,3}, capabilityMask 0x[\da-fA-F]{1,16}'
    rb'(?:, (?:capabMask2RespTime|(?:redirect|gfm)(?:GIDLo|GIDHi|TC_SL_FL|LID|Pkey|QP|QKey|QP_HL|Qkey))'
    rb' 0x[\da-fA-F]{1,16}){1,20}')
_SWEEP = (
    rb'[A-Z][a-z]{2} {1,2}\d\d? \d\d:\d\d:\d\d \d{6} \[[\da-fA-F]{1,16}\] 0x[\da-fA-F]{2} -> (?:'
    rb'do_sweep:(?: Sanity heavy sweep is triggered| Entering heavy sweep with flags: force_heavy_sweep [01],'
    rb' coming out of standby [01], subnet initialization error [01], sm port change [01])?'
    rb'|osm_ucast_mgr_process: ar_minhop tables configured on all switches'
    rb'|osm_ar_calculate_pfrn: No fabric switch supports pFRN\. Hence, avoid configuring pFRN'
    rb'|SUBNET UP|GFM_PLUGIN - HandleEvents: Pkey sweep done'
    rb'|mcmr_rcv_join_mgrp: ERR 1B12: validate_more_comp_fields, validate_port_caps, or JoinState = 0 failed'
    rb' for MGID: [\da-fA-F:]{1,39} port 0x[\da-fA-F]{16} \(MT\d{1,6} ConnectX\d {1,6}Mellanox Technologies\),'
    rb' sending IB_SA_MAD_STATUS_REQ_INVALID)'
    rb'|AR Manager - Configuration cycle \(number \d{1,12}\) completed successfully'
    rb'|\*{12,100}(?: HEAVY SWEEP (?:START|END) \*{1,100})?')
# Timing arrays embedded in a text dump. A standalone JSON input always
# belongs to the structured collector, even when its fields look identical.
_TIMING = (
    rb' {2,16}(?:\{|\},?|\],|"subtasks": \[|"name": "[A-Z_]{1,64}",|"duration": \d{1,16}'
    rb'|"(?:start|end)_time": "\d{4} [A-Z][a-z]{2} {1,2}\d\d? \d\d:\d\d:\d\d:\d{6}",)')
# Allow empty separators only after a recognized message. Isolated blank
# lines are too common in unrelated sections to trigger dense probing.
_FABRIC_BLOCK = re.compile(rb'(?:(?:' + _FM + rb'|' + _SWEEP + rb'|' + _TIMING + rb')\r?\n(?:\r?\n)*)+')


# Only the closed byte grammars are accelerated. The leading anchor is
# essential: never search past an unknown line to find a later match.
try:
    import pcre2
except (ImportError, OSError):
    pcre2 = None


def _compile_prefix():
    if pcre2 is None:
        return None
    try:
        # Possessive repetition keeps long runs of tiny rows off the JIT
        # backtracking stack. All alternatives end at a line boundary.
        pattern = rb'\A(?:' + _FABRIC_BLOCK.pattern + rb'+|' + _PLAIN_BLOCK.pattern + rb'+' + rb')'
        return pcre2.compile(pattern, flags=pcre2.ASCII).search
    except (pcre2.LibraryError, pcre2.PatternError, ValueError):
        return None


_fast_prefix = _compile_prefix()


def _structured_candidate(line):
    if line.isascii():
        lower = line.lower()
        if ('nvidia-nvswitch' not in lower and 'event-log' not in lower
                and 'operational' not in lower):
            return False
    return STRUCTURED_TEXT.search(line)


def digest(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def valid(value):
    marker = str(value).strip().lower()
    if marker.startswith('[') and marker.endswith(']'):marker = marker[1:-1].strip()
    return marker not in UNAVAILABLE and marker not in diagnostics.READ_ERRORS

class Parser(BaseParser):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.r.update(server_fields={}, pci_nodes={}, metrics={}, gpu_indices={}, event_records=[])
        self.r['fabricPorts'] = []
        self.r['fabricSwitches'] = []
        self.dmi_type=None;self.pci_node=None;self.os_block=False;self.smi_scope='';self.in_sysfs=None;self.dmi_slot={}
        self.r['dmi_slots']=[]
        self.r['host_firmware']={}
        self.kernel_ports=host_topology.KernelPorts()
        self.csv_columns=None
        self.smi_path=[]
        self.r['scoped_metrics']={}
        self.r['health_fields']={}
        self.diagnostics=diagnostics.Collector(self)
        self.fabric_topology = FabricTopology()
        self.remote_links = diagnostics.RemoteLinks()
        self.link_status = diagnostics.LinkStatus()
        self.identities = IdentityHistory()
        self.last_identity = {}
        self.init_run = None
        self.init_count = 0
        self.subnet = Subnet()
        self.slot_history = SlotHistory()
        self._module_rows = set()
        self._port_tables = {}
        self.module_evidence = module_slots.ModuleEvidence()
        self.filtered_smi = module_slots.FilteredSmi()
        self.r['nvlinkPorts'] = self.remote_links.rows
        self.structured=structured_events.Collector(self.r['source'])
        self.structured_prefix_lines=self.structured_prefix_bytes=0
        self.structured_json_source=bool(re.search(r'\.json(?:\.gz)?$',self.r['source'],re.I))

    def field(self,address,key,value,n,line,origin):
        if not valid(value):return
        # The core also sees identity-like keys inside nested sections.
        # Only first-level fields can identify the physical GPU.
        if origin == 'nvidia_smi_snapshot' and self.smi_path:
            indent = len(line) - len(line.lstrip())
            if indent > self.smi_path[0][0]:
                return
        if key in ('uuid', 'serial'):
            evidence = self.evidence(n, line)
            self.identities.field(address, key, str(value).strip(), origin, evidence)
            if key == 'uuid' and origin == 'kernel_history':
                anchor = self.identities.kernel.get(n)
                self.last_identity[address] = (anchor, *structured_events.evidence_clock(evidence))
        super().field(address,key,str(value).strip(),n,line,origin)

    def recover_line_error(self):
        super().recover_line_error()
        self.dmi_type=self.pci_node=self.in_sysfs=self.csv_columns=None
        self.os_block=False;self.smi_path=[];self.dmi_slot={}
        self.filtered_smi = module_slots.FilteredSmi()
        self.diagnostics.snapshot=self.diagnostics.matrix=self.diagnostics.pci=None
        self.diagnostics.hierarchy=[];self.diagnostics.cpu_columns=None

    def evidence(self,n,line):
        ev=super().evidence(n,line);ev['text']=line;ev['truncated']=False
        return ev

    def flush_slot(self):
        if self.dmi_slot.get('address') and self.dmi_slot.get('designation'):
            self.r['dmi_slots'].append(self.dmi_slot)
        self.dmi_slot={}

    def put(self,fields,key,value,n,line,origin):
        value=str(value).strip()
        if not valid(value) and not (value=='0' and (key in {'numa','index','memory_used','memory_total'} or key.startswith(('ecc','ECC Errors/','Remapped Rows/','Retired Pages/')) or key.endswith(('Instance ID','/Index')))):return
        values=fields.setdefault(key,[])
        if not any(x['value']==value for x in values):values.append({'value':value,'origin':origin,'evidence':self.evidence(n,line)})

    def event(self,kind,address,code,n,line):
        if kind in {'mods','thermal'}:return
        records = self.r['event_records']
        if kind == 'init':
            # Pack only long bursts of the same initialization failure. Count
            # every occurrence, keep both endpoints and never pack Xids.
            key = (address, code, self.section, self.boot, len(self.r['lifecycle_records']),
                   line.partition('NVRM:')[2])
            if self.init_run == key and records and 0 < n - self.init_last <= 4:
                self.init_count += 1
                if self.init_count > 16 and records[-1]['kind'] == 'init' and (kind, address, str(code)) in self.groups:
                    prev = records[-1]
                    prev['occurrenceCount'] = prev.get('occurrenceCount', 1) + 1
                    prev['lastLine'] = self.init_last = n
                    group = self.groups[kind, address, str(code)]
                    group['matched_lines'] += 1
                    group['last_sample'] = self.evidence(n, line)
                    return
            else:
                self.init_count = 1
            self.init_run, self.init_last = key, n
        else:
            self.init_run = None
        super().event(kind,address,code,n,line)
        if len(records)<200000:
            event = dict(kind=kind, address=address, code=str(code), evidence=self.evidence(n,line))
            if kind == 'xid' and address in self.last_identity:
                anchor, origin, start = self.last_identity[address]
                scope, now = structured_events.evidence_clock(event['evidence'])
                lifecycle = self.r['lifecycle_records']
                # A local identity hint, never a time window for grouping faults.
                if (anchor and 0 < n - anchor['line'] <= 16 and scope == origin
                        and start is not None and now is not None and 0 <= now - start <= 5
                        and (not lifecycle or lifecycle[-1]['evidence']['line'] < anchor['line'])):
                    event['identity'] = anchor
            records.append(event)
        else:
            self.init_run = None
            self.r['complete']=False;self.warn('错误记录达到 200000 条，后续记录未保存。')

    def consume_structured(self,line,n):
        collector=self.structured
        if collector.json_mode is None:
            # Ordinary logs and long blank prefixes must not be retained as JSON.
            if not line.strip():
                self.structured_prefix_lines+=1
                self.structured_prefix_bytes+=len(line.encode('utf-8'))+1
                return False
            json_candidate=self.structured_json_source or line.lstrip('\ufeff').lstrip().startswith('{')
            if json_candidate and self.structured_prefix_lines:
                if self.structured_prefix_bytes>collector.max_json_bytes:
                    collector.json_overflow=True
                else:
                    collector.consume('\n'*(self.structured_prefix_lines-1),1,self.section,self.boot)
                collector.json_bytes=self.structured_prefix_bytes
            if json_candidate:collector.json_mode=True
        elif not collector.json_mode and not collector.goe_enabled and not _structured_candidate(line):
            if collector.sxid_pending and (core.section_boundary(line) or 'NVRM: loading' in line):
                collector.sxid_pending.clear()
            return False
        return collector.consume(line,n,self.section,self.boot)

    def _plain_rows(self):
        # Even a non-event can terminate a table or affect the next line.
        # Let the normal path handle the transition out of such a section.
        diag = self.diagnostics
        return not (self.current_gpu or self.pci_node or self.csv_columns or self.in_sysfs
                    or self.filtered_smi.active or diag.snapshot or diag.tree_stack or diag.pci
                    or diag.cpu_columns or diag.count >= 50000)

    def plain_prefix(self, data):
        if (self.structured.json_mode is not False or self.structured.goe_enabled
                or self.subnet.block or self.remote_links.active or self.link_status.active
                or self.slot_history.in_lids
                or 'hostname' in self.section.lower() or not self._plain_rows()):
            return 0
        if self.slot_history.pending:
            return self.slot_history.entry_prefix(data, self.r['lines_read'] + 1, self._port_tables)
        # Frequent probes are never batchable. Avoid handing the entire
        # buffer to the block matcher just to reject its first row.
        if data.startswith(b'Message payload details: Probe request:') or (
                data.startswith(b'[') and data.find(b'] fid: ', 0, 80) >= 0):
            return 0
        if _fast_prefix is not None:
            try:
                match = _fast_prefix(data)
                return match.end() if match else 0
            except pcre2.LibraryError:
                pass
        if data.startswith(b'0x') and (match := _NETIR_BLOCK.match(data)):
            return match.end()
        match = _FABRIC_BLOCK.match(data) or _PLAIN_BLOCK.match(data)
        return match.end() if match else 0

    def consume_block(self, block):
        if self.slot_history.pending:
            # Cache only whole validated tables, never fragments or a
            # decision about their owner. The current header binds the rows.
            if not self.slot_history.pending[1] and block.count(b'\n') == 18:
                if len(self._port_tables) < 16:
                    self._port_tables[block[:48]] = block
            self.slot_history.accept_entries(block)

    def _consume_csv(self, s, line, n):
        # Explicit nvidia-smi CSV headers establish the BDF/identity mapping.
        if ',' in s:
            values=next(csv.reader([s]))
            # Every accepted header needs a PCI bus column. Avoid stripping
            # units from unrelated fields in comma-heavy log messages.
            if not self.csv_columns and not any(v.lstrip().startswith(('p', 'P', 'b', 'B', '[')) for v in values):
                return False
            labels=[(re.sub(r'\s*\[.*?\]\s*','',v) if '[' in v else v).strip().lower() for v in values]
            aliases={'pci.bus_id':'pci','pci bus id':'pci','bus id':'pci','uuid':'uuid','gpu uuid':'uuid','serial':'serial','serial number':'serial','name':'model','gpu name':'model','index':'index'}
            columns={aliases[label]:i for i,label in enumerate(labels) if label in aliases}
            if 'pci' in columns and any(k in columns for k in ('uuid','serial','model')):
                self.csv_columns=columns
                return True
            if self.csv_columns and len(values)>max(self.csv_columns.values()):
                address=values[self.csv_columns['pci']].strip()
                if re.fullmatch(core.BDF,address):
                    address=core.bdf(address)
                    for key,i in self.csv_columns.items():
                        value=values[i].strip()
                        if key=='index' and re.fullmatch(r'\d+',value):self.put(self.r['gpu_indices'].setdefault(address,{}),'index',value,n,line,'nvidia-smi CSV')
                        elif key in ('uuid','serial','model'):self.field(address,key,value,n,line,'nvidia-smi CSV')
                    self.r['recognized']=True
                    return True
        elif s:
            self.csv_columns=None
        return False

    def _observe_fabric(self, line, n):
        scope = self.section, self.boot
        self.fabric_topology.observe(line, n, scope)
        self.identities.observe(line, n, scope)

    def _background_message(self, line, n):
        """A no-op only when no active section needs a row or a state reset."""
        if (n <= 200 or self.structured.json_mode is not False or self.structured.goe_enabled
                or self.current_gpu or self.pci_node or self.csv_columns or self.in_sysfs):
            return False
        diag = self.diagnostics
        if (diag.snapshot or diag.tree_stack or diag.pci or diag.cpu_columns or diag.count >= 50000
                or len(line) > 4096 or not line.isascii() or not LOG_MESSAGE.match(line)):
            return False
        lower = line.lower()
        return not any(hint in lower for hint in MESSAGE_HINTS)

    def consume(self,line,n):
        if (self.structured.json_mode is False and not self.structured.goe_enabled
                and (self.slot_history.pending or self.slot_history.in_lids or
                     line.startswith(('fmMajorVer ', '*** nvlsm-bug-report: ')) or
                     'received general port info response message:' in line or
                     'Missing GPU node guid' in line or 'Removed port with GUID:' in line or
                     'changed state from ACTIVE to DOWN' in line)):
            self.slot_history.observe(line, n)
        # NetIR dumps may contain millions of address/value pairs. Preserve
        # line numbers and the content digest, but skip diagnostic regexes.
        if (self.structured.json_mode is False and not self.structured.goe_enabled
                and not self.subnet.block and not self.remote_links.active and not self.link_status.active):
            # observe() above must run even for a known module line:
            # the latest line number and identity conflict checks matter.
            if line.startswith('fmMajorVer ') and line in self._module_rows:
                return
            if 'NVRM: ' in line and len(line) < 512 and LOG_MESSAGE.match(line):
                message = line.partition('NVRM: ')[2].strip()
                if DRIVER_TRACE.fullmatch(message):
                    return
                if match := INIT_LINE.fullmatch(message):
                    self.event('init', core.bdf(match[1]), match[2], n, line)
                    return
            if (n > 200 and ('Physical ID:' in line or line.startswith('Message payload details: Probe request:'))
                    and self._plain_rows() and _FM_OBSERVATION.fullmatch(line)):
                self._observe_fabric(line, n)
                return
            if not line and n > 200 and self._plain_rows():
                return
            if line.startswith('0x') and NETIR_ROW.fullmatch(line):
                return
            if (n > 200 and 20 <= len(line) < 512 and self._plain_rows()
                    and _PLAIN_TEXT.fullmatch(line) and 'hostname' not in self.section.lower()):
                return
            if (line.startswith(('entries[', 'fmMajorVer ', 'baseVer ')) or
                    (line.startswith('[') and '] [INFO]' in line and
                     ('sent Hello Message' in line or 'general port info' in line or 'general info response' in line))
                    or ' -> mcmr_rcv_join_mgrp:' in line or ' -> do_sweep:' in line
                    or 'NVRM: _intrServiceStallCommonCheckBegin: Failed GPU reg read' in line
                    or 'NVRM: nvAssertOkFailedNoLog: Assertion failed: GPU lost from the bus' in line
                    or 'NVRM: _issueRpcAndWait: rpcSendMessage failed' in line):
                if not any(t in line for t in ('Xid', 'Probe', 'Missing ', 'Updated links', 'nvidia-smi',
                                               'GPU at PCI', 'GPU Board Serial', 'AER:', 'PCIe Bus Error',
                                               'NVSwitch', 'NVRM: GPU', '*** ', 'nvlsm-bug-report:')):
                    if line.startswith('fmMajorVer ') and len(line) <= 2048 and len(self._module_rows) < 16:
                        self._module_rows.add(line)
                    return
        if (line.startswith('[') and ('PCI bridge to [bus ' in line or 'pciehp: Slot #' in line or
                ' type 0' in line and ' class 0x' in line) and not self.structured.json_mode):
            self.kernel_ports.consume(line, n)
        if not self.remote_links.active and self._background_message(line, n):
            return
        was_goe=self.structured.goe_enabled
        consumed=self.consume_structured(line,n)
        if self.structured.json_mode:
            # JSON strings are data, including embedded NVRM text or commands.
            return
        if not was_goe and self.structured.goe_enabled:
            self.flush_slot();self.recover_line_error();self.section=line.strip().removeprefix('*** ')
            return
        if consumed:
            self.r['recognized']|=self.structured.result['recognized']
            return
        if (self.subnet.block or 'nvlsm-bug-report:' in line or 'GPU Fabric GUID' in line or
                'received GPU Probe Request' in line or 'Updated links for switch' in line or 'Missing ' in line):
            self.subnet.observe(line, n, self.current_gpu)
            if 'received GPU Probe Request' in line:
                self.module_evidence.probe(line, n)
        if line.startswith('Skipping nvidia-smi') and 'due to --safe-mode argument' in line:
            self.r['nvlinkCollection'] = dict(kind='safeMode', line=n)
        elif self.remote_links.active and line.strip().startswith('Unable to determine the device handle for GPU'):
            self.r['nvlinkCollection'] = dict(kind='handleError', line=n)
        if self.link_status.active or ('nvlink' in line and 'nvidia-smi' in line):
            self.link_status.consume(line, n)
        if (not self.remote_links.overflow and
                (self.remote_links.active or ('nvlink' in line and 'nvidia-smi' in line))):
            self.remote_links.consume(line, n)
            if self.remote_links.overflow:
                self.r['complete'] = False
                self.warn('NVLink 端口记录超过上限，已跳过端口映射。')
        if ('topology file ' in line or 'Physical I' in line or 'Fabric Manager ' in line
                or 'Module Id:' in line or 'Compute NodeId:' in line):
            self._observe_fabric(line, n)
        if 'a fatal error occurred on NVSwitch port(s)' in line:
            self.fabric_topology.reset_list(line, n)
        if 'NVSwitch port connected to GPU' in line or 'detected NVSwitch fatal error' in line:
            switch = 'detected NVSwitch fatal error' in line
            records = self.r['fabricSwitches' if switch else 'fabricPorts']
            port = fabric_port(line, n, self.section, self.boot, switch=switch)
            if port and len(records) < 10000:
                if switch:
                    self.fabric_topology.alarm(port, line)
                else:
                    self.fabric_topology.member(port, line)
                records.append(port)
                self.r['recognized'] = True
        # Keep unanchored event detectors above and in the core. Bypass only
        # table/snapshot handling when a timestamp rules out a row, and
        # defer to the full path for embedded commands and OS metadata.
        if (n > 200 and self._plain_rows() and SYSTEM_ROW.match(line)
                and not ('nvidia-smi' in line and 'topo' in line) and 'NVRM version:' not in line
                and 'DMI: ' not in line and 'CPU' not in line and '\x1b' not in line):
            if 'NVRM:' in line or 'GPU reset executed:' in line:
                # Driver loads, adjacent serials and reset outcomes also
                # update the lifecycle and identity timelines.
                super().consume(line, n)
            else:
                self.consume_events(line, n)
            if ',' in line and 'NVRM:' not in line and not line.startswith('['):
                self._consume_csv(line.strip(), line, n)
            return
        s=line.strip()
        boundary=core.section_boundary(line)
        if boundary:
            self.last_identity.clear()
            self.init_run = None
            self.fabric_topology.save(self.r)
            self.fabric_topology = FabricTopology()
            self.flush_slot()
            self.dmi_type=None;self.pci_node=None;self.os_block=False;self.smi_scope='';self.in_sysfs=None
            self.csv_columns=None
        address_match = core.SMI_GPU_RE.match(line)
        if boundary or address_match or re.match(r'Attached GPUs\s*:',s):self.smi_path=[]
        if boundary or address_match or s.startswith('Attached GPUs'):
            self.filtered_smi.active = False
        if not self.current_gpu and not self.diagnostics.snapshot and (self.filtered_smi.active or s.startswith('---')):
            self.filtered_smi.consume(s, n, self)
        health_start=len(self.r['health_counters'])
        super().consume(line,n)
        self.diagnostics.consume(line,n)
        # A copied nvidia-smi -q block may start at the GPU address. The
        # diagnostic collector scopes this case without inventing a GPU count.
        snapshot=self.diagnostics.snapshot
        metric_gpu=snapshot['address'] if snapshot else None
        # The adapter retains the full hierarchy, including MIG instance scope.
        if metric_gpu and s and not address_match:
            indent=len(line)-len(line.lstrip())
            while self.smi_path and self.smi_path[-1][0]>=indent:self.smi_path.pop()
            if ':' not in s:self.smi_path.append((indent,s))
            m=re.match(r'Index\s*:\s*(\d+)$',s)
            if m and self.smi_path and self.smi_path[-1][1]=='MIG Device':
                self.smi_path[-1]=(self.smi_path[-1][0],'MIG Device '+m[1])
            path=[name for _,name in self.smi_path]
            for counter in self.r['health_counters'][health_start:]:
                counter['path']='/'.join(path+[s.split(':',1)[0].strip()])
            if s.startswith('Virtualization Mode') and ':' in s and s.split(':', 1)[1].strip() != 'None':
                self.r['virtualized_gpu'] = True
            if s.startswith('Module Id') and path in ([], ['Platform Info']):
                self.module_evidence.module(metric_gpu, s, n)
            if path and path[0] in {'ECC Errors','Remapped Rows','Retired Pages'} and ':' in s:
                key,value=(v.strip() for v in s.split(':',1))
                if re.fullmatch(r'\d+|yes|no',value,re.I):
                    self.put(self.r['health_fields'].setdefault(metric_gpu,{}),'/'.join(path+[key]),value,n,line,'nvidia-smi')
        driver=core.nvidia_driver_version(line)
        if driver:
            self.put(self.r['server_fields'],'driver',driver,n,line,'NVIDIA driver')
        if address_match:self.field(core.bdf(address_match[1]),'pci',core.bdf(address_match[1]),n,line,'nvidia-smi GPU')
        if line.startswith('*** ') and self.proc_gpu:self.field(self.proc_gpu,'pci',self.proc_gpu,n,line,'proc GPU path')
        if 'DMI: ' in line:
            host_topology.kernel_dmi(self.r['host_firmware'], line, n)
        if 'NVRM:' in line or line.startswith('['):return
        if self._consume_csv(s, line, n):
            return
        if n<=150:
            m=re.match(r'^uname:\s+Linux\s+(\S+)',line)
            if m:self.put(self.r['server_fields'],'host',m[1],n,line,'report uname')
            m=re.search(r'\|\s*Hostname\s*:\s*(\S+)',line)
            if m:self.put(self.r['server_fields'],'host',m[1],n,line,'report OS Details')
            m=re.search(r'(?:OS Details\s*)?\|\s*Distribution\s*:\s*(.+)',line)
            if m:self.put(self.r['server_fields'],'os_header',m[1],n,line,'report OS Details')
        if line.startswith('*** '):
            self.os_block='os-release' in line
            m=re.search(r'/sys/bus/pci/devices/('+core.BDF+r')/(numa_node|local_cpulist)',line)
            if m:self.in_sysfs=(core.bdf(m[1]),m[2])
        m=re.search(r'^Handle .+ DMI type (\d+),',s)
        if m:self.flush_slot();self.dmi_type=int(m[1])
        if s=='System Information' and ('dmidecode' in self.section.lower() or self.dmi_type==1):self.dmi_type=1
        if s=='System Slot Information':self.dmi_type=9
        if self.dmi_type == 0 and s.startswith('Version:'):
            host_topology.observe(self.r['host_firmware'], 'bios', s.partition(':')[2].strip(), n)
        if self.dmi_type==1:
            m=re.match(r'(Manufacturer|Product Name|Serial Number|UUID):\s*(.*)',s)
            if m:self.put(self.r['server_fields'],{'Manufacturer':'manufacturer','Product Name':'model','Serial Number':'sn','UUID':'uuid'}[m[1]],m[2],n,line,'dmidecode Type 1')
        if self.dmi_type==9:
            m=re.match(r'Designation:\s*(.+)',s)
            if m and valid(m[1]) and m[1]!='NotAvailable':self.dmi_slot.update(designation=m[1],evidence=self.evidence(n,line))
            m=re.match(r'Bus Address:\s*('+core.BDF+r')\s*$',s)
            if m:self.dmi_slot.update(address=core.bdf(m[1]),bus_evidence=self.evidence(n,line))
        # 主板、机箱和 Type 9 记录不冒充服务器 SN；未知总线关联不生成槽位。
        m=PCI_HEADER.match(line)
        if m and re.fullmatch(r'class=0x[\da-fA-F]{6}\s+numa=-?\d{1,5}', m[2].strip()):
            self.pci_node=None
            m=None
        if m:
            address=core.bdf(m[1]);self.pci_node=address
            node=self.r['pci_nodes'].setdefault(address,{'address':address,'fields':{},'bridge':'PCI bridge' in m[2],'gpu':bool(core.LSPCI_RE.match(line))})
            if node['gpu']:self.put(node['fields'],'pci_model',pci_description(m[2]),n,line,'lspci')
            node['evidence']=self.evidence(n,line)
        elif s and not line[:1].isspace():self.pci_node=None
        if self.pci_node:
            fields=self.r['pci_nodes'][self.pci_node]['fields']
            if s.startswith('DeviceName:'):
                self.put(fields,'deviceName',s.partition(':')[2],n,line,'lspci DeviceName')
            m=re.match(r'Physical Slot:\s*(.+)',s)
            if m:self.put(fields,'slot',m[1],n,line,'lspci Physical Slot')
            m=re.match(r'Bus:\s*primary=([\da-f]+),\s*secondary=([\da-f]+),\s*subordinate=([\da-f]+)',s,re.I)
            if m:
                self.put(fields,'secondary',m[2].lower(),n,line,'lspci Bus secondary')
                self.put(fields,'subordinate',m[3].lower(),n,line,'lspci Bus subordinate')
            m=re.match(r'Capabilities:\s*\[[\da-f]+\]\s*Express\s*(?:\([^)]+\)\s*)?(Root Port|Upstream Port|Downstream Port|Endpoint|Legacy Endpoint)',s,re.I)
            if m:self.put(fields,'pcie_port_type',m[1],n,line,'lspci Express')
            m=re.match(r'NUMA node:\s*(-?\d+)',s)
            if m and int(m[1])>=0:self.put(fields,'numa',m[1],n,line,'lspci NUMA node')
            m=re.match(r'(LnkCap|LnkSta):.*?Speed\s+([\d.]+GT/s).*?Width\s+(x\d+)',s)
            if m:self.put(fields,'link_max' if m[1]=='LnkCap' else 'link',f'{m[2]} · {m[3]}',n,line,'lspci '+m[1])
        if self.in_sysfs and re.match(r'^-?\d+(?:[-,]\d+)*$',s):
            address,key=self.in_sysfs;node=self.r['pci_nodes'].setdefault(address,{'address':address,'fields':{},'bridge':False,'gpu':False})
            if s!='-1':self.put(node['fields'],'numa' if key=='numa_node' else 'cpu_affinity',s,n,line,'sysfs '+key)
            self.in_sysfs=None
        if self.os_block and s.startswith('PRETTY_NAME='):self.put(self.r['server_fields'],'os',s.split('=',1)[1].strip('"'),n,line,'os-release')
        if (('hostname' in self.section.lower() and not 'hostnamectl' in self.section.lower()) and re.match(r'^[\w.-]+$',s) and not s.startswith(('_','-'))):
            self.put(self.r['server_fields'],'host',s,n,line,'hostname')
        # NVIDIA-SMI 表格中的 GPU 索引和 BDF 在同一行时才关联。
        m=re.search(r'^\|\s*(\d+)\s+[^|]+\|\s*('+core.BDF+r')\s+',s)
        if m:
            address=core.bdf(m[2])
            self.put(self.r['gpu_indices'].setdefault(address,{}),'index',m[1],n,line,'nvidia-smi table')
            self.field(address,'pci',address,n,line,'nvidia-smi table')
            self.r['recognized']=True
        if metric_gpu:
            scopes=[name for _,name in self.smi_path]
            self.smi_scope=scopes[-1] if scopes else ''
            is_mig=any(name.startswith('MIG Device') for name in scopes)
            if is_mig:
                m=re.match(r'(Index|GPU Instance ID|Compute Instance ID)\s*:\s*(\d+)',s)
                if m:self.put(self.r['scoped_metrics'].setdefault(metric_gpu,{}),'/'.join(scopes+[m[1]]),m[2],n,line,'nvidia-smi snapshot')
            m=re.match(r'(GPU Current Temp|GPU Power Draw|Power Draw|Instantaneous Power Draw|Average Power Draw|DRAM Uncorrectable|Used|Total|Volatile Uncorr\. ECC)\s*:\s*(.*)',s)
            if m:
                key={'GPU Current Temp':'temp','Volatile Uncorr. ECC':'ecc'}.get(m[1])
                if m[1] in {'GPU Power Draw','Power Draw'} and (not scopes or self.smi_scope in {'GPU Power Readings','Power Readings'}):key='power'
                if m[1] in {'Instantaneous Power Draw','Average Power Draw'} and self.smi_scope in {'GPU Power Readings','Power Readings'}:key='power' if m[1]=='Instantaneous Power Draw' else 'power_average'
                if m[1]=='DRAM Uncorrectable' and scopes[-2:]==['ECC Errors','Volatile']:key='ecc_dram_volatile'
                if m[1] in {'Used','Total'} and self.smi_scope=='FB Memory Usage':key='memory_'+m[1].lower()
                if key:
                    target=self.r['scoped_metrics'] if is_mig else self.r['metrics']
                    self.put(target.setdefault(metric_gpu,{}),'/'.join(scopes+[key]) if is_mig else key,m[2],n,line,'nvidia-smi snapshot')
            if scopes[-3:]==['ECC Errors','Volatile','Double Bit']:
                m=re.match(r'Device Memory\s*:\s*(.*)',s)
                if m and not is_mig:self.put(self.r['metrics'].setdefault(metric_gpu,{}),'ecc_dram_volatile',m[1],n,line,'nvidia-smi snapshot')

    def parse(self,stream):
        result=super().parse(stream);self.flush_slot()
        result['kernel_positions'] = self.kernel_ports.positions()
        self.fabric_topology.save(result)
        result['identities'] = self.identities.finish(result)
        result['module_evidence'] = self.module_evidence.finish(self.slot_history, self.subnet)
        subnet = self.subnet.routes(result)
        if subnet:
            result['subnetRoutes'] = subnet
            if subnet[0].get('nodeGuid'):
                result['slot_history'] = self.slot_history.resolve(subnet)
        result['linkStatus'] = self.link_status.rows
        if result.get('fabricRoutes') and not result.get('nvlinkPorts'):
            result['fabricRoutes'] = self.link_status.inventory(result['fabricRoutes'])
        result['diagnostic_collector']={key:getattr(self.diagnostics,key) for key in ('snapshots','matrices','paths','tree_paths','tree_roots','cpu_rows','nic_paths')}
        core.check_cancel(self.cancel_event)
        result['structured_import']=self.structured.finish()
        core.check_cancel(self.cancel_event)
        return result

core.Parser=Parser

def one(fields,key):
    values=fields.get(key,[])
    return values[0]['value'] if len(values)==1 else ('冲突' if len(values)>1 else '')

def refs(fields,key):return fields.get(key,[])

def sampled(fields,key):
    value=one(fields,key)
    return '多个采集值' if value=='冲突' else value

def lifecycle_events(r,gpus,cancel_event=None):
    rows=[]
    for i,record in enumerate(r.get('lifecycle_records',[])):
        core.check_cancel(cancel_event)
        ev=record['evidence']
        row={key:value for key,value in record.items() if key!='evidence'}
        row.update(id=f'l{i}',gpu=None,address='',code='',line=ev['line'],raw=ev['text'],
                   time=ev['time']['raw'] or '—',timeInfo={**ev['time'],'boot':ev['boot_marker']},
                   section=ev['section'],boot=ev['boot_marker'],source=r['source'],
                   truncated=ev.get('truncated',False))
        if row['kind']=='reset':
            row['title']='GPU 重置完成' if row['outcome']=='completed' else 'GPU 重置失败'
            target=row['targetUUID'].lower()
            candidates=[gpu for gpu in gpus if any(str(ref['value']).lower()==target
                        for ref in gpu['fields'].get('uuid',[]))]
            if len(candidates)==1 and candidates[0]['uuid'].lower()==target:
                # UUID links identity only. The reset line does not establish a BDF.
                gpu=candidates[0]
                row['gpu']=gpu['id']
                row['association']={'method':'uuid','refs':refs(gpu['fields'],'uuid')}
        else:
            row['title']='驱动加载记录'
        if 'source_member' in r:row['sourceMember']=r['source_member']
        rows.append(row)
    return rows


def inventory_addresses(r, addresses):
    """Retain the event at its recorded address without inventing another live GPU."""
    nodes, inventory = r['pci_nodes'], r['gpu_inventory']
    physical = set(r['pci_gpu_addresses']) | {a for a, node in nodes.items() if node.get('gpu')}
    def uuid(p):
        return one(inventory.get(p, {}).get('fields', {}), 'uuid').lower()
    enumerated = {uuid(a) for a in physical}
    for address in addresses:
        node = nodes.get(address, {})
        if node.get('physicalFunction'):
            continue
        if address not in physical:
            fields = inventory.get(address, {}).get('fields', {})
            historical = all(row['origin'].startswith('kernel_history')
                             for values in fields.values() for row in values)
            uid = uuid(address)
            if historical and (node.get('kind') in {'nvme', 'nic', 'bridge'} or
                               (valid_id(uid) and not uid.startswith('gpu-00000000-')
                                and uid in enumerated and not node)):
                continue
        yield address


def convert(r,container_warnings=(),cancel_event=None,catalog=None):
    catalog = CATALOG if catalog is None else catalog
    inventory=r['gpu_inventory'];nodes=r['pci_nodes']
    diagnostics.identify_virtual_functions(nodes, cancel_event)
    collector=r.get('diagnostic_collector')
    if collector:
        for snapshot in collector['snapshots']:
            inventory.setdefault(snapshot['address'],{'fields':{}})
    addresses=sorted(set(inventory)|set(r['pci_gpu_addresses'])|{p for p,node in nodes.items() if node.get('gpu')}|{e['address'] for e in r['event_records'] if e['address'] and e['kind'] in {'xid','init','fallen','channel','ecc','smi_error'}})
    addresses=list(inventory_addresses(r, addresses))
    gpus=[]
    parent_index={}
    for p,node in nodes.items():
        if node.get('bridge'):
            secondary=one(node['fields'],'secondary')
            if secondary and secondary!='冲突':parent_index.setdefault((p.split(':')[0],secondary),[]).append(p)
    for i,address in enumerate(addresses):
        core.check_cancel(cancel_event)
        fields=inventory.get(address,{}).get('fields',{});nf=nodes.get(address,{}).get('fields',{});mf=r['metrics'].get(address,{})
        for ds in r['dmi_slots']:
            if ds['address']==address:
                values=nf.setdefault('slotDesignation',[])
                if not any(x['value']==ds['designation'] for x in values):values.append({'value':ds['designation'],'origin':'dmidecode Type 9 · Bus Address exact match','evidence':ds['evidence'],'bus_evidence':ds['bus_evidence']})
        index=one(r['gpu_indices'].get(address,{}),'index')
        sn=one(fields,'serial');physical=one(nf,'slot');designation=one(nf,'slotDesignation')
        slot=' / '.join(filter(None,[physical,designation]))
        if '冲突' in (physical,designation):slot='冲突'
        slot_refs=refs(nf,'slot')+refs(nf,'slotDesignation')
        parents=[p for p in parent_index.get(tuple(address.split(':')[:2]),[]) if p!=address]
        parent=parents[0] if len(parents)==1 else ''
        if index:
            fields={**fields, 'index':refs(r['gpu_indices'][address],'index')}
        model=one(fields,'model') or one(nf,'pci_model')
        uuid=one(fields,'uuid')
        status='已读取' if inventory.get(address) else '仅 PCI / 错误记录'
        if '冲突' in (index,model,sn,uuid,slot):
            status='有冲突'
        gpus.append({
            'id':i, 'index':index, 'label':f'GPU {index}' if index not in ('','冲突') else f'GPU · {address[5:]}',
            'pci':address, 'model':model, 'sn':sn, 'uuid':uuid, 'slot':slot, 'status':status,
            'slotSource':'; '.join(x['origin'] for x in slot_refs),
            'slotRaw':'\n\n'.join(f"{r['source']} · 第 {v['evidence']['line']} 行\n{v['evidence']['text']}" for v in slot_refs),
            'temp':sampled(mf,'temp'),
            'power':sampled(mf,'power') or (sampled(mf,'power_average')+'（平均）' if sampled(mf,'power_average') else ''),
            'memory':' / '.join(filter(None,[sampled(mf,'memory_used'),sampled(mf,'memory_total')])),
            'ecc':sampled(mf,'ecc_dram_volatile'), 'numa':one(nf,'numa'), 'cpuAffinity':one(nf,'cpu_affinity'),
            'parent':parent, 'link':one(nf,'link'), 'linkMax':one(nf,'link_max'),
            'healthFields':r['health_fields'].get(address,{}), 'pciEvidence':nodes.get(address,{}).get('evidence'),
            'fields':fields, 'pciFields':nf, 'metrics':mf, 'scopedMetrics':r['scoped_metrics'].get(address,{}),
            'healthCounters':[c for c in r['health_counters'] if c['address']==address], 'errors':0,
        })
    ids={g['pci']:g['id'] for g in gpus};events=[]
    uuid_ids = {}
    for g in gpus:
        uid = g['uuid'].lower()
        if valid_id(uid) and not uid.startswith('gpu-00000000-'):
            uuid_ids[uid] = None if uid in uuid_ids else g['id']
    for i,e in enumerate(r['event_records']):
        core.check_cancel(cancel_event)
        ev=e['evidence'];item=catalog['codes'].get(e['code']) if e['kind']=='xid' else None
        title=item['title'] if item else (f"未收录 Xid {e['code']}" if e['kind']=='xid' else core.LABELS.get(e['kind'],e['kind']))
        row={'id':f'e{i}','gpu':ids.get(e['address']),'address':e['address'] or '', 'kind':e['kind'],'code':e['code'],'time':ev['time']['raw'] or '—','title':title,'description':item['description'] if item else '', 'actions':item['actions'] if item else [],'line':ev['line'],'raw':ev['text'],'truncated':ev.get('truncated',False),'section':ev['section'],'boot':ev['boot_marker'],'manual':item,'source':r['source']}
        row['timeInfo']={**ev['time'],'boot':ev['boot_marker']}
        if 'occurrenceCount' in e:
            row.update(occurrenceCount=e['occurrenceCount'], lastLine=e['lastLine'])
        if row['gpu'] is None and (anchor := e.get('identity')):
            uid = anchor['uuid']
            fields = inventory.get(e['address'], {}).get('fields', {})
            target = uuid_ids.get(uid)
            if (target is not None and one(fields, 'uuid').lower() == uid
                    and not nodes.get(e['address'], {}).get('physicalFunction')):
                row.update(gpu=target, historicalIdentity=dict(line=anchor['line'], uuid=uid))
        if e['kind']=='xid' and e['code']=='154':
            action=core.RECOVERY_ACTION_RE.search(ev['text'])
            if action:
                row['recoveryAction']={'previous':{'code':action[1],'label':action[2].strip()},
                                       'current':{'code':action[3],'label':action[4].strip()}}
        events.append(row)
        if row['gpu'] is not None:gpus[row['gpu']]['errors']+=row.get('occurrenceCount', 1)
    sf=r['server_fields'];server={k:one(sf,k) for k in ('model','sn','host','os','manufacturer','uuid')}
    if not server['os']:server['os']=one(sf,'os_header')
    server.update(driver=' / '.join(r['driver_versions']),time=' / '.join(x['raw'] for x in r['collection_time']),fields=sf)
    raw='\n\n'.join(f"{p}\n"+'\n'.join(f"{k}: {v['value']} [第 {v['evidence']['line']} 行]" for k,vs in node['fields'].items() for v in vs) for p,node in nodes.items() if node.get('bridge') or p in ids)
    warnings=list(dict.fromkeys(list(container_warnings)+r['warnings']))
    if has_device_conflict(gpus):
        warnings.append(PCI_CONFLICT)
    result={'source':r['source'],'server':server,'gpus':gpus,'events':events,'nodes':nodes,'topologyRaw':raw,'warnings':warnings,'complete':r['complete'],'recognized':r['recognized'],'lines':r['lines_read'],'bytes':r['bytes_read'],'smiCounts':[s['attached'] for s in r['smi_snapshots']],'catalog':{k:catalog[k] for k in ('file','sha256','importFile','sourceSha256','origin') if k in catalog},'contentSha256':r['sha256_content']}
    result['lifecycleEvents']=lifecycle_events(r,gpus,cancel_event)
    if r.get('nvlinkCollection') and not r.get('nvlinkPorts'):
        result['nvlinkCollection'] = r['nvlinkCollection']
    if r.get('fabricRoutes') and result['complete'] and not r.get('nvlinkPorts'):
        models = {(g['pci'], str(g.get('uuid')).lower()): str(g.get('model')) for g in gpus}
        routes = [w for w in r['fabricRoutes'] if w['profile'] != 'A800'
                  or 'A800' in models.get((w['address'], w['uuid']), '')]
        if routes:
            result['fabricRoutes'] = routes
    for key in ('fabricPorts', 'fabricSwitches', 'nvlinkPorts'):
        if r.get(key):
            result[key] = r[key]
    for gpu in gpus:
        history = r.get('identities', {}).get(gpu['pci'])
        if history and result['complete']:
            gpu['identityHistory'] = history
    archive = {a: h for a, h in r.get('identities', {}).items() if a not in ids}
    if archive and result['complete']:
        result['identityArchive'] = archive
    positions = module_slots.resolve(result, r.get('module_evidence'))
    for gpu in gpus:
        if gpu['pci'] in positions:
            gpu['modulePosition'] = positions[gpu['pci']]
    if r.get('subnetRoutes') and result['complete']:
        routes = [row for row in r['subnetRoutes'] if 'moduleGuid' not in row or
                  positions.get(row['address'], {}).get('nodeGuid') == row['moduleGuid']]
        if routes:
            result['subnetRoutes'] = routes
        if r.get('slot_history'):
            evidence = r.get('module_evidence')
            # Never let a board template override a rejected module/probe association.
            has_bindings = evidence and any(evidence[key] for key in ('smi', 'probes', 'guids'))
            history = (bind_history(result, r['slot_history'])
                       if evidence and (positions or not has_bindings) else [])
            if history:
                result['slotHistory'] = history
                for card in history:
                    if card['source'] == 'board':
                        gpu = gpus[ids[card['address']]]
                        gpu['modulePosition'] = dict(slot=card['slot'], kind='board', nodeGuid=card['nodeGuid'],
                            refs=dict(board=card['slotLine'], pci=card['busLine'], module=card['moduleLine']))
    bridges = [] if result.get('subnetRoutes') else bridge_candidates(result, r.get('linkStatus'))
    if bridges:
        result['bridgeRoutes'] = bridges
    if 'source_member' in r:result['sourceMember']=r['source_member']
    if collector:result['diagnostics']=diagnostics.finish(r,collector,gpus,events,cancel_event)
    if r.get('structured_import'):
        structured_events.merge_into_report(result,r['structured_import'])
    host_topology.attach(result, r)
    if not r.get('virtualized_gpu'):
        slot_calibration.prepare(result, r.get('module_evidence'), r['smi_snapshots'])
    return result

def analyze(path,cancel_event=None,progress=None,catalog=None):
    catalog = CATALOG if catalog is None else catalog
    limits = {}
    if core.single_report(path):
        limits = dict(max_bytes=core.SINGLE_REPORT_LIMIT, max_total_bytes=core.SINGLE_REPORT_LIMIT)
    result=core.analyze_path(path,cancel_event=cancel_event,progress=progress,**limits)
    if progress:progress({'phase':'organizing'})
    cases=[convert(r,result['warnings'],cancel_event,catalog) for r in result['reports']]
    for case in cases:
        case['complete']=case['complete'] and result['complete']
    return cases
