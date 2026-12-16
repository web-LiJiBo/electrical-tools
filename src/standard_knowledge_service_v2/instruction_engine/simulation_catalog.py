"""Reusable simulation templates, instance points and scenario seed configuration.

This catalog never owns live state or performs communication. Legacy profiles are
copied through an adapter so local/custom actions keep their original contracts.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path

from .simulation import DEFAULT_PROFILES, SimulationInstructionService
from .point_usage import modbus_space, validate_device_points


CONFIG_ROOT = DEFAULT_PROFILES.parent


def _modbus_range(point):
    width = 2 if point.get('data_type') in ('int32', 'uint32', 'float32') else 1
    address = point['address']
    if address + width > 65536:
        raise ValueError('模拟Modbus点位占用范围越界')
    return range(address, address + width)


ACTION_LABELS = {
    'start': '启动', 'stop': '停止', 'trip': '分闸', 'close': '合闸',
    'open': '分闸', 'raise': '升一档', 'lower': '降一档', 'set_tap': '设定档位',
    'alarm': '发出模拟告警', 'runback_power': '功率回降', 'limit_power': '设定功率上限',
    'adjust_active_power': '调整有功功率', 'adjust_reactive_power': '调整无功功率',
    'regulate_voltage': '调整电压',
}


class SimulationCatalog:
    """Expand four independent configuration layers into encoder-compatible devices."""

    def __init__(self, legacy_service: SimulationInstructionService | None = None,
                 config_dir: str | Path | None = None) -> None:
        root = Path(config_dir) if config_dir is not None else CONFIG_ROOT
        self.device_templates = self._load(root, 'device_templates', 'template_id')
        self.action_templates = self._load(root, 'action_templates', 'template_id')
        self.scenarios = self._load(root, 'scenario_profiles', 'scenario_id')
        instances = self._load(root, 'device_instances', 'device_id')
        self.devices = deepcopy((legacy_service or SimulationInstructionService()).devices)
        for device in self.devices.values():
            self._adapt_legacy(device)
        for identifier, instance in instances.items():
            if identifier in self.devices:
                raise ValueError(f'显式实例与兼容设备ID冲突: {identifier}')
            self.devices[identifier] = self._expand_instance(instance)
        # Custom bindings reference effective existing instances without
        # registering duplicates of explicit instances or copying their points.
        for identifier, device in getattr(legacy_service, 'customization_overrides', {}).items():
            if identifier not in self.devices:
                raise ValueError(f'自定义关联引用未知设备: {identifier}')
            expanded = deepcopy(device)
            self._adapt_legacy(expanded)
            self.devices[identifier] = expanded
        self._business_profiles(instances)
        from .simulation_wire_profiles import apply_simulation_protocol_profiles
        self.wire_profile_diagnostics = apply_simulation_protocol_profiles(self.devices)
        self._validate()

    def _business_profiles(self, explicit_instances):
        """Business views own instances; the aggregate references their union."""
        configured_scenes = ['substation_maintenance']
        if 'offshore_wind' in self.scenarios:
            configured_scenes.append('offshore_wind')
        business = [*configured_scenes, 'grid_fault_isolation', 'renewable_grid_integration', 'power_grid_operation']
        owned = set()
        for scene in configured_scenes:
            identifiers = self.scenarios[scene]['device_ids']
            for identifier, device in self.devices.items():
                if device.get('scenario') == scene and identifier not in identifiers:
                    identifiers.append(identifier)
            for identifier in identifiers:
                self.devices[identifier]['business_scenario'] = scene
            owned.update(identifiers)
        labels = {'grid_fault_isolation': '故障隔离', 'renewable_grid_integration': '新能源',
                  'power_grid_operation': '调度'}
        types = {'breaker': '断路器', 'inverter': '逆变器', 'battery_pcs': '储能变流器',
                 'pole_controller': '换流阀'}
        originals = list(self.devices.items())
        for scene, label in labels.items():
            declared = deepcopy(self.scenarios.get(scene, {}))
            identifiers = []
            for identifier, original in originals:
                if original.get('scenario') != scene:
                    continue
                device = original
                if identifier in owned:
                    device = deepcopy(original)
                    identifier = 'SIM-GFI-' + identifier[4:]
                    device['device_id'] = identifier
                    device['aliases'] = []
                    # The independent simulated instance needs distinct bus points too.
                    used = {p['slave_id'] for d in self.devices.values() for p in d['points'].values()
                            if 'slave_id' in p}
                    slave = next((value for value in range(200, 248) if value not in used), None)
                    if device['protocol'] == 'Modbus' and slave is None:
                        raise ValueError('没有可用的独立模拟Modbus从站编号')
                    def remap(value):
                        if isinstance(value, dict):
                            for key, item in value.items():
                                if key == 'object_reference' and isinstance(item, str):
                                    value[key] = 'GFI_' + item
                                elif key == 'slave_id':
                                    value[key] = slave
                                else:
                                    remap(item)
                        elif isinstance(value, list):
                            for item in value:
                                remap(item)
                    remap(device)
                    self.devices[identifier] = device
                kind = '馈线断路器' if 'FEEDER' in identifier else types.get(device['device_type'], device['device_type'])
                if (identifier not in explicit_instances
                        and device.get('source') not in {'manual_device_import', 'customization'}):
                    device['display_name'] = f"{label}{kind}（{device['protocol']}）"
                    device.setdefault('aliases', []).append(device['display_name'])
                device['business_scenario'] = scene
                if scene == 'grid_fault_isolation' and device['device_type'] == 'breaker':
                    facts = device['runtime_facts']
                    facts.setdefault('disconnector_closed', 1)
                    facts.setdefault('earthing_switch_open', 1)
                    close = device['actions'].get('close')
                    if close:
                        close.pop('relation_requirements', None)
                        constraints = close.setdefault('constraints', [])
                        for sensor in ('disconnector_closed', 'earthing_switch_open'):
                            if not any(row.get('parameter') == sensor for row in constraints):
                                constraints.append({'parameter': sensor, 'operator': '==', 'value': 1, 'role': 'precondition'})
                identifiers.append(identifier)
                owned.add(identifier)
            conditions = {'normal': {}, **declared.get('conditions', {})}
            condition_labels = {'normal': '正常运行', **declared.get('condition_labels', {})}
            self.scenarios[scene] = {**declared, 'scenario_id': scene,
                'display_name': declared.get('display_name', label),
                'device_ids': identifiers, 'groups': declared.get('groups', {}),
                'conditions': conditions, 'condition_labels': condition_labels}
            if scene == 'grid_fault_isolation':
                breakers = [key for key in identifiers if self.devices[key]['device_type'] == 'breaker']
                overcurrent = {key: {'runtime_facts': {'current': 120, 'trip_permission': 1}} for key in breakers}
                restoration = {}
                for key in breakers:
                    facts = {'current': 0, 'close_permission': 1, 'disconnector_closed': 1, 'earthing_switch_open': 1}
                    if 'breaker_closed' in self.devices[key]['runtime_facts']:
                        facts['breaker_closed'] = 0
                    restoration[key] = {'state': {'position': 'open'}, 'runtime_facts': facts}
                conditions['overcurrent'] = {**overcurrent, **conditions.get('overcurrent', {})}
                conditions['restoration_ready'] = {**restoration, **conditions.get('restoration_ready', {})}
                condition_labels.setdefault('overcurrent', '模拟过流待隔离')
                condition_labels.setdefault('restoration_ready', '模拟故障排除且恢复条件满足')
        identifiers, groups, normal = [], {}, {}
        names = set()
        for scene in business:
            profile = self.scenarios[scene]
            for identifier in profile['device_ids']:
                name = self.devices[identifier]['display_name']
                if identifier in identifiers or name in names:
                    raise ValueError('具体业务场景的设备编号或名称重复')
                identifiers.append(identifier)
                names.add(name)
            groups.update({scene + ':' + key: value for key, value in profile['groups'].items()})
            normal.update(deepcopy(profile['conditions']['normal']))
        self.scenarios['all_devices'] = {'scenario_id': 'all_devices', 'display_name': '全部业务场景设备',
            'device_ids': identifiers, 'groups': groups, 'conditions': {'normal': normal},
            'condition_labels': {'normal': '正常运行'}, 'business_scenarios': business}

    @staticmethod
    def _load(root: Path, name: str, identifier: str) -> dict:
        data = json.loads((root / f'{name}.json').read_text(encoding='utf-8'))
        if data.get('simulation_only') is not True:
            raise ValueError('只允许加载simulation_only=true的模拟目录')
        indexed = {}
        for row in data[name]:
            key = row[identifier]
            if not isinstance(key, str) or not key or key in indexed:
                raise ValueError(f'重复或无效的{identifier}: {key}')
            indexed[key] = row
        return indexed

    def _metadata(self, device: dict) -> None:
        kind = device['device_type']
        if kind not in self.device_templates:
            self.device_templates[kind] = {
                'template_id': kind, 'device_type': kind, 'display_name': kind,
                'state_fields': {}, 'runtime_fact_fields': {},
                'capabilities': ['query_state', 'query_measurements', 'query_alarms'],
                'point_specs': {}, 'action_refs': [],
            }
        template = self.device_templates[device.get('device_template_ref', kind)]
        device.setdefault('device_template_ref', kind)
        device.setdefault('state_fields', deepcopy(template['state_fields']))
        device.setdefault('runtime_fact_fields', deepcopy(template['runtime_fact_fields']))
        device['capabilities'] = list(dict.fromkeys([
            *template['capabilities'], *device.get('actions', {}),
        ]))
        for section, metadata in [('initial_state', 'state_fields'), ('runtime_facts', 'runtime_fact_fields')]:
            for key, value in device.get(section, {}).items():
                inferred = 'boolean' if type(value) is bool else 'integer' if type(value) is int else 'number' if type(value) is float else 'enum'
                device[metadata].setdefault(key, {'display_name': key, 'unit': '', 'type': inferred,
                                                'source': 'synthetic_test_fixture'})

    def _adapt_legacy(self, device: dict) -> None:
        identifier, kind = device['device_id'], device['device_type']
        index = '2' if identifier in {'SIM-TRANSFORMER-02', 'SIM-MB-FAN-01', 'SIM-MB-PUMP-01', 'SIM-MB-BREAKER-01'} else '1'
        labels = {'transformer': '变压器', 'breaker': '断路器', 'cooling_fan': '冷却风机', 'oil_pump': '冷却油泵'}
        label = labels.get(kind, kind)
        device.setdefault('display_name', f'模拟{label}{index}')
        aliases = device.setdefault('aliases', [])
        manual = device.get('source') in {'manual_device_import', 'customization'}
        imported = manual or device.get('source') == 'synthetic_device_import'
        default_aliases = [device['display_name']] if imported else [device['display_name'], f'{label}{index}']
        aliases.extend(x for x in default_aliases if x not in aliases)
        if kind == 'transformer':
            aliases.extend(x for x in [f'主变{index}', f'模拟变压器{index}'] if x not in aliases)
            device['runtime_facts'].setdefault('load_percent', 70 if index == '1' else 55)
            device['runtime_facts'].setdefault('alarm_active', False)
        if kind == 'cooling_fan':
            if not imported:
                aliases.extend(x for x in [f'模拟风机{index}', f'冷却风机{index}'] if x not in aliases)
            device['runtime_facts'].setdefault('control_mode', 'remote')
        if kind == 'breaker':
            device['runtime_facts'].setdefault('voltage_present', 1 if device['initial_state'].get('position') == 'closed' else 0)
        self._metadata(device)
        device.setdefault('points', {})
        for action_name, action in device['actions'].items():
            ref = f'{kind}.{action_name}'
            if ref not in self.action_templates:
                # Source metadata and concrete addresses remain on the legacy
                # expanded action; an independent reusable definition is exposed.
                generic = {k: deepcopy(v) for k, v in action.items() if k not in {
                    'mapping', 'source_rule_ids', 'source_scope', 'scenario', 'device_id',
                    'feedback_mapping', 'simulation_effects', 'relation_requirements',
                }}
                digest = hashlib.sha256(json.dumps(generic, sort_keys=True).encode()).hexdigest()[:10]
                ref = f'legacy.{kind}.{action_name}.{digest}'
                self.action_templates.setdefault(ref, {
                    **generic, 'template_id': ref, 'device_type': kind, 'action': action_name,
                    'display_name': ACTION_LABELS.get(action_name, action_name),
                    'command_point': f'{action_name}_command',
                })
            action.setdefault('template_ref', ref)
            action.setdefault('display_name', ACTION_LABELS.get(action_name, action_name))
            effects = action['simulation_effects'] if manual else self._legacy_effects(device, action_name, action)
            action.setdefault('simulation_effects', effects)
            generic = self.action_templates[ref]
            if generic.get('relation_requirements'):
                action.setdefault('relation_requirements', deepcopy(generic['relation_requirements']))
            command_point = f'{action_name}_command'
            mapping = {**device['mapping'], **action.get('mapping', {})}
            device['points'][command_point] = {**mapping, 'protocol': device['protocol'],
                                                'direction': 'write', 'unit': action.get('unit', '')}
            section = 'state' if effects.get('state') else 'runtime_facts'
            state_key = next(iter(effects[section]))
            feedback_name = f'{state_key}_feedback'
            feedback = (deepcopy(action['feedback_mapping']) if manual else
                        self._legacy_feedback(device, feedback_name, section, state_key, action))
            device['points'].setdefault(feedback_name, feedback)
            action.setdefault('feedback_mapping', deepcopy(device['points'][feedback_name]))
        # Transformer observations are read points; there are no invented body
        # start, stop or trip commands.
        for section, metadata in [('state', 'state_fields'), ('runtime_facts', 'runtime_fact_fields')]:
            for field, spec in device[metadata].items():
                name = f'{field}_feedback' if section == 'state' else f'{field}_measurement'
                if name not in device['points']:
                    device['points'][name] = {
                        'protocol': device['protocol'], 'direction': 'read', 'field': f'{section}.{field}',
                        'object_reference': f'LOCAL_{identifier.replace("-", "_")}/STATUS/GGIO1.{field}',
                        **deepcopy(spec),
                    } if device['protocol'] == 'IEC61850' else {
                        'protocol': 'Modbus', 'direction': 'read', 'field': f'{section}.{field}',
                        'transport': 'SIMULATED', 'slave_id': device['mapping']['slave_id'],
                        'address': 2000 + len(device['points']), 'function_code': 3,
                        'data_type': 'uint16', 'scale': 1, **deepcopy(spec),
                    }

    @staticmethod
    def _legacy_effects(device: dict, name: str, action: dict) -> dict:
        if name in {'trip', 'close'}:
            return {'state': {'position': 'open' if name == 'trip' else 'closed'},
                    'runtime_facts': {'current': 0, 'breaker_closed': 0, 'voltage_present': 0} if name == 'trip'
                    else {'breaker_closed': 1, 'voltage_present': 1}}
        if action.get('parameter'):
            key = action.get('current_state_key') or {
                'limit_power': 'power_limit_kw', 'runback_power': 'active_power_mw',
                'adjust_active_power': 'active_power_kw', 'adjust_reactive_power': 'reactive_power_kvar',
            }.get(name, action['parameter'])
            return {'state': {key: {'from_parameter': action['parameter']}}}
        if name == 'alarm':
            return {'state': {'alarm_active': bool(action.get('value', True))}}
        if 'running' in device['initial_state']:
            return {'state': {'running': bool(action.get('value'))}}
        return {'state': {f'{name}_active': action.get('value')}}

    @staticmethod
    def _legacy_feedback(device: dict, point: str, section: str, field: str, action: dict) -> dict:
        value = device['initial_state'].get(field) if section == 'state' else device['runtime_facts'].get(field)
        position = field == 'position'
        # A newly added boolean action may introduce its first state field.
        # Its declared value still defines a boolean feedback point.
        boolean = type(value) is bool or position or (value is None and type(action.get('value')) is bool)
        mapping = {**device['mapping'], **action.get('mapping', {})}
        feedback = {'protocol': device['protocol'], 'point': point, 'direction': 'read',
                    'field': f'{section}.{field}', 'unit': action.get('unit', '')}
        if device['protocol'] == 'IEC61850':
            feedback.update(object_reference=mapping['object_reference'].replace('/CTRL/', '/STATUS/') + '.' + field,
                            data_type='enum' if position else 'bool' if boolean else 'uint16', scale=1)
        else:
            feedback.update(transport='SIMULATED', slave_id=mapping['slave_id'], address=mapping['address'] + 1000,
                            function_code=1 if boolean else 3, data_type='bool' if boolean else 'uint16',
                            scale=1 if boolean else mapping.get('scale', 1))
        if position:
            feedback['value_encoding'] = {'open': 1, 'closed': 2} if device['protocol'] == 'IEC61850' else {'open': False, 'closed': True}
        return feedback

    def _expand_instance(self, instance: dict) -> dict:
        ref = instance['device_template_ref']
        if ref not in self.device_templates:
            raise ValueError(f'未知设备模板: {ref}')
        template = self.device_templates[ref]
        device = deepcopy(instance)
        device['device_type'] = template['device_type']
        if device['protocol'] not in template['protocols']:
            raise ValueError('设备协议与模板不兼容')
        device['actions'] = {}
        device['mapping'] = {}
        self._metadata(device)
        for action_ref in template['action_refs']:
            if action_ref not in self.action_templates:
                raise ValueError(f'未知动作模板: {action_ref}')
            action = deepcopy(self.action_templates[action_ref])
            if action['device_type'] != device['device_type'] or device['protocol'] not in action['protocols']:
                raise ValueError('动作类型或协议与设备不兼容')
            try:
                action['mapping'] = deepcopy(device['points'][action['command_point']])
                action['feedback_mapping'] = deepcopy(device['points'][action['feedback_point']])
            except KeyError as exc:
                raise ValueError(f'实例缺少命令或反馈点: {instance["device_id"]}') from exc
            action['feedback_mapping']['point'] = action['feedback_point']
            action['template_ref'] = action_ref
            action['source_scope'] = 'synthetic_test_fixture'
            device['actions'][action['action']] = action
        return device

    def _validate(self) -> None:
        addresses = {}
        for identifier, device in self.devices.items():
            if not identifier.startswith('SIM-'):
                raise ValueError('模拟设备ID必须以SIM-开头')
            for point in device['points'].values():
                communication = device.get('communication', {})
                endpoint = (str(communication.get('host', point.get('host', ''))).strip().casefold(),
                            communication.get('port', point.get('port', 502 if device['protocol'] == 'Modbus' else 102)))
                if point.get('protocol') == 'Modbus':
                    slave, address = point.get('slave_id'), point.get('address')
                    if type(slave) is not int or not 1 <= slave <= 247 or type(address) is not int or not 0 <= address <= 65535:
                        raise ValueError('模拟Modbus点位地址无效')
                    # Coil/register spaces are distinct in Modbus.
                    space = modbus_space(point.get('function_code'))
                    keys = [('Modbus', endpoint, slave, space, offset) for offset in _modbus_range(point)]
                elif point.get('protocol') == 'IEC61850' and point.get('object_reference'):
                    # MMS identifiers are what the encoder sends. Object references
                    # may name either the object or its attribute (short/long form).
                    location = ((point['domain_id'], point['item_id'])
                                if point.get('domain_id') and point.get('item_id')
                                else point['object_reference'])
                    keys = [('IEC61850', endpoint, location)]
                else:
                    raise ValueError(f'模拟点位缺少协议或地址: {identifier}')
                for key in keys:
                    if key in addresses and addresses[key] != identifier:
                        raise ValueError(f'模拟总线点位冲突: {identifier} / {addresses[key]}')
                    addresses[key] = identifier
            for action in device['actions'].values():
                command = {**device['mapping'], **action.get('mapping', {})}
                feedback = action['feedback_mapping']
                field = 'address' if device['protocol'] == 'Modbus' else 'object_reference'
                if device['protocol'] == 'Modbus':
                    command_space = modbus_space(command.get('function_code'))
                    feedback_space = modbus_space(feedback.get('function_code'))
                    overlap = (command.get('slave_id') == feedback.get('slave_id')
                               and command_space == feedback_space
                               and bool(set(_modbus_range(command)) & set(_modbus_range(feedback))))
                else:
                    overlap = command.get(field) == feedback.get(field)
                if overlap:
                    raise ValueError('命令点与反馈点必须分开')
            validate_device_points(device)
        for scenario in self.scenarios.values():
            ids = scenario['device_ids']
            if len(ids) != len(set(ids)) or not set(ids) <= self.devices.keys():
                raise ValueError('场景引用了重复或未知设备')
            for group in scenario['groups'].values():
                if not set(group.values()) <= set(ids):
                    raise ValueError('场景关系引用了场景外设备')
                for role, identifier in group.items():
                    if role != self.devices[identifier]['device_type']:
                        raise ValueError('场景关系角色与设备类型不匹配')
            for overrides in scenario['conditions'].values():
                if not set(overrides) <= set(ids):
                    raise ValueError('工况引用了场景外设备')

    def make_service(self) -> SimulationInstructionService:
        # Build the legacy encoder first: it does not construct a catalog, so
        # neither path can recurse through the other.
        service = SimulationInstructionService()
        service.devices = deepcopy(self.devices)
        service.states = {key: deepcopy(device['initial_state']) for key, device in service.devices.items()}
        return service

    def describe(self) -> dict:
        return deepcopy({
            'simulation_only': True, 'dispatch_allowed': False,
            'devices': list(self.devices.values()), 'device_templates': list(self.device_templates.values()),
            'action_templates': list(self.action_templates.values()), 'scenarios': list(self.scenarios.values()),
            'wire_profile_diagnostics': self.wire_profile_diagnostics,
        })
