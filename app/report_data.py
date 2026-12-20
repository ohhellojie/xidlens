"""Validate saved reports at the read boundary; never rewrite their source files."""


import re

from subnet_history import slot_inventory
from module_slots import validate_positions
import slot_calibration


PCI_CONFLICT = '设备编号、槽位或 PCI 型号记录存在冲突，请核对字段来源。'


def pci_description(value):
    # lspci -v appends the programming interface to the same device name.
    return re.sub(r'\s+\(prog-if [0-9a-fA-F]{2}(?: \[[^]]*\])?\)$', '', value)


def has_device_conflict(gpus):
    for gpu in gpus:
        if '冲突' in (gpu.get('index'), gpu.get('slot')):
            return True
        rows = gpu.get('pciFields', {}).get('pci_model', [])
        if len({pci_description(row['value']) for row in rows}) > 1:
            return True
    return False


def require(value, kind, path):
    if type(value) is not kind:
        raise ValueError(f'报告数据格式不正确：{path}')
    return value


def defaults(record, values, path):
    require(record, dict, path)
    for key, value in values.items():
        if key not in record: record[key] = value.copy() if isinstance(value, (list, dict)) else value
        require(record[key], type(value), path + '.' + key)


def evidence(value):
    defaults(value, {'line': 0, 'text': '', 'section': ''}, 'evidence')


def field_map(value):
    require(value, dict, 'fields')
    for rows in value.values():
        for row in require(rows, list, 'fields.values'):
            defaults(row, {'value': '', 'origin': '', 'evidence': {}}, 'field')
            evidence(row['evidence'])
            if 'bus_evidence' in row: evidence(row['bus_evidence'])


def diagnostics(data):
    require(data, dict, 'diagnostics')
    for key in ('snapshots', 'checks', 'topology', 'matrices', 'cpuRows'):
        require(data.get(key), list, 'diagnostics.' + key)
    for snapshot in data['snapshots']:
        defaults(snapshot, {'id': '', 'address': '', 'line': 0, 'fields': []}, 'snapshot')
        for field in snapshot['fields']:
            defaults(field, {'name': '', 'path': '', 'value': '', 'group': '', 'description': '', 'evidence': {}}, 'snapshot.field')
            evidence(field['evidence'])
    for check in data['checks']:
        defaults(check, {'id': '', 'status': '', 'address': '', 'title': '', 'evidence': []}, 'check')
        for ref in check['evidence']: evidence(ref)
    for edge in data['topology']:
        defaults(edge, {'address': '', 'parent': '', 'evidence': []}, 'topology')
        for ref in edge['evidence']: evidence(ref)
    for matrix in data['matrices']:
        defaults(matrix, {'id': '', 'mode': 'unknown', 'labels': [], 'rows': [], 'mapping': {}, 'evidence': {}, 'warnings': [], 'complete': False}, 'matrix')
        labels = matrix['labels']
        for label in labels: require(label, str, 'matrix.label')
        if not labels or len(labels) > 256 or len(set(labels)) != len(labels): raise ValueError('矩阵表头无效')
        evidence(matrix['evidence'])
        for address in matrix['mapping'].values(): require(address, str, 'matrix.mapping')
        for row in matrix['rows']:
            defaults(row, {'label': '', 'cells': [], 'affinity': [], 'evidence': {}}, 'matrix.row')
            for cell in row['cells'] + row['affinity']: require(cell, str, 'matrix.cell')
            if 'affinityValues' in row:
                for value in require(row['affinityValues'], dict, 'affinityValues').values(): require(value, str, 'affinityValues.value')
            evidence(row['evidence'])
        for name_rows in require(matrix.get('nicNames', {}), dict, 'nicNames').values():
            for row in require(name_rows, list, 'nicNames.rows'): defaults(row, {'name': ''}, 'nicName')
        for refs in require(matrix.get('mappingEvidence', {}), dict, 'mappingEvidence').values():
            for ref in require(refs, list, 'mappingEvidence.refs'): evidence(ref)
    for row in data['cpuRows']: defaults(row, {'CPU': '', 'NODE': '', 'SOCKET': ''}, 'cpuRow')
    if 'derivedMatrix' in data and data['derivedMatrix'] is not None:
        dm = require(data['derivedMatrix'], dict, 'diagnostics.derivedMatrix')
        defaults(dm, {'id': 'derived-lspci', 'source': 'lspci', 'mode': 'mp', 'labels': [], 'rows': [], 'mapping': {}, 'nicNames': {}, 'warnings': [], 'complete': True}, 'derivedMatrix')
        for label in dm['labels']: require(label, str, 'derivedMatrix.label')
        for address in dm['mapping'].values(): require(address, str, 'derivedMatrix.mapping')
        for row in dm['rows']:
            defaults(row, {'label': '', 'cells': [], 'numa': '', 'rootBus': '', 'path': []}, 'derivedMatrix.row')
            for cell in row['cells']: require(cell, str, 'derivedMatrix.cell')
            for node in row['path']: require(node, str, 'derivedMatrix.path')


def optional_types(record, fields, path):
    require(record, dict, path)
    for key, kind in fields.items():
        if key in record: require(record[key], kind, path + '.' + key)


def bounded_integer(value, path, minimum=0):
    require(value, int, path)
    if value < minimum or value > 9007199254740991: raise ValueError('记录整数超出范围')


def event_clock(value):
    optional_types(value, {'kind': str, 'raw': str, 'epochMicroseconds': str}, 'time')
    require(value.get('kind'), str, 'time.kind')
    require(value.get('raw'), str, 'time.raw')
    for key in ('boot', 'utc'):
        if value.get(key) is not None: require(value[key], str, 'time.' + key)


def structured_evidence(value):
    optional_types(value, {'line': int, 'endLine': int, 'text': str, 'source': str, 'section': str,
                           'jsonPointer': str, 'truncated': bool}, 'structured.evidence')
    for key in ('line', 'endLine'):
        if key in value:
            bounded_integer(value[key], 'evidence.' + key)
            if value[key] > 2147483647: raise ValueError('来源行号超出范围')
    if 'time' in value: event_clock(value['time'])
    if value.get('boot_marker') is not None: require(value['boot_marker'], str, 'evidence.boot_marker')


def recovery_action(value):
    require(value, dict, 'recoveryAction')
    for key in ('previous', 'current'):
        if key in value: optional_types(value[key], {'code': str, 'label': str}, 'recoveryAction.' + key)


def association(value):
    optional_types(value, {'method': str, 'refs': list}, 'association')
    for row in value.get('refs', []):
        require(row, dict, 'association.ref')
        if 'evidence' in row: structured_evidence(row['evidence'])


def structured_event(value):
    optional_types(value, {'kind': str, 'address': str, 'code': str, 'message': str,
        'moduleSignature': str, 'deviceUUID': str, 'instanceId': str, 'originator': str,
        'traceId': str, 'groupCursor': str, 'driverVersion': str, 'experimental': bool,
        'identityConflict': bool, 'representations': list, 'rawFields': dict}, 'structured.event')
    for key in ('evidence',):
        if key in value: structured_evidence(value[key])
    for item in value.get('representations', []): structured_evidence(item)
    if 'timestamp' in value: event_clock(value['timestamp'])
    for key in ('category', 'moduleEventCode', 'switch', 'occurrences'):
        if key in value: bounded_integer(value[key], 'structured.event.' + key)


def fabric_ports(value):
    require(value, list, 'fabricPorts')
    if len(value) > 10000:
        raise ValueError('端口记录过多')
    for row in value:
        require(row, dict, 'fabricPort')
        bounded_integer(row.get('line'), 'fabricPort.line', 1)
        for key in ('address', 'time'):
            require(row.get(key), str, 'fabricPort.' + key)
        for key in ('host', 'boot', 'section'):
            if row.get(key) is not None:
                require(row[key], str, 'fabricPort.' + key)


def nvlink_collection(value):
    require(value, dict, 'nvlinkCollection')
    bounded_integer(value.get('line'), 'nvlinkCollection.line', 1)
    if value.get('kind') not in ('safeMode', 'handleError'):
        raise ValueError('未知的 NVLink 采集状态')


def nvlink_ports(value):
    require(value, list, 'nvlinkPorts')
    if len(value) > 10000:
        raise ValueError('NVLink 端口记录过多')
    for row in value:
        require(row, dict, 'nvlinkPort')
        for key in ('remote', 'uuid'):
            require(row.get(key), str, 'nvlinkPort.' + key)
        for key in ('headerLine', 'line', 'link', 'remoteLink'):
            bounded_integer(row.get(key), 'nvlinkPort.' + key, 1 if key in ('headerLine', 'line') else 0)
        if row['headerLine'] >= row['line']:
            raise ValueError('NVLink 端口行号不正确')


def identity_archive(value):
    for address, history in require(value, dict, 'identityArchive').items():
        require(address, str, 'address')
        identity_history(history)


def subnet_routes(value):
    require(value, list, 'subnetRoutes')
    if not 0 < len(value) <= 8192:
        raise ValueError('子网端口数量无效')
    local, remote = set(), set()
    for row in value:
        require(row, dict, 'subnetRoute')
        unbound = 'nodeGuid' in row
        for key in ('switch', 'kind') + (() if unbound else ('address', 'uuid')):
            require(row.get(key), str, key)
        if not re.fullmatch(r'0x[0-9a-f]{16}', row['switch']) or not int(row['switch'], 16):
            raise ValueError('交换机标识不正确')
        kind = row['kind']
        if kind not in ('measured', 'cache', 'history'):
            raise ValueError('未知的子网连接来源')
        if 'moduleGuid' in row and (kind == 'measured' or unbound or
                not re.fullmatch(r'0x[0-9a-f]{16}', require(row['moduleGuid'], str, 'moduleGuid'))):
            raise ValueError('模块缓存身份无效')
        if unbound and (kind != 'history' or 'address' in row or 'uuid' in row or
                        not re.fullmatch(r'0x[0-9a-f]{16}', require(row['nodeGuid'], str, 'nodeGuid')) or
                        not int(row['nodeGuid'], 16) or row['nodeGuid'] == row['switch']):
            raise ValueError('历史节点无效')
        required = [] if unbound else ['switchLine', 'identityLine']
        if kind != 'history':
            required.append('localLine')
        else:
            required.extend(['missingLine', 'stateLine'])
        if kind == 'measured':
            required.append('line')
        if kind != 'measured' or 'cacheLine' in row:
            required.extend(['cacheLine', 'reverseLine'])
        for key in required:
            bounded_integer(row.get(key), key, 1)
        bounded_integer(row.get('link'), 'link', 0)
        bounded_integer(row.get('port'), 'port', 1)
        a, b = (row.get('nodeGuid') or row['address'], row['link']), (row['switch'], row['port'])
        if row['link'] >= 18 or row['port'] > 255 or a in local or b in remote:
            raise ValueError('子网端口冲突')
        local.add(a)
        remote.add(b)


def slot_history(data):
    slots = slot_inventory(data)
    rows = require(data['slotHistory'], list, 'slotHistory')
    routes = {(r['nodeGuid'], r['link']): r for r in data['subnetRoutes']}
    if len(rows) != 8 or len(routes) != 144 or not slots:
        raise ValueError('槽位映射不完整')
    seen, lids = set(), set()

    def ref(row, key):
        bounded_integer(row[key], key, 1)
        if row[key] > data['lines']:
            raise ValueError('证据超出原文范围')

    for card in rows:
        require(card, dict, 'card')
        slot = require(card['slot'], int, 'slot')
        guid = require(card['nodeGuid'], str, 'nodeGuid')
        if guid in seen or slots.pop(slot) != (card['address'], card['uuid'], card['slotLine'], card['busLine']):
            raise ValueError('槽位与设备不一致')
        position = next(g.get('modulePosition') for g in data['gpus'] if g['pci'] == card['address'])
        if (position and (position['slot'] != slot or position['nodeGuid'] != guid)
                or card.get('source') == 'module' and not position):
            raise ValueError('模块与历史 GUID 不一致')
        seen.add(guid)
        for key in ('slotLine', 'busLine', 'moduleLine', 'missingLine', 'responseLine'):
            ref(card, key)
        for name in ('when', 'response'):
            if not re.fullmatch(r'[A-Z][a-z]{2} \d\d [0-2]\d:[0-5]\d:[0-5]\d', card[name]):
                raise ValueError('时间无效')
        if not re.fullmatch(r'\d{4}', card['year']) or len(require(card['ports'], list, 'ports')) != 18:
            raise ValueError('子网历史记录不完整')
        for i, port in enumerate(card['ports']):
            require(port, dict, 'port')
            for key in ('fmLine', 'lidLine', 'downLine', 'removedLine'):
                ref(port, key)
            bounded_integer(port['lid'], 'lid', 1)
            if (require(port['link'], int, 'link') != i or routes[guid, i]['missingLine'] != card['missingLine']
                    or port['lid'] > 65535 or port['lid'] in lids or not re.fullmatch(r'\d{6}', port['micros'])
                    or port['fmLine'] != card['responseLine'] + 1 + i):
                raise ValueError('历史端口证据不一致')
            lids.add(port['lid'])


def bridge_routes(value):
    require(value, list, 'bridgeRoutes')
    if len(value) > 96:
        raise ValueError('桥接记录过多')
    edges = set()
    for row in value:
        require(row, dict, 'bridgeRoute')
        for key in ('address', 'remote', 'uuid', 'remoteUuid'):
            require(row.get(key), str, key)
        for key in ('link', 'remoteLink', 'slot', 'remoteSlot', 'activeIndex', 'statusCount', 'slotLine', 'peerLine', 'statusLine', 'peerStatusLine'):
            bounded_integer(row.get(key), key, 1 if key.endswith('Line') else 0)
        if abs(row['slot'] - row['remoteSlot']) != 1 or row['remote'] == row['address']:
            raise ValueError('桥接槽位无效')
        edges.add((row['address'], row['link'], row['remote']))
    if len({(a, i) for a, i, b in edges}) != len(value) or any((b, i, a) not in edges for a, i, b in edges):
        raise ValueError('桥接关系不完整')


def identity_history(value):
    require(value, dict, 'identityHistory')
    if 'current' in value:
        current = require(value['current'], dict, 'current')
        require(current.get('uuid'), str, 'uuid')
        optional_types(current, {'sn': str}, 'current')
        for key in ('procLine', 'smiLine'):
            bounded_integer(current.get(key), key, 1)
    for kind in ('inventory', 'alarms'):
        for row in require(value.get(kind), list, kind):
            require(row, dict, 'identity')
            require(row.get('uuid'), str, 'uuid')
            require(row.get('time'), str, 'time')
            optional_types(row, {'sn': str, 'previous': str, 'swap': bool, 'lastTime': str}, kind)
            if kind == 'alarms':
                require(row.get('code'), str, 'code')
                require(row.get('section'), str, 'section')
                bounded_integer(row.get('eventLine'), 'eventLine', 1)
            bounded_integer(row.get('line'), 'line', 1)
            for key in ('serialLine', 'previousLine', 'lastLine'):
                if key in row:
                    bounded_integer(row[key], key, 1)


def fabric_routes(value):
    require(value, list, 'fabricRoutes')
    if len(value) > 144:
        raise ValueError('推算端口记录过多')
    local, remote = set(), set()
    for row in value:
        require(row, dict, 'fabricRoute')
        for key in ('address', 'remote', 'uuid', 'profile'):
            require(row.get(key), str, 'fabricRoute.' + key)
        for key in ('module', 'link', 'physicalLink', 'remoteLink',
                    'topologyLine', 'gpuLine', 'moduleLine', 'switchLine'):
            bounded_integer(row.get(key), 'fabricRoute.' + key, 1 if key.endswith('Line') else 0)
        if 'statusLine' in row:
            bounded_integer(row['statusLine'], 'fabricRoute.statusLine', 1)
        local.add((row['address'], row['link']))
        remote.add((row['remote'], row['remoteLink']))
    if len(local) != len(value) or len(remote) != len(value):
        raise ValueError('推算端口存在重复映射')


def fabric_switches(value):
    fabric_ports(value)
    for row in value:
        require(row.get('code'), str, 'fabricSwitch.code')
        bounded_integer(row.get('link'), 'fabricSwitch.link', 0)
        for name in ('wiring', 'delta'):
            if name not in row:
                continue
            value = row[name]
            require(value, dict, name)
            require(value.get('address'), str, name + '.address')
            bounded_integer(value.get('gpuLine'), name + '.gpuLine', 1)
            if name == 'wiring':
                require(value.get('uuid'), str, name + '.uuid')
                if 'moduleLine' in value:
                    bounded_integer(value['moduleLine'], 'wiring.moduleLine', 1)
                for key in ('module', 'link', 'topologyLine', 'switchLine'):
                    bounded_integer(value.get(key), name + '.' + key, 1 if key.endswith('Line') else 0)
            else:
                bounded_integer(value.get('listLine'), name + '.listLine', 1)
                if value.get('priorLine') is not None:
                    bounded_integer(value['priorLine'], name + '.priorLine', 1)


def lifecycle_events(value):
    require(value, list, 'lifecycleEvents')
    ids = set()
    for row in value:
        require(row, dict, 'lifecycleEvent')
        for key in ('id', 'kind', 'raw'):
            require(row.get(key), str, 'lifecycleEvent.' + key)
        if row['id'] in ids: raise ValueError('动作记录编号重复')
        ids.add(row['id'])
        optional_types(row, {'address': str, 'title': str, 'time': str, 'outcome': str,
                            'targetUUID': str, 'source': str, 'section': str}, 'lifecycleEvent')
        bounded_integer(row.get('line'), 'lifecycleEvent.line')
        if row.get('gpu') is not None: bounded_integer(row['gpu'], 'lifecycleEvent.gpu')
        if row.get('boot') is not None: require(row['boot'], str, 'lifecycleEvent.boot')
        if 'timeInfo' in row: event_clock(row['timeInfo'])
        if 'association' in row: association(row['association'])
        if 'recoveryAction' in row: recovery_action(row['recoveryAction'])


def structured_data(value):
    require(value, dict, 'structured')
    require(value.get('format'), str, 'structured.format')
    optional_types(value, {'source': str, 'parserVersion': str, 'recognized': bool,
        'complete': bool, 'warnings': list, 'events': list, 'experimental': bool,
        'deduplicationScope': str}, 'structured')
    for warning in value.get('warnings', []): require(warning, str, 'structured.warning')
    for row in value.get('events', []): structured_event(row)
    if value['format'] == 'dcgm-json' or 'dcgm' in value:
        dcgm = require(value.get('dcgm'), dict, 'structured.dcgm')
        for key in ('runs', 'results', 'summaries'): require(dcgm.get(key), list, 'dcgm.' + key)
        for run in dcgm['runs']:
            optional_types(run, {'version': str, 'driverVersion': str, 'metadata': dict, 'rawPointer': str}, 'dcgm.run')
            bounded_integer(run.get('run'), 'dcgm.run', 1)
            if 'evidence' in run: structured_evidence(run['evidence'])
            if run.get('runtimeEvidence') is not None: structured_evidence(run['runtimeEvidence'])
        for row in dcgm['results'] + dcgm['summaries']:
            optional_types(row, {'id': str, 'category': str, 'test': str, 'entity': dict,
                'resultKind': str, 'status': str, 'statusLabel': str}, 'dcgm.result')
            bounded_integer(row.get('run'), 'dcgm.result.run', 1)
            if 'evidence' in row: structured_evidence(row['evidence'])
    # Raw documents, payloads and unknown extensions remain untouched.


def incomplete(data, warning):
    data['complete'] = False
    if warning not in data['warnings']: data['warnings'].append(warning)


def optional_event_data(data):
    for event in data['events']:
        for key, validate in (('timeInfo', event_clock), ('recoveryAction', recovery_action),
                              ('structured', structured_event), ('association', association)):
            if key not in event: continue
            try: validate(event[key])
            except (ValueError, KeyError, TypeError):
                event.pop(key)
                incomplete(data, '部分事件附加数据结构不完整，原始事件仍保留，请重新解析原日志。')
        for key in ('occurrenceCount', 'representationCount'):
            if key not in event: continue
            try: bounded_integer(event[key], 'event.' + key)
            except (ValueError, TypeError):
                event.pop(key)
                incomplete(data, '部分事件附加数据结构不完整，原始事件仍保留，请重新解析原日志。')
        for key in ('deviceNamespace', 'targetUUID', 'source', 'timeKind'):
            if key in event and type(event[key]) is not str:
                event.pop(key)
                incomplete(data, '部分事件附加数据结构不完整，原始事件仍保留，请重新解析原日志。')


def normalize_report(data):
    require(data, dict, 'report')
    for key, kind in (('source', str), ('gpus', list), ('events', list)):
        require(data.get(key), kind, key)
    defaults(data, {'server': {}, 'nodes': {}, 'warnings': [], 'complete': True, 'lines': 0, 'topologyRaw': ''}, 'report')
    for warning in data['warnings']: require(warning, str, 'warnings')
    defaults(data['server'], {'fields': {}}, 'server'); field_map(data['server']['fields'])
    ids = set()
    for gpu in data['gpus']:
        defaults(gpu, {'id': 0, 'pci': '', 'label': '', 'fields': {}, 'pciFields': {}, 'metrics': {}, 'scopedMetrics': {}, 'healthCounters': []}, 'gpu')
        if 'identityHistory' in gpu:
            try: identity_history(gpu['identityHistory'])
            except (ValueError, TypeError, KeyError):
                gpu.pop('identityHistory')
                incomplete(data, '设备身份记录不完整，请重新解析原日志。')
        if gpu['id'] in ids: raise ValueError('GPU 编号重复')
        ids.add(gpu['id'])
        for key in ('fields', 'pciFields', 'metrics', 'scopedMetrics', 'healthFields'):
            if key in gpu: field_map(gpu[key])
        for row in gpu['healthCounters']:
            defaults(row, {'path': '', 'value': '', 'evidence': {}}, 'healthCounter'); evidence(row['evidence'])
        for key in ('uuid', 'sn', 'model'):
            if key in gpu: require(gpu[key], str, 'gpu.' + key)
    for event in data['events']:
        defaults(event, {'id': '', 'kind': '', 'code': '', 'address': '', 'raw': '', 'time': '', 'title': '', 'line': 0, 'actions': []}, 'event')
    # Older reports compare the short and verbose lspci lines literally.
    # Only suppress this warning when those variants are actually present.
    if PCI_CONFLICT in data['warnings'] and not has_device_conflict(data['gpus']):
        if any(len(gpu['pciFields'].get('pci_model', [])) > 1 for gpu in data['gpus']):
            data['warnings'].remove(PCI_CONFLICT)
    optional_event_data(data)
    for node in data['nodes'].values():
        defaults(node, {'address': '', 'fields': {}}, 'node'); field_map(node['fields'])
        if 'evidence' in node: evidence(node['evidence'])
    if 'diagnostics' in data:
        try: diagnostics(data['diagnostics'])
        except (ValueError, KeyError, TypeError):
            data.pop('diagnostics')
            data['complete'] = False
            data['warnings'].append('诊断数据结构不完整，请在报告管理中重新解析原日志。')
    for key, validate, warning in (
        ('fabricPorts', fabric_ports, '端口记录结构不完整，请重新解析原日志。'),
        ('nvlinkCollection', nvlink_collection, 'NVLink 采集记录不完整，请重新解析原日志。'),
        ('nvlinkPorts', nvlink_ports, 'NVLink 端口记录结构不完整，请重新解析原日志。'),
        ('identityArchive', identity_archive, '历史地址记录不完整，请重新解析原日志。'),
        ('subnetRoutes', subnet_routes, '子网端口记录不完整，请重新解析原日志。'),
        ('bridgeRoutes', bridge_routes, '桥接记录不完整，请重新解析原日志。'),
        ('fabricRoutes', fabric_routes, '推算端口记录不完整，请重新解析原日志。'),
        ('fabricSwitches', fabric_switches, '交换机记录结构不完整，请重新解析原日志。'),
        ('lifecycleEvents', lifecycle_events, '动作记录结构不完整，其他记录仍保留，请重新解析原日志。'),
        ('structured', structured_data, '结构化结果不完整，其他记录仍保留，请重新解析原日志。')):
        if key not in data: continue
        try: validate(data[key])
        except (ValueError, KeyError, TypeError):
            data.pop(key)
            incomplete(data, warning)
    try:
        validate_positions(data)
    except (ValueError, KeyError, TypeError, AttributeError):
        data.pop('calibrationInput', None)
        for gpu in data['gpus']:
            gpu.pop('modulePosition', None)
        data.pop('slotHistory', None)
    slot_calibration.validate(data)
    if data.get('subnetRoutes'):
        bound = {g['pci']: g.get('modulePosition', {}).get('nodeGuid') for g in data['gpus']}
        data['subnetRoutes'] = [r for r in data['subnetRoutes'] if 'moduleGuid' not in r
                                or bound.get(r['address']) == r['moduleGuid']]
        if not data['subnetRoutes']:
            data.pop('subnetRoutes')
    if 'slotHistory' in data:
        try:
            slot_history(data)
        except (KeyError, TypeError, ValueError, AttributeError):
            # The underlying GUID-only cache remains independently usable.
            data.pop('slotHistory')
            for gpu in data['gpus']:
                if gpu.get('modulePosition', {}).get('kind') == 'board':
                    gpu.pop('modulePosition')
    return data
