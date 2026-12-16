"""Exercise offshore wind and fault isolation actions through both local protocol encoders."""
from types import SimpleNamespace

import pytest

from standard_knowledge_service_v2.application.simulation_query import answer_simulation_query
from standard_knowledge_service_v2.contracts import AnalysisRequest
from standard_knowledge_service_v2.instruction_engine.point_usage import point_keys
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
from standard_knowledge_service_v2.instruction_engine.template_library import TemplateLibrary
from standard_knowledge_service_v2.scenarios.grid_fault_isolation import GRID_FAULT_ACTIONS
from standard_knowledge_service_v2.scenarios.offshore_wind import OFFSHORE_ACTIONS


TARGETS = {
    'power_limit_mw': 6, 'reactive_power_mvar': 1.5, 'tap_position': 11,
    'voltage_kv': 35.5, 'power_factor_target': 0.98,
    'sampling_interval_s': 2, 'scan_interval_s': 30,
}


@pytest.fixture(scope='module')
def runtime():
    return SimulationRuntime()


def _preview_in_preset(runtime, scene, keys, action, params):
    """Find a real scenario preset without injecting facts to bypass a guard."""
    scenario = runtime.catalog.scenarios[scene]
    ids = list(keys)
    for group in scenario.get('groups', {}).values():
        if any(key in group.values() for key in keys):
            ids.extend(key for key in group.values() if key not in ids)
    blocked = {}
    for name, rows in scenario['conditions'].items():
        if name != 'normal' and rows.keys().isdisjoint(ids):
            continue
        before = runtime.create_session(scene, device_ids=ids, condition=name)
        preview = runtime.preview(before['session_id'], keys[0], action, params)
        if preview['status'] == 'generated':
            return before, preview
        assert preview['command_id'] is None and not preview['candidate']['payload']
        blocked[name] = preview['explanation']
    pytest.fail(f'No usable {scene} preset for {keys[0]} / {action}: {blocked}')


def _confirm(runtime, before, key, action, preview):
    sid = before['session_id']
    profile = runtime.catalog.devices[key]
    protocol = profile['protocol']
    spec = profile['actions'][action]
    command_point = profile['points'][spec['command_point']]
    feedback = profile['points'][spec['feedback_point']]
    assert command_point['direction'] == 'write' and feedback['direction'] == 'read'
    assert set(point_keys(protocol, command_point)).isdisjoint(point_keys(protocol, feedback))
    assert preview['status'] == 'generated', preview['explanation']
    assert preview['dispatch_allowed'] is False
    assert len(preview['relation_checks']) == len(spec.get('relation_requirements', []))
    for check in preview['relation_checks']:
        peer = runtime.catalog.devices[check['device_id']]
        assert check['status'] == 'pass' and peer['protocol'] == protocol
        assert peer['device_type'] == check['role']
    assert set(preview['expected_changes']) == {key}
    command = preview['command_id'], preview['expected_version']
    message = runtime.generate_message(sid, *command, {})
    assert message['sent'] is False
    assert message['protocol'] == protocol
    assert runtime.snapshot(sid) == before
    expected = message['readback_expectation']
    assert expected['field'] == feedback['field']
    assert expected['before'] != expected['expected_after_operation']
    if spec.get('parameter'):
        assert expected['expected_after_operation'] == TARGETS[spec['parameter']]

    result = runtime.execute(sid, *command)
    assert result['simulation_only'] and not result['dispatch_allowed']
    assert result['status'] == result['feedback']['status'] == 'succeeded'
    assert result['feedback']['point']['field'] == expected['field']
    assert result['feedback']['value'] == expected['expected_after_operation']
    after = {d['device_id']: d for d in result['after']['devices']}
    assert all(after[d['device_id']] == d for d in before['devices'] if d['device_id'] != key)
    device = after[key]
    readings = {p['field']: p['value'] for p in device['points'].values() if p['direction'] == 'read'}
    assert readings == {f'{section}.{k}': v for section in ('state', 'runtime_facts')
                        for k, v in device[section].items()}
    assert readings[expected['field']] == expected['expected_after_operation']
    return readings


@pytest.mark.parametrize('kind', [
    'wind_turbine', 'collector_line', 'submarine_cable', 'breaker',
    'step_up_transformer', 'static_var_generator', 'met_mast',
])
def test_offshore_actions_have_equivalent_local_results(runtime, kind):
    _check_actions(runtime, 'offshore_wind', kind, OFFSHORE_ACTIONS)


@pytest.mark.parametrize('kind', ['protection_relay', 'recloser', 'sectionalizer', 'fault_indicator'])
def test_isolation_actions_have_equivalent_local_results(runtime, kind):
    _check_actions(runtime, 'grid_fault_isolation', kind, GRID_FAULT_ACTIONS)


def _check_actions(runtime, scene, kind, declared_actions):
    catalog = runtime.catalog
    pair = [catalog.devices[k] for k in catalog.scenarios[scene]['device_ids']
            if catalog.devices[k]['device_type'] == kind]
    assert len(pair) == 2 and {d['protocol'] for d in pair} == {'IEC61850', 'Modbus'}
    keys = [d['device_id'] for d in pair]
    actions = pair[0]['actions']
    assert actions.keys() == pair[1]['actions'].keys()
    library = TemplateLibrary()
    for device in pair:
        assert set(actions) == set(declared_actions[device['device_template_ref']])
        addresses = set()
        for point in device['points'].values():
            if point['direction'] == 'read':
                locations = set(point_keys(device['protocol'], point))
                assert addresses.isdisjoint(locations)
                addresses.update(locations)
        for action in actions:
            assert library.find(scene, action, kind, device['protocol'])
    assert len(actions.keys() - {'alarm', 'acknowledge_alarm'}) >= 2
    for action, spec in actions.items():
        parameter = spec.get('parameter')
        params = {parameter: TARGETS[parameter]} if parameter else {}
        before, preview = _preview_in_preset(runtime, scene, keys, action, params)
        sid = before['session_id']
        if parameter:
            for key in keys:
                invalid = runtime.preview(sid, key, action, {parameter: spec['maximum'] + 1})
                assert invalid['status'] == 'blocked' and invalid['command_id'] is None
        first = _confirm(runtime, before, keys[0], action, preview)
        second = runtime.preview(sid, keys[1], action, params)
        assert _confirm(runtime, runtime.snapshot(sid), keys[1], action, second) == first, (kind, action)


@pytest.mark.parametrize('suffix, condition, action, params', [
    ('TURBINE', 'turbine_standby', 'connect_grid', {}),
    ('TURBINE', 'wind_curtailment', 'release_power_limit', {}),
    ('COLLECTOR-LINE', 'collector_overcurrent', 'locate_fault', {}),
    ('SUBMARINE-CABLE', 'cable_fiber_fault', 'scan_temperature', {}),
    ('BREAKER', 'breaker_needs_charge', 'close', {}),
    ('BREAKER', 'breaker_restoration_ready', 'trip', {}),
    ('TRANSFORMER', 'transformer_overheat', 'stop_cooling', {}),
    ('TRANSFORMER', 'transformer_auto_voltage', 'set_tap', {'tap_position': 11}),
    ('TRANSFORMER', 'normal', 'set_tap', {'tap_position': 10.5}),
    ('SVG', 'svg_cooling_fault', 'reset', {}),
    ('SVG', 'svg_voltage_control', 'adjust_reactive_power', {'reactive_power_mvar': 3}),
    ('SVG', 'normal', 'regulate_voltage', {'voltage_kv': 35.5}),
    ('MET-MAST', 'strong_gust', 'stop_acquisition', {}),
    ('MET-MAST', 'normal', 'set_sampling_interval', {'sampling_interval_s': 1.5}),
    ('MET-MAST', 'normal', 'backfill_data', {}),
])
def test_offshore_interlocks_do_not_change_state(runtime, suffix, condition, action, params):
    ids = [f'SIM-OW-{tag}-{suffix}-01' for tag in ('IEC', 'MB')]
    before = runtime.create_session('offshore_wind', device_ids=ids, condition=condition)
    sid = before['session_id']
    for key in ids:
        preview = runtime.preview(sid, key, action, params)
        assert preview['status'] == 'blocked' and preview['command_id'] is None
        assert not preview['candidate']['payload']
    assert runtime.snapshot(sid) == before


@pytest.mark.parametrize('suffix, condition, query, action, value', [
    ('TURBINE', 'normal', '将{}的无功功率调至1.5 Mvar', 'adjust_reactive_power', 1.5),
    ('COLLECTOR-LINE', 'collector_overcurrent', '请为{}触发集电线路故障录波', 'trigger_recording', True),
    ('SUBMARINE-CABLE', 'normal', '将{}的测温扫描周期设为30秒', 'set_scan_interval', 30),
    ('BREAKER', 'breaker_needs_charge', '请为{}启动断路器弹簧储能', 'charge_spring', True),
    ('TRANSFORMER', 'normal', '将{}的分接开关调到11档', 'set_tap', 11),
    ('SVG', 'svg_cooling_fault', '请为{}启动备用冷却泵', 'start_backup_pump', True),
    ('SVG', 'svg_pf_control', '将{}的功率因数设为0.98', 'set_power_factor', 0.98),
    ('MET-MAST', 'normal', '将{}的采样周期设为2秒', 'set_sampling_interval', 2),
])
def test_chinese_offshore_commands_select_the_intended_action(runtime, suffix, condition, query, action, value):
    key = f'SIM-OW-IEC-{suffix}-01'
    snapshot = runtime.create_session('offshore_wind', condition=condition)
    sid = snapshot['session_id']
    request = AnalysisRequest(query.format(key), parameters={
        'simulation_mode': True, 'simulation_session_id': sid, 'simulation_scenario_id': 'offshore_wind'})
    status, data, *_ = answer_simulation_query(SimpleNamespace(simulation_runtime=runtime), request)
    assert status == 'generated', data['answer']
    payload = data['candidate_instruction']['payload']
    assert payload['requested_action'] == action
    assert payload['engineering_value'] == value
    assert runtime.snapshot(sid) == snapshot
