import json
from copy import deepcopy

from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService, _advice_failure
from standard_knowledge_service_v2.application.request_review_budget import review_scope
from standard_knowledge_service_v2.decomposition.model_errors import ModelCallError
from test_grounded_advice import setup


class Sequence:
    def __init__(self,*outputs):
        self.outputs=outputs;self.calls=[]
    def complete(self,system,user):
        self.calls.append((system,json.loads(user)))
        value=self.outputs[min(len(self.calls)-1,len(self.outputs)-1)]
        if isinstance(value,Exception):raise value
        return json.dumps(value,ensure_ascii=False)


def sample():
    pipeline,data,good,request=setup()
    good['instruction']=None
    good['scope_assessments']=[dict(rule_id='r1',quote='测试条件满足时模拟分闸',applicability='applicable',reason='合成测试来源')]
    bad=deepcopy(good);bad['scope_assessments'][0]['rule_id']='not-in-sources'
    return pipeline,data,good,bad,request


def test_bad_reference_is_repaired_then_checked_by_the_same_validator():
    p,d,good,bad,r=sample();client=Sequence(bad,good)
    with review_scope() as budget:GroundedAdviceService(client).enrich(p,r,d)
    assert d['advice']['status']=='generated'
    assert len(client.calls)==2 and budget.used==1
    assert d['advice_output_review']['status']=='corrected'
    assert not (d.get('candidate_instruction') or {}).get('payload')


def test_legal_output_uses_no_review_calls():
    p,d,good,_,r=sample();client=Sequence(good)
    with review_scope() as budget:GroundedAdviceService(client).enrich(p,r,d)
    assert d['advice']['status']=='generated' and len(client.calls)==1 and budget.used==0


def test_persistent_bad_reference_obeys_existing_shared_budget():
    p,d,_,bad,r=sample();client=Sequence(bad)
    with review_scope() as budget:
        budget.used=2
        GroundedAdviceService(client).enrich(p,r,d)
    assert d['advice']['status']=='unavailable'
    assert len(client.calls)==2 and budget.used==3


def test_authentication_failure_during_repair_stops_without_further_attempts():
    p,d,_,bad,r=sample();client=Sequence(bad,ModelCallError('authentication_failed'))
    with review_scope() as budget:GroundedAdviceService(client).enrich(p,r,d)
    assert len(client.calls)==2 and budget.used==1
    assert d['advice']['reason_code']=='authentication_failed'


def test_repair_cannot_add_an_instruction_that_was_not_in_the_original_advice():
    p,d,good,bad,r=sample();changed=deepcopy(good)
    changed['instruction']=dict(device_id='SIM-IEC-BREAKER-01',action='trip',parameters={},rule_ids=['r1'],text='建议分闸')
    client=Sequence(bad,changed)
    with review_scope() as budget:GroundedAdviceService(client).enrich(p,r,d)
    assert d['advice']['status']=='unavailable' and not (d.get('candidate_instruction') or {}).get('payload')
    assert budget.used==3 and len(client.calls)==4


def test_advice_failure_preserves_known_missing_target_without_claiming_a_clause_conclusion():
    d=dict(advice={'error_code':'invalid_model_output'},advice_parameter_resolution=[dict(device_id='SIM-A',action='set',status='unresolved',reason='尚无可用的操作目标值，请补充目标值（单位：MW）。')],decomposition={'requested_output':{'kind':'candidate'}})
    _advice_failure(d)
    assert '条款分析未完成' in d['answer']['text']
    assert '目标值' in d['answer']['text'] and 'MW' in d['answer']['text']
    assert d['advice']['answer_supported'] is False


def test_readonly_failure_does_not_talk_about_instruction_generation():
    d=dict(advice={'error_code':'invalid_model_output'},decomposition={'requested_output':{'kind':'answer'}})
    _advice_failure(d)
    assert '条款分析未完成' in d['answer']['text']
    assert '未生成指令' not in d['answer']['text']


def test_reference_repair_cannot_upgrade_overall_support_using_a_new_source():
    from types import SimpleNamespace
    from standard_knowledge_service_v2.application.advice_output_review import review_advice_output
    unit=SimpleNamespace(metadata={});rule=SimpleNamespace(content='测试条件满足时模拟分闸')
    sources={'r1':(unit,rule),'r2':(unit,rule)}
    old=dict(summary='原来源不支持回答',answer_supported=False,unable_reason='无支持来源',rule_ids=[],suggestions=[],instruction=None,
             support_assessments=[dict(rule_id='r1',supports_answer=False,reason='不支持')],
             scope_assessments=[dict(rule_id='bad',quote=rule.content,applicability='applicable',reason='坏编号')])
    new=deepcopy(old);new.update(answer_supported=True,rule_ids=['r2'],summary='转为支持',unable_reason='')
    new['scope_assessments'][0]['rule_id']='r1';new['support_assessments'].append(dict(rule_id='r2',supports_answer=True,reason='新增来源'))
    client=Sequence(new);checked,report=review_advice_output(client,'',{'clauses':[{'rule_id':'r1'},{'rule_id':'r2'}]},old,lambda x:GroundedAdviceService._validate(x,sources,{}))
    assert checked is None and report['status']=='failed'


def test_literal_quote_repair_cannot_change_known_applicability():
    from types import SimpleNamespace
    from standard_knowledge_service_v2.application.advice_output_review import review_advice_output
    unit=SimpleNamespace(metadata={});rule=SimpleNamespace(content='测试条件满足时模拟分闸');sources={'r1':(unit,rule)}
    old=dict(summary='范围不同',answer_supported=True,unable_reason='',rule_ids=['r1'],suggestions=[],instruction=None,
             support_assessments=[dict(rule_id='r1',supports_answer=True,reason='仅解释范围差异')],
             scope_assessments=[dict(rule_id='r1',quote='不是原文',applicability='not_applicable',reason='范围不同')])
    new=deepcopy(old);new['scope_assessments'][0].update(quote=rule.content,applicability='applicable')
    checked,report=review_advice_output(Sequence(new),'',{'clauses':[{'rule_id':'r1'}]},old,lambda x:GroundedAdviceService._validate(x,sources,{}))
    assert checked is None and report['status']=='failed'


def test_valid_negative_advice_does_not_trigger_repair():
    p,d,good,_,r=sample()
    good.update(answer_supported=False,unable_reason='来源不足',rule_ids=[],suggestions=[],support_assessments=[dict(rule_id='r1',supports_answer=False,reason='不足')])
    client=Sequence(good)
    with review_scope() as budget:GroundedAdviceService(client).enrich(p,r,d)
    assert len(client.calls)==1 and budget.used==0 and d['advice']['status']=='unsupported'
