from types import SimpleNamespace as NS
import pytest
from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService


def result():
    return dict(summary='通信延时不能替代温度保护触发。', answer_supported=True,
        support_assessments=[dict(rule_id='r', supports_answer=True, support_kind='direct_action', reason='解释触发范围')],
        unable_reason='', rule_ids=['r'], suggestions=[], instructions=[],
        operation_assessments=[dict(device_id='d', action='runback_power', source_text='延时就回降吗',
            order=None, supported=False, reason='原文触发为温度保护', rule_ids=['r'])])


def test_negative_operation_can_have_supported_explanation():
    sources={'r': (NS(metadata={}), NS(content='温度保护动作后回降'))}
    checked=GroundedAdviceService._validate(result(), sources)
    assert checked['answer_supported'] and not checked['instructions']
    assert not checked['operation_assessments'][0]['supported']


def test_same_operation_cannot_be_both_rejected_and_proposed():
    raw=result()
    raw['instructions']=[dict(text='回降',device_id='d',action='runback_power',parameters={},rule_ids=['r'],
        support=dict(reason='温度保护',quotes=[dict(rule_id='r',quote='温度保护动作后回降')]),
        operation=dict(source_text='延时就回降吗',order=None))]
    with pytest.raises(ValueError):
        GroundedAdviceService._validate(raw, {'r':(NS(metadata={}),NS(content='温度保护动作后回降'))})


def test_independent_positive_item_survives_negative_assessment():
    raw=result()
    raw['operation_assessments'].append(dict(device_id='d',action='runback_power',source_text='温度保护后回降',
        order=None,supported=True,reason='温度保护触发',rule_ids=['r']))
    raw['instructions']=[dict(text='回降',device_id='d',action='runback_power',parameters={},rule_ids=['r'],
        support=dict(reason='温度保护',quotes=[dict(rule_id='r',quote='温度保护动作后回降')]),
        operation=dict(source_text='温度保护后回降',order=None))]
    checked=GroundedAdviceService._validate(raw, {'r':(NS(metadata={}),NS(content='温度保护动作后回降'))})
    assert len(checked['instructions'])==1 and len(checked['operation_assessments'])==2


def test_parameter_context_resolves_question_before_simulated_preset():
    from standard_knowledge_service_v2.application.advice_parameters import parameter_context
    device=dict(device_id='d',runtime_facts={'runback_target_mw':80})
    profiles={'d':dict(actions={'runback_power':dict(parameter='target_power_mw',unit='MW',configured_parameter_fact='runback_target_mw')})}
    rows=parameter_context('回降到75MW',{}, {}, [device],profiles)
    assert rows[0]['parameters']=={'target_power_mw':75}
    assert rows[0]['parameter_sources'][0]['origin']=='question'
    assert rows[0]['configured_target']==80 and rows[0]['differs_from_configuration']
    conflict=parameter_context('回降到75MW',{'action_parameters':{'target_power_mw':70}}, {}, [device],profiles)
    assert conflict[0]['status']=='unresolved' and not conflict[0]['parameters']


def test_target_guard_never_overwrites_conflicting_model_value():
    from standard_knowledge_service_v2.application.advice_parameters import check_proposal_parameters
    row=dict(device_id='d',action='runback_power',order=None,status='resolved',parameters={'target_power_mw':75})
    item=dict(device_id='d',action='runback_power',parameters={'target_power_mw':80})
    with pytest.raises(ValueError): check_proposal_parameters([item],[row])
    assert item['parameters']['target_power_mw']==80
    item['parameters']={}
    check_proposal_parameters([item],[row])
    assert item['parameters']=={'target_power_mw':75}


def test_global_support_contradiction_is_still_rejected():
    raw=result();raw['answer_supported']=False;raw['unable_reason']='矛盾'
    with pytest.raises(ValueError):
        GroundedAdviceService._validate(raw, {'r':(NS(metadata={}),NS(content='温度保护动作后回降'))})


def test_supported_answer_can_omit_unused_failure_reason():
    raw=result();raw.pop('unable_reason')
    checked=GroundedAdviceService._validate(raw, {'r':(NS(metadata={}),NS(content='温度保护动作后回降'))})
    assert checked['unable_reason']==''


def test_failed_advice_clears_old_chapter_and_candidates():
    from standard_knowledge_service_v2.application.grounded_advice import _advice_failure
    data=dict(advice=dict(status='unavailable'),answer=dict(text='旧整章原文',conclusion='旧结论'),
        candidate_instruction={'payload':{'old':True}},simulation_preview={'status':'generated'})
    _advice_failure(data)
    assert '旧' not in data['answer']['text']
    assert not data.get('candidate_instruction') and not data.get('simulation_preview')


def test_advice_context_reuses_registered_base_name(monkeypatch):
    from standard_knowledge_service_v2.application import advice_conversion as m
    device=dict(device_id='d',display_name='调度换流阀（IEC61850）',device_type='pole_controller',
        aliases=[],actions={},protocol='IEC61850',state={},runtime_facts={})
    snapshot=dict(devices=[device],scenario_id='s')
    runtime=NS(snapshot=lambda sid:snapshot,catalog=NS(devices={'d':device},scenarios={}))
    monkeypatch.setattr(m,'simulation_runtime',lambda p:runtime)
    monkeypatch.setattr(m,'view_snapshot',lambda p,r,s:s)
    request=NS(query='调度换流阀回降到75MW',parameters={'simulation_session_id':'s'})
    _,_,devices,_,error=m.advice_context(NS(),request,multiple=True)
    assert not error and devices[0]['device_id']=='d'


def test_actual_blocked_conversion_is_shown_before_provisional_analysis():
    from standard_knowledge_service_v2.application.grounded_advice import show_conversion_status
    data=dict(advice=dict(conversion=dict(status='blocked',reason='超出范围')),
        answer=dict(text='条款支持回降。'))
    show_conversion_status(data)
    assert data['answer']['text'].startswith('本次未生成指令：超出范围')
    assert '条款支持回降' in data['answer']['text']
