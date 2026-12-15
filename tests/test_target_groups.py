from copy import deepcopy
from types import SimpleNamespace

import pytest

from standard_knowledge_service_v2.application.semantic_operations import _bind_plan_targets, plan_coverage, catalog_context
from standard_knowledge_service_v2.contracts import AnalysisRequest
from standard_knowledge_service_v2.instruction_engine.simulation_catalog import SimulationCatalog


def plan(query, target, members, *, action='start'):
    operations = [dict(device_id=key, target_text=target, source_text=query, owner_id=owner,
                       action=action, parameters={}, conditions=[], order=None, order_evidence='',
                       negated=False, clarification='', clarification_kind='none') for key, owner in members]
    return SimpleNamespace(operations=operations, queries=[], prohibitions=[], clarifications=[],
                           actions=[action], requested_output={'kind':'candidate','source_text':query},
                           request_controls={'analysis_only':False,'source_text':''})


def binding(query, target, members, *, devices=None, profile=None):
    catalog = SimulationCatalog()
    understanding = plan(query, target, members)
    devices = list(catalog.devices.values()) if devices is None else devices
    profile = catalog.scenarios['all_devices'] if profile is None else profile
    result, error = _bind_plan_targets(understanding, AnalysisRequest(query), devices, profile)
    return understanding, result, error, devices, profile


@pytest.mark.parametrize('target', ['一号和二号主变的冷却油泵','主变1和2的冷却油泵','主变1和主变2的冷却油泵'])
def test_shared_owner_group_binds_each_accessory(target):
    query = f'给{target}各生成启动指令'
    u, bindings, error, devices, profile = binding(query,target,[('SIM-IEC-PUMP-01','SIM-TRANSFORMER-01'),('SIM-MB-PUMP-01','SIM-TRANSFORMER-02')])
    assert not error, error
    assert set(bindings.values()) == {'SIM-IEC-PUMP-01','SIM-MB-PUMP-01'}
    assert not plan_coverage(u,query,devices,profile)


def test_two_devices_share_one_plural_phrase_without_single_reference_cache_collision():
    query='把两台新能源逆变器的有功设为165kW，只预览'
    _, bindings, error, _, _ = binding(query,'两台新能源逆变器',[('SIM-IEC-INVERTER-01',''),('SIM-MB-INVERTER-01','')])
    assert not error, error
    assert len(bindings)==2 and len(set(bindings.values()))==2


def test_plural_group_cannot_omit_one_member():
    query='给两台新能源逆变器生成指令'
    _, _, error, _, _ = binding(query,'两台新能源逆变器',[('SIM-IEC-INVERTER-01','')])
    assert error


def test_two_of_three_devices_remains_ambiguous():
    catalog=SimulationCatalog();devices=deepcopy(list(catalog.devices.values()))
    third=deepcopy(catalog.devices['SIM-IEC-INVERTER-01']);third.update(device_id='SIM-TEST-INVERTER-03',display_name='新能源逆变器（第三台）')
    devices.append(third)
    _, _, error, _, _ = binding('给两台新能源逆变器生成指令','两台新能源逆变器',[('SIM-IEC-INVERTER-01',''),('SIM-MB-INVERTER-01','')],devices=devices)
    assert error


def test_wrong_owner_is_not_accepted_as_group_membership():
    _, _, error, _, _ = binding('启动一号和二号主变的冷却油泵','一号和二号主变的冷却油泵',[('SIM-IEC-PUMP-01','SIM-TRANSFORMER-02'),('SIM-MB-PUMP-01','SIM-TRANSFORMER-01')])
    assert error


def test_unknown_shared_owner_is_not_dropped_when_model_omits_it():
    _, _, error, _, _ = binding('启动主变1和3的冷却油泵','主变1和3的冷却油泵',[('SIM-IEC-PUMP-01','SIM-TRANSFORMER-01')])
    assert error


def test_custom_registered_type_name_supports_plural_binding():
    devices=[dict(device_id='SIM-LOOP-A',display_name='循环泵甲',device_type='process_loop',device_type_name='循环泵',aliases=[]),
             dict(device_id='SIM-LOOP-B',display_name='循环泵乙',device_type='process_loop',device_type_name='循环泵',aliases=[])]
    _, bindings, error, _, _ = binding('给两台循环泵生成启动预览','两台循环泵',[('SIM-LOOP-A',''),('SIM-LOOP-B','')],devices=devices,profile={})
    assert not error, error
    assert set(bindings.values())=={'SIM-LOOP-A','SIM-LOOP-B'}


def test_single_ambiguous_name_is_not_treated_as_plural():
    _, _, error, _, _=binding('给新能源逆变器生成指令','新能源逆变器',[('SIM-IEC-INVERTER-01',''),('SIM-MB-INVERTER-01','')])
    assert error


def test_shared_suffix_model_labels_can_be_grounded_without_rewriting_original_source():
    query='给一号和二号主变的油泵生成启动预览'
    u=plan(query,'', [('SIM-IEC-PUMP-01','SIM-TRANSFORMER-01'),('SIM-MB-PUMP-01','SIM-TRANSFORMER-02')])
    u.operations[0]['target_text']='一号主变的油泵';u.operations[1]['target_text']='二号主变的油泵'
    original=deepcopy(u.operations);c=SimulationCatalog()
    bindings,error=_bind_plan_targets(u,AnalysisRequest(query),list(c.devices.values()),c.scenarios['all_devices'])
    assert not error, error
    assert set(bindings.values())=={'SIM-IEC-PUMP-01','SIM-MB-PUMP-01'} and u.operations==original


def test_first_model_context_receives_verified_collective_members():
    from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
    pipeline=SimpleNamespace(simulation_runtime=SimulationRuntime(event_path=None))
    query='给一号和二号主变的油泵生成启动预览；两台新能源逆变器设为175kW'
    packet=catalog_context(pipeline,AnalysisRequest(query,parameters={'simulation_scenario_id':'all_devices'}))
    assert {frozenset(r['device_ids']) for r in packet['collective_references']}=={
        frozenset(['SIM-IEC-PUMP-01','SIM-MB-PUMP-01']),frozenset(['SIM-IEC-INVERTER-01','SIM-MB-INVERTER-01'])}


def test_specific_named_scope_does_not_expand_to_every_device_of_the_type():
    devices=[dict(device_id='SIM-EAST-A',display_name='东区循环泵甲',device_type='process_loop',device_type_name='循环泵',aliases=[]),
             dict(device_id='SIM-EAST-B',display_name='东区循环泵乙',device_type='process_loop',device_type_name='循环泵',aliases=[]),
             dict(device_id='SIM-WEST',display_name='西区循环泵',device_type='process_loop',device_type_name='循环泵',aliases=[])]
    query='给所有西区循环泵生成启动预览'
    _,_,error,_,_=binding(query,'所有西区循环泵',[(d['device_id'],'') for d in devices],devices=devices,profile={})
    assert error
    _,bound,error,_,_=binding(query,'所有西区循环泵',[('SIM-WEST','')],devices=devices,profile={})
    assert not error and set(bound.values())=={'SIM-WEST'}


def test_derived_numbered_name_scope_does_not_expand_to_other_locations():
    from standard_knowledge_service_v2.application.target_groups import catalog_group_evidence
    devices=[dict(device_id=f'SIM-{area}-{i}',display_name=f'{label}循环泵{i}',
                  device_type='process_loop',device_type_name='循环泵',aliases=[])
             for area,label in [('EAST','东区'),('WEST','西区')] for i in (1,2)]
    evidence=catalog_group_evidence('给所有西区循环泵生成启动预览',devices,{})
    assert list(evidence.values())==[frozenset({'SIM-WEST-1','SIM-WEST-2'})]
    query='给所有西区循环泵生成启动预览'
    _,_,error,_,_=binding(query,'所有西区循环泵',[(d['device_id'],'') for d in devices],devices=devices,profile={})
    assert error


def test_member_coverage_is_checked_for_each_collective_occurrence():
    query='两台新能源逆变器有功设为160kW；两台新能源逆变器无功设为20kvar'
    u=plan(query,'两台新能源逆变器',[('SIM-IEC-INVERTER-01',''),('SIM-MB-INVERTER-01','')])
    u.operations[0].update(source_text=query.split('；')[0],action='adjust_active_power')
    u.operations[1].update(source_text=query.split('；')[1],action='adjust_reactive_power')
    u.actions=['adjust_active_power','adjust_reactive_power'];c=SimulationCatalog()
    _,error=_bind_plan_targets(u,AnalysisRequest(query),list(c.devices.values()),c.scenarios['all_devices'])
    assert error


def test_complete_different_collective_tasks_are_both_accepted():
    query='两台新能源逆变器有功设为160kW；两台新能源逆变器无功设为20kvar'
    members=[('SIM-IEC-INVERTER-01',''),('SIM-MB-INVERTER-01','')]
    u=plan(query,'两台新能源逆变器',members+members)
    for i,op in enumerate(u.operations):op.update(source_text=query.split('；')[i//2],action=['adjust_active_power','adjust_reactive_power'][i//2])
    c=SimulationCatalog();bound,error=_bind_plan_targets(u,AnalysisRequest(query),list(c.devices.values()),c.scenarios['all_devices'])
    assert not error and len(bound)==4
