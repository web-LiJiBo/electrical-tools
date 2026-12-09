"""Program regressions; real API acceptance is recorded separately."""
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from standard_knowledge_service_v2.contracts import AnalysisRequest
from standard_knowledge_service_v2.decomposition.models import DecompositionResult
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime


def plan_fixture():
    runtime = SimulationRuntime(event_path=None)
    snap = runtime.create_session('all_devices')
    query = '启动SIM-MB-PUMP-01，另外对SIM-IEC-VALVE-01执行反吹，两项独立，只预览。'
    ops = [dict(device_id=key, target_text=key, owner_id='', action=action, parameters={},
        parameter_evidence=[], condition_evidence=[], source_text=query, negated=False,
        conditions=[], order=None, order_evidence='', clarification=reason,
        clarification_kind='action_not_configured' if reason else 'none')
        for key, action, reason in [('SIM-MB-PUMP-01', 'start', ''),
            ('SIM-IEC-VALVE-01', 'alarm', '未配置反吹动作，请补充动作及报文映射')]]
    plan = DecompositionResult(intent='instruction', source='model_api', operations=ops, queries=[],
        actions=['start', 'alarm'], scenario={'query_kind':'operation', 'instruction_basis':'direct'})
    request = AnalysisRequest(query, parameters={'simulation_mode':True, 'simulation_session_id':snap['session_id']})
    devices = [{**runtime.catalog.devices[d['device_id']], **d} for d in snap['devices']]
    return runtime, snap, devices, plan, request


def test_independent_clarification_reaches_review_and_never_becomes_another_action():
    from standard_knowledge_service_v2.application.semantic_resolution import clarification_questions
    from standard_knowledge_service_v2.application.generation_diagnostics import attach_generation_diagnostics
    from standard_knowledge_service_v2.application.operation_review import review_packet, validate_review
    from standard_knowledge_service_v2.application.semantic_operations import operation_previews
    r, snap, devices, plan, request = plan_fixture()
    original = deepcopy(plan.operations)
    assert clarification_questions(plan, r.catalog, query=request.query, parameters=request.parameters) == []
    packet = review_packet(request.query, plan, {})
    attach_generation_diagnostics(NS(simulation_runtime=r), request, plan, packet)
    assert packet['operations'][1]['review_role'] == 'diagnostic_only'
    assert packet['operations'][1]['clarification'] == original[1]['clarification']
    raw = dict(approved=True, items=[dict(index=i, matches_request=True, reason='处置正确',
        device_id=op['device_id'], action=op['action'], parameters=op['parameters']) for i, op in enumerate(original)],
        missing_requests=[], has_negation=False, has_conditions=False, has_order=False, reason='完整覆盖')
    assert validate_review(raw, packet['operations'], query=request.query)['status'] == 'approved'
    plan.generation_diagnostics = packet['generation_diagnostics']
    result = operation_previews(NS(simulation_runtime=r), request, snap, devices, r.catalog.scenarios['all_devices'], plan)
    rows = result[1]['simulation_batch']['items']
    assert [x['preview']['status'] for x in rows] == ['generated', 'blocked']
    assert rows[1]['preview']['command_id'] is None and rows[1]['preview']['candidate'] is None
    assert plan.operations == original


@pytest.mark.parametrize('restriction', ['order', 'identity', 'global', 'shared_condition'])
def test_genuine_global_or_dependent_clarification_is_not_bypassed(restriction):
    from standard_knowledge_service_v2.application.semantic_resolution import clarification_questions
    r, _, _, plan, request = plan_fixture()
    if restriction == 'order':
        for i, op in enumerate(plan.operations):
            op.update(order=i+1, order_evidence=request.query)
    elif restriction == 'identity':
        plan.operations[1]['target_text'] = 'SIM-MB-PUMP-01'
    elif restriction == 'global':
        plan.clarifications = ['操作要求存在未解决的全局冲突']
    else:
        for op in plan.operations:
            op.update(conditions=['permission == 1'], condition_evidence=[dict(source_text='两项均须有许可')])
    assert clarification_questions(plan, r.catalog, query=request.query, parameters=request.parameters)


def test_empty_action_is_allowed_only_in_server_diagnostic_review_item():
    from standard_knowledge_service_v2.application.operation_review import validate_review
    op = dict(device_id='SIM-A', action='', parameters={}, order=None, conditions=[], clarification='缺动作')
    raw = dict(approved=True, items=[dict(index=0, matches_request=True, reason='诊断正确', device_id='SIM-A', action='', parameters={})],
        missing_requests=[], has_negation=False, has_conditions=False, has_order=False, reason='已说明缺口')
    assert validate_review(raw, [op], query='给SIM-A反吹')['status'] != 'approved'
    op.update(review_role='diagnostic_only', diagnostic_reason='缺动作')
    assert validate_review(raw, [op], query='给SIM-A反吹')['status'] == 'approved'


def parameter_fixture():
    profiles = {'FAN':dict(actions={'set_ratio':dict(parameter='ratio', unit='%', parameter_type='number')}),
                'FILTER':dict(actions={'reset':dict(parameter=None)}),
                'FAN2':dict(actions={'set_ratio':dict(parameter='ratio', unit='%', parameter_type='number')})}
    ops = [dict(device_id='FAN', action='set_ratio', parameters={'ratio':35}, source_text='设置FAN送风比例',
        order=None, parameter_evidence=[]), dict(device_id='FILTER', action='reset', parameters={}, source_text='复位FILTER', order=None)]
    return ops, profiles


def test_unique_business_parameter_is_scoped_and_source_preserved_in_advice():
    from standard_knowledge_service_v2.application.advice_parameters import parameter_context
    ops, profiles = parameter_fixture()
    rows = parameter_context('设置FAN送风比例并复位FILTER', {'action_parameters':{'ratio':35}},
        {'operations':ops}, [{'device_id':key} for key in ('FAN','FILTER')], profiles)
    row = rows[0]
    assert row['status'] == 'resolved' and row['parameters'] == {'ratio':35}
    assert row['parameter_sources'][0]['origin'] == 'business_parameters'


def test_business_binding_does_not_broadcast_to_multiple_eligible_operations():
    from standard_knowledge_service_v2.application.action_parameters import bind_business_parameters
    ops, profiles = parameter_fixture()
    assert bind_business_parameters(ops, profiles, {'ratio':35}) == [{'ratio':35}, {}]
    ops.append({**ops[0], 'device_id':'FAN2'})
    with pytest.raises(ValueError, match='多个|多条'):
        bind_business_parameters(ops, profiles, {'ratio':35})
    with pytest.raises(ValueError, match='未.*对应|不适用'):
        bind_business_parameters(ops, profiles, {'unknown':1})


def test_business_parameter_does_not_override_explicit_question_target():
    from standard_knowledge_service_v2.application.advice_parameters import parameter_context
    ops, profiles = parameter_fixture()
    ops[0].update(source_text='设置FAN送风比例为40%', parameters={'ratio':40},
        parameter_evidence=[dict(parameter='ratio', role='target', value_text='40', unit_text='%', source_text='设置FAN送风比例为40%')])
    row = parameter_context('设置FAN送风比例为40%，复位FILTER', {'action_parameters':{'ratio':35}},
        {'operations':ops}, [{'device_id':key} for key in ('FAN','FILTER')], profiles)[0]
    assert row['status'] == 'unresolved' and not row['parameters']


@pytest.mark.parametrize('restriction', ['', 'identity', 'order', 'unclassified', 'missing_request'])
def test_review_classified_action_gap_can_only_quarantine_an_independent_bound_item(restriction):
    from standard_knowledge_service_v2.application.generation_diagnostics import apply_review_action_gaps
    r, _, _, plan, request = plan_fixture()
    # The first model may pick the wrong available action without a clarification.
    plan.operations[1]['clarification'] = ''
    packet = dict(query=request.query, operations=deepcopy(plan.operations), generation_diagnostics=[],
        identity_resolution={'status':'verified'})
    review = dict(status='blocked', reason_code='review_rejected', reason='第二项没有所需动作', items=[
        dict(index=0,matches_request=True,reason='一致'),
        dict(index=1,matches_request=False,issue_kind='action_not_configured',reason='反吹未配置，不能用报警代替')])
    if restriction == 'identity':packet['identity_resolution']['status']='unresolved'
    elif restriction == 'order':packet['operations'][0].update(order=1,order_evidence=request.query)
    elif restriction == 'unclassified':review['items'][1].pop('issue_kind')
    elif restriction == 'missing_request':review['reason_code']='review_missing_requests'
    result = apply_review_action_gaps(review, packet)
    if restriction:
        assert result['status'] == 'blocked' and not packet['generation_diagnostics']
    else:
        assert result['status'] == 'approved'
        assert packet['generation_diagnostics'][0]['index'] == 1
        assert packet['generation_diagnostics'][0]['reason_code'] == 'action_not_configured'
        assert packet['operations'] == plan.operations


def test_action_gap_explanation_keeps_business_reason_instead_of_generic_state_warning():
    from standard_knowledge_service_v2.application.answer_summary import blocked_preview_summary
    preview = dict(reason_code='action_not_configured', explanation='反吹未配置，reset_filter为滤网复位，不能代替反吹。')
    text = blocked_preview_summary(preview, {'actions':{'reset_filter':{'display_name':'滤网复位'}}})
    assert '反吹' in text and 'reset_filter' not in text and '运行条件' not in text


def test_repeated_global_authorization_clarification_is_never_downgraded():
    from standard_knowledge_service_v2.application.semantic_resolution import clarification_questions
    r, _, _, plan, request = plan_fixture()
    reason = '两项操作都需要负责人授权，请确认整批已获批准'
    plan.operations[1].update(clarification=reason, clarification_kind='authorization')
    plan.clarifications = [reason]
    assert clarification_questions(plan, r.catalog, query=request.query) == [reason]


def test_independent_local_condition_survives_another_action_gap():
    from standard_knowledge_service_v2.application.maintenance_plans import prepare_operation_plan, preview_operation_plan
    from standard_knowledge_service_v2.application.generation_diagnostics import attach_generation_diagnostics
    from standard_knowledge_service_v2.application.operation_review import review_packet, validate_review
    r, _, _, plan, request = plan_fixture()
    request.query = '只有SIM-MB-PUMP-01启动许可为1才启动，另外对SIM-IEC-VALVE-01执行反吹；两项独立，只预览。'
    for op in plan.operations:op['source_text']=request.query
    plan.operations[0].update(conditions=['start_permission == 1'], condition_evidence=[
        dict(expression='start_permission == 1', kind='user_condition', source_text='只有SIM-MB-PUMP-01启动许可为1才启动')])
    prepared = prepare_operation_plan(NS(simulation_runtime=r), request, plan)
    assert prepared['status'] == 'prepared'
    packet = review_packet(request.query, plan, {})
    packet['execution_support'] = prepared['execution_support']
    attach_generation_diagnostics(NS(simulation_runtime=r), request, plan, packet, allow_restrictions=True)
    raw = dict(approved=True,items=[dict(index=i,matches_request=True,reason='完整',device_id=op['device_id'],action=op['action'],parameters=op['parameters'])
        for i,op in enumerate(plan.operations)],missing_requests=[],has_negation=False,has_conditions=True,has_order=False,reason='条件及诊断忠实')
    assert validate_review(raw,packet['operations'],packet['execution_support'],request.query)['status']=='approved'
    plan.generation_diagnostics=packet['generation_diagnostics']
    result=preview_operation_plan(NS(simulation_runtime=r),request,plan,prepared)
    rows=result[1]['simulation_batch']['items']
    assert [x['preview']['status'] for x in rows]==['generated','blocked']
    assert rows[0]['preview']['condition_checks']


def test_template_unit_proves_question_business_conflict_even_when_first_model_omits_target():
    from standard_knowledge_service_v2.application.advice_parameters import parameter_context
    ops,profiles=parameter_fixture()
    ops[0].update(source_text='设置FAN送风比例为40%',parameters={},parameter_evidence=[])
    row=parameter_context(ops[0]['source_text'],{'action_parameters':{'ratio':35}}, {'operations':ops},
        [{'device_id':'FAN'},{'device_id':'FILTER'}],profiles)[0]
    assert row['status']=='unresolved' and not row['parameters']


def test_cited_surviving_item_does_not_receive_rejected_items_business_parameter():
    from standard_knowledge_service_v2.application.action_parameters import scoped_business_parameters
    ops,profiles=parameter_fixture()
    assert scoped_business_parameters([ops[1]],profiles,{'ratio':35},full_operations=ops)==[{}]
    assert scoped_business_parameters([ops[0]],profiles,{'ratio':35},full_operations=ops)==[{'ratio':35}]


def test_cited_advice_cannot_reenable_a_clarified_substitute_action(monkeypatch):
    from standard_knowledge_service_v2.application import clause_operation_bridge as bridge
    r,snap,_,plan,request=plan_fixture()
    plan.requested_output={'kind':'candidate','source_text':request.query}
    data=dict(decomposition=plan.to_dict(),advice={'summary':'测试条款支持'},answer={'text':'测试'})
    item=dict(device_id=plan.operations[1]['device_id'],action='alarm',parameters={},rule_ids=['r'],
        operation=deepcopy(plan.operations[1]))
    monkeypatch.setattr(bridge,'dynamic_evidence',lambda *args:([{'rule_id':'r'}],[],[]))
    called=[]
    pipeline=NS(simulation_runtime=r,_analyze_decomposed=lambda *a,**kw:called.append(a))
    status,reason=bridge.execute_cited_plan(pipeline,request,data,[item],{'r':(NS(metadata={}),NS(content='仅测试来源'))},snap,r.catalog.devices)
    assert not called and '反吹' in reason


def test_advice_catalog_keeps_named_device_when_another_target_uses_an_id():
    from standard_knowledge_service_v2.application.advice_conversion import advice_context
    r=SimulationRuntime(event_path=None);snap=r.create_session('all_devices')
    request=AnalysisRequest('调度换流阀按条款回降，同时为SIM-IEC-INVERTER-01生成功率调整候选。',
        parameters={'simulation_mode':True,'simulation_session_id':snap['session_id']})
    _,_,devices,_,error=advice_context(NS(simulation_runtime=r),request,multiple=True)
    assert not error and {d['device_id'] for d in devices}=={'SIM-IEC-VALVE-01','SIM-IEC-INVERTER-01'}
    request.query='调度换流阀按条款回降，同时操作SIM-UNREGISTERED-99。'
    assert advice_context(NS(simulation_runtime=r),request,multiple=True)[-1]


def test_cited_configured_target_keeps_program_parameter_provenance(monkeypatch):
    from standard_knowledge_service_v2.application import clause_operation_bridge as bridge
    from standard_knowledge_service_v2.contracts import AnalysisResponse
    r,snap,_,plan,_=plan_fixture()
    query='调度换流阀出水温度保护动作了，按条款生成回降指令，只预览。'
    original={**plan.operations[1],'action':'runback_power','target_text':'调度换流阀','source_text':query,
              'clarification':'','clarification_kind':'none'}
    plan.operations=[original];plan.actions=['runback_power'];plan.requested_output={'kind':'candidate','source_text':query}
    data=dict(decomposition=plan.to_dict(),advice={'summary':'条款支持回降'},answer={'text':'条款分析'})
    # Configuration values are server provenance, not an invented user quote.
    item=dict(device_id=original['device_id'],action='runback_power',parameters={'target_power_mw':80},rule_ids=['r'],
        operation={**deepcopy(original),'parameter_evidence':[dict(parameter='target_power_mw',value=80,source='configuration')]})
    monkeypatch.setattr(bridge,'dynamic_evidence',lambda *args:([{'rule_id':'r'}],[],[]))
    captured=[]
    def analyze(request,converted,**kwargs):
        captured.append(converted)
        return AnalysisResponse('test','generated',{'answer':{'text':'预览'}})
    pipeline=NS(simulation_runtime=r,_analyze_decomposed=analyze)
    state,reason=bridge.execute_cited_plan(pipeline,AnalysisRequest(query,parameters={'simulation_mode':True}),data,[item],
        {'r':(NS(metadata={}),NS(content='仅测试来源'))},snap,r.catalog.devices)
    assert not reason and captured and captured[0].operations[0]['parameter_evidence']==[]


@pytest.mark.parametrize('held', [True,False])
def test_known_cited_source_gap_stays_held_without_rejecting_another_valid_item(held):
    from standard_knowledge_service_v2.application.generation_diagnostics import apply_review_action_gaps
    _,_,_,plan,request=plan_fixture()
    packet=dict(query=request.query,operations=deepcopy(plan.operations),identity_resolution={'status':'verified'},
        clause_basis={'unsupported_operations':[{'device_id':plan.operations[1]['device_id']}]})
    packet['operations'][1].update(review_role='diagnostic_only' if held else 'candidate',
        diagnostic_code='source_not_supporting',diagnostic_reason='条款不支持该项动作')
    review=dict(status='blocked',reason_code='review_rejected',items=[dict(index=0,matches_request=True),
        dict(index=1,matches_request=False,issue_kind='source_not_supporting',reason='该项已正确拒绝')])
    result=apply_review_action_gaps(review,packet)
    assert result['status']==('approved' if held else 'blocked')


def test_cited_identity_proof_also_checks_held_original_operations():
    from standard_knowledge_service_v2.application.semantic_operations import identity_resolution
    r,_,_,plan,request=plan_fixture()
    held=deepcopy(plan.operations[1]);held.update(device_id='SIM-UNREGISTERED-99',target_text='SIM-UNREGISTERED-99',clarification='')
    plan.operations=plan.operations[:1]
    plan.clause_context=dict(unsupported_operations=[held],review_operations=[*plan.operations,held])
    assert identity_resolution(NS(simulation_runtime=r),request,plan)['status']=='unresolved'
