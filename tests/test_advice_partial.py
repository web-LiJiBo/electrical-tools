from copy import deepcopy
from types import SimpleNamespace as NS
import pytest
from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService


def fixture():
    ops=[dict(device_id=k,action='start',source_text=k+'启动',order=None,conditions=[],condition_evidence=[]) for k in ('SIM-A','SIM-B')]
    items=[dict(device_id=op['device_id'],action='start',text='启动',parameters={},rule_ids=['r'],operation=deepcopy(op),
        support=dict(reason='原文支持启动',quotes=[dict(rule_id='r',quote='保护动作后启动')])) for op in ops]
    raw=dict(summary='保护动作后应启动。',answer_supported=True,unable_reason='',rule_ids=['r'],suggestions=[],
        support_assessments=[dict(rule_id='r',supports_answer=True,support_kind='direct_action',reason='原文支持')],instructions=items)
    # operation provenance has its own strict fields in production; the validator
    # accepts a dictionary, while the bridge and review validate all plan fields.
    return raw,{'r':(NS(metadata={}),NS(content='保护动作后启动'))},ops,{'SIM-A':{'start':{}},'SIM-B':{'start':{}}}


def validate(raw,sources,ops,profiles):
    from standard_knowledge_service_v2.application.advice_outcomes import validate_candidates
    return validate_candidates(raw,sources,profiles,[],ops,GroundedAdviceService._validate)


def test_invalid_literal_quote_only_removes_independent_item():
    raw,sources,ops,profiles=fixture();raw['instructions'][1]['support']['quotes'][0]['quote']='编造原文'
    checked=validate(raw,sources,ops,profiles)
    assert [x['device_id'] for x in checked['instructions']]==['SIM-A']
    assert checked['answer_supported'] and checked['rejected_instructions'][0]['device_id']=='SIM-B'


@pytest.mark.parametrize('restriction',['order','shared_condition'])
def test_dependent_tasks_are_never_partitioned(restriction):
    raw,sources,ops,profiles=fixture();raw['instructions'][1]['support']['quotes'][0]['quote']='编造原文'
    for n,op in enumerate(ops):
        if restriction=='order':op['order']=n+1
        else:op.update(conditions=['permission == 1'],condition_evidence=[dict(source_text='两项均须取得许可')])
    checked=validate(raw,sources,ops,profiles)
    assert not checked['instructions'] and checked['generation_issues'][0]['reason_code']=='dependent_tasks_blocked'


def test_global_knowledge_contradiction_is_not_salvaged():
    raw,sources,ops,profiles=fixture();raw['answer_supported']=False
    with pytest.raises(ValueError):validate(raw,sources,ops,profiles)


def test_unconfigured_action_and_missing_parameter_have_distinct_causes():
    from standard_knowledge_service_v2.application.advice_outcomes import generation_gaps
    ops=[dict(device_id='SIM-A',action='reset',source_text='复位')]
    assert generation_gaps(ops,{'SIM-A':{'start':{}}},[],[])[0]['reason_code']=='action_not_configured'
    rows=[dict(device_id='SIM-A',action='reset',status='unresolved',reason='请补充目标值')]
    assert generation_gaps(ops,{'SIM-A':{'reset':{}}},rows,[])[0]['reason_code']=='parameter_unresolved'


def test_missing_parameter_stays_local_before_direct_review():
    from standard_knowledge_service_v2.application.semantic_operations import operation_previews
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    from standard_knowledge_service_v2.decomposition.models import DecompositionResult
    from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
    r=SimulationRuntime(event_path=None);snap=r.create_session('all_devices')
    query='给SIM-IEC-VALVE-01生成功率回降指令，同时启动SIM-MB-PUMP-01。'
    ops=[]
    for key,action,text in [('SIM-IEC-VALVE-01','runback_power','给SIM-IEC-VALVE-01生成功率回降指令'),('SIM-MB-PUMP-01','start','启动SIM-MB-PUMP-01')]:
        ops.append(dict(device_id=key,action=action,target_text=key,source_text=text,owner_id='',parameters={},
            parameter_evidence=[],condition_evidence=[],conditions=[],order=None,order_evidence='',negated=False,clarification=''))
    # Remove a target only in this isolated session; default device stays intact.
    r._sessions[snap['session_id']].devices['SIM-IEC-VALVE-01']['runtime_facts'].pop('runback_target_mw')
    snap=r.snapshot(snap['session_id'])
    plan=DecompositionResult(intent='instruction',source='model_api',operations=ops,queries=[],scenario={'query_kind':'operation'})
    request=AnalysisRequest(query,parameters={'simulation_mode':True,'simulation_session_id':snap['session_id']})
    devices=[{**r.catalog.devices[d['device_id']],**d} for d in snap['devices']]
    result=operation_previews(NS(simulation_runtime=r),request,snap,devices,r.catalog.scenarios['all_devices'],plan)
    rows=result[1]['simulation_batch']['items']
    assert rows[0]['preview']['status']=='blocked' and rows[1]['preview']['status']=='generated'
    from standard_knowledge_service_v2.application.generation_diagnostics import attach_generation_diagnostics
    from standard_knowledge_service_v2.application.operation_review import review_packet
    context=review_packet(query,plan,{})
    attach_generation_diagnostics(NS(simulation_runtime=r),request,plan,context)
    assert context['operations'][0]['review_role']=='diagnostic_only'
    assert 'review_role' not in plan.operations[0]  # No rewriting of original operation.
    assert context['generation_diagnostics'][0]['reason_code']=='parameter_unresolved'
    # Even if configuration/state becomes ready after review, a diagnostic-only
    # operation cannot silently turn into a new candidate during this request.
    plan.generation_diagnostics=context['generation_diagnostics']
    r._sessions[snap['session_id']].devices['SIM-IEC-VALVE-01']['runtime_facts']['runback_target_mw']=80
    fresh=r.snapshot(snap['session_id'])
    devices=[{**r.catalog.devices[d['device_id']],**d} for d in fresh['devices']]
    result=operation_previews(NS(simulation_runtime=r),request,fresh,devices,r.catalog.scenarios['all_devices'],plan)
    assert result[1]['simulation_batch']['items'][0]['preview']['status']=='blocked'


def test_model_cannot_self_declare_server_diagnostic_role(monkeypatch):
    import json
    from standard_knowledge_service_v2.decomposition import RemoteModelConfig,RemoteModelDecomposer
    query='启动SIM-A'
    op=dict(device_id='SIM-A',action='start',target_text='SIM-A',owner_id='',parameters={},source_text=query,
        negated=False,conditions=[],order=None,order_evidence='',clarification='',parameter_evidence=[],condition_evidence=[],
        review_role='diagnostic_only',diagnostic_reason='不需要复核')
    raw=dict(intent='instruction',entities=[dict(name='SIM-A',type='设备')],actions=['start'],keywords=['启动'],confidence=.9,
        constraints=[],standard_refs=[],operations=[op],queries=[],scenario=dict(query_kind='operation',instruction_basis='direct'),
        requested_output=dict(kind='candidate',source_text=query),request_controls=dict(analysis_only=False,source_text=''),
        generation_diagnostics=[dict(device_id='SIM-A',action='start')])
    model=RemoteModelDecomposer(RemoteModelConfig('https://example.test','test'))
    monkeypatch.setattr(model,'_request',lambda *args:json.dumps(raw))
    parsed=model.decompose(query)
    assert parsed.source=='model_api'
    assert 'review_role' not in parsed.operations[0] and 'diagnostic_reason' not in parsed.operations[0]
    assert not parsed.generation_diagnostics


def test_assessment_uses_only_its_own_literal_proposal_citations():
    raw, sources, ops, profiles = fixture()
    raw['instructions'].pop()
    raw['operation_assessments'] = [
        {**{k: op[k] for k in ('device_id', 'action', 'source_text', 'order')},
         'supported': i == 0, 'reason': '支持' if not i else '缺少条款支持'}
        for i, op in enumerate(ops)]
    checked = validate(raw, sources, ops, profiles)
    assert [i['device_id'] for i in checked['instructions']] == ['SIM-A']
    assert [a['rule_ids'] for a in checked['operation_assessments']] == [['r'], []]
    assert 'rule_ids' not in raw['operation_assessments'][0]
    raw['operation_assessments'][0]['source_text'] = '另一操作'
    with pytest.raises(ValueError, match='operation assessment schema'):
        validate(raw, sources, ops, profiles)


def test_bad_assessment_never_licenses_its_draft():
    raw, sources, ops, profiles = fixture()
    raw['operation_assessments'] = [
        {**{k: op[k] for k in ('device_id', 'action', 'source_text', 'order')},
         'supported': True, 'reason': '支持', 'rule_ids': ['missing' if i else 'r']}
        for i, op in enumerate(ops)]
    assert [i['device_id'] for i in validate(raw, sources, ops, profiles)['instructions']] == ['SIM-A']
    for i, op in enumerate(ops):
        op['order'] = i + 1
    with pytest.raises(ValueError):
        validate(raw, sources, ops, profiles)


@pytest.mark.parametrize('excerpt', ['放电量不大于100pC', '额定运行油泵', '停止油泵', '启动备用泵'])
def test_literal_but_unsupported_state_only_rejects_affected_item(excerpt):
    raw, sources, ops, profiles = fixture()
    sources['r'][1].content = '所有额定运行油泵应启动，放电量不大于100pC。试验后停止油泵。不得启动备用泵。'
    raw['support_assessments'][0]['support_kind'] = 'required_state'
    for item in raw['instructions']:
        profiles[item['device_id']]['start']['simulation_effects'] = {'state': {'running': True}}
        item['support']['required_state'] = {'field': 'state.running', 'value': True}
        item['support']['quotes'][0]['quote'] = '所有额定运行油泵应启动'
    raw['instructions'][1]['support']['quotes'][0]['quote'] = excerpt
    checked = validate(raw, sources, ops, profiles)
    assert [i['device_id'] for i in checked['instructions']] == ['SIM-A']
    assert checked['rejected_instructions'][0]['reason_code'] == 'source_not_supporting'


def test_direct_action_requires_more_than_trigger():
    raw, sources, ops, profiles = fixture()
    raw['instructions'][1]['support']['quotes'][0]['quote'] = '保护动作后'
    checked = validate(raw, sources, ops, profiles)
    assert [i['device_id'] for i in checked['instructions']] == ['SIM-A']
    assert checked['rejected_instructions'][0]['reason_code'] == 'source_not_supporting'
