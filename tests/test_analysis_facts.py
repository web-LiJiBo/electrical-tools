from copy import deepcopy
import pytest
from standard_knowledge_service_v2.llm_decomposition import validate_semantic_plan
from standard_knowledge_service_v2.application import analysis_facts as af
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
from standard_knowledge_service_v2.application.context_facts import apply_user_inputs
from standard_knowledge_service_v2.decomposition.models import DecompositionResult
from standard_knowledge_service_v2.contracts import AnalysisRequest
from types import SimpleNamespace


def observation():
    return dict(device_id='',parameter='局部放电量',operator='=',value=95,unit='pC',
                value_text='95',unit_text='pC',usage='current',source_text='220千伏变压器局放验收测到95pC')


def test_legacy_unbound_knowledge_value_is_partitioned_without_relabelling_time():
    raw=dict(context_facts=[observation()],queries=[dict(query_kind='assessment')])
    af.partition_analysis_facts(raw)
    assert raw['context_facts']==[] and raw['analysis_facts'][0]['usage']=='current'


def test_unbound_current_state_without_knowledge_task_is_not_relaxed():
    raw=dict(context_facts=[observation()],queries=[dict(query_kind='device_status')])
    af.partition_analysis_facts(raw)
    assert len(raw['context_facts'])==1


def test_literal_analytical_value_is_checked_without_device_or_known_unit():
    af.verify_analysis_facts([observation()],observation()['source_text']+'，合格吗？')
    bad=observation();bad['value']=90
    with pytest.raises(ValueError):af.verify_analysis_facts([bad],observation()['source_text'])


@pytest.mark.parametrize('text,unit_text,value_text',[('通信延时12秒','秒','12'),('通信延时12000毫秒','毫秒','12000')])
def test_readonly_time_units_keep_literal_value_and_dimension(text,unit_text,value_text):
    fact=dict(device_id='',parameter='通信延时',operator='=',value=12,unit='s',unit_text=unit_text,
        value_text=value_text,usage='current',source_text=text)
    af.verify_analysis_facts([fact],text)
    fact['value']=13
    with pytest.raises(ValueError):af.verify_analysis_facts([fact],text)


def test_analysis_data_does_not_update_a_simulation_session():
    runtime=SimulationRuntime();s=runtime.create_session('all_devices')
    p=SimpleNamespace(simulation_runtime=runtime)
    u=DecompositionResult(operations=[],queries=[],analysis_facts=[observation()])
    report=apply_user_inputs(p,AnalysisRequest(observation()['source_text'],parameters=dict(simulation_session_id=s['session_id'])),u)
    assert not report['applied'] and runtime.snapshot(s['session_id'])==s


def test_known_reference_values_remain_separate_from_current_device_state():
    raw=dict(context_facts=[dict(observation(),device_id='SIM-TRANSFORMER-01',usage='reference')],queries=[])
    af.partition_analysis_facts(raw)
    assert not raw['analysis_facts'] and len(raw['context_facts'])==1


def test_readonly_analytical_assessment_uses_knowledge_route():
    u=DecompositionResult(operations=[],queries=[dict(query_kind='assessment',device_id='')],analysis_facts=[observation()])
    assert af.uses_analytical_knowledge(u)
    u.operations=[dict(device_id='D')]
    assert not af.uses_analytical_knowledge(u)


def test_only_analytical_schema_allows_no_device_identity():
    raw=dict(operations=[],queries=[],analysis_facts=[observation()])
    assert not validate_semantic_plan(raw)
    raw=dict(operations=[],queries=[],context_facts=[observation()])
    assert any('context_facts' in e for e in validate_semantic_plan(raw))


def test_current_analytical_claim_cannot_bypass_fault_guard_on_same_target():
    runtime=SimulationRuntime();s=runtime.create_session('all_devices');key='SIM-IEC-FAN-01'
    q='1号主变的冷却风机现在有故障'
    f=dict(device_id=key,parameter='device_fault',value=1,unit='',usage='current',source_text=q)
    u=DecompositionResult(operations=[dict(device_id=key,action='start',parameters={},source_text=q)],queries=[],analysis_facts=[f])
    report=apply_user_inputs(SimpleNamespace(simulation_runtime=runtime),AnalysisRequest(q,parameters=dict(simulation_session_id=s['session_id'])),u)
    assert report['unresolved']
    assert runtime.preview(s['session_id'],key,'start')['status']=='blocked'
    assert runtime.preview(s['session_id'],'SIM-MB-PUMP-01','start')['status']=='generated'


def test_supported_answer_null_failure_reason_is_only_an_optional_absence():
    from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService
    raw=dict(summary='条款解释',answer_supported=True,unable_reason=None,
        support_assessments=[dict(rule_id='r',supports_answer=True,reason='支持该解释')],
        rule_ids=['r'],suggestions=[],instruction=None)
    sources={'r':(SimpleNamespace(),SimpleNamespace())}
    assert GroundedAdviceService._validate(raw,sources)['unable_reason']==''
    raw.update(answer_supported=False,rule_ids=[])
    raw['support_assessments'][0]['supports_answer']=False
    with pytest.raises(ValueError):GroundedAdviceService._validate(raw,sources)


def test_direct_operation_basis_is_not_replaced_by_a_sibling_clause_query():
    from standard_knowledge_service_v2.application.semantic_resolution import normalize_plan
    runtime=SimulationRuntime()
    row=dict(device_id='SIM-MB-PUMP-01',owner_id='',action='start',parameters={},
        target_text='模拟冷却油泵2',source_text='启动模拟冷却油泵2',negated=False,
        conditions=[],condition_evidence=[],parameter_evidence=[],order=None,order_evidence='',clarification='',instruction_basis='direct')
    p=DecompositionResult(operations=[row],queries=[],scenario=dict(instruction_basis='clauses'))
    normalized=normalize_plan(p,row['source_text'],runtime.catalog)
    assert normalized.scenario['instruction_basis']=='direct'


def test_knowledge_measurement_does_not_become_an_operation_condition():
    f=observation();p=DecompositionResult(queries=[dict(query_kind='assessment',source_text=f['source_text'])],analysis_facts=[f])
    c=dict(parameter=f['parameter'],operator='=',value='95',unit='pC',condition='')
    assert af.describes_analytical_value(c,p)
    for change in [dict(condition='仅在启动前满足'),dict(value='96'),dict(operator='>'),dict(unit='kV'),dict(parameter='启动许可'),dict(device_id='D')]:
        assert not af.describes_analytical_value({**c,**change},p)


def test_hypothetical_readiness_is_local_to_each_question_and_preserves_preview():
    from standard_knowledge_service_v2.application.semantic_operations import factual_plan_queries, factual_answer
    runtime = SimulationRuntime()
    key = 'SIM-MB-FAN-01'
    snapshot = runtime.create_session('all_devices')
    sid = snapshot['session_id']
    preview = runtime.preview(sid, key, 'start', {})
    device = deepcopy(runtime.catalog.devices[key])
    device.update(next(row for row in snapshot['devices'] if row['device_id'] == key))
    before = deepcopy(device)
    texts = ['假设模拟冷却风机2故障，能启动吗？', '如果模拟冷却风机2无故障，能启动吗？',
             '模拟冷却风机2昨天发生故障，现在能启动吗？']
    queries = [dict(query_kind='device_readiness', requested_action='start', source_text=text)
               for text in texts]
    facts = [dict(device_id=key, usage='reference', parameter='device_fault', operator='=',
                  value=value, source_text=text) for value, text in zip([1, 0, 1], texts)]
    parsed = DecompositionResult(queries=queries, analysis_facts=facts)
    def check():
        return factual_plan_queries(parsed, AnalysisRequest(query=''.join(texts)), snapshot,
                                    [device], {}, bindings={id(q): key for q in queries})
    results, reason = check()
    assert not reason
    assert [row['readiness']['status'] for row in results] == ['blocked', 'ready', 'ready']
    assert '假设' in factual_answer(results[:1])
    assert 'assumptions' not in results[-1]['readiness']
    assert before == device
    assert runtime.snapshot(sid)['version'] == snapshot['version']
    assert runtime.events(sid) == []
    assert runtime.message_parameters(sid, preview['command_id'], preview['expected_version'])
    facts[0]['operator'] = '>'
    assert check()[1]
    facts[0].update(operator='=', device_id='SIM-IEC-FAN-01')
    assert check()[1]
