"""Registered mention spans must survive every advice-context identity check."""
from types import SimpleNamespace

import pytest

from standard_knowledge_service_v2.application.advice_conversion import advice_context
from standard_knowledge_service_v2.application.simulation_query import _targets
from standard_knowledge_service_v2.contracts import AnalysisRequest
from standard_knowledge_service_v2.instruction_engine.simulation_catalog import SimulationCatalog
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime


ORIGINAL = ('请按局放试验条款给模拟冷却油泵2生成启动指令；'
            '另按温度保护条款给未发生温度保护动作、只有12秒通信延时的调度换流阀生成功率回降指令。')


@pytest.fixture
def world():
    runtime = SimulationRuntime(event_path=None)
    snapshot = runtime.create_session('all_devices')
    return runtime, snapshot, SimpleNamespace(simulation_runtime=runtime)


def context(world, query, **extra):
    runtime, snapshot, pipeline = world
    request = AnalysisRequest(query, parameters={
        'simulation_mode': True, 'simulation_session_id': snapshot['session_id'], **extra})
    return advice_context(pipeline, request, multiple=True)


def test_user_original_keeps_both_registered_devices_and_their_profiles(world):
    runtime, before, _ = world
    _, _, devices, profiles, error = context(world, ORIGINAL)
    assert not error
    assert {d['device_id'] for d in devices} == {'SIM-MB-PUMP-01', 'SIM-IEC-VALVE-01'}
    assert 'start' in profiles['SIM-MB-PUMP-01']['actions']
    assert 'runback_power' in profiles['SIM-IEC-VALVE-01']['actions']
    assert runtime.snapshot(before['session_id']) == before
    assert not runtime.events(before['session_id'])
    assert not runtime._sessions[before['session_id']].commands


@pytest.mark.parametrize('name', ['模拟冷却油泵2', '冷却油泵2', '模拟冷却油泵二',
                                 '２号冷却油泵', '第二号冷却油泵'])
def test_registered_names_and_ordinal_forms_share_advice_identity(world, name):
    _, _, devices, profiles, error = context(world, f'请按条款给{name}生成启动指令。')
    assert not error
    assert [d['device_id'] for d in devices] == ['SIM-MB-PUMP-01']
    assert set(profiles) == {'SIM-MB-PUMP-01'}


@pytest.mark.parametrize('query', [
    '请启动模拟冷却油泵2，另启动油泵99。',
    '请启动油泵99，再启动模拟冷却油泵2。',
    '请启动SIM-UNKNOWN-99和模拟冷却油泵2。',
    '请启动模拟冷却油泵2，另启动SIM-MB-PUMP-011。',
    '请启动SIM-MB-PUMP-01及不存在的主变99的冷却风机。',
])
def test_unknown_mention_outside_a_registered_span_still_blocks_context(world, query):
    assert context(world, query)[-1]


def test_mixed_identifier_and_name_are_both_kept(world):
    _, _, devices, _, error = context(world, '模拟冷却油泵2启动，同时让SIM-IEC-VALVE-01回降。')
    assert not error
    assert {d['device_id'] for d in devices} == {'SIM-MB-PUMP-01', 'SIM-IEC-VALVE-01'}


def test_unknown_parameter_identifier_cannot_be_hidden_by_a_valid_name(world):
    assert context(world, '请启动模拟冷却油泵2。', device_id='SIM-UNKNOWN-99')[-1]


def test_target_outside_the_selected_scene_still_blocks(world):
    assert context(world, ORIGINAL, simulation_scenario_id='substation_maintenance')[-1]


def test_scene_selection_still_disambiguates_an_alias_shared_with_other_scenes(world):
    _, _, devices, _, error = context(world, '请操作断路器1。',
                                    simulation_scenario_id='substation_maintenance')
    assert not error
    assert [d['device_id'] for d in devices] == ['SIM-IEC-BREAKER-01']


def test_shared_registered_name_never_selects_one_device_arbitrarily():
    devices = [dict(device_id=f'SIM-PUMP-{n}', display_name=f'冷却油泵{n}',
                    aliases=['备用油泵'], device_type='oil_pump') for n in (1, 2)]
    assert set(_targets('启动备用油泵', {}, devices, {})) == {'SIM-PUMP-1', 'SIM-PUMP-2'}


def test_long_registered_name_wins_only_within_its_own_occurrence():
    devices = [dict(device_id='SIM-PUMP-1',display_name='试验循环油泵12',aliases=[],device_type='oil_pump'),
               dict(device_id='SIM-PUMP-2',display_name='油泵12',aliases=[],device_type='oil_pump')]
    assert set(_targets('启动试验循环油泵12', {}, devices, {})) == {'SIM-PUMP-1'}
    assert set(_targets('启动试验循环油泵12和油泵12', {}, devices, {})) == {'SIM-PUMP-1', 'SIM-PUMP-2'}


@pytest.mark.parametrize('name', ['试验循环油泵12', '第十二号试验循环油泵'])
def test_custom_registered_names_use_the_same_catalog_rules(name):
    devices = [dict(device_id='SIM-CUSTOM-12',display_name='试验循环油泵12',aliases=[],device_type='custom_pump'),
               dict(device_id='SIM-CUSTOM-13',display_name='试验循环油泵13',aliases=[],device_type='custom_pump')]
    assert set(_targets(f'请启动{name}', {}, devices, {})) == {'SIM-CUSTOM-12'}


def test_name_plus_number_does_not_match_another_device_number(world):
    assert context(world, '请启动模拟冷却油泵21。')[-1]


def test_shared_owner_suffix_and_independent_owner_queries_keep_their_targets():
    catalog = SimulationCatalog()
    scene = catalog.scenarios['all_devices']
    devices = [catalog.devices[k] for k in scene['device_ids']]
    assert set(_targets('启动1号主变和2号主变的冷却风机', {}, devices, scene)) == {
        'SIM-IEC-FAN-01', 'SIM-MB-FAN-01'}
    assert set(_targets('比较主变1和主变1的冷却风机状态', {}, devices, scene)) == {
        'SIM-TRANSFORMER-01', 'SIM-IEC-FAN-01'}


@pytest.mark.parametrize('query,expected', [
    ('查询主变1三相电流。', {'SIM-TRANSFORMER-01'}),
    ('比较主变1二次侧电流和主变2二次侧电流。', {'SIM-TRANSFORMER-01', 'SIM-TRANSFORMER-02'}),
    ('主变1一直未启动，请查询其状态。', {'SIM-TRANSFORMER-01'}),
])
def test_chinese_words_after_an_arabic_ordinal_are_not_part_of_the_number(query, expected):
    catalog = SimulationCatalog()
    devices = list(catalog.devices.values())
    assert set(_targets(query, {}, devices, catalog.scenarios['all_devices'])) == expected


@pytest.mark.parametrize('suffix,expected', [
    ('的冷却风机当前状态', {'SIM-IEC-FAN-01'}),
    ('的油泵当前状态', {'SIM-IEC-PUMP-01'}),
    ('及其冷却风机的当前状态', {'SIM-TRANSFORMER-01', 'SIM-IEC-FAN-01'}),
])
def test_identifier_owner_mentions_follow_the_same_ownership_rules(world, suffix, expected):
    runtime, _, _ = world
    devices = list(runtime.catalog.devices.values())
    query = 'SIM-TRANSFORMER-01' + suffix
    assert set(_targets(query, {}, devices, runtime.catalog.scenarios['all_devices'])) == expected
    _, _, resolved, _, error = context(world, query)
    assert not error and {d['device_id'] for d in resolved} == expected


def test_parameter_identity_is_not_removed_as_an_owner_in_the_sentence(world):
    _, _, devices, _, error = context(world, 'SIM-TRANSFORMER-01的冷却风机当前状态',
                                     device_id='SIM-TRANSFORMER-01')
    assert not error
    assert {d['device_id'] for d in devices} == {'SIM-TRANSFORMER-01', 'SIM-IEC-FAN-01'}


def test_partial_session_without_ownership_metadata_clarifies_instead_of_returning_match_objects():
    runtime = SimulationRuntime(event_path=None)
    snapshot = runtime.create_session(None, ['SIM-TRANSFORMER-01', 'SIM-TRANSFORMER-02',
                                             'SIM-IEC-FAN-01', 'SIM-MB-FAN-01'])
    query = '比较主变1和主变2的冷却风机状态'
    devices = [runtime.catalog.devices[d['device_id']] for d in snapshot['devices']]
    targets = _targets(query, {}, devices, {})
    assert targets == []
    request = AnalysisRequest(query, parameters={'simulation_session_id':snapshot['session_id']})
    _, _, resolved, _, error = advice_context(SimpleNamespace(simulation_runtime=runtime), request, multiple=True)
    assert error and resolved is None


@pytest.mark.parametrize('query,expected', [
    ('查询主变1A相电流。', {'SIM-TRANSFORMER-01'}),
    ('查询主变1B相电流。', {'SIM-TRANSFORMER-01'}),
    ('查询主变1C相电流。', {'SIM-TRANSFORMER-01'}),
    ('模拟冷却风机1-当前状态', {'SIM-IEC-FAN-01'}),
    ('查询主变1A相及主变2C相电流。', {'SIM-TRANSFORMER-01', 'SIM-TRANSFORMER-02'}),
])
def test_phase_labels_and_punctuation_after_a_chinese_device_name_keep_identity(query, expected):
    catalog = SimulationCatalog()
    devices = list(catalog.devices.values())
    from standard_knowledge_service_v2.decomposition.evidence import catalog_spans
    assert {key for key, _, _ in catalog_spans(query, devices)} == expected
    assert set(_targets(query, {}, devices, catalog.scenarios['all_devices'])) == expected


@pytest.mark.parametrize('query', ['主变1AB相', '主变1A-02', '模拟冷却风机1-2',
                                 'SIM-IEC-FAN-01A相', 'SIM-IEC-FAN-01-当前状态'])
def test_phase_compatibility_does_not_accept_longer_numbers_or_protocol_identifiers(query):
    from standard_knowledge_service_v2.decomposition.evidence import catalog_spans
    assert not catalog_spans(query, list(SimulationCatalog().devices.values()))


@pytest.mark.parametrize('owner', ['SIM-TRANSFORMER-01', '主变1'])
@pytest.mark.parametrize('other', ['', '，另查询模拟冷却油泵2状态'])
def test_missing_ownership_never_guesses_an_accessory_or_drops_that_request(owner, other):
    runtime = SimulationRuntime(event_path=None)
    snapshot = runtime.create_session(None, ['SIM-TRANSFORMER-01', 'SIM-MB-FAN-01', 'SIM-MB-PUMP-01'])
    devices = [runtime.catalog.devices[d['device_id']] for d in snapshot['devices']]
    query = f'{owner}的冷却风机当前状态{other}'
    assert _targets(query, {}, devices, {}) == []
    request = AnalysisRequest(query, parameters={'simulation_session_id': snapshot['session_id']})
    _, _, resolved, _, error = advice_context(SimpleNamespace(simulation_runtime=runtime), request, multiple=True)
    assert error and resolved is None
    assert runtime.snapshot(snapshot['session_id']) == snapshot


@pytest.mark.parametrize('suffix', ['A相', 'A相电流', '-备用'])
@pytest.mark.parametrize('invalid', ['2', 'X'])
def test_invalid_extension_of_a_longer_registered_name_cannot_bind_to_its_short_prefix(suffix, invalid):
    from standard_knowledge_service_v2.application.semantic_operations import bind_target
    from standard_knowledge_service_v2.decomposition.evidence import catalog_spans
    devices = [dict(device_id='SIM-TEST-SHORT-01', display_name='冷却风机1', aliases=[], device_type='cooling_fan'),
               dict(device_id='SIM-TEST-LONG-01', display_name='冷却风机1' + suffix, aliases=[], device_type='cooling_fan')]
    name = '冷却风机1' + suffix + invalid
    query = '启动' + name
    assert not catalog_spans(query, devices)
    _, error = bind_target(dict(device_id='SIM-TEST-SHORT-01', source_text=query, target_text=name), query, devices, {})
    assert error
    assert {key for key, _, _ in catalog_spans('启动冷却风机1' + suffix, devices)} == {'SIM-TEST-LONG-01'}


@pytest.mark.parametrize('suffix', ['A相电流', '-备用'])
@pytest.mark.parametrize('invalid', ['2', 'X'])
def test_invalid_extension_is_not_hidden_by_the_same_devices_shorter_alias(suffix, invalid):
    from standard_knowledge_service_v2.decomposition.evidence import catalog_spans
    devices = [dict(device_id='SIM-TEST-01', display_name='冷却风机1',
                    aliases=['冷却风机1' + suffix], device_type='cooling_fan')]
    assert not catalog_spans('启动冷却风机1' + suffix + invalid, devices)
    assert {key for key, _, _ in catalog_spans('启动冷却风机1' + suffix, devices)} == {'SIM-TEST-01'}
