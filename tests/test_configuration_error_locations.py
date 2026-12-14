from copy import deepcopy

from standard_knowledge_service_v2.instruction_engine import customization as c
from test_customization import setup, sample, wire


def validate(session, runtime, state):
    before = deepcopy(state)
    result = c.process(session, runtime, dict(state=state, base_revision=c.snapshot(session, runtime)['base_revision']))
    assert state == before
    assert not c.CUSTOM_PATH.exists()
    return result


def test_second_device_error_identifies_the_actual_row_and_field(setup):
    session, runtime = setup
    state = sample()
    state['devices'].append({**deepcopy(state['devices'][0]), 'display_name': '另一台风机'})
    result = validate(session, runtime, state)
    assert result['status'] == 'invalid'
    error = result['errors'][0]
    assert error['device_id'] == 'SIM-CUSTOM-01'
    assert error['path'] == ['devices', 1, 'device_id']
    assert error['code'] == 'device_id_invalid'


def test_wire_unit_error_has_device_instruction_action_and_exact_field(setup):
    session, runtime = setup
    state = sample()
    state['bindings'][0]['wire']['command']['unit'] = 'kW'
    result = validate(session, runtime, state)
    error = result['errors'][0]
    assert result['status'] == 'invalid'
    assert error['device_id'] == 'SIM-CUSTOM-01' and error['instruction_id'] == 'CUSTOM-START'
    assert error['action'] == 'start'
    assert error['path'] == ['bindings', 0, 'wire', 'command', 'unit']
    assert error['current'] == 'kW' and error['expected'] == ''
    assert error['message'] == '报文映射工程单位必须与指令单位一致。'


def test_unknown_structure_does_not_fabricate_a_device_or_field(setup):
    session, runtime = setup
    result = validate(session, runtime, {'unexpected': []})
    assert result['status'] == 'invalid'
    assert result['errors'][0].get('device_id') is None
    assert not result['errors'][0].get('path')


def test_valid_configuration_has_the_same_publication_contract(setup):
    session, runtime = setup
    result = validate(session, runtime, sample())
    assert result['status'] == 'validated' and result['errors'] == []


def test_final_device_compilation_retains_the_actual_device_location(setup):
    session, runtime = setup
    state = sample()
    state['devices'].append({**deepcopy(state['devices'][0]), 'device_id': 'SIM-CUSTOM-02', 'display_name': '第二台定制风机'})
    state['bindings'].append(dict(device_id='SIM-CUSTOM-02', instruction_id='CUSTOM-START', wire=wire(2)))
    state['devices'][1]['fields'][0]['value'] = 'invalid'
    result = validate(session, runtime, state)
    assert result['status'] == 'invalid'
    assert result['errors'][0]['device_id'] == 'SIM-CUSTOM-02'
    assert result['errors'][0]['path'][:2] == ['devices', 1]


def test_published_device_metadata_failure_retains_location_without_saving(setup):
    session, runtime = setup
    state = sample()
    payload = dict(state=state, base_revision=c.snapshot(session, runtime)['base_revision'])
    payload['revision'] = c.process(session, runtime, payload)['revision']
    assert c.process(session, runtime, payload, publish=True)['status'] == 'published'
    before = c.CUSTOM_PATH.read_bytes()
    state['devices'][0]['fields'][0]['unit'] = 'kW'
    result = c.process(session, runtime, dict(state=state, base_revision=c.snapshot(session, runtime)['base_revision']))
    assert result['status'] == 'invalid'
    assert result['errors'][0]['device_id'] == 'SIM-CUSTOM-01'
    assert result['errors'][0]['path'][:2] == ['devices', 0]
    assert c.CUSTOM_PATH.read_bytes() == before
