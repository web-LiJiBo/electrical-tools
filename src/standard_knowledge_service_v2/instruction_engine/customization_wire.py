from copy import deepcopy
import math
from .protocol_messages import build_message, numeric
from .simulation_wire_profiles import _missing_fields
from .configuration_errors import ConfigurationError


def extract_wire(device, action):
    template = device['actions'][action]
    wire = dict(protocol=device['protocol'], communication=deepcopy(device.get('communication', {})),
                command={k: deepcopy(v) for k, v in {**device.get('mapping', {}), **template.get('mapping', {})}.items() if k not in ('host', 'port')},
                feedback={k: deepcopy(v) for k, v in template.get('feedback_mapping', {}).items() if k not in ('host', 'port')})

    if wire['protocol'] == 'Modbus':
        for mapping in (wire['command'], wire['feedback']):
            if 'slave_id' in mapping:
                mapping.pop('unit_id', None)
    return wire


def _validate_feedback_encoding(profile, mapping, section, field, effect, values):
    encoding = mapping.get('value_encoding', {})
    if not isinstance(encoding, dict):
        raise ValueError('反馈value_encoding须为值映射对象。')
    initial = profile.get('initial_state' if section == 'state' else 'runtime_facts', {})
    # IEC test-mode readback uses the original state; normal operation uses the
    # effect, which can differ from the command value (for example open/closed).
    expected = [initial[field]] if field in initial else []
    if isinstance(effect, dict) and 'increment' in effect:
        expected.append(initial[field] + effect['increment'])
    else:
        expected.extend(values if isinstance(effect, dict) else [effect])
    if any(type(value) is bool for value in expected):
        expected.extend((False, True))
    encoded_values = [*encoding.values(), *(encoding.get(str(value), value) for value in expected)]
    for encoded in encoded_values:
        if mapping.get('data_type') == 'bool':
            if type(encoded) is not bool:
                raise ValueError('布尔反馈编码必须为布尔值，不能使用文本或数值替代。')
        else:
            numeric(encoded, mapping.get('data_type'), mapping.get('scale', 1))


def apply_wire(profile, action, wire, *, strict=True):
    if not isinstance(wire, dict) or set(wire) != {'protocol', 'communication', 'command', 'feedback'}:
        raise ValueError('关联必须补齐完整wire通信、写入及独立读回配置。')
    protocol = wire['protocol']
    if protocol not in ('IEC61850', 'Modbus') or any(not isinstance(wire[k], dict) for k in ('communication', 'command', 'feedback')):
        raise ValueError('wire协议或映射格式无效。')
    wire = deepcopy(wire)
    for section in ('command', 'feedback'):
        mapping = wire[section]
        if protocol == 'Modbus' and 'unit_id' in mapping:
            alias = mapping.pop('unit_id')
            if strict and (type(alias) is not int or alias != mapping.get('slave_id', alias)):
                raise ValueError('单元标识 unit_id 与 slave_id 不一致或不是整数，请核对后只保留 slave_id。')
            mapping.setdefault('slave_id', alias)
        for key in ('host', 'port'):
            if strict and key in wire[section] and wire[section][key] != wire['communication'].get(key):
                raise ValueError('映射内通信地址与communication不一致，请只在通信配置中设置host和port。')
            wire[section].pop(key, None)
    profile['mapping'] = {k: v for k, v in profile.get('mapping', {}).items() if k not in ('host', 'port')}
    # A prior expanded catalog may retain endpoint copies on observation points.
    for point in profile.get('points', {}).values():
        if isinstance(point, dict):
            point.pop('host', None)
            point.pop('port', None)
    for existing_action in profile.get('actions', {}).values():
        for mapping_key in ('mapping', 'feedback_mapping'):
            for endpoint_key in ('host', 'port'):
                existing_action.get(mapping_key, {}).pop(endpoint_key, None)
    profile['protocol'] = protocol
    if protocol == 'Modbus':
        profile['mapping'] = {'slave_id': wire['command'].get('slave_id')}
    profile['communication'] = {**deepcopy(wire['communication']), 'simulation_only': True}
    template = profile['actions'][action]
    effects = template['simulation_effects']
    # Use the original template's readback, never the submitted mapping. A
    # recording can update a measurement and a secondary state flag together.
    section, _, field = template.get('feedback_mapping', {}).get('field', '').partition('.')
    if field not in effects.get(section, {}):
        section = 'state' if effects.get('state') else 'runtime_facts'
        field = next(iter(effects[section]))
    metadata = profile.get('state_fields' if section == 'state' else 'runtime_fact_fields', {}).get(field, {})
    # A fixed boolean pulse may have a numeric result (e.g. an event counter).
    pulse = type(template.get('value')) is bool and metadata.get('type') in ('integer', 'number')
    unit = template.get('unit', '')
    units = {'command': unit, 'feedback': metadata.get('unit', unit) if pulse else unit}
    for part, expected_unit in units.items():
        if strict and 'unit' in wire[part] and wire[part]['unit'] != expected_unit:
            message = ('报文映射工程单位必须与指令单位一致。' if part == 'command'
                       else '读回报文工程单位必须与对应的反馈字段一致。')
            raise ConfigurationError(message, path=(part, 'unit'),
                                     code='wire_unit_mismatch', field_label=('写入报文' if part == 'command' else '读回报文') + ' → 工程单位',
                                     current=wire[part]['unit'], expected=expected_unit)
    template['mapping'] = deepcopy(wire['command'])
    template['feedback_mapping'] = deepcopy(wire['feedback'])
    template['mapping'].setdefault('unit', template.get('unit', ''))
    template['feedback_mapping'].setdefault('unit', units['feedback'])
    missing = _missing_fields(wire['command'], protocol, command=True)
    missing += ['feedback.' + k for k in _missing_fields(wire['feedback'], protocol, command=False)]
    if strict and missing:
        raise ConfigurationError('报文配置不完整：' + '、'.join(missing), code='wire_incomplete',
                                 field_label='模拟报文必填字段', missing_fields=missing)
    if strict and protocol == 'IEC61850':
        if wire['command'].get('service') != 'Operate':
            raise ValueError('IEC写入service须为Operate，实际通过MMS Write发送Oper控制。')
        if wire['feedback'].get('service', 'Read') != 'Read':
            raise ValueError('IEC读回service须为Read，与实际MMS读取服务一致。')
        for mapping in (wire['command'], wire['feedback']):
            if any(not isinstance(mapping.get(key), str) for key in ('object_reference', 'domain_id', 'item_id')):
                raise ValueError('IEC点位标识须为文本。')
            domain, separator, reference = mapping['object_reference'].partition('/')
            parts, path = mapping['item_id'].split('$'), reference.split('.')
            if (not separator or domain != mapping['domain_id'] or len(parts) < 3
                    or len(path) < 2 or not all(path) or parts[0] != path[0]
                    or parts[2:2 + len(path) - 1] != path[1:]):
                raise ValueError('IEC点位标识不一致：对象引用须与MMS域及变量标识指向同一对象。')
    template['wire_profile_missing_fields'] = missing
    if strict and wire['feedback'].get('field') != f'{section}.{field}':
        raise ConfigurationError('读回映射field必须对应动作结果字段。', path=('feedback', 'field'),
                                 field_label='读回报文 → 反馈字段', current=wire['feedback'].get('field'), expected=f'{section}.{field}')
    if strict and any(wire[k].get('protocol', protocol) != protocol for k in ('command', 'feedback')):
        raise ValueError('写入及读回协议必须与设备协议一致。')
    if strict:
        command, feedback = wire['command'], wire['feedback']
        result_type = metadata.get('type')
        effect = effects[section][field]
        boolean_result = result_type == 'boolean' or type(effect) is bool
        numeric_result = result_type in ('integer', 'number') or isinstance(effect, dict) and 'from_parameter' in effect
        if boolean_result and any(mapping.get('data_type') != 'bool' for mapping in (command, feedback)):
            raise ValueError('布尔结果必须使用bool写入和读回类型，不能隐式转换数值反馈。')
        if pulse and command.get('data_type') != 'bool':
            raise ValueError('固定布尔脉冲必须使用bool写入类型。')
        numeric_points = (feedback,) if pulse else (command, feedback)
        if numeric_result and any(mapping.get('data_type') not in ('uint16', 'int16', 'uint32', 'int32', 'float32') for mapping in numeric_points):
            raise ValueError('数值结果必须使用支持的数值写入和读回类型。')
        if protocol == 'Modbus':
            if command.get('slave_id') != feedback.get('slave_id'):
                raise ValueError('写入与读回必须使用同一设备单元标识slave_id。')
            for label, mapping in (('写入', command), ('读回', feedback)):
                if any(mapping.get(key) not in ('big', 'little') for key in ('byte_order', 'word_order')):
                    raise ValueError(f'{label}字节序和字序只能为big或little。')
                scale = mapping.get('scale')
                if type(scale) not in (int, float) or not math.isfinite(scale) or not 0 < scale <= 1e12:
                    raise ValueError(f'{label}倍率须为有限正数且不超过1e12。')
                if mapping.get('data_type') == 'bool' and scale != 1:
                    raise ValueError(f'{label}布尔类型倍率须为1。')
        values = [template['value']] if 'value' in template else [template['minimum'], template['maximum']]
        try:
            _validate_feedback_encoding(profile, feedback, section, field, effect, values)
            for value in values:
                candidate = dict(protocol=protocol, target=profile['device_id'], payload=dict(engineering_value=value, unit=template.get('unit', '')))
                build_message(candidate, profile, action, {})
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f'完整报文编码校验失败：{exc}') from exc
    # Stable per-device/action point identities prevent a shared feedback point
    # from silently overriding an independent mapping during catalog adaptation.
    command_name, feedback_name = f'{action}_command', f'{action}_feedback'
    template['command_point'], template['feedback_point'] = command_name, feedback_name
    template['feedback_mapping']['point'] = feedback_name
    points = profile.setdefault('points', {})
    points[command_name] = {**deepcopy(template['mapping']), 'protocol': protocol, 'direction': 'write', 'unit': template.get('unit', '')}
    points[feedback_name] = deepcopy(template['feedback_mapping'])
