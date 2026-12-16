"""Readback and display-name routing for the offshore and isolation device pairs."""
from types import SimpleNamespace

import pytest

from standard_knowledge_service_v2.application.simulation_query import answer_simulation_query
from standard_knowledge_service_v2.contracts import AnalysisRequest
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
from standard_knowledge_service_v2.instruction_engine.template_library import TemplateLibrary
from standard_knowledge_service_v2.scenarios.registry import ScenarioRegistry


@pytest.fixture(scope='module')
def world():
    runtime = SimulationRuntime()
    initial = runtime.create_session(scenario_id='all_devices')
    return SimpleNamespace(simulation_runtime=runtime), initial['session_id']


@pytest.mark.parametrize('scene, prefix, suffix, kind, name', [
    ('offshore_wind', 'OW', 'TRANSFORMER', 'step_up_transformer', '升压变压器'),
    ('offshore_wind', 'OW', 'SVG', 'static_var_generator', '静止无功发生器'),
    ('offshore_wind', 'OW', 'MET-MAST', 'met_mast', '测风塔'),
    ('grid_fault_isolation', 'GFI', 'RELAY', 'protection_relay', '保护装置'),
    ('grid_fault_isolation', 'GFI', 'RECLOSER', 'recloser', '重合器'),
    ('grid_fault_isolation', 'GFI', 'SECTIONALIZER', 'sectionalizer', '分段器'),
    ('grid_fault_isolation', 'GFI', 'FAULT-INDICATOR', 'fault_indicator', '故障指示器'),
])
def test_protocol_pair_has_unique_names_and_complete_readback(world, scene, prefix, suffix, kind, name):
    pipeline, sid = world
    catalog = pipeline.simulation_runtime.catalog
    definition = ScenarioRegistry().infer(name)
    assert definition.name == scene
    library = TemplateLibrary()
    pair = {key for key in catalog.scenarios[scene]['device_ids']
            if catalog.devices[key]['device_type'] == kind}
    assert pair == {f'SIM-{prefix}-{tag}-{suffix}-01' for tag in ('IEC', 'MB')}

    for tag, protocol in [('IEC', 'IEC61850'), ('MB', 'Modbus')]:
        key = f'SIM-{prefix}-{tag}-{suffix}-01'
        device = catalog.devices[key]
        display_name = f'{name}（{protocol}）'
        assert device['display_name'] == display_name
        assert device['scenario'] == device['business_scenario'] == scene
        assert device['protocol'] == protocol
        assert not device['wire_profile_missing_fields']
        for action in device['actions']:
            assert action in definition.allowed_actions
            assert library.find(scene, action, kind, protocol)
        assert all(p['protocol'] == protocol for p in device['points'].values())

        request = AnalysisRequest(f'查询{display_name}的当前状态和读数', parameters={
            'simulation_mode': True, 'simulation_session_id': sid, 'simulation_scenario_id': scene})
        status, result, *_ = answer_simulation_query(pipeline, request)
        assert status == 'answered'
        assert result['candidate_instruction'] is None
        assert [d['device_id'] for d in result['devices']] == [key]
        observed = result['devices'][0]
        readings = {p['field']: p['value'] for p in observed['points'].values() if p['direction'] == 'read'}
        assert len(readings) >= 12
        assert readings == {f'{section}.{field}': value for section in ('state', 'runtime_facts')
                            for field, value in observed[section].items()}


def _preview_and_confirm(runtime, sid, key, action, expected, parameters=None):
    before = runtime.snapshot(sid)
    preview = runtime.preview(sid, key, action, parameters)
    assert preview['status'] == 'generated', preview['explanation']
    assert set(preview['expected_changes']) == {key}
    assert preview['dispatch_allowed'] is False
    command = preview['command_id'], preview['expected_version']
    message = runtime.generate_message(sid, *command, {})
    assert message['protocol'] == runtime.catalog.devices[key]['protocol']
    assert message['sent'] is False
    readback = message['readback_expectation']
    assert readback['expected_after_operation'] == expected
    assert runtime.snapshot(sid) == before
    result = runtime.execute(sid, *command)
    assert result['status'] == result['feedback']['status'] == 'succeeded'
    after = {d['device_id']: d for d in result['after']['devices']}
    assert all(d == after[d['device_id']] for d in before['devices'] if d['device_id'] != key)
    section, field = readback['field'].split('.')
    assert after[key][section][field] == expected
    return after[key]


@pytest.mark.parametrize('tag', ['IEC', 'MB'])
@pytest.mark.parametrize('suffix, condition, trigger', [
    ('TRANSFORMER', 'transformer_overheat', 'thermal_alarm'),
    ('MET-MAST', 'strong_gust', 'gust_alarm'),
    ('SVG', 'svg_cooling_fault', 'thermal_alarm'),
])
def test_offshore_notification_and_acknowledgement_preserve_source_alarm(world, tag, suffix, condition, trigger):
    runtime = world[0].simulation_runtime
    key = f'SIM-OW-{tag}-{suffix}-01'
    sid = runtime.create_session('offshore_wind')['session_id']
    assert runtime.preview(sid, key, 'alarm')['status'] == 'blocked'
    runtime.set_condition(sid, condition)
    assert runtime.preview(sid, key, 'acknowledge_alarm')['status'] == 'blocked'
    _preview_and_confirm(runtime, sid, key, 'alarm', True)
    device = _preview_and_confirm(runtime, sid, key, 'acknowledge_alarm', True)
    assert device['runtime_facts'][trigger] is True
    assert runtime.preview(sid, key, 'acknowledge_alarm')['status'] == 'blocked'


@pytest.mark.parametrize('tag', ['IEC', 'MB'])
def test_svg_setpoint_is_signed_bounded_and_distinct_from_measurement(world, tag):
    runtime = world[0].simulation_runtime
    key = f'SIM-OW-{tag}-SVG-01'
    sid = runtime.create_session('offshore_wind')['session_id']
    action = 'adjust_reactive_power'
    for value in (-51, 51):
        assert runtime.preview(sid, key, action, {'reactive_power_mvar': value})['status'] == 'blocked'
    for value in (-12.5, 16.5):
        device = _preview_and_confirm(runtime, sid, key, action, value, {'reactive_power_mvar': value})
        assert device['runtime_facts']['measured_reactive_power_mvar'] == 7.9
    runtime.set_condition(sid, 'svg_cooling_fault')
    assert runtime.preview(sid, key, action, {'reactive_power_mvar': 5})['status'] == 'blocked'


@pytest.mark.parametrize('tag', ['IEC', 'MB'])
def test_isolation_checks_upstream_position_counts_and_recovery_order(world, tag):
    runtime = world[0].simulation_runtime
    recloser = f'SIM-GFI-{tag}-RECLOSER-01'
    section = f'SIM-GFI-{tag}-SECTIONALIZER-01'
    sid = runtime.create_session('grid_fault_isolation', condition='overcurrent')['session_id']
    assert runtime.preview(sid, section, 'open')['status'] == 'blocked'
    device = _preview_and_confirm(runtime, sid, recloser, 'trip', 'open')
    assert device['runtime_facts']['current'] == 0
    assert runtime.preview(sid, recloser, 'close')['status'] == 'blocked'
    runtime.set_condition(sid, 'relay_trip_recorded')
    assert runtime.preview(sid, section, 'open')['status'] == 'blocked'
    runtime.set_condition(sid, 'sectionalizing_ready')
    preview = runtime.preview(sid, section, 'open')
    assert {check['device_id'] for check in preview['relation_checks']} == {recloser}
    device = _preview_and_confirm(runtime, sid, section, 'open', 'open')
    assert device['runtime_facts']['interruption_count'] == 0
    assert runtime.preview(sid, section, 'close')['status'] == 'blocked'
    runtime.set_condition(sid, 'section_repaired')
    assert runtime.preview(sid, recloser, 'close')['status'] == 'blocked'
    _preview_and_confirm(runtime, sid, section, 'close', 'closed')
    _preview_and_confirm(runtime, sid, recloser, 'close', 'closed')


@pytest.mark.parametrize('tag', ['IEC', 'MB'])
def test_reset_requires_clearance_and_preserves_fault_history(world, tag):
    runtime = world[0].simulation_runtime
    key = f'SIM-GFI-{tag}-FAULT-INDICATOR-01'
    sid = runtime.create_session('grid_fault_isolation', condition='earth_fault_indicated')['session_id']
    device = _preview_and_confirm(runtime, sid, key, 'alarm', True)
    assert device['runtime_facts']['earth_fault_recorded'] is True
    assert runtime.preview(sid, key, 'reset')['status'] == 'blocked'
    runtime.set_condition(sid, 'restoration_ready')
    device = _preview_and_confirm(runtime, sid, key, 'reset', False)
    assert device['state']['flashing'] is False
    assert device['runtime_facts']['current'] == 0
    assert device['runtime_facts']['last_fault_current_a'] == 265


@pytest.mark.parametrize('name, tag', [('静止无功发生器（IEC61850）', 'IEC'), ('SVG（Modbus）', 'MB')])
def test_direct_svg_assignment_uses_the_correct_device_and_does_not_execute(world, name, tag):
    pipeline, sid = world
    params = dict(simulation_mode=True, simulation_session_id=sid, simulation_scenario_id='offshore_wind')
    before = pipeline.simulation_runtime.snapshot(sid)
    request = AnalysisRequest(f'将{name}的无功功率设为-12.5Mvar', parameters=params)
    status, result, *_ = answer_simulation_query(pipeline, request)
    assert status == 'generated'
    preview = result['simulation_preview']
    assert preview['expected_changes'] == {f'SIM-OW-{tag}-SVG-01': {'state': {'reactive_power_mvar': -12.5}}}
    assert pipeline.simulation_runtime.snapshot(sid) == before


def test_met_mast_can_query_gust_without_an_action(world):
    pipeline, sid = world
    request = AnalysisRequest('测风塔（IEC61850）的阵风和气压是多少？', parameters={
        'simulation_mode': True, 'simulation_session_id': sid, 'simulation_scenario_id': 'offshore_wind'})
    status, result, *_ = answer_simulation_query(pipeline, request)
    assert status == 'answered'
    assert '三秒阵风峰值(m/s)：13.2' in result['answer']['text']
    assert '气压(hPa)：1013.2' in result['answer']['text']
    assert result['candidate_instruction'] is None
