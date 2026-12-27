"""Factual device queries and explicit previews do not need an action clause."""
from copy import deepcopy
import re

from .simulation_access import default_session, simulation_runtime, view_snapshot
from .action_request import action_request_restriction
from .action_parameters import NUMBER, PARAMETER_ALIASES, resolve_action_parameters
from .request_controls import analysis_only_requested, request_controls_error

ACTION_NAMES = {'start': '启动', 'stop': '停止', 'trip': '分闸', 'open': '分闸',
                'close': '合闸', 'raise_tap': '升一档', 'lower_tap': '降一档',
                'raise': '升一档', 'lower': '降一档', 'set_tap': '设定档位',
                'alarm': '告警', 'reset': '复归', 'lockout': '闭锁',
                'adjust_active_power': '调整有功功率', 'adjust_reactive_power': '调整无功功率',
                'regulate_voltage': '调整电压', 'limit_power': '限制功率', 'runback_power': '功率回降'}
FIELD_NAMES = {'running': '运行中', 'position': '分合位置', 'operating_state': '运行状态',
               'winding_hotspot_rise_k': '绕组热点温升(K)', 'top_oil_rise_k': '顶层油温升(K)',
               'winding_average_rise_k': '绕组平均温升(K)', 'cooling_mode': '冷却方式',
               'current': '电流(A)', 'current_a': '电流(A)', 'tap_position': '档位',
               'active_power_kw': '有功功率(kW)', 'reactive_power_kvar': '无功功率(kvar)',
               'voltage_v': '电压(V)',
               'fault': '故障', 'alarm_active': '告警', 'load_rate': '负载率(%)',
               'start_permission': '启动许可', 'stop_permission': '停止许可',
               'power_available': '供电可用', 'device_fault': '设备故障',
               'maintenance_lockout': '检修闭锁', 'tap_permission': '调档许可',
               'remote_control_enabled': '远方控制使能', 'control_permission': '控制许可',
               'control_mode': '控制模式', 'redundant_cooling_available': '备用冷却可用',
               'active_power_mw': '有功功率(MW)', 'dc_blocked': '直流闭锁',
               'outlet_temperature_protection_operated': '出水温度保护已动作',
               'runback_permission': '功率回降许可', 'runback_applied': '功率回降已执行',
               'runback_target_configured': '已配置回降目标', 'runback_target_mw': '回降目标功率(MW)',
               'close_permission': '合闸许可', 'alarm_required': '需要告警',
               'voltage_in_range': '电压在允许范围内', 'discharge_complete': '放电完成',
               'switching_interval_elapsed': '已满足投切间隔', 'ventilation_stop_permitted': '允许停止通风',
               'control_power_available': '控制电源可用', 'trip_permission': '分闸许可',
               'breaker_closed': '断路器已合闸', 'spring_charged': '弹簧已储能',
               'earth_switch_open': '接地开关已分闸', 'truck_in_service': '手车处于工作位置',
               'closing_circuit_healthy': '合闸回路正常', 'trip_circuit_healthy': '分闸回路正常',
               'closing_sync_permitted': '同期合闸许可'}


def _query_labels(profile):
    fields = {}
    for key, spec in {**profile.get('state_fields', {}), **profile.get('runtime_fact_fields', {})}.items():
        label = spec.get('display_name')
        if not label or label == key:
            label = '运行状态' if key == 'running' else FIELD_NAMES.get(key, key)
        unit = spec.get('unit', '')
        if unit and not label.endswith((f'({unit})', f'（{unit}）')):
            label += f'({unit})'
        fields[key] = label
    actions = {key: spec.get('display_name') if spec.get('display_name') and spec['display_name'] != key
               else ACTION_NAMES.get(key, key) for key, spec in profile.get('actions', {}).items()}
    return {'field_labels': fields, 'action_labels': actions}


def _query_value(field, value):
    # Only defined binary states may reinterpret 0/1; preserve measurements.
    binary = {'dc_blocked': ('未闭锁', '已闭锁'), 'maintenance_lockout': ('未闭锁', '已闭锁'),
              'running': ('未运行', '运行中'), 'alarm_acknowledged': ('未确认', '已确认'),
              'device_fault': ('无故障', '有故障'), 'fault': ('无故障', '有故障'),
              'alarm_active': ('未告警', '已告警'), 'remote_control_enabled': ('未启用', '已启用'),
              'outlet_temperature_protection_operated': ('未动作', '已动作')}
    if field in ('start_permission', 'stop_permission', 'control_permission', 'tap_permission',
                 'runback_permission', 'close_permission', 'trip_permission', 'closing_sync_permitted'):
        binary[field] = ('不允许', '允许')
    if field in ('power_available', 'control_power_available', 'redundant_cooling_available'):
        binary[field] = ('不可用', '可用')
    if field in binary and type(value) in (bool, int, float) and value in (0, 1):
        return binary[field][int(value)]
    if type(value) is bool:
        return ('运行中' if value else '未运行') if field == 'running' else ('是' if value else '否')
    labels = {'control_mode': {'remote': '远方控制', 'local': '就地控制', 'auto': '自动', 'manual': '手动'},
              'position': {'open': '分位', 'closed': '合位'},
              'operating_state': {'running': '运行中', 'stopped': '已停止'}}
    return labels.get(field, {}).get(value, value) if isinstance(value, str) else value


def _status_answer(entries):
    """Group already-selected readouts without repeating the user's question."""
    import json
    groups = {}
    for device, fields in entries:
        key = device['device_id']
        group = groups.setdefault(key, {'device': device, 'rows': [], 'seen': set()})
        for field, value in fields.items():
            identity = (field, type(value).__name__, json.dumps(value, ensure_ascii=False, sort_keys=True))
            if identity in group['seen']:
                continue
            group['seen'].add(identity)
            label = device.get('field_labels', {}).get(field) or ('运行状态' if field == 'running' else FIELD_NAMES.get(field, field))
            if value is None:
                shown = '待核实'
            elif isinstance(value, (dict, list)):
                shown = json.dumps(value, ensure_ascii=False)
            else:
                shown = str(_query_value(field, value))
            group['rows'].append(f'• {label}：{shown}')
    blocks = []
    for key, group in groups.items():
        name = group['device'].get('display_name') or key
        heading = name if key in name else f'{name}（{key}）'
        blocks.append(heading + '\n' + ('\n'.join(group['rows']) or '暂无可显示的查询字段。'))
    return '\n\n'.join(blocks)


def _readiness_state_summary(state):
    if not isinstance(state, dict) or not state:
        return '当前运行状态：待核验（缺少状态事实）'
    fields = []
    labels = {'running': '运行状态', 'tap_position': '当前档位'}
    for key, value in state.items():
        label = labels.get(key, FIELD_NAMES.get(key, key))
        if value is None:
            shown = '待核验'
        elif key == 'running' and type(value) is bool:
            shown = '运行中' if value else '未运行'
        elif key == 'operating_state' and isinstance(value, str):
            shown = {'running': '运行中', 'stopped': '已停止'}.get(value, value)
        elif key == 'position' and isinstance(value, str):
            shown = {'open': '分位', 'closed': '合位'}.get(value, value)
        else:
            shown = str(_query_value(key, value))
        fields.append(f'{label}：{shown}')
    return '；'.join(fields)


def _targets(query, parameters, devices, profile, *, entity_names=()):
    from ..decomposition.evidence import CHINESE, catalog_spans, reference_text
    from .semantic_operations import _explicit_targets

    text = reference_text(query)
    spans = catalog_spans(query, devices)
    kind = r'(?:主变(?:压器)?|变压器|(?:冷却)?风机|(?:冷却)?油泵|断路器|隔离开关|接地开关|(?:有载)?调压装置)'
    ordinal = r'(?:[0-9]+|[' + CHINESE + r']+)'
    named = list(re.finditer(r'(?:模拟)?' + kind + ordinal + r'|' + ordinal + kind, text))
    # A fragment inside a registered mention is not another device. Check
    # occurrence spans, so a separate unknown mention still blocks the request.
    unknown_names = [match[0] for match in named
                     if not any(start <= match.start() and match.end() <= end for _, start, end in spans)]
    parameter_targets = ([parameters['device_id']] if parameters.get('device_id') else [])
    parameter_targets += parameters.get('device_ids', []) if isinstance(parameters.get('device_ids'), list) else []
    query_targets = re.findall(r'(?<![a-z0-9-])sim-[a-z0-9-]+', text)
    # Registered IDs in the sentence participate in owner/accessory parsing;
    # only unknown IDs must be kept outside it. Parameter IDs remain explicit
    # independent claims, even if they conflict with the sentence.
    known_ids = {device['device_id'] for device in devices}
    explicit = [*parameter_targets, *(key for key in query_targets if key.upper() not in known_ids)]
    if explicit and not all(isinstance(v, str) for v in explicit):
        raise ValueError('模拟设备编号须为文本')
    selected = list(dict.fromkeys(v.upper() for v in explicit))
    if unknown_names:
        return list(dict.fromkeys([*selected, *unknown_names]))
    # Use the same catalog names, ordinal forms and owner/accessory resolution
    # as semantic-plan validation. Explicit parameter IDs remain independent
    # claims and cannot be hidden by a matching natural-language name.
    try:
        selected.extend(sorted(_explicit_targets(query, devices, profile, require_ownership=True)))
    except ValueError:
        # An explicit owner without a registered accessory cannot be replaced
        # by whichever device of that type happens to be in a partial session.
        return []
    if not selected:
        if named:
            return list(dict.fromkeys(match[0] for match in named))
        # Model-resolved follow-up references still have to match a catalog
        # identity/alias in the current view; no invented device is accepted.
        for name in entity_names:
            for device in devices:
                aliases = [device['device_id'], device.get('display_name', ''), *device.get('aliases', [])]
                if name.casefold() in {alias.casefold() for alias in aliases if alias}:
                    selected.append(device['device_id'])
        if selected:
            return list(dict.fromkeys(selected))
        kinds = {'cooling_fan': r'风机', 'oil_pump': r'油泵', 'transformer': r'主变|变压器',
                 'breaker': r'断路器', 'disconnector': r'隔离开关',
                 'earthing_switch': r'接地开关', 'tap_changer': r'调压装置'}
        for kind, pattern in kinds.items():
            if re.search(pattern, query):
                selected.extend(d['device_id'] for d in devices if d['device_type'] == kind)
    return list(dict.fromkeys(selected))


_MANUAL_NUMERIC_ACTIONS = {
    'adjust_active_power': r'(?<!无)有功(?:功率|出力)',
    'limit_power': r'功率上限|功率限额',
    'adjust_reactive_power': r'无功(?:功率|出力)',
    'regulate_voltage': r'电压(?:设定值)?',
    'set_power_factor': r'功率因数(?:目标)?',
    'set_scan_interval': r'(?:测温)?扫描周期|测温周期',
    'set_sampling_interval': r'(?:采集器)?采样(?:周期|间隔)',
}
_NUMERIC_ASSIGN = r'(?:调(?:整|节)?|设(?:定|置)?|改)(?:至|到|为|成)'


def _supports_offline_assignment(device):
    return (device.get('source') in {'manual_device_import', 'customization'}
            or device.get('device_template_ref') in {'static_var_generator', 'wind_turbine', 'met_mast', 'submarine_cable'})


def _manual_numeric_actions(query):
    return [action for action, field in _MANUAL_NUMERIC_ACTIONS.items()
            if re.search(r'(?:' + field + r')\s*' + _NUMERIC_ASSIGN + r'\s*[+\-−]?\s*\d', query)]


def _offline_assignment(query, device, action, parameter):
    """Bind the entire simple sentence before interpreting raw numbers as targets."""
    names = [device['device_id'], device.get('display_name'), *device.get('aliases', [])]
    owner = '|'.join(re.escape(name) for name in sorted(filter(None, set(names)), key=len, reverse=True))
    unit = '' if action == 'set_power_factor' else r'[A-Za-z]+|兆瓦|千瓦|瓦|兆乏|千乏|乏|千伏|伏特|伏|毫秒|秒'
    return re.fullmatch(
        rf'\s*(?:请\s*)?(?:把|将)\s*(?:{owner})\s*(?:的\s*)?'
        rf'(?:{_MANUAL_NUMERIC_ACTIONS[action]})\s*{_NUMERIC_ASSIGN}\s*'
        rf'(?P<value>{NUMBER})\s*(?P<unit>{unit})\s*[。！!]?\s*',
        query, re.IGNORECASE) if parameter and owner else None


def _catalog_action(query, device):
    """Accept a single explicit offline command using the device's own labels."""
    if device.get('business_scenario') not in {'offshore_wind', 'grid_fault_isolation'}:
        return ''
    names = [device['device_id'], device.get('display_name'), *device.get('aliases', [])]
    owner = '|'.join(re.escape(name) for name in filter(None, names))
    for code, spec in device.get('actions', {}).items():
        if spec.get('parameter') or not spec.get('display_name'):
            continue
        label = re.escape(spec['display_name'])
        if re.fullmatch(rf'\s*(?:请)?(?:为|给|对)?(?:{owner})[，,：:\s]*(?:请)?{label}[。！!]?\s*',
                        query, re.IGNORECASE):
            return code
    return ''


# Readback labels contain switch verbs, but do not request a switch operation.
_SWITCH_FIELDS = re.compile(r'重合闸|(?:分闸|合闸|跳闸)(?:回路|位置|状态|许可|输出|信号|记录)')


def _action(query, device):
    actions = device.get('actions', {})
    available = set(actions) if isinstance(actions, dict) else {
        a['action'] if isinstance(a, dict) else a for a in actions}
    patterns = [('raise', r'升(?:一)?档'), ('lower', r'降(?:一)?档'),
                ('raise_tap', r'升(?:一)?档'), ('lower_tap', r'降(?:一)?档'),
                ('set_tap', r'设定.*档|调(?:到|至)\s*\d+\s*档'),
                ('start', r'启动|开启|开动'), ('stop', r'停止|停机|关闭风机|关闭油泵'),
                ('trip', r'分闸|跳闸|断开'), ('open', r'分闸|分开|断开'), ('close', r'合闸|合上')]
    if _supports_offline_assignment(device):
        numeric = _manual_numeric_actions(query)
        if numeric:
            return numeric[0] if len(numeric) == 1 and numeric[0] in available else ''
    explicit = _catalog_action(query, device)
    if explicit:
        return explicit
    if 'start_backup_pump' in available and re.search(r'冷却泵|备用泵', query):
        # A pump request must never be converted into an SVG start or stop.
        return 'start_backup_pump' if re.search(r'启动备用(?:冷却)?泵', query) else ''
    command = _SWITCH_FIELDS.sub(' ', query)
    return next((a for a, pattern in patterns if a in available and re.search(pattern, command)), '')


def answer_simulation_query(pipeline, request, *, decomposed=None, intent=None):
    if request.parameters.get('simulation_mode') is not True:
        return None
    query = request.query
    kind = decomposed.scenario.get('query_kind') if decomposed else None
    semantic = decomposed is not None and decomposed.operations is not None and decomposed.queries is not None
    # Standard and provenance questions continue through the full knowledge path.
    if not semantic and (kind in ('standard_query', 'assessment', 'other') or re.search(r'标准|条款|规范|规程|依据|要求|符合|合规|限值|规定', query)):
        return None
    # The API's structured purpose drives routing. Legacy/offline decomposers
    # without that optional field retain their explicit compatibility path.
    capability = kind == 'device_capability' if kind else bool(re.search(r'哪些(?:操作|动作|指令)|(?:支持|能做|可以做|可用).*?(?:操作|动作|指令)|操作能力', query))
    factual = kind == 'device_status' if kind else bool(re.search(
        r'状态|数据|读数|测量|温升|温度|油温|电流|电压|风速|风向|阵风|湿度|气压|湍流强度|负载率|重合次数|失电计数|故障指示保持|转速|桨距角|振动|载流量|告警|档位|位置|正常|异常|比较|对比',
        query))
    readiness = kind == 'device_readiness'
    if not kind and _SWITCH_FIELDS.search(query):
        factual = True
    operation = kind == 'operation' if kind else bool(re.search(
        r'启动|开启|开动|停止|停机|关闭风机|关闭油泵|分闸|合闸|跳闸|升.*档|降.*档|设定.*档|调到.*档',
        _SWITCH_FIELDS.sub(' ', query)))
    tentative_manual = not semantic and not kind and bool(_manual_numeric_actions(query))
    tentative_catalog = not semantic and not kind and bool(re.search(r'SIM-(?:OW|GFI)-|（IEC61850）|（Modbus）', query, re.I))
    if semantic:
        operation = bool(decomposed.operations)
        capability = any(item['query_kind'] == 'device_capability' for item in decomposed.queries)
        factual = any(item['query_kind'] == 'device_status' for item in decomposed.queries)
        readiness = any(item['query_kind'] == 'device_readiness' for item in decomposed.queries)
    controls_error = request_controls_error(decomposed, query)
    if controls_error or operation and analysis_only_requested(decomposed):
        from .semantic_operations import clarification
        return clarification({'simulation_factual': True, 'candidate_instruction': None},
            controls_error or '本次请求仅限分析，不生成操作指令或计划预览。')
    if not (capability or factual or readiness or operation or tentative_manual or tentative_catalog):
        return None
    runtime = simulation_runtime(pipeline)
    sid = request.parameters.get('simulation_session_id')
    try:
        snapshot = runtime.snapshot(sid) if sid else default_session(pipeline)
    except (KeyError, ValueError):
        return 'uncertain', {'answer': {'text': '模拟会话不存在，请重新选择或创建会话。'},
                             'candidate_instruction': None, 'simulation_factual': True}, [], []
    snapshot = view_snapshot(pipeline, request, snapshot)
    profile = runtime.catalog.scenarios.get(snapshot.get('scenario_id'), {})
    devices = snapshot['devices']
    # Read aliases/capabilities from the catalog, not from a model's invented IDs.
    devices = [{**deepcopy(runtime.catalog.devices[d['device_id']]), **d,
                'actions': deepcopy(runtime.catalog.devices[d['device_id']].get('actions', {}))}
               for d in devices]
    names = [e['name'] for e in decomposed.entities if isinstance(e, dict) and isinstance(e.get('name'), str)] if decomposed else []
    if semantic and (decomposed.operations or operation):
        from .semantic_operations import operation_previews
        return operation_previews(pipeline, request, snapshot, devices, profile, decomposed)
    if semantic:
        from .semantic_operations import clarification, factual_plan_queries, plan_coverage
        from .device_references import with_question_aliases
        devices = with_question_aliases(devices, decomposed)
        reason = plan_coverage(decomposed, query, devices, profile)
        if reason:
            return clarification({'simulation_factual': True, 'candidate_instruction': None}, reason)
        query_results, reason = factual_plan_queries(decomposed, request, snapshot, devices, profile)
        if reason:
            return clarification({'simulation_factual': True, 'candidate_instruction': None}, reason)
        ids = list(dict.fromkeys(device['device_id'] for item in query_results for device in item['devices']))
        if not ids:
            return clarification({'simulation_factual': True, 'candidate_instruction': None}, '请明确要查询的设备。')
    else:
        ids = _targets(query, request.parameters, devices, profile, entity_names=names)
    from .mixed_operation_preview import answer_mixed_operations
    mixed = None if semantic else answer_mixed_operations(pipeline, request, snapshot, devices, decomposed, intent)
    if mixed is not None:
        return mixed
    by_id = {d['device_id']: d for d in devices}
    if tentative_catalog and not (operation or tentative_manual or capability or readiness):
        operation = len(ids) == 1 and bool(_catalog_action(query, by_id.get(ids[0], {})))
        if not operation and not factual:
            return None
    offline_numeric_action = ''
    if tentative_manual:
        matched = [by_id.get(key, {}) for key in ids]
        assignment_target = any(_supports_offline_assignment(item) for item in matched)
        if assignment_target:
            numeric_actions = _manual_numeric_actions(query)
            if len(ids) != 1 or len(numeric_actions) != 1:
                from .semantic_operations import clarification
                return clarification({'simulation_factual': True, 'candidate_instruction': None},
                                      '离线数值调节请明确一台模拟设备和一个动作目标。')
            offline_numeric_action = numeric_actions[0]
        operation = operation or assignment_target
        if not (capability or factual or readiness or operation):
            return None
    unknown = [key for key in ids if key not in by_id]
    base = {'simulation_factual': True, 'simulation_session_id': snapshot['session_id'],
            'context': {'scenario': snapshot.get('scenario_id', 'general')},
            'candidate_instruction': None, 'devices': [],
            'fact_source': 'simulation_snapshot', 'dispatch_allowed': False}
    if unknown:
        base['answer'] = {'text': '该会话未登记以下设备：' + '、'.join(unknown) + '。请核对编号或创建包含该设备的会话。'}
        return 'uncertain', base, [], []
    if not ids:
        base['answer'] = {'text': '请指定要查询的模拟设备。当前会话支持：' + '、'.join(d.get('display_name', d['device_id']) for d in devices)}
        return 'uncertain', base, [], []
    selected = [by_id[key] for key in ids]
    base['devices'] = [{k: deepcopy(d.get(k)) for k in ('device_id', 'display_name', 'device_type', 'protocol', 'state', 'runtime_facts', 'points')}
                       for d in selected]
    model_actions = list(dict.fromkeys(a for a in (decomposed.actions if decomposed else []) if a != 'inspect'))
    restriction = action_request_restriction(query, decomposed)
    if operation and not capability and (restriction or len(model_actions) > 1):
        base['answer'] = {'text': restriction or '当前只支持明确的单项操作，请拆分多步骤请求。'}
        return 'uncertain', base, [], []
    authorized = intent.intent == 'instruction' if intent else not re.search(
        r'禁止|不应|不得|不要|不执行|不启动|不停止|取消|如何|怎么|为什么|能否|是否|可以|能不能|吗', query)
    if operation and not capability and authorized:
        if len(selected) != 1:
            from .multi_device_preview import batch_restriction, build_batch
            reason = batch_restriction(query, request.parameters, selected)
            supplied = request.parameters.get('device_ids')
            if supplied:
                stated = _targets(query, {}, devices, profile)
                if stated and set(stated) != set(supplied):
                    reason = '业务参数的设备列表与正文目标不一致，请核对目标。'
            if reason:
                base['answer'] = {'text': reason}
                return 'uncertain', base, [], []
            batch = build_batch(runtime, snapshot, selected, request, decomposed, model_actions, _action)
            base['simulation_batch'] = batch
            base['answer'] = {'text': f"已识别{len(selected)}台设备：{batch['generated_count']}条模拟指令可预览，"
                f"{batch['blocked_count']}条被阻止。请在“操作建议”中逐台核对并模拟下发；尚未执行。"}
            return ('generated' if batch['generated_count'] else 'uncertain'), base, [], []
        device = selected[0]
        available = runtime.catalog.devices[device['device_id']]['actions']
        understood = [a for a in model_actions if a in available]
        text_action = offline_numeric_action or _action(query, device)
        action = request.parameters.get('action') or (understood[0] if len(understood) == 1 else text_action)
        if text_action and action != text_action:
            base['answer'] = {'text': '问题中的动作与理解结果或业务参数不一致，未生成预览，请明确所需操作。'}
            return 'uncertain', base, [], []
        if not isinstance(action, str) or not action or action not in available:
            base['answer'] = {'text': '该设备未配置所请求的操作，请查看其通用模板中的可用动作。'}
            return 'uncertain', base, [], []
        parameters = request.parameters.get('action_parameters', {})
        template = available[action]
        understanding = decomposed
        if offline_numeric_action and (decomposed is None or decomposed.source == 'raw_text_fallback'):
            parameter = template.get('parameter')
            match = _offline_assignment(query, device, action, parameter)
            if not match:
                base['answer'] = {'text': '离线数值调节只接受明确的单台设备、单个目标及单位。请拆开背景和条件后重试。'}
                return 'uncertain', base, [], []
            # Raw fallback labels all numbers as untyped excerpts; only a complete
            # unambiguous assignment can promote one to a typed target.
            understanding = {'constraints': [{'parameter': parameter, 'operator': '=',
                                              'value': match['value'], 'unit': match['unit']}]}
        restriction = action_request_restriction(query, understanding, instruction_request=True,
            action_parameter=template.get('parameter'),
            action_parameter_aliases=PARAMETER_ALIASES.get(template.get('parameter'), ()))
        if restriction:
            base['answer'] = {'text': restriction}
            return 'uncertain', base, [], []
        parameters, parameter_error = resolve_action_parameters(query, template, parameters, understanding)
        if parameter_error:
            base['answer'] = {'text': parameter_error}
            return 'uncertain', base, [], []
        preview = runtime.preview(snapshot['session_id'], device['device_id'], action, parameters)
        base['simulation_preview'] = preview
        base['candidate_instruction'] = preview.get('candidate')
        base['answer'] = {'text': '已生成模拟操作预览，尚未执行。请在“操作建议”中核对后点击“模拟下发”。' if preview['status'] == 'generated'
                          else '模拟操作暂不可执行：' + str(preview.get('explanation', preview.get('candidate', {}).get('explanation', '条件不满足')))}
        return ('generated' if preview['status'] == 'generated' else 'uncertain'), base, [], []
    base['device_capabilities'] = []
    lines = []
    capabilities_by_id = {}
    for device in selected:
        name = device.get('display_name') or device['device_id']
        state = device.get('state', {})
        facts = device.get('runtime_facts', {})
        if not semantic:
            lines.append(_status_answer([({**device, **_query_labels(runtime.catalog.devices[device['device_id']])}, {**state, **facts})]))
        actions = runtime.catalog.devices[device['device_id']].get('actions', {})
        capabilities = [{'action': key, 'name': item.get('display_name') or ACTION_NAMES.get(key, key),
                         'parameter': item.get('parameter'), 'unit': item.get('unit', ''),
                         'minimum': item.get('minimum'), 'maximum': item.get('maximum'),
                         'condition': item.get('condition', ''), 'template_ref': item.get('template_ref')}
                        for key, item in actions.items()]
        base['device_capabilities'].append({'device_id': device['device_id'], 'actions': capabilities})
        capabilities_by_id[device['device_id']] = capabilities
        if not semantic and (capability or operation):
            lines.append('可用操作：' + ('、'.join(a['name'] for a in capabilities) or '本体仅提供状态和测量查询'))
    if semantic:
        base['query_results'] = query_results
        status_entries = []
        for item in query_results:
            if item['query_kind'] in ('device_capability', 'device_readiness'):
                continue
            for device in item['devices']:
                fields = {**(device.get('state') or {}), **(device.get('runtime_facts') or {})}
                requested = [name.split('.')[-1] for name in item.get('requested_fields', [])]
                if requested:
                    fields = {key: value for key, value in fields.items() if key in requested}
                status_entries.append((device, fields))
        status_written = False
        for item in query_results:
            device = item['devices'][0]
            name = device.get('display_name') or device['device_id']
            if item['query_kind'] == 'device_capability':
                capabilities = capabilities_by_id[device['device_id']]
                lines.append(f'{name}（{device["device_id"]}）可用操作：'
                    + ('、'.join(a['name'] for a in capabilities) or '本体仅提供状态和测量查询'))
            elif item['query_kind'] == 'device_readiness':
                readiness_result = item['readiness']
                labels = {'ready': '已满足', 'blocked': '不满足', 'unknown': '待核验'}
                action_name = device.get('action_labels', {}).get(readiness_result['requested_action']) or ACTION_NAMES.get(readiness_result['requested_action'], readiness_result['requested_action'])
                if readiness_result.get('assumptions'):
                    from .device_readiness import assumption_summary
                    lines.extend(assumption_summary(readiness_result, device))
                    continue
                if readiness_result.get('target_check'):
                    lines.append(name + '：' + readiness_result['target_check']['message'])
                lines.append(f'{name}（{device["device_id"]}）{action_name}前置条件：'
                    + labels[readiness_result['status']])
                lines.append(_readiness_state_summary(device.get('state')))
                if readiness_result.get('reason'):
                    lines.append(readiness_result['reason'])
                for check in readiness_result['checks']:
                    actual = check.get('actual')
                    value = '缺少事实' if actual is None else str(_query_value(check.get('field'), actual))
                    field = check.get('field')
                    label = device.get('field_labels', {}).get(field) or FIELD_NAMES.get(field, field) or check.get('expression', '未解析条件')
                    detail = check['reason']
                    suffix = '' if detail in ('条件满足', '条件不满足', labels[check['status']]) else '；' + detail
                    lines.append(f"{label}：当前{value}，" + labels[check['status']] + suffix)
                scope = '以上为模拟核对结果' if readiness_result.get('target_check') else '以上仅判断当前动作前置条件'
                lines.append(scope + '，不代表检修许可或实际操作授权；未生成控制指令。')
            else:
                if not status_written:
                    lines.append(_status_answer(status_entries))
                    status_written = True
    if not semantic or not any(row.get('readiness', {}).get('assumptions') for row in query_results):
        lines.append('以上为当前模拟状态；整体健康或标准符合性需结合适用依据判断。')
    base['answer'] = {'text': '\n'.join(lines)}
    response_status = 'answered'
    if semantic:
        from .semantic_operations import untraced_text
        remainder = untraced_text(decomposed, query)
        if remainder:
            base.update(coverage_notice={'untraced_text': remainder}, clarification_required=False)
            base['answer']['text'] += '\n已返回识别到的查询结果；以下文字未被查询清单明确覆盖：' + remainder
            response_status = 'partial'
    # Preserve source-based temperature assessment as optional evidence, never a fact gate.
    has_knowledge_task = semantic and any(item['query_kind'] in ('assessment', 'standard_query') for item in decomposed.queries)
    if not semantic and not has_knowledge_task and len(selected) == 1 and selected[0]['device_type'] == 'transformer' and re.search(r'正常|异常|温升', query):
        from .real_clause_assessment import assess_real_clause
        _, assessment, evidence = assess_real_clause(pipeline, request, snapshot=snapshot, device_id=selected[0]['device_id'], decomposed=decomposed)
        if assessment.get('real_clause_evidence'):
            base.update({k: v for k, v in assessment.items() if k not in ('answer', 'context', 'candidate_instruction', 'device_assessment')})
            base['device_assessment'] = assessment['device_assessment']
            base['answer']['text'] += '\n' + assessment['answer']['text']
            return response_status, base, evidence, []
    return response_status, base, [], []
