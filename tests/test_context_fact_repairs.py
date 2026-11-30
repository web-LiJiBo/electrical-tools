"""Observations retain typed values, ownership, and collective source evidence."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from standard_knowledge_service_v2.application.context_facts import describes_observation
from standard_knowledge_service_v2.instruction_engine.simulation_catalog import SimulationCatalog
from standard_knowledge_service_v2.instruction_engine.simulation_inputs import collect_inputs


def observation(**changes):
    fact = dict(device_id='GAS-1', parameter='gas_accumulation_ml', operator='=',
                value=250, unit='mL', usage='current', source_text='GAS-1当前存气量250mL')
    fact.update(changes)
    return fact


def background(*facts):
    return SimpleNamespace(scenario={'context_kind': 'background'}, context_facts=list(facts))


def gas_profile(device_id='GAS-1'):
    return dict(device_id=device_id, device_type='gas_monitor',
                runtime_facts={'gas_accumulation_ml': 0},
                runtime_fact_fields={'gas_accumulation_ml': {'type': 'number', 'unit': 'mL'}},
                unit_definitions=[dict(symbol='L', base_unit='', scale=1, offset=0),
                                  dict(symbol='mL', base_unit='L', scale=.001, offset=0)])


@pytest.mark.parametrize('operator', ['=', '=='])
def test_numeric_json_string_observation_is_not_an_extra_execution_condition(operator):
    constraint = dict(parameter='gas_accumulation_ml', operator=operator, value='250', unit='mL')
    assert describes_observation(constraint, background(observation()))


def test_registered_units_and_explicit_field_path_match_the_same_observation():
    constraint = dict(parameter='runtime_facts.gas_accumulation_ml', operator='==', value='0.25', unit='L')
    assert describes_observation(constraint, background(observation()), devices=[gas_profile()])


@pytest.mark.parametrize('constraint', [
    dict(parameter='running', operator='=', value=0, unit=''),
    dict(parameter='running', operator='=', value='0', unit=''),
])
def test_boolean_observation_cannot_erase_a_numeric_constraint(constraint):
    assert not describes_observation(constraint, background(observation(parameter='running', value=False, unit='')))


@pytest.mark.parametrize('change', [
    dict(operator='>'), dict(value='251'), dict(unit='kV'),
    dict(condition='仅在设备满足试验前提时'), dict(device_id='GAS-2'),
])
def test_different_values_scope_and_real_conditions_are_not_observations(change):
    constraint = dict(parameter='gas_accumulation_ml', operator='=', value=250, unit='mL')
    constraint.update(change)
    assert not describes_observation(constraint, background(observation()))


def test_unscoped_constraint_is_not_assigned_between_different_device_observations():
    constraint = dict(parameter='gas_accumulation_ml', operator='=', value=250, unit='mL')
    assert not describes_observation(constraint, background(observation(), observation(device_id='GAS-2', value=300)))


def test_explicit_device_scope_can_match_its_own_observation():
    constraint = dict(device_id='GAS-1', parameter='gas_accumulation_ml', operator='==', value='250', unit='mL')
    assert describes_observation(constraint, background(observation(), observation(device_id='GAS-2', value=300)))


def pump_fixture(source, *, numeric=False):
    catalog = SimulationCatalog()
    ids = ['SIM-IEC-PUMP-01', 'SIM-MB-PUMP-01']
    profiles = {key: deepcopy(catalog.devices[key]) for key in ids}
    if numeric:
        for profile in profiles.values():
            profile.setdefault('runtime_facts', {})['temperature'] = 0
            profile.setdefault('runtime_fact_fields', {})['temperature'] = {'type': 'number', 'unit': '℃'}
    facts = [dict(device_id=key, parameter='temperature' if numeric else 'running', operator='==',
                  value=25 if numeric else False, unit='℃' if numeric else '',
                  value_text='25' if numeric else '停止', unit_text='℃' if numeric else '',
                  usage='current', source_text=source) for key in ids]
    return profiles, facts, catalog.scenarios['all_devices']


@pytest.mark.parametrize('source', [
    'SIM-IEC-PUMP-01和SIM-MB-PUMP-01目前均停止。',
    'SIM-IEC-PUMP-01和SIM-MB-PUMP-01是本次全部额定运行油泵，目前均停止。',
    '模拟冷却油泵1与模拟冷却油泵2当前都停止。',
])
def test_collective_observation_updates_each_named_device_and_keeps_the_source(source):
    profiles, facts, scene = pump_fixture(source)
    original = deepcopy(profiles)
    updates, skipped = collect_inputs(profiles, facts, {}, source + '请分别预览启动。', scene)
    assert skipped == []
    assert {(row['device_id'], row['field'], row['value']) for row in updates} == {
        ('SIM-IEC-PUMP-01', 'state.running', False), ('SIM-MB-PUMP-01', 'state.running', False)}
    assert all(row['sources'][0]['source_text'] == source for row in updates)
    assert profiles == original


def test_collective_numeric_observation_still_requires_literal_number_and_unit():
    source = 'SIM-IEC-PUMP-01和SIM-MB-PUMP-01当前温度均为25℃。'
    profiles, facts, scene = pump_fixture(source, numeric=True)
    updates, _ = collect_inputs(profiles, facts, {}, source, scene)
    assert [row['value'] for row in updates] == [25, 25]
    assert all(row['sources'][0]['value_evidence']['method'] == 'literal_numeric' for row in updates)
    facts[1]['value'] = 26
    with pytest.raises(ValueError):
        collect_inputs(profiles, facts, {}, source, scene)


@pytest.mark.parametrize('source', [
    'SIM-IEC-PUMP-01和SIM-MB-PUMP-01其中一台停止。',
    'SIM-IEC-PUMP-01和SIM-MB-PUMP-01部分停止。',
    'SIM-IEC-PUMP-01和SIM-MB-PUMP-01分别运行和停止。',
    'SIM-IEC-PUMP-01和SIM-MB-PUMP-01目前均运行，其中一台停止。',
    'SIM-IEC-PUMP-01和SIM-MB-PUMP-01目前均停止吗？',
])
def test_multi_device_observation_cannot_guess_which_device_has_the_status(source):
    profiles, facts, scene = pump_fixture(source)
    with pytest.raises(ValueError):
        collect_inputs(profiles, facts, {}, source, scene)


def test_collective_marker_for_another_fact_cannot_justify_numeric_update():
    source = 'SIM-IEC-PUMP-01和SIM-MB-PUMP-01目前均停止，其中一台温度25℃。'
    profiles, facts, scene = pump_fixture(source, numeric=True)
    with pytest.raises(ValueError):
        collect_inputs(profiles, facts, {}, source, scene)


def test_model_selected_target_cannot_disambiguate_an_unspecified_member():
    source = 'SIM-IEC-PUMP-01和SIM-MB-PUMP-01其中一台停止。'
    profiles, facts, scene = pump_fixture(source)
    for fact in facts:
        fact['target_text'] = fact['device_id']
    with pytest.raises(ValueError):
        collect_inputs(profiles, facts, {}, source, scene)


def test_collective_fact_cannot_borrow_the_owner_of_another_device():
    source = 'SIM-IEC-PUMP-01和SIM-MB-PUMP-01目前均停止。'
    profiles, facts, scene = pump_fixture(source)
    facts[0]['owner_id'] = 'SIM-TRANSFORMER-02'
    with pytest.raises(ValueError):
        collect_inputs(profiles, facts, {}, source, scene)


def test_collective_status_value_text_must_be_present_in_its_own_predicate():
    source = 'SIM-IEC-PUMP-01和SIM-MB-PUMP-01目前均运行。'
    profiles, facts, scene = pump_fixture(source)
    with pytest.raises(ValueError):
        collect_inputs(profiles, facts, {}, source, scene)


def test_explicit_owner_scope_must_match_the_fact_device():
    profile = gas_profile()
    profile['device_type'] = 'gas_monitor'
    scene = {'groups': [{'transformer': 'OWNER-1', 'gas_monitor': 'GAS-1'},
                        {'transformer': 'OWNER-2', 'gas_monitor': 'GAS-2'}]}
    constraint = dict(owner_id='OWNER-2', parameter='gas_accumulation_ml', operator='=', value=250, unit='mL')
    assert not describes_observation(constraint, background(observation()), devices=[profile], scenario=scene)
    constraint['owner_id'] = 'OWNER-1'
    assert describes_observation(constraint, background(observation()), devices=[profile], scenario=scene)


def test_individually_stated_opposite_statuses_keep_their_own_device_and_source():
    first = 'SIM-IEC-PUMP-01当前停止'
    second = 'SIM-MB-PUMP-01当前运行'
    profiles, facts, scene = pump_fixture(first)
    facts[1].update(value=True, value_text='运行', source_text=second)
    updates, skipped = collect_inputs(profiles, facts, {}, first + '，' + second, scene)
    assert skipped == []
    assert [(row['device_id'], row['value'], row['sources'][0]['source_text']) for row in updates] == [
        ('SIM-IEC-PUMP-01', False, first), ('SIM-MB-PUMP-01', True, second)]
