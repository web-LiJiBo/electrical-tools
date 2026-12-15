from types import SimpleNamespace

import pytest

from standard_knowledge_service_v2.application.semantic_operations import _bind_plan_targets, plan_coverage
from standard_knowledge_service_v2.contracts import AnalysisRequest
from standard_knowledge_service_v2.instruction_engine.simulation_catalog import SimulationCatalog


def accessory_plan(query, targets):
    rows = [dict(device_id=key, target_text=target, owner_id=owner, query_kind='device_status',
                 source_text=query, requested_fields=['running'], clarification='') for key,target,owner in targets]
    return SimpleNamespace(operations=[],queries=rows,prohibitions=[],clarifications=[],actions=[],
        requested_output={'kind':'answer','source_text':''},request_controls={'analysis_only':False,'source_text':''})


@pytest.mark.parametrize('combined_both',[False,True])
def test_coordinated_accessories_keep_their_individual_directory_identities(combined_both):
    query='二号主变的风机和油泵现在都在运行吗？'
    combined='二号主变的风机和油泵'
    plan=accessory_plan(query,[('SIM-MB-FAN-01',combined if combined_both else '二号主变的风机','SIM-TRANSFORMER-02'),
                               ('SIM-MB-PUMP-01',combined,'SIM-TRANSFORMER-02')])
    catalog=SimulationCatalog();devices=list(catalog.devices.values());profile=catalog.scenarios['all_devices']
    bound,error=_bind_plan_targets(plan,AnalysisRequest(query),devices,profile)
    assert not error,error
    assert set(bound.values())=={'SIM-MB-FAN-01','SIM-MB-PUMP-01'}
    assert not plan_coverage(plan,query,devices,profile)


def test_coordinated_accessory_query_cannot_drop_a_requested_role():
    query='二号主变的风机和油泵现在都在运行吗？'
    plan=accessory_plan(query,[('SIM-MB-FAN-01','二号主变的风机','SIM-TRANSFORMER-02')])
    catalog=SimulationCatalog()
    assert plan_coverage(plan,query,list(catalog.devices.values()),catalog.scenarios['all_devices'])


def test_different_explicit_owners_cannot_share_the_first_owners_accessories():
    query='二号主变的风机和一号主变的油泵现在都在运行吗？'
    plan=accessory_plan(query,[('SIM-MB-FAN-01','二号主变的风机','SIM-TRANSFORMER-02'),
                               ('SIM-MB-PUMP-01','一号主变的油泵','SIM-TRANSFORMER-02')])
    catalog=SimulationCatalog()
    _,error=_bind_plan_targets(plan,AnalysisRequest(query),list(catalog.devices.values()),catalog.scenarios['all_devices'])
    assert error


def numeric_plan(query, value=185, literal_value='185', literal_unit=''):
    from standard_knowledge_service_v2.decomposition.models import DecompositionResult
    operation=dict(device_id='SIM-IEC-INVERTER-01',action='adjust_active_power',owner_id='',target_text='新能源逆变器（IEC61850）',
                   parameters={'power_kw':value},source_text=query,negated=False,conditions=[],order=None,order_evidence='',
                   parameter_evidence=[dict(parameter='power_kw',value_text=literal_value,unit_text=literal_unit,source_text=query,role='target')],
                   condition_evidence=[],clarification='',instruction_basis='direct')
    return DecompositionResult(intent='instruction',operations=[operation],queries=[],
        requested_output={'kind':'candidate','source_text':query},request_controls={'analysis_only':False,'source_text':''})


def resolve_numeric(plan,query,business):
    from standard_knowledge_service_v2.application.semantic_resolution import normalize_plan
    from standard_knowledge_service_v2.application.action_parameters import resolve_operation_parameters
    catalog=SimulationCatalog();normalized=normalize_plan(plan,query,catalog,{'action_parameters':business})
    op=normalized.operations[0];device=catalog.devices[op['device_id']]
    values,sources,error=resolve_operation_parameters(query,device['actions'][op['action']],op['parameters'],business,op,device)
    return normalized,values,sources,error


@pytest.mark.parametrize('suffix',['','，工单号JOB-185'])
def test_business_target_does_not_become_a_numeric_fragment_inside_identifiers(suffix):
    query='给新能源逆变器（IEC61850）生成有功设定指令'+suffix+'。'
    normalized,values,sources,error=resolve_numeric(numeric_plan(query),query,{'power_kw':185})
    assert not error,error
    assert values=={'power_kw':185}
    assert normalized.operations[0]['parameter_evidence']==[]
    assert sources[0]['origin']=='business_parameters'


def test_real_converted_question_target_keeps_its_evidence_and_source():
    query='把新能源逆变器（IEC61850）的有功设为0.185MW。'
    normalized,values,sources,error=resolve_numeric(numeric_plan(query,literal_value='0.185',literal_unit='MW'),query,{'power_kw':185})
    assert not error and values=={'power_kw':185}
    assert normalized.operations[0]['parameter_evidence']
    assert {r['origin'] for r in sources}=={'question','business_parameters'}


def test_real_question_business_conflict_remains_a_conflict():
    query='把新能源逆变器（IEC61850）的有功设为180kW。'
    normalized,values,sources,error=resolve_numeric(numeric_plan(query,value=180,literal_value='180',literal_unit='kW'),query,{'power_kw':185})
    assert normalized.operations[0]['parameter_evidence']
    assert error and '180' in error and '185' in error and not values


def test_invalid_rate_is_not_replaced_with_a_valid_business_power():
    query='把新能源逆变器（IEC61850）的有功设为30kW/s。'
    _,values,_,error=resolve_numeric(numeric_plan(query,value=30,literal_value='30',literal_unit='kW'),query,{'power_kw':30})
    assert error and not values


def test_unbound_shared_business_field_is_not_broadcast_to_two_operations():
    from copy import deepcopy
    from standard_knowledge_service_v2.application.semantic_resolution import normalize_plan
    from standard_knowledge_service_v2.application.action_parameters import bind_business_parameters
    query='给两台新能源逆变器生成有功设定指令。'
    plan=numeric_plan(query);second=deepcopy(plan.operations[0]);second['device_id']='SIM-MB-INVERTER-01';plan.operations.append(second)
    catalog=SimulationCatalog();normalized=normalize_plan(plan,query,catalog,{'action_parameters':{'power_kw':185}})
    with pytest.raises(ValueError,match='多个操作'):
        bind_business_parameters(normalized.operations,catalog.devices,{'power_kw':185})
