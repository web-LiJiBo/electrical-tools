"""Normalized local device/instruction bindings and transactional publication."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from . import manual_device_config as manual
from .customization_wire import extract_wire, apply_wire
from .device_import import _encode, _replace, _identity
from .simulation import DEFAULT_PROFILES, SimulationInstructionService
from .simulation_catalog import SimulationCatalog
from .device_names import DeviceNameRegistry, DeviceNameCollision
from .configuration_errors import ConfigurationError, configuration_context, error_details

CUSTOM_PATH = DEFAULT_PROFILES.parents[1] / 'data' / 'simulation' / 'customization.json'
EMPTY = {'devices': [], 'instructions': [], 'bindings': []}
MAX_SIZE = 1024 * 1024


def _read():
    path = Path(CUSTOM_PATH)
    if not path.exists():
        return deepcopy(EMPTY)
    content = path.read_bytes()
    if len(content) > MAX_SIZE:
        raise ValueError('自定义配置文件过大，未覆盖原文件。')
    data = json.loads(content)
    if (not isinstance(data, dict) or data.get('schema_version') != 1
            or data.get('simulation_only') is not True or not isinstance(data.get('state'), dict)):
        raise ValueError('自定义配置文件结构无效，未覆盖原文件。')
    return data['state']


def _base():
    from .device_import import load_imported
    from .template_editor import load_custom
    service = SimulationInstructionService()
    load_imported(service)
    load_custom(service, strict=False)
    if getattr(service, 'import_load_error', ''):
        raise ValueError(service.import_load_error)
    return service


def device_fields(device):
    fields = []
    for section, values, metadata in [('state', 'initial_state', 'state_fields'),
                                      ('runtime_facts', 'runtime_facts', 'runtime_fact_fields')]:
        for key, value in device.get(values, {}).items():
            spec = device.get(metadata, {}).get(key, {})
            kind = spec.get('type') or ('boolean' if type(value) is bool else 'integer' if type(value) is int else 'number' if type(value) is float else 'enum')
            fields.append(dict(key=key, label=spec.get('display_name', key), section=section,
                               type=kind, unit=spec.get('unit', '') or '', value=value))
    return fields


def _compile(device, actions, definitions=None, device_types=None):
    return manual.compile_device(dict(device, template_id='manual_iec61850', actions=actions), definitions=definitions, device_types=device_types)


def _catalog_types(catalog):
    labels = {'pole_controller':'换流阀', 'battery_pcs':'储能变流器', 'inverter':'逆变器',
              'transformer':'变压器', 'breaker':'断路器', 'disconnector':'隔离开关',
              'earthing_switch':'接地开关', 'oil_pump':'油泵', 'tap_changer':'有载调压装置',
              'capacitor_bank':'电容器组', 'ventilation':'通风装置'}
    types = {}
    for device in catalog.devices.values():
        kind = device['device_type']
        template = catalog.device_templates.get(device.get('device_template_ref'), {})
        types[kind] = (device.get('device_type_name') or labels.get(kind) or manual.DEVICE_TYPES.get(kind)
                       or template.get('display_name') or kind)
    return types


def _device_scenario(device):
    # Effective business ownership takes precedence over a legacy seed scenario.
    scenario = device.get('business_scenario') or device.get('scenario')
    if not isinstance(scenario, str) or not scenario:
        raise ValueError(f"{device.get('device_id', '')}：设备缺少明确的所属业务场景。")
    return scenario


def _presets(catalog):
    result = []
    for key, device in catalog.devices.items():
        if device.get('source') == 'customization':
            continue
        kind = device['device_type']
        if kind not in manual.DEVICE_TYPES:
            continue
        fields = device_fields(device)
        specs = {f['key']: f for f in fields}
        for name, action in device['actions'].items():
            if name not in manual.ACTIONS[kind]:
                continue
            try:
                effects = action['simulation_effects']
                section = 'state' if effects.get('state') else 'runtime_facts'
                field = next(iter(effects[section]))
                conditions = []
                expressions = [action['condition']]
                for rule in action.get('constraints', []):
                    if rule.get('role') != 'precondition':
                        raise ValueError('不支持复用的联锁')
                    expressions.append(f"{rule['parameter']} {rule['operator']} {rule['value']}")
                for expression in expressions:
                    match = re.fullmatch(r'([a-z][a-z0-9_]*)\s*(==|!=|<=|>=|<|>)\s*(.+)', expression.strip())
                    if not match:
                        raise ValueError('复杂条件保留原目录查看')
                    f, op, value = match.groups()
                    spec = specs[f]
                    if spec['type'] == 'boolean':
                        if value.lower() not in ('true', 'false', '0', '1'):
                            raise ValueError('条件值无效')
                        wanted = value.lower() in ('true', '1')
                    elif spec['type'] == 'integer':
                        wanted = int(value)
                    else:
                        wanted = float(value)
                    conditions.append(dict(field=f, operator=op, value=wanted))
                needed = {field, *(r['field'] for r in conditions)}
                required = [deepcopy(f) for f in fields if f['key'] in needed]
                row = dict(action=name, result_field=field, minimum=action.get('minimum'), maximum=action.get('maximum'), conditions=conditions)
                _compile(dict(device_id=key, display_name=device['display_name'], scenario_id=_device_scenario(device), device_type=kind, fields=required), [row])
                result.append(dict(instruction_id=f'PRESET:{key}:{name}', display_name=f"{device['display_name']} · {manual.ACTIONS[kind][name]}",
                    device_type=kind, fields=required, action=row, readonly=True, source_device_id=key, wire=extract_wire(device, name)))
            except (KeyError, TypeError, ValueError, StopIteration):
                continue
    return result


def _revision(state, catalog):
    # Include legacy imports/templates: an editor cannot confirm against stale references.
    return hashlib.sha256(_encode([state, catalog.devices])).hexdigest()


def snapshot(session, runtime):
    with session.lock:
        state = _read()
        base = SimulationCatalog(legacy_service=_base())
        devices = []
        for key, device in runtime.catalog.devices.items():
            devices.append(dict(deepcopy(device), scenario_id=_device_scenario(device),
                                fields=device_fields(device), readonly=key not in {d['device_id'] for d in state['devices']}))
        return dict(state=deepcopy(state), base_revision=_revision(state, base), devices=devices,
                    instructions=[*deepcopy(state['instructions']), *_presets(base)], options={**manual.options(state.get('definitions'), device_types=_catalog_types(base)), 'wire_presets': [dict(device_id=k, action=a, wire=extract_wire(d, a)) for k, d in base.devices.items() for a in d['actions']], 'wire_schema': {'protocols': ['IEC61850', 'Modbus'], 'sections': ['communication', 'command', 'feedback']}},
                    load_error=getattr(session.service, 'customization_load_error', ''), load_warning=getattr(session.service, 'customization_load_warning', ''), incomplete_bindings=[deepcopy(r) for r in state['bindings'] if 'wire' not in r])


def _keys(row, expected, message):
    if not isinstance(row, dict) or set(row) != set(expected.split()):
        raise ValueError(message)


def _prepare(state, previous, *, base_service=None, strict=True):
    if not isinstance(state, dict) or set(state) - {*EMPTY, 'definitions'} or not set(EMPTY) <= set(state):
        raise ValueError('配置须包含devices、instructions、bindings，可附带definitions。')
    from .custom_definitions import normalize
    definitions = normalize(state.get('definitions'))
    previous_definitions = normalize(previous.get('definitions'))
    used_units = {f['unit'] for row in [*previous['devices'], *previous['instructions']] for f in row['fields']}
    for _ in previous_definitions['units']:
        used_units.update(row['base_unit'] for row in previous_definitions['units'] if row['symbol'] in used_units and row['base_unit'])
    new_units = {row['symbol']: row for row in definitions['units']}
    for row in previous_definitions['units']:
        if row['symbol'] in used_units and new_units.get(row['symbol']) != row:
            raise ValueError('已使用单位的换算定义不能直接改变或删除，请先迁移相关字段。')
    if any(not isinstance(state[k], list) or len(state[k]) > 500 for k in EMPTY):
        raise ValueError('每类配置必须是最多500条的数组。')
    # Legacy template publication supplies its prospective, old-only service:
    # rebuilding from disk here would discard that not-yet-published template.
    service = deepcopy(base_service) if base_service is not None else _base()
    base = SimulationCatalog(legacy_service=service)
    device_types = _catalog_types(base)
    presets = {r['instruction_id']: r for r in _presets(base)}
    custom, instructions, bound = {}, {}, {}
    wires, field_additions = {}, {}
    previous_instructions = {row['instruction_id']: row for row in previous['instructions']}
    published_fields = {(device['device_id'], f['key']): f
                        for device in previous['devices'] for f in device['fields']}
    previous_fields = {(binding['device_id'], field['key']): field for binding in previous['bindings']
                       for field in previous_instructions.get(binding['instruction_id'], {}).get('fields', [])}
    used_instructions = set()
    names = DeviceNameRegistry(base.devices.values())
    for device_index, row in enumerate(state['devices']):
        with configuration_context(path=('devices', device_index), entity_type='device', device_id=row.get('device_id') if isinstance(row, dict) else None):
            _keys(row, 'device_id display_name scenario_id device_type fields' + (' aliases' if isinstance(row, dict) and 'aliases' in row else ''), '设备字段不完整或含未知字段。')
            key, name = row['device_id'], row['display_name']
            if (not isinstance(key, str) or len(key) > 48 or not re.fullmatch(r'SIM-[A-Z0-9]+(?:-[A-Z0-9]+)*', key)
                    or key in custom or key in base.devices):
                raise ConfigurationError('新设备编号必须唯一，以SIM-开头，最多48个大写字母、数字或连字符。',
                                         path=('device_id',), code='device_id_invalid', field_label='设备编号', current=key)
            if (not isinstance(name, str) or not 2 <= len(name) <= 40 or name != name.strip()
                    or any(ord(c) < 32 for c in name) or _identity(name).startswith('sim-')):
                raise ConfigurationError('设备名称须为2至40字符且不能与已有设备或别名重复。',
                                         path=('display_name',), field_label='设备名称', current=name)
            names.check(key, key)
            names.check(name, key)
            names.add(dict(device_id=key, display_name=name))
            aliases = row.get('aliases', [])
            if not isinstance(aliases, list) or len(aliases) > 20:
                raise ValueError('设备别名须为最多20项的文本数组。')
            literal_aliases = {''.join(name.split()).casefold()}
            for alias in aliases:
                if (not isinstance(alias, str) or not 2 <= len(alias) <= 40 or alias != alias.strip()
                        or any(ord(c) < 32 for c in alias) or _identity(alias).startswith('sim-')):
                    raise ValueError('设备别名无效或与已有编号、名称、别名重复。')
                names.check(alias, key)
                spelling = ''.join(alias.split()).casefold()
                if spelling in literal_aliases:
                    raise ValueError('设备别名与本设备名称或已填写别名重复，请保留一次。')
                literal_aliases.add(spelling)
                names.add(dict(device_id=key, display_name=name, aliases=[alias]))
            custom[key] = row
    for instruction_index, row in enumerate(state['instructions']):
        with configuration_context(path=('instructions', instruction_index), entity_type='instruction', instruction_id=row.get('instruction_id') if isinstance(row, dict) else None, action=row.get('action', {}).get('action') if isinstance(row, dict) and isinstance(row.get('action'), dict) else None):
            _keys(row, 'instruction_id display_name device_type fields action', '指令字段不完整或含未知字段。')
            key = row['instruction_id']
            if (not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}', key)
                    or key.startswith('PRESET:') or key in instructions):
                raise ConfigurationError('指令编号须唯一，不能使用PRESET:保留前缀。',
                                         path=('instruction_id',), field_label='指令编号', current=key)
            if not isinstance(row['display_name'], str) or not 1 <= len(row['display_name'].strip()) <= 80:
                raise ValueError('请填写有效的指令名称。')
            _compile(dict(device_id='SIM-VALIDATE', display_name='校验设备', scenario_id='substation_maintenance',
                          device_type=row['device_type'], fields=row['fields']), [row['action']], definitions, device_types)
            instructions[key] = row
    library = {**presets, **instructions}
    seen = set()
    for binding_index, row in enumerate(state['bindings']):
        with configuration_context(path=('bindings', binding_index), entity_type='binding', device_id=row.get('device_id') if isinstance(row, dict) else None, instruction_id=row.get('instruction_id') if isinstance(row, dict) else None):
            if not isinstance(row, dict) or set(row) not in ({'device_id', 'instruction_id'}, {'device_id', 'instruction_id', 'wire'}):
                raise ValueError('关联须包含device_id、instruction_id和wire。')
            key, identifier = row['device_id'], row['instruction_id']
            if not isinstance(key, str) or not isinstance(identifier, str) or key not in custom and key not in base.devices or identifier not in library:
                raise ValueError('关联引用了不存在的设备或指令。')
            instruction = library[identifier]
            action = instruction['action']
            identity = (key, action['action'])
            if identity in seen:
                raise ValueError('同一设备同一动作不能关联多个指令或重复关联。')
            seen.add(identity)
            target = custom.get(key) or base.devices[key]
            if target['device_type'] != instruction['device_type']:
                raise ValueError(f'{key}：设备类型与指令不兼容。')
            fields = target['fields'] if key in custom else device_fields(target)
            specs = {f['key']: f for f in fields}
            required = {action['result_field'], *(r['field'] for r in action['conditions'])}
            declared = {f['key']: f for f in instruction['fields']}
            if key in base.devices:
                for field, spec in declared.items():
                    if field not in specs:
                        old = previous_fields.get((key, field))
                        if old and any(old[part] != spec[part] for part in ('section', 'type', 'unit')):
                            raise ValueError(f'{key}：已补充字段{field}的分区、类型或单位不能直接改变。')
                        prior = field_additions.setdefault(key, {}).get(field)
                        if prior and any(prior[part] != spec[part] for part in ('section', 'type', 'unit', 'value')):
                            raise ValueError(f'{key}：新增字段{field}的定义或默认值冲突。')
                        field_additions[key][field] = deepcopy(spec)
                        specs[field] = spec
                    elif any(specs[field][part] != spec[part] for part in ('section', 'type', 'unit')):
                        raise ValueError(f'{key}：不能改变已有字段{field}的分区、类型或单位。')
            for field in sorted(required):
                old = published_fields.get((key, field))
                if old and field in specs and field in declared:
                    for part in ('section', 'type', 'unit'):
                        if specs[field][part] != old[part] and specs[field][part] != declared[field][part]:
                            device_index = next(i for i, d in enumerate(state['devices']) if d['device_id'] == key)
                            field_index = next(i for i, f in enumerate(fields) if f['key'] == field)
                            raise ConfigurationError(
                                f'{key}：字段 {field} 的分区、类型或单位与指令不兼容。',
                                path=('devices', device_index, 'fields', field_index, part),
                                entity_type='device', current=specs[field][part], expected=declared[field][part])
                if field not in specs or field not in declared or any(specs[field][part] != declared[field][part] for part in ('section', 'type', 'unit')):
                    raise ValueError(f'{key}：字段 {field} 的分区、类型或单位与指令不兼容。')
            wire = row.get('wire')
            if wire is None and identifier in presets and presets[identifier]['source_device_id'] == key:
                wire = presets[identifier]['wire']
            if strict and wire is None:
                raise ConfigurationError(f'{key}：指令须同时配置完整通信、写入及读回报文。',
                                         path=('wire',), code='wire_missing', field_label='模拟报文')
            if wire is not None:
                if not isinstance(wire, dict):
                    raise ValueError('wire必须为完整对象。')
                # An unchanged legacy binding must keep its original encoded address.
                if strict and wire.get('protocol') == 'Modbus' and row in previous['bindings']:
                    wire = deepcopy(wire)
                    for section in ('command', 'feedback'):
                        mapping = wire.get(section)
                        if isinstance(mapping, dict) and 'slave_id' in mapping:
                            mapping.pop('unit_id', None)
                prior_protocols = {r['wire']['protocol'] for r in previous['bindings'] if r['device_id'] == key and isinstance(r.get('wire'), dict) and 'protocol' in r['wire']}
                if strict and prior_protocols and wire.get('protocol') not in prior_protocols:
                    raise ValueError(f'{key}：已发布设备不能更换协议。')
                if key in base.devices and wire.get('protocol') != base.devices[key]['protocol']:
                    raise ValueError(f'{key}：已有设备不能更换协议。')
                for prior in wires.get(key, {}).values():
                    if prior is not None and (prior.get('protocol') != wire.get('protocol') or prior.get('communication') != wire.get('communication')):
                        raise ValueError(f'{key}：各动作必须共用相同协议及通信配置。')
            wires.setdefault(key, {})[action['action']] = wire
            used_instructions.add(identifier)
            bound.setdefault(key, []).append(action)
    if strict and instructions.keys() - used_instructions:
        raise ValueError('自定义指令至少关联一个设备并补齐完整报文。')
    overlays = {}
    for key in custom.keys() | bound.keys():
        location = next((i for i, device in enumerate(state['devices']) if device['device_id'] == key), None)
        path = ('devices', location) if location is not None else ()
        with configuration_context(path=path, entity_type='device', device_id=key):
            row = custom.get(key)
            target = base.devices.get(key)
            if row is None:
                fields = [*device_fields(target), *field_additions.get(key, {}).values()]
                if len(fields) > 30:
                    raise ValueError(f'{key}：补充后的字段不能超过30项。')
                required = {a['result_field'] for a in bound.get(key, [])} | {r['field'] for a in bound.get(key, []) for r in a['conditions']}
                row = dict(device_id=key, display_name=target['display_name'], scenario_id=_device_scenario(target),
                           device_type=target['device_type'], fields=[f for f in fields if f['key'] in required])
            actions = bound.get(key, [])
            if not actions:
                raise ValueError(f'{key}：新设备至少关联一个指令。')
            compiled = _compile(row, actions, definitions, device_types)
            for action_name, wire in wires.get(key, {}).items():
                if wire is not None:
                    location = next((i for i, binding in enumerate(state['bindings'])
                                     if binding['device_id'] == key and library[binding['instruction_id']]['action']['action'] == action_name), None)
                    identifier = state['bindings'][location]['instruction_id'] if location is not None else None
                    with configuration_context(path=('bindings', location, 'wire') if location is not None else (),
                                               entity_type='binding', device_id=key, instruction_id=identifier, action=action_name):
                        apply_wire(compiled, action_name, wire, strict=strict)
                else:
                    compiled['actions'][action_name]['wire_profile_missing_fields'] = ['legacy_wire_configuration']
            if target is None:
                compiled['source'] = 'customization'
                service.devices[key] = compiled
                service.states[key] = deepcopy(compiled['initial_state'])
            else:
                device = deepcopy(target)
                for field in field_additions.get(key, {}).values():
                    section = 'initial_state' if field['section'] == 'state' else 'runtime_facts'
                    metadata = 'state_fields' if field['section'] == 'state' else 'runtime_fact_fields'
                    device.setdefault(section, {})[field['key']] = deepcopy(field['value'])
                    device.setdefault(metadata, {})[field['key']] = dict(display_name=field['label'], type=field['type'], unit=field['unit'])
                for action_name, generated in compiled['actions'].items():
                    original = target['actions'].get(action_name)
                    if original:
                        if generated.get('custom_action'):
                            raise ValueError(f'{key}：该动作编号已被现有设备使用，请为新增动作填写独立编号。')
                        original_effects = original.get('simulation_effects', {})
                        result = next(r['result_field'] for r in actions if r['action'] == action_name)
                        section = next(f['section'] for f in row['fields'] if f['key'] == result)
                        if result not in original_effects.get(section, {}):
                            raise ValueError(f'{key}：修改已有动作不能改变结果字段，以保留原协议反馈。')
                        merged = deepcopy(original)
                        for field in ('condition', 'constraints', 'minimum', 'maximum'):
                            if field in generated:
                                merged[field] = deepcopy(generated[field])
                        device['actions'][action_name] = merged
                    else:
                        device['actions'][action_name] = generated
                    wire = wires.get(key, {}).get(action_name)
                    if wire is not None:
                        apply_wire(device, action_name, wire, strict=strict)
                overlays[key] = device
                if key in service.devices:
                    service.devices[key] = deepcopy(device)
                    for field, value in device.get('initial_state', {}).items():
                        service.states[key].setdefault(field, deepcopy(value))
    service.customization_overrides = overlays
    catalog = SimulationCatalog(legacy_service=service)
    return service, catalog, sorted(custom.keys() | bound.keys())


def load_customization(service):
    """Load after both legacy files; quarantine a bad file as a complete unit."""
    try:
        state = _read()
        if state == EMPTY:
            return
        staged, _, _ = _prepare(state, deepcopy(EMPTY), base_service=service, strict=False)
        service.devices, service.states = staged.devices, staged.states
        service.customization_overrides = staged.customization_overrides
        service.customization_load_error = ''
        service.customization_load_warning = ('旧配置缺少报文，请补齐后重新发布。' if any('wire' not in r for r in state['bindings']) else '')
    except DeviceNameCollision as exc:
        service.customization_load_error = ''
        service.customization_load_warning = f'历史自定义配置存在名称冲突，暂未加载；请在自定义页面改名并重新校验保存：{exc}'
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
        service.customization_load_error = f'自定义配置未加载：{exc}'


def _communication_changes(before, after):
    def normalized(device):
        value = deepcopy(device.get('communication', {}))
        for key in ('simulation_only', 'profile_id'):
            value.pop(key, None)
        value['host'] = str(value.get('host', '')).strip().casefold()
        value.setdefault('port', 502 if device['protocol'] == 'Modbus' else 102)
        return value
    changes = []
    # Removing the last overlay also restores the original endpoint.
    for key in sorted(before.devices.keys() & after.devices.keys()):
        old, new = normalized(before.devices[key]), normalized(after.devices[key])
        if old != new:
            changes.append(dict(device_id=key, before=old, after=new,
                                affected_actions=sorted(after.devices[key]['actions']),
                                affected_action_names=[row.get('display_name', action) for action, row in sorted(after.devices[key]['actions'].items())]))
    return changes


def _field_additions(before, after, affected):
    changes = []
    for key in affected:
        if key not in before.devices:
            continue
        known = {field['key'] for field in device_fields(before.devices[key])}
        added = [field for field in device_fields(after.devices[key]) if field['key'] not in known]
        if added:
            changes.append(dict(device_id=key, fields=added))
    return changes


def _device_changes(previous, state, catalog):
    """Only published custom identities may be retired or migrated here."""
    labels = manual.options(state.get('definitions'), device_types=_catalog_types(catalog))
    current = {d['device_id']: d for d in state['devices']}
    changes = []
    for old in previous['devices']:
        key = old['device_id']
        new = current.get(key)
        reasons = []
        if new is None:
            reasons.append('删除设备及其报文关联')
        else:
            for field, label in [('scenario_id', '所属场景'), ('device_type', '设备类型')]:
                if old[field] != new[field]:
                    names = labels['scenarios' if field == 'scenario_id' else 'device_types']
                    reasons.append(f"{label}由 {names.get(old[field], old[field])} 改为 {names.get(new[field], new[field])}")
            fields = {f['key']: f for f in new['fields']}
            for f in old['fields']:
                target = fields.get(f['key'])
                if not target:
                    reasons.append(f"移除字段 {f['label']}")
                elif any(f[k] != target[k] for k in ('section', 'type', 'unit')):
                    reasons.append(f"变更字段 {f['label']} 的分区、类型或单位")
        if reasons:
            changes.append(dict(device_id=key, display_name=old['display_name'],
                                removed=new is None, reasons=reasons))
    return changes


def process(session, runtime, payload, *, publish=False):
    with session.lock:
        try:
            previous = _read()
            base = SimulationCatalog(legacy_service=_base())
            baseline = _revision(previous, base)
            if payload.get('base_revision') != baseline:
                raise ValueError('配置已变化，请重新加载后校验；未覆盖现有数据。')
            state = deepcopy(payload.get('state'))
            content = _encode(dict(schema_version=1, simulation_only=True, state=state))
            if len(content) > MAX_SIZE:
                raise ValueError('自定义配置超过文件大小限制（合并后最多1MiB），请拆分或清理草稿。')
            staged, catalog, affected = _prepare(state, previous)
            device_changes = _device_changes(previous, state, catalog)
            reset_ids = {row['device_id'] for row in device_changes}
            communication_changes = _communication_changes(runtime.catalog, catalog)
            affected = sorted(set(affected) | {row['device_id'] for row in communication_changes})
            token = hashlib.sha256(_encode([baseline, state, catalog.devices])).hexdigest()
            result = dict(status='validated', revision=token, affected_devices=sorted(set(affected) | reset_ids), device_changes=device_changes,
                          communication_changes=communication_changes, field_additions=_field_additions(runtime.catalog, catalog, affected), errors=[])
            if not publish:
                return result
            if payload.get('revision') != token:
                raise ValueError('发布确认已失效，请重新校验当前配置。')
            if reset_ids and payload.get('device_change_confirmations') != sorted(reset_ids):
                raise ValueError('请核对设备删除、场景或字段变更，并确认重新初始化模拟状态。')
            confirmations = payload.get('communication_confirmations', [])
            if (not isinstance(confirmations, list) or any(not isinstance(key, str) for key in confirmations)
                    or {row['device_id'] for row in communication_changes} - set(confirmations)):
                raise ValueError('通信配置变化会影响整台设备，请核对受影响动作并确认通信变更后再保存。')
            if state == previous:
                return dict(result, status='published', changed=False, requires_reanalysis=False,
                            configuration_revision=runtime.configuration_revision, base_revision=baseline)
            path = Path(CUSTOM_PATH)
            old = path.read_bytes() if path.exists() else None
            content = _encode(dict(schema_version=1, simulation_only=True, state=state))
            if len(content) > MAX_SIZE:
                raise ValueError('自定义配置超过文件大小限制。')
            # Keep compatible live values. Re-seed migrated profiles from the validated defaults.
            for key in (staged.states.keys() & session.service.states.keys()) - reset_ids:
                staged.states[key].update(deepcopy(session.service.states[key]))
            facts = {key: {**deepcopy(device.get('runtime_facts', {})), **deepcopy({} if key in reset_ids else session.facts.get(key, {}))}
                     for key, device in staged.devices.items()}
            _replace(path, content)
            try:
                if reset_ids:
                    runtime.refresh_catalog(catalog, reset_sessions=True)
                else:
                    runtime.refresh_catalog(catalog)
            except Exception as exc:
                if old is None:
                    path.unlink(missing_ok=True)
                else:
                    _replace(path, old)
                raise ValueError(f'运行目录刷新失败，已回滚：{exc}') from exc
            session.service.devices, session.service.states = staged.devices, staged.states
            session.service.customization_overrides = staged.customization_overrides
            session.service.customization_load_error = ''
            session.service.customization_load_warning = ''
            session.facts = facts
            return dict(result, status='published', changed=True, base_revision=_revision(state, base))
        except (OSError, ValueError, TypeError, KeyError, RecursionError, RuntimeError) as exc:
            return dict(status='invalid', errors=[error_details(exc)], affected_devices=[])
