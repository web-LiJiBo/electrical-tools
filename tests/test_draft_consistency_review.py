import importlib
import importlib.util
import json
from copy import deepcopy

import pytest


def module(name):
    path='standard_knowledge_service_v2.application.'+name
    assert importlib.util.find_spec(path), '缺少程序核对与有界AI复核实现'
    return importlib.import_module(path)


def profiles():
    return {'SIM-A':dict(device_id='SIM-A',display_name='试验逆变器1',aliases=[],device_type='inverter',
        actions={'adjust_active_power':dict(parameter='power_kw',unit='kW',display_name='有功功率调整')})}


def draft(text='将有功功率调整为130kW'):
    return dict(device_id='SIM-A',action='adjust_active_power',parameters={'power_kw':120},text=text,
                rule_ids=['r'],operation=dict(order=None,conditions=[],source_text='设置为120kW'))


class Client:
    def __init__(self, responses): self.responses=iter(responses);self.calls=[]
    def complete(self, system, user):
        self.calls.append((system,json.loads(user)))
        value=next(self.responses)
        if isinstance(value,Exception):raise value
        return value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)


def reply(text='将有功功率调整为120kW',status='corrected'):
    return {'items':[dict(index=0,status=status,text=text,reason='保留已核验目标') ]}


@pytest.mark.parametrize('text', ['将有功功率调整为120kW','将有功功率调整为0.12MW',
                                 '当前功率130kW，将有功功率调整为120kW',
                                 '将有功功率调整为120kW（待确认）'])
def test_normal_or_equivalent_draft_needs_no_extra_model_call(text):
    m=module('draft_consistency');client=Client([])
    items=[draft(text)];kept,report=m.review_drafts(client,'设置为120kW',{},items,profiles())
    assert kept==items and not client.calls and report['status']=='passed'


def test_background_stopped_state_is_not_an_extra_stop_command():
    m=module('draft_consistency');p=profiles()
    p['SIM-A']['actions']={'start':dict(parameter=None,unit='',display_name='启动')}
    item=dict(device_id='SIM-A',action='start',parameters={},text='在停止状态下启动风机')
    client=Client([]);kept,report=m.review_drafts(client,'启动风机',{},[item],p)
    assert kept==[item] and not client.calls


@pytest.mark.parametrize('text',['检修闭锁解除后启动油泵','确认无闭锁后启动油泵',
                                 '解除检修闭锁后启动油泵','停止许可满足后启动油泵'])
def test_action_preconditions_are_not_extra_actions(text):
    m=module('draft_consistency');p=profiles()
    p['SIM-A']['actions']={'start':dict(parameter=None,unit='',display_name='启动')}
    item=dict(device_id='SIM-A',action='start',parameters={},text=text)
    client=Client([]);kept,report=m.review_drafts(client,text,{},[item],p)
    assert kept==[item] and not client.calls


def test_explicit_target_after_current_measurement_without_comma_is_still_checked():
    m=module('draft_consistency');client=Client([reply()])
    kept,report=m.review_drafts(client,'设置120kW',{},[draft('当前功率100kW调整为130kW')],profiles())
    assert len(client.calls)==1 and report['status']=='corrected' and kept[0]['parameters']=={'power_kw':120}


@pytest.mark.parametrize('restriction',['不进行直流闭锁','不应触发直流闭锁','未执行直流闭锁'])
def test_negated_dc_blocking_is_a_restriction_not_an_added_command(restriction):
    m=module('draft_consistency');p=profiles()
    p['SIM-A']['actions']={'runback_power':dict(parameter='target_power_mw',unit='MW',display_name='功率回降')}
    item=dict(device_id='SIM-A',action='runback_power',parameters={'target_power_mw':80},
              text='功率回降至80MW，'+restriction)
    client=Client([]);kept,report=m.review_drafts(client,'回降但不闭锁直流',{},[item],p)
    assert kept==[item] and not client.calls


def test_ai_may_correct_text_but_never_change_operation_or_source():
    m=module('draft_consistency');client=Client([reply()]);items=[draft()];before=deepcopy(items)
    kept,report=m.review_drafts(client,'设置为120kW',{'power_kw':120},items,profiles())
    assert len(client.calls)==1 and len(kept)==1 and report['status']=='corrected'
    assert kept[0]['text']=='将有功功率调整为120kW'
    assert {k:v for k,v in kept[0].items() if k!='text'}=={k:v for k,v in before[0].items() if k!='text'}
    assert items==before


@pytest.mark.parametrize('text',['目标有功功率130kW','目标值为130kW','启动风机与否待确认'])
def test_obvious_target_labels_and_undecided_drafts_trigger_review(text):
    m=module('draft_consistency')
    if text.startswith('启动'):
        p=profiles();p['SIM-A']['actions']={'start':dict(parameter=None,unit='',display_name='启动')}
        item=dict(device_id='SIM-A',action='start',parameters={},text=text)
        answer=reply('启动风机')
    else:p=profiles();item=draft(text);answer=reply()
    client=Client([answer])
    kept,report=m.review_drafts(client,'用户的明确请求',{},[item],p)
    assert kept and len(client.calls)==1 and report['status']=='corrected'


def test_claimed_approval_with_wrong_number_is_checked_again_and_capped_at_three():
    m=module('draft_consistency');client=Client([reply('调整为130kW','consistent')]*4)
    kept,report=m.review_drafts(client,'设置为120kW',{},[draft()],profiles())
    assert not kept and len(client.calls)==3 and report['status']=='unresolved'
    assert report['failed_indexes']==[0]


def test_no_numeric_target_cannot_hide_a_failed_numeric_repair():
    m=module('draft_consistency');client=Client([reply('按要求操作')]*3)
    kept,report=m.review_drafts(client,'设置为120kW',{},[draft()],profiles())
    assert not kept and len(client.calls)==3


def test_one_batch_budget_includes_existing_review_and_reserves_final_operation_review():
    budget=module('request_review_budget');m=module('draft_consistency')
    client=Client([reply(),reply(),reply()])
    with budget.review_scope() as state:
        budget.review_completion(client,'existing-review','{}',kind='operation')
        kept,report=m.review_drafts(client,'设置为120kW',{},[draft()],profiles(),reserve=1)
        assert kept and state.used==2
        budget.review_completion(client,'final-review','{}',kind='operation')
        with pytest.raises(Exception,match='复核'):
            budget.review_completion(client,'forbidden-fourth','{}',kind='operation')
    assert len(client.calls)==3


def test_extra_response_fields_cannot_change_the_target():
    m=module('draft_consistency');bad=reply();bad['items'][0]['parameters']={'power_kw':130}
    client=Client([bad]*3);items=[draft()]
    kept,report=m.review_drafts(client,'设置为120kW',{},items,profiles())
    assert not kept and items[0]['parameters']=={'power_kw':120}


def test_failed_item_does_not_drop_an_independent_clean_draft():
    m=module('draft_consistency');client=Client([reply(status='unresolved')]*3)
    kept,report=m.review_drafts(client,'设置两项',{},[draft(),draft('调整为120kW')],profiles())
    assert kept==[draft('调整为120kW')] and report['failed_indexes']==[0]


def test_nested_and_separate_scopes_keep_request_counts_isolated():
    m=module('request_review_budget');client=Client(['{}']*3)
    with m.review_scope() as first:
        m.review_completion(client,'x','{}',kind='draft')
        with m.review_scope() as nested:
            assert nested is first and nested.used==1
    with m.review_scope() as second:
        assert second.used==0


def test_unserializable_review_input_finishes_without_looping():
    import subprocess
    import sys
    script='''from standard_knowledge_service_v2.application.draft_consistency import review_drafts
p={'SIM-A':dict(device_id='SIM-A',display_name='逆变器1',actions={'adjust_active_power':dict(parameter='power_kw',unit='kW')})}
i=dict(device_id='SIM-A',action='adjust_active_power',parameters={'power_kw':120},text='调整为130kW')
class C:
 def complete(self,*args):raise AssertionError('invalid packet must not reach API')
kept,report=review_drafts(C(),'设置120kW',{'bad':{1}},[i],p)
assert not kept and report['calls']==0
'''
    try:
        result=subprocess.run([sys.executable,'-c',script],capture_output=True,text=True,timeout=5)
    except subprocess.TimeoutExpired:
        pytest.fail('复核输入序列化失败后发生无进展循环')
    assert result.returncode==0,result.stderr


def test_parallel_requests_have_separate_hard_limits():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    m=module('request_review_budget');barrier=Barrier(2)
    def run(_):
        client=Client(['{}']*3)
        with m.review_scope() as state:
            barrier.wait(timeout=5)
            for _ in range(3):m.review_completion(client,'x','{}',kind='draft')
            return state.used
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(run,[0,1]))==[3,3]


def cited_pipeline(monkeypatch, *, dependent=False):
    from types import SimpleNamespace as NS
    from test_grounded_advice import setup
    from test_semantic_operation_plan import planned_app
    from test_review_numeric_hypothesis_guards import cited_proposal
    from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService
    base,_,_,_=setup();unit=base.retriever.repository.unit_for_rule('r1')
    unit.rules[0].content='合成测试来源：逆变器有功可调整，油泵可启动。'
    unit.text=unit.rules[0].content
    query=('先把SIM-IEC-INVERTER-01有功设为120kW，成功后再启动模拟冷却油泵2。' if dependent
           else '按测试条款把SIM-IEC-INVERTER-01有功设为120kW，另外启动模拟冷却油泵2。两项独立，只预览。')
    ops=[]
    for i,(key,action) in enumerate([('SIM-IEC-INVERTER-01','adjust_active_power'),('SIM-MB-PUMP-01','start')]):
        ops.append(dict(device_id=key,action=action,parameters={'power_kw':120} if i==0 else {},
            source_text=query,target_text='SIM-IEC-INVERTER-01' if i==0 else '模拟冷却油泵2',owner_id='',
            parameter_evidence=[dict(parameter='power_kw',value_text='120',unit_text='kW',source_text=query,role='target')] if i==0 else [],
            condition_evidence=[],conditions=[],order=i+1 if dependent else None,order_evidence=query if dependent else '',
            negated=False,clarification='',instruction_basis='clauses'))
    app,params,before,_=planned_app(monkeypatch,query,ops)
    original=app.decomposer.complete
    def complete(system,user):
        raw=original(system,user)
        if 'OPERATION_PLAN_REVIEW' not in system:
            data=json.loads(raw);data['scenario']['instruction_basis']='clauses'
            return json.dumps(data,ensure_ascii=False)
        return raw
    monkeypatch.setattr(app.decomposer,'complete',complete)
    app.retriever=NS(repository=base.retriever.repository,last_trace=None,
        match=lambda *_:NS(rules=[NS(rule=unit.rules[0],rank=1,combined_score=1)],matched_entities=[],warnings=[]))
    proposal=cited_proposal(query,120,130,unit.rules[0].content)
    proposal['instructions'][0]['operation']=deepcopy(ops[0])
    proposal['instructions'].append(dict(text='启动模拟冷却油泵2',device_id=ops[1]['device_id'],action='start',parameters={},
        operation=deepcopy(ops[1]),rule_ids=['r1'],support=dict(reason='测试来源支持启动',quotes=[dict(rule_id='r1',quote=unit.rules[0].content)])))
    proposal['operation_assessments']=[dict(device_id=op['device_id'],action=op['action'],source_text=query,
        order=op['order'],supported=True,reason='合成来源支持操作',rule_ids=['r1']) for op in ops]
    class Advice:
        def __init__(self):self.repairs=[];self.correct=True
        def complete(self,system,user):
            if 'DRAFT_CONSISTENCY_REVIEW' in system:
                self.repairs.append(json.loads(user))
                return json.dumps(reply() if self.correct else reply('调整为130kW','consistent'),ensure_ascii=False)
            return json.dumps(proposal,ensure_ascii=False)
    client=Advice();app.advisor=GroundedAdviceService(client)
    return app,params,before,query,client


def test_real_cited_pipeline_repairs_before_commands_and_final_review_sees_the_text(monkeypatch):
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    app,params,before,query,client=cited_pipeline(monkeypatch)
    response=app.analyze(AnalysisRequest(query,parameters=params))
    assert response.status=='generated',response.data.get('answer')
    data=response.data
    assert data['draft_consistency']['status']=='corrected' and len(client.repairs)==1
    assert data['ai_review']=={'used':2,'limit':3,'counts':{'draft':1,'operation':1}}
    assert data['advice']['instructions'][0]['parameters']=={'power_kw':120}
    assert '130kW' not in data['advice']['instructions'][0]['text']
    review=json.loads(app._test_review_calls[0][1])
    assert review['clause_basis']['drafts'][0]['text']=='将有功功率调整为120kW'
    assert app.simulation_runtime.snapshot(before['session_id'])==before


@pytest.mark.parametrize('dependent',[False,True])
def test_failed_draft_is_local_but_a_dependent_group_cannot_skip_it(monkeypatch,dependent):
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    app,params,before,query,client=cited_pipeline(monkeypatch,dependent=dependent);client.correct=False
    response=app.analyze(AnalysisRequest(query,parameters=params));data=response.data
    commands=app.simulation_runtime._sessions[before['session_id']].commands
    assert data['draft_consistency']['failed_indexes']==[0]
    assert len(client.repairs)==2 and data['ai_review']['used']<=3
    if dependent:
        assert not commands and not (data.get('candidate_instruction') or {}).get('payload')
    else:
        assert len(commands)==1
        assert data['simulation_preview']['candidate']['target']=='SIM-MB-PUMP-01'
    assert all('130kW' not in item['text'] for item in data['advice']['instructions'])


def test_final_operation_recheck_cannot_make_a_fourth_review_call(monkeypatch):
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    from semantic_fixture_helpers import approve_review_packet
    app,params,before,query,client=cited_pipeline(monkeypatch)
    advice_complete=client.complete
    def advice(system,user):
        if 'DRAFT_CONSISTENCY_REVIEW' in system and not client.repairs:
            client.repairs.append(json.loads(user))
            return json.dumps(reply('调整为130kW','consistent'))
        return advice_complete(system,user)
    client.complete=advice
    original=app.decomposer.complete;reviews=[]
    def complete(system,user):
        if 'OPERATION_PLAN_REVIEW' in system:
            reviews.append(user)
            response=approve_review_packet(json.loads(user))
            response.update(approved=False,reason='总判定与逐项故意矛盾，需复核')
            return json.dumps(response)
        return original(system,user)
    monkeypatch.setattr(app.decomposer,'complete',complete)
    response=app.analyze(AnalysisRequest(query,parameters=params))
    assert response.data['ai_review']=={'used':3,'limit':3,'counts':{'draft':2,'operation':1}}
    assert len(reviews)==1 and not app.simulation_runtime._sessions[before['session_id']].commands
    assert response.data['operation_review']['reason_code']=='review_limit_reached'
