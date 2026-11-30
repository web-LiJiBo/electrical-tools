from copy import deepcopy
from types import SimpleNamespace

import pytest

from standard_knowledge_service_v2.application.advice_conversion import advice_context
from standard_knowledge_service_v2.application.analysis_pipeline import AnalysisPipeline
from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService
from standard_knowledge_service_v2.contracts import AnalysisRequest
from standard_knowledge_service_v2.decomposition.models import DecompositionResult
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
from test_grounded_advice import Client, setup


def proposal():
    row = dict(text='启动额定油泵', device_id='SIM-MB-PUMP-01', action='start', parameters={}, rule_ids=['r1'],
               support=dict(reason='验收条件要求额定油泵运行', quotes=[dict(rule_id='r1', quote='测试条件满足时模拟分闸')]))
    return dict(summary='条款分析', answer_supported=True, support_assessments=[dict(rule_id='r1', supports_answer=True, reason='相关原文')],
                unable_reason='', rule_ids=['r1'], suggestions=[], instructions=[row])


def test_batch_proposals_keep_individual_targets_and_literal_support():
    pipeline, _, _, _ = setup()
    p = proposal(); second = deepcopy(p['instructions'][0]); second['device_id'] = 'SIM-IEC-PUMP-01'
    p['instructions'].append(second)
    sources = {'r1': (pipeline.retriever.repository.unit_for_rule('r1'), pipeline.retriever.repository.unit_for_rule('r1').rules[0])}
    value = GroundedAdviceService._validate(p, sources)
    assert [i['device_id'] for i in value['instructions']] == ['SIM-MB-PUMP-01', 'SIM-IEC-PUMP-01']
    assert value['instruction'] is None
    p['instructions'][0]['support']['quotes'][0]['quote'] = '原文没有的授权'
    with pytest.raises(ValueError): GroundedAdviceService._validate(p, sources)


def test_multi_device_advice_context_contains_each_snapshot_and_profile():
    runtime = SimulationRuntime(event_path=None); s = runtime.create_session('all_devices')
    pipeline = SimpleNamespace(simulation_runtime=runtime)
    r = AnalysisRequest('请依据条款为SIM-IEC-PUMP-01和SIM-MB-PUMP-01生成启动候选。', parameters={'simulation_session_id': s['session_id']})
    _, _, devices, profiles, error = advice_context(pipeline, r, multiple=True)
    assert not error
    assert {d['device_id'] for d in devices} == {'SIM-IEC-PUMP-01', 'SIM-MB-PUMP-01'}
    assert all('start' in profiles[d['device_id']]['actions'] for d in devices)


def test_supported_advice_replaces_old_unadopted_answer():
    pipeline, data, _, request = setup()
    p = proposal(); p['instructions'] = []
    data['answer']['text'] = '不应拼入的旧结论'
    GroundedAdviceService(Client(p)).enrich(pipeline, request, data)
    assert data['advice']['status'] == 'generated'
    assert '不应拼入' not in data['answer']['text']


def test_knowledge_subrequest_preserves_original_equipment_context():
    captured = {}
    pipeline = SimpleNamespace(_analyze_decomposed=lambda r, d, **kw: captured.update(query=r.query, entities=d.entities))
    r = AnalysisRequest('独立油室的气体继电器存气量120mL。请检索报警要求。')
    d = DecompositionResult(entities=[{'name':'气体继电器','type':'设备'}], operations=[], queries=[])
    q = dict(device_id='', target_text='报警要求', source_text='请检索报警要求。', query_kind='standard_query')
    AnalysisPipeline._question_response(pipeline, r, d, [q])
    assert captured['query'] == r.query
    assert {'name':'气体继电器','type':'设备'} in captured['entities']


def test_bridge_creates_one_batch_with_per_device_evidence_and_packets():
    from standard_knowledge_service_v2.application.clause_operation_bridge import execute_cited_plan
    from standard_knowledge_service_v2.contracts import AnalysisResponse
    runtime = SimulationRuntime(event_path=None); before = runtime.create_session('all_devices')
    ids = ['SIM-IEC-PUMP-01', 'SIM-MB-PUMP-01']
    query = '请依据条款分别为SIM-IEC-PUMP-01和SIM-MB-PUMP-01生成启动候选，只预览。'
    original = []
    for key in ids:
        original.append(dict(device_id=key, action='start', parameters={}, target_text=key, owner_id='',
                             source_text=query, parameter_evidence=[], condition_evidence=[], conditions=[],
                             order=None, order_evidence='', negated=False, clarification=''))
    original[0]['conditions']=['power_available == 1']
    original[0]['condition_evidence']=[{'kind':'user_condition','expression':'power_available == 1','source_text':query}]
    captured = []
    def analyze(request, plan, **kwargs):
        captured.append(plan)
        previews = [runtime.preview(before['session_id'], op['device_id'], op['action'], op['parameters']) for op in plan.operations]
        for p in previews:
            assert p['status'] == 'generated'
            assert runtime.generate_message(before['session_id'], p['command_id'], p['expected_version'], {})['engineering_value'] is True
        return AnalysisResponse('test', 'generated', {'answer': {'text':'2条候选，未执行'}, 'simulation_batch': {'items':[{'preview':p} for p in previews], 'generated_count':2}})
    pipeline = SimpleNamespace(simulation_runtime=runtime, _analyze_decomposed=analyze)
    base, _, _, _ = setup(); unit=base.retriever.repository.unit_for_rule('r1')
    items=[dict(text='测试启动', device_id=key, action='start', parameters={}, rule_ids=['r1'], operation=deepcopy(op)) for key,op in zip(ids,original)]
    items[0]['operation']['conditions']=[]
    items[0]['operation']['condition_evidence']=[]
    data={'decomposition':DecompositionResult(source='model_api', valid=True, intent='instruction', operations=original, queries=[]).to_dict(),
          'advice':{'device_snapshots':[]}, 'answer':{'text':'测试依据'}}
    state, reason=execute_cited_plan(pipeline, AnalysisRequest(query, parameters={'simulation_mode':True}), data, items,
                    {'r1':(unit,unit.rules[0])}, before, {key:runtime.catalog.devices[key] for key in ids})
    assert state=='generated' and not reason and len(captured)==1
    assert len(captured[0].clause_context['operations'])==2
    assert captured[0].operations[0]['conditions']==['power_available == 1']
    assert data['simulation_batch']['generated_count']==2
    assert runtime.snapshot(before['session_id'])['devices']==before['devices']


def test_per_operation_evidence_and_packet_provenance():
    from standard_knowledge_service_v2.application.clause_proposals import operation_evidence
    context={'evidence':[{'rule_id':'r1'},{'rule_id':'r2'}], 'operations':[
        dict(device_id='SIM-MB-PUMP-01',action='start',order=None,rule_ids=['r1']),
        dict(device_id='SIM-IEC-PUMP-01',action='start',order=None,rule_ids=['r2'])]}
    e=operation_evidence(context,dict(device_id='SIM-MB-PUMP-01',action='start',order=None))
    assert e==[{'rule_id':'r1'}]
    runtime=SimulationRuntime(event_path=None);s=runtime.create_session('all_devices')
    p=runtime.preview(s['session_id'],'SIM-MB-PUMP-01','start',{},evidence=e)
    packet=runtime.generate_message(s['session_id'],p['command_id'],p['expected_version'],{})
    assert packet['analysis_evidence']==e


@pytest.mark.parametrize('business_ids', [None, ['SIM-MB-PUMP-01','SIM-IEC-PUMP-01']])
def test_independent_unsupported_task_does_not_block_supported_candidate(business_ids):
    from standard_knowledge_service_v2.application.clause_operation_bridge import execute_cited_plan
    from standard_knowledge_service_v2.application.semantic_operations import operation_previews
    from standard_knowledge_service_v2.contracts import AnalysisResponse
    runtime=SimulationRuntime(event_path=None);snap=runtime.create_session('all_devices')
    query='请依据条款分别启动SIM-MB-PUMP-01和SIM-IEC-PUMP-01，只预览。'
    ops=[dict(device_id=key,action='start',parameters={},target_text=key,owner_id='',source_text=query,
              parameter_evidence=[],condition_evidence=[],conditions=[],order=None,order_evidence='',negated=False,clarification='')
         for key in ['SIM-MB-PUMP-01','SIM-IEC-PUMP-01']]
    pipeline=SimpleNamespace(simulation_runtime=runtime)
    def analyze(request,plan,**kw):
        from standard_knowledge_service_v2.application.operation_review import review_packet
        packet=review_packet(query,plan,{})
        assert len(packet['operations'])==2
        assert [row['review_role'] for row in packet['operations']]==['candidate','diagnostic_only']
        devices=[{**runtime.catalog.devices[d['device_id']],**d} for d in snap['devices']]
        state,data,evidence,warnings=operation_previews(pipeline,request,snap,devices,runtime.catalog.scenarios['all_devices'],plan)
        return AnalysisResponse('test',state,data,evidence,warnings)
    pipeline._analyze_decomposed=analyze
    base,_,_,_=setup();unit=base.retriever.repository.unit_for_rule('r1')
    data={'decomposition':DecompositionResult(source='model_api',valid=True,intent='instruction',operations=ops,queries=[]).to_dict(),
          'advice':{'device_snapshots':[]},'answer':{'text':'测试依据'}}
    item=dict(device_id=ops[0]['device_id'],action='start',parameters={},rule_ids=['r1'],operation=ops[0])
    state,reason=execute_cited_plan(pipeline,AnalysisRequest(query,parameters={'simulation_mode':True,**({'device_ids':business_ids} if business_ids else {})}),data,[item],
                                  {'r1':(unit,unit.rules[0])},snap,runtime.catalog.devices)
    assert not reason and state=='partial'
    assert data['simulation_preview']['candidate']['target']=='SIM-MB-PUMP-01'
    assert data['advice']['unsupported_operations'][0]['device_id']=='SIM-IEC-PUMP-01'


def test_batch_rejects_a_device_action_outside_its_own_catalog():
    pipeline, _, _, _ = setup(); unit=pipeline.retriever.repository.unit_for_rule('r1')
    with pytest.raises(ValueError, match='unsupported device action'):
        GroundedAdviceService._validate(proposal(), {'r1':(unit,unit.rules[0])}, {'SIM-MB-PUMP-01':{'stop':{}}})


def test_non_citation_limitation_does_not_cancel_supported_operation():
    pipeline, _, _, _ = setup(); unit=pipeline.retriever.repository.unit_for_rule('r1')
    p=proposal();p['suggestions']=[dict(text='状态查询不构成动作授权。',purpose='limitation',rule_ids=[])]
    assert len(GroundedAdviceService._validate(p,{'r1':(unit,unit.rules[0])})['instructions'])==1


def test_unadopted_candidate_does_not_cancel_fully_cited_operation():
    pipeline,_,_,_=setup();unit=pipeline.retriever.repository.unit_for_rule('r1')
    sources={'r1':(unit,unit.rules[0]),'unused':(unit,unit.rules[0])}
    p=proposal()
    assert GroundedAdviceService._validate(p,sources)['unassessed_rule_ids']==['unused']
    p['instructions'][0]['rule_ids']=['unused']
    with pytest.raises(ValueError):GroundedAdviceService._validate(p,sources)


def test_state_support_is_separate_from_answer_only_and_unsupported():
    pipeline,_,_,_=setup();unit=pipeline.retriever.repository.unit_for_rule('r1');sources={'r1':(unit,unit.rules[0])}
    p=proposal();p['support_assessments'][0]['support_kind']='required_state'
    assert len(GroundedAdviceService._validate(p,sources)['instructions'])==1
    p['support_assessments'][0]['support_kind']='answer_only'
    with pytest.raises(ValueError):GroundedAdviceService._validate(p,sources)
    p['support_assessments'][0].update(support_kind='required_state',supports_answer=False)
    with pytest.raises(ValueError):GroundedAdviceService._validate(p,sources)


def test_quote_may_use_provided_complete_source_without_losing_qualifier():
    pipeline,_,_,_=setup();unit=pipeline.retriever.repository.unit_for_rule('r1')
    unit.metadata['source']={'source_text':'测试条件满足时（如有）模拟分闸，其他条件仍须核验。'}
    p=proposal();p['instructions'][0]['support']['quotes'][0]['quote']='测试条件满足时（如有）模拟分闸'
    assert GroundedAdviceService._validate(p,{'r1':(unit,unit.rules[0])})['instructions']
    p['instructions'][0]['support']['quotes'][0]['quote']='测试条件无条件满足可以模拟分闸'
    with pytest.raises(ValueError):GroundedAdviceService._validate(p,{'r1':(unit,unit.rules[0])})


def test_conditional_candidate_binding_excludes_review_only_diagnostics():
    from standard_knowledge_service_v2.application.operation_review import validate_review
    op=dict(device_id='SIM-MB-PUMP-01',action='start',parameters={},conditions=['power_available == 1'],order=None,
            negated=False,clarification='')
    diagnostic=dict(device_id='SIM-IEC-PUMP-01',action='stop',parameters={},conditions=[],order=None,negated=False,
                    clarification='',review_role='diagnostic_only',diagnostic_reason='无停止依据')
    tasks=[dict(op,review_role='candidate'),diagnostic]
    raw=dict(approved=True,items=[dict(index=i,matches_request=True,reason='原任务及处置一致',**{k:row[k] for k in ('device_id','action','parameters')}) for i,row in enumerate(tasks)],
             missing_requests=[],has_negation=False,has_conditions=True,has_order=False,reason='支持项满足编译约束，另一项仅诊断')
    result=validate_review(raw,tasks,dict(operations=[op],conditions=True,order=False),'仅在供电正常时启动油泵')
    assert result['status']=='approved'


def test_advisor_does_not_drop_retrieved_rule_at_rank_eleven():
    pipeline,data,_,request=setup(); original=pipeline.retriever.repository.unit_for_rule('r1')
    units={}
    for n in range(12):
        unit=deepcopy(original);unit.rules[0].rule_id=f'r{n}';units[f'r{n}']=unit
    pipeline.retriever.repository.unit_for_rule=lambda key:units.get(key)
    data['selected_rule']={'rule_id':'r0'};data['matching']={'rules':[{'rule_id':f'r{n}'} for n in range(12)]}
    class Capture:
        packet=None
        def complete(self,system,user):
            import json
            self.packet=json.loads(user)
            raise TimeoutError()
    client=Capture();GroundedAdviceService(client).enrich(pipeline,request,data)
    assert 'r10' in [row['rule_id'] for row in client.packet['clauses']]
