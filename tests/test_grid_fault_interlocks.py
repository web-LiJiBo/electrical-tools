"""Single-device previews, blocked actions and retained records on simulated feeders."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from standard_knowledge_service_v2.application.simulation_query import answer_simulation_query
from standard_knowledge_service_v2.contracts import AnalysisRequest
from standard_knowledge_service_v2.instruction_engine.customization_wire import apply_wire, extract_wire
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime


SCENE = 'grid_fault_isolation'


@pytest.fixture(scope='module')
def runtime():
    return SimulationRuntime()


@pytest.mark.parametrize('tag', ['IEC', 'MB'])
def test_count_pulse_cannot_be_remapped_as_a_setpoint_or_a_boolean_readback(runtime, tag):
    profile = runtime.catalog.devices[f'SIM-GFI-{tag}-SECTIONALIZER-01']
    wire = extract_wire(profile, 'test_count')
    assert wire['command']['unit'] == '' and wire['feedback']['unit'] == '次'
    apply_wire(deepcopy(profile), 'test_count', wire)
    for part, key, value in [('command', 'data_type', 'int16'), ('feedback', 'data_type', 'bool'),
                             ('command', 'unit', '次'), ('feedback', 'unit', 'A')]:
        bad = deepcopy(wire)
        bad[part][key] = value
        with pytest.raises(ValueError):
            apply_wire(deepcopy(profile), 'test_count', bad)


def test_relay_secondary_state_cannot_replace_the_recording_readback(runtime):
    profile = runtime.catalog.devices['SIM-GFI-IEC-RELAY-01']
    wire = extract_wire(profile, 'trigger_recording')
    wire['feedback']['field'] = 'state.recording_uploaded'
    with pytest.raises(ValueError, match='读回映射'):
        apply_wire(deepcopy(profile), 'trigger_recording', wire)


def _confirm(runtime, sid, key, action):
    preview = runtime.preview(sid, key, action)
    assert preview['status'] == 'generated', preview['explanation']
    assert not preview['dispatch_allowed']
    result = runtime.execute(sid, preview['command_id'], preview['expected_version'])
    assert result['status'] == 'succeeded'
    return next(d for d in result['after']['devices'] if d['device_id'] == key)


@pytest.mark.parametrize('suffix, condition, action', [
    ('RELAY', 'normal', 'upload_recording'),
    ('RELAY', 'relay_trip_recorded', 'trigger_recording'),
    ('RELAY', 'relay_trip_recorded', 'reset_target'),
    ('RELAY', 'overcurrent', 'earth_fault_alarm'),
    ('RELAY', 'earth_fault_indicated', 'check_trip_circuit'),
    ('RECLOSER', 'overcurrent', 'block_reclosing'),
    ('RECLOSER', 'reclose_lockout', 'reset_lockout'),
    ('RECLOSER', 'lockout_reset_ready', 'close'),
    ('RECLOSER', 'reclose_lockout', 'test_battery'),
    ('SECTIONALIZER', 'sectionalizing_ready', 'reset_count'),
    ('SECTIONALIZER', 'section_repaired', 'enter_count_test'),
    ('SECTIONALIZER', 'count_test_ready', 'test_count'),
    ('SECTIONALIZER', 'count_test_active', 'close'),
    ('FAULT-INDICATOR', 'normal', 'upload_fault_record'),
    ('FAULT-INDICATOR', 'earth_fault_indicated', 'acknowledge_alarm'),
    ('FAULT-INDICATOR', 'earth_fault_indicated', 'test_lamp'),
    ('FAULT-INDICATOR', 'earth_fault_indicated', 'test_sensor'),
])
def test_blocked_actions_do_not_issue_commands(runtime, suffix, condition, action):
    before = runtime.create_session(SCENE, condition=condition)
    for tag in ('IEC', 'MB'):
        result = runtime.preview(before['session_id'], f'SIM-GFI-{tag}-{suffix}-01', action)
        assert result['status'] == 'blocked'
        assert not result['command_id'] and not result['candidate']['payload']
    assert runtime.snapshot(before['session_id']) == before


@pytest.mark.parametrize('condition, suffix, action, peer, field, value', [
    ('relay_reset_ready', 'RELAY', 'reset_target', 'RECLOSER', 'runtime_facts.fault_cleared', False),
    ('reclosing_restore_ready', 'RECLOSER', 'enable_reclosing', 'SECTIONALIZER', 'runtime_facts.backfeed_present', True),
    ('count_test_ready', 'SECTIONALIZER', 'enter_count_test', 'RECLOSER', 'state.auto_reclose_enabled', True),
    ('residual_count', 'SECTIONALIZER', 'reset_count', 'RECLOSER', 'runtime_facts.reclose_in_progress', True),
])
def test_interlock_uses_only_the_matching_feeder(runtime, condition, suffix, action, peer, field, value):
    sid = runtime.create_session(SCENE, condition=condition)['session_id']
    runtime.apply_fact_inputs(sid, [dict(device_id=f'SIM-GFI-IEC-{peer}-01', field=field,
                                         value=value, unit='', sources=[])], expected_version=0)
    before = runtime.snapshot(sid)
    assert runtime.preview(sid, f'SIM-GFI-IEC-{suffix}-01', action)['status'] == 'blocked'
    assert runtime.preview(sid, f'SIM-GFI-MB-{suffix}-01', action)['status'] == 'generated'
    assert runtime.snapshot(sid) == before


@pytest.mark.parametrize('tag', ['IEC', 'MB'])
def test_reset_keeps_records_and_never_closes_the_recloser(runtime, tag):
    sid = runtime.create_session(SCENE, condition='relay_reset_ready')['session_id']
    relay = _confirm(runtime, sid, f'SIM-GFI-{tag}-RELAY-01', 'reset_target')
    assert not relay['state']['target_latched']
    assert relay['runtime_facts']['disturbance_record_ready']
    assert relay['runtime_facts']['overcurrent_operated']

    runtime.set_condition(sid, 'lockout_reset_ready')
    key = f'SIM-GFI-{tag}-RECLOSER-01'
    device = _confirm(runtime, sid, key, 'reset_lockout')
    assert not device['state']['lockout'] and device['state']['position'] == 'open'
    assert device['runtime_facts']['reclose_attempts'] == 0
    assert not device['runtime_facts']['close_permission']
    assert runtime.preview(sid, key, 'close')['status'] == 'blocked'


@pytest.mark.parametrize('tag', ['IEC', 'MB'])
def test_count_test_is_observable_without_operating_the_sectionalizer(runtime, tag):
    sid = runtime.create_session(SCENE, condition='count_test_ready')['session_id']
    key = f'SIM-GFI-{tag}-SECTIONALIZER-01'
    _confirm(runtime, sid, key, 'enter_count_test')
    pulse = _confirm(runtime, sid, key, 'test_count')
    assert pulse['state']['test_count'] == 1
    assert pulse['runtime_facts']['interruption_count'] == 0
    done = _confirm(runtime, sid, key, 'exit_count_test')
    assert not done['state']['count_test_mode'] and done['state']['position'] == 'open'
    assert done['runtime_facts']['output_isolated']
    assert runtime.preview(sid, key, 'close')['status'] == 'blocked'


@pytest.mark.parametrize('tag', ['IEC', 'MB'])
def test_indication_acknowledgement_does_not_clear_a_fault(runtime, tag):
    sid = runtime.create_session(SCENE, condition='earth_fault_indicated')['session_id']
    key = f'SIM-GFI-{tag}-FAULT-INDICATOR-01'
    _confirm(runtime, sid, key, 'alarm')
    _confirm(runtime, sid, key, 'acknowledge_alarm')
    device = _confirm(runtime, sid, key, 'upload_fault_record')
    assert device['state']['alarm_acknowledged'] and device['state']['fault_record_uploaded']
    assert device['state']['fault_latched'] and device['state']['flashing']
    assert device['runtime_facts']['last_residual_current_a'] == 18.4
    assert runtime.preview(sid, key, 'reset')['status'] == 'blocked'


@pytest.mark.parametrize('condition, query, action', [
    ('overcurrent', '请为SIM-GFI-IEC-RELAY-01触发保护故障录波', 'trigger_recording'),
    ('reclosing_block_ready', '请为重合器（IEC61850）退出自动重合闸', 'block_reclosing'),
    ('reclosing_restore_ready', '请为重合器（IEC61850）投入自动重合闸', 'enable_reclosing'),
    ('residual_count', '请为分段器（IEC61850）复归残余失电计数', 'reset_count'),
    ('earth_fault_indicated', '请为故障指示器（IEC61850）补传故障记录', 'upload_fault_record'),
    ('normal', '查询保护装置（IEC61850）的跳闸回路监视状态', None),
    ('restoration_ready', '重合器（IEC61850）的自动重合闸已投入吗', None),
    ('sectionalizing_ready', '查询分段器（IEC61850）的分闸位置和失电计数', None),
    ('earth_fault_indicated', '查询故障指示器（IEC61850）的故障记录和电流读数', None),
])
def test_offline_readbacks_are_distinct_from_explicit_commands(runtime, condition, query, action):
    before = runtime.create_session(SCENE, condition=condition)
    request = AnalysisRequest(query, parameters={
        'simulation_mode': True, 'simulation_session_id': before['session_id'], 'simulation_scenario_id': SCENE})
    status, response, *_ = answer_simulation_query(SimpleNamespace(simulation_runtime=runtime), request)
    if action:
        assert status == 'generated', response['answer']
        assert response['candidate_instruction']['payload']['requested_action'] == action
    else:
        assert status == 'answered' and response['candidate_instruction'] is None
        assert len(response['devices']) == 1 and response['devices'][0]['runtime_facts']
    assert runtime.snapshot(before['session_id']) == before
