"""Whole-request semantic plans must never be split or silently overwritten."""
import json
from copy import deepcopy

import pytest

from standard_knowledge_service_v2.application import AnalysisPipeline
from standard_knowledge_service_v2.contracts import AnalysisRequest
from standard_knowledge_service_v2.decomposition import RemoteModelConfig, RemoteModelDecomposer
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
from standard_knowledge_service_v2.retrieval_engine import JsonClauseRepository, LocalLunwenRetrievalAdapter


def operation(source, device='SIM-IEC-FAN-01', action='start', **changes):
    return dict(device_id=device, target_text=source, owner_id='', action=action,
                parameters={}, source_text=source, negated=False, conditions=[],
                order=None, clarification='', **changes)


def planned_app(monkeypatch, query, operations, queries=None, *, legacy=False):
    model = RemoteModelDecomposer(RemoteModelConfig('https://example.test', 'test'))
    calls = []
    review_calls = []
    def complete(system, user):
        if 'OPERATION_PLAN_REVIEW' in system:
            from semantic_fixture_helpers import approve_review_packet
            review_calls.append((system, user))
            return json.dumps(approve_review_packet(json.loads(user)), ensure_ascii=False)
        calls.append((system, user))
        payload = {'intent': 'instruction' if operations else 'search',
            'entities': [{'name': '主变1', 'type': '设备'}],
            'actions': list(dict.fromkeys(item['action'] for item in operations)),
            'constraints': [], 'standard_refs': [], 'keywords': ['模拟设备'],
            'scenario': {'query_kind': 'operation' if operations else 'device_status', 'operating_condition': ''},
            'confidence': .95}
        if not legacy:
            payload.update(operations=deepcopy(operations), queries=queries or [])
            from semantic_fixture_helpers import current_request
            payload = current_request(payload, query, candidate=bool(operations))
        return json.dumps(payload, ensure_ascii=False)
    monkeypatch.setattr(model, 'complete', complete)
    app = AnalysisPipeline(LocalLunwenRetrievalAdapter(JsonClauseRepository([])), decomposer=model)
    app.simulation_runtime = SimulationRuntime(event_path=None)
    before = app.simulation_runtime.create_session('all_devices')
    parameters = {'simulation_mode': True, 'simulation_session_id': before['session_id'],
                  'simulation_scenario_id': 'all_devices'}
    app._test_review_calls = review_calls
    return app, parameters, before, calls


@pytest.mark.parametrize('query', ['请启动主变1的冷却风机，谢谢', '启动主变 1 的冷却风机'])
def test_single_semantic_operation_ignores_politeness_and_alias_spaces(monkeypatch, query):
    item = operation(query)
    item['owner_id'] = 'SIM-TRANSFORMER-01'
    app, params, before, calls = planned_app(monkeypatch, query, [item])
    response = app.analyze(AnalysisRequest(query, parameters=params))
    assert response.status == 'generated'
    assert response.data['candidate_instruction']['target'] == 'SIM-IEC-FAN-01'
    assert len(calls) == 1
    assert app.simulation_runtime.snapshot(before['session_id']) == before
    assert 'SIM-IEC-FAN-01' in calls[0][1]
    assert 'SIM-TRANSFORMER-01' in calls[0][1]
    assert 'ownership' in calls[0][1]


def test_two_operations_are_generated_from_one_understanding(monkeypatch):
    query = '启动主变1的冷却风机，同时停止主变2的油泵'
    first = operation('启动主变1的冷却风机'); first['owner_id'] = 'SIM-TRANSFORMER-01'
    second = operation('停止主变2的油泵', 'SIM-MB-PUMP-01', 'stop'); second['owner_id'] = 'SIM-TRANSFORMER-02'
    app, params, before, calls = planned_app(monkeypatch, query, [first, second])
    result = app.analyze(AnalysisRequest(query, parameters=params))
    rows = result.data['simulation_batch']['items']
    assert [(row['device_id'], row['action']) for row in rows] == [('SIM-IEC-FAN-01', 'start'), ('SIM-MB-PUMP-01', 'stop')]
    assert all(row['source_query'] and row['scoped_query'] and row['decomposition'] for row in rows)
    assert len(calls) == 1
    assert app.simulation_runtime.snapshot(before['session_id']) == before


def test_ui_action_cannot_replace_semantic_action(monkeypatch):
    query = '请让主变1的冷却风机开始转动'
    app, params, _, calls = planned_app(monkeypatch, query, [operation(query)])
    result = app.analyze(AnalysisRequest(query, parameters={**params, 'action': 'stop'}))
    assert '冲突' in result.data['simulation_inputs']['error']
    assert not (result.data.get('candidate_instruction') or {}).get('payload')
    assert not result.data.get('simulation_batch')
    assert len(calls) == 1


def test_state_modifier_does_not_override_requested_stop(monkeypatch):
    query = '停止已经启动的主变1的冷却风机'
    app, params, _, _ = planned_app(monkeypatch, query, [operation(query, action='stop')])
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert result.status == 'generated'
    assert result.data['candidate_instruction']['payload']['requested_action'] == 'stop'


def test_conflicting_explicit_ownership_never_adds_targets(monkeypatch):
    query = '启动主变1的冷却风机2'
    wrong = operation(query, device='SIM-MB-FAN-01'); wrong['owner_id'] = 'SIM-TRANSFORMER-01'
    app, params, before, _ = planned_app(monkeypatch, query, [wrong])
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert result.data.get('clarification_required') is True
    assert not result.data.get('simulation_batch')
    assert not (result.data.get('candidate_instruction') or {}).get('payload')
    assert app.simulation_runtime.snapshot(before['session_id']) == before


@pytest.mark.parametrize('query,changes', [
    ('待批准后启动主变1的冷却风机', {'conditions': ['批准后']}),
    ('启动主变1的冷却风机', {'negated': True}),
])
def test_negation_conditions_and_order_fail_closed(monkeypatch, query, changes):
    item = operation(query); item.update(changes)
    app, params, before, calls = planned_app(monkeypatch, query, [item])
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert not (result.data.get('candidate_instruction') or {}).get('payload')
    assert not result.data.get('simulation_batch')
    assert len(calls) == 1
    assert app.simulation_runtime.snapshot(before['session_id']) == before


def test_explicit_single_step_order_uses_confirmed_plan(monkeypatch):
    query = '先启动主变1的冷却风机'
    item = operation(query); item['order'] = 1
    item['order_evidence'] = query
    app, params, before, calls = planned_app(monkeypatch, query, [item])
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert result.status == 'generated'
    plan = result.data['simulation_plan']
    assert len(plan['steps']) == 1
    assert plan['steps'][0]['preview']['status'] == 'generated'
    assert len(calls) == len(app._test_review_calls) == 1
    assert app.simulation_runtime.snapshot(before['session_id']) == before


def test_online_missing_plan_schema_does_not_fall_back_to_hard_splitting(monkeypatch):
    query = '启动主变1的冷却风机，同时停止主变2的油泵'
    app, params, before, calls = planned_app(monkeypatch, query, [operation(query)], legacy=True)
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert result.data['model_understanding']['status'] == 'failed'
    assert not result.data.get('simulation_batch')
    assert len(calls) == 1
    assert app.simulation_runtime.snapshot(before['session_id']) == before


def test_status_query_consumes_the_same_semantic_device_binding(monkeypatch):
    query = '我想确认主变2那台冷却风机此刻是否运行。'
    queries = [{'device_id': 'SIM-MB-FAN-01', 'target_text': '主变2那台冷却风机',
                'owner_id': 'SIM-TRANSFORMER-02', 'query_kind': 'device_status',
                'source_text': query, 'clarification': ''}]
    app, params, before, calls = planned_app(monkeypatch, query, [], queries)
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert [device['device_id'] for device in result.data['devices']] == ['SIM-MB-FAN-01']
    assert not result.data.get('simulation_batch')
    assert not result.data.get('simulation_preview')
    assert len(calls) == 1
    assert app.simulation_runtime.snapshot(before['session_id']) == before


def test_invented_source_evidence_is_not_accepted(monkeypatch):
    query = '启动主变1的冷却风机'
    item = operation('启动主变2的冷却风机', device='SIM-MB-FAN-01')
    app, params, _, _ = planned_app(monkeypatch, query, [item])
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert not (result.data.get('candidate_instruction') or {}).get('payload')
    assert not result.data.get('simulation_batch')


@pytest.mark.parametrize('query', [
    '启动主变1的冷却风机和主变2的冷却风机',
    '启动主变1的冷却风机，同时停止主变2的油泵',
])
def test_omitted_explicit_targets_cannot_produce_a_partial_plan(monkeypatch, query):
    item = operation(query); item['owner_id'] = 'SIM-TRANSFORMER-01'
    app, params, _, _ = planned_app(monkeypatch, query, [item])
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert result.data.get('clarification_required') is True
    assert not result.data.get('simulation_preview')
    assert not result.data.get('simulation_batch')


def test_reviewer_rejects_action_omitted_from_first_plan(monkeypatch):
    query = '启动主变1的冷却风机，同时停止它'
    app, params, _, _ = planned_app(monkeypatch, query, [operation(query)])
    original = app.decomposer.complete
    def complete(*args):
        data = json.loads(original(*args))
        if 'OPERATION_PLAN_REVIEW' in args[0]:
            data.update(approved=False, missing_requests=['遗漏用户要求的停止操作'], reason='操作清单遗漏停止')
        else:
            data['actions'] = ['start', 'stop']
        return json.dumps(data, ensure_ascii=False)
    monkeypatch.setattr(app.decomposer, 'complete', complete)
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert not result.data.get('simulation_preview')
    assert result.data['operation_review']['status'] == 'blocked'


def test_model_cannot_invent_a_numeric_target_not_present_in_source(monkeypatch):
    query = '调整SIM-IEC-INVERTER-01的有功功率'
    item = operation(query, device='SIM-IEC-INVERTER-01', action='adjust_active_power')
    item['parameters'] = {'power_kw': 120}
    app, params, _, _ = planned_app(monkeypatch, query, [item])
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert not (result.data.get('candidate_instruction') or {}).get('payload')
    assert not result.data.get('simulation_preview', {}).get('command_id')


def test_operation_and_status_query_share_one_understanding(monkeypatch):
    query = '启动主变1的冷却风机，同时查询主变2的油泵状态'
    item = operation('启动主变1的冷却风机'); item['owner_id'] = 'SIM-TRANSFORMER-01'
    questions = [{'device_id': 'SIM-MB-PUMP-01', 'target_text': '主变2的油泵',
                  'owner_id': 'SIM-TRANSFORMER-02', 'query_kind': 'device_status',
                  'source_text': '查询主变2的油泵状态', 'clarification': ''}]
    app, params, before, calls = planned_app(monkeypatch, query, [item], questions)
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert result.status == 'generated'
    assert result.data['query_results'][0]['devices'][0]['device_id'] == 'SIM-MB-PUMP-01'
    assert len(calls) == 1
    assert app.simulation_runtime.snapshot(before['session_id']) == before


def test_shared_owner_suffix_from_observed_model_output_has_grounded_targets(monkeypatch):
    query = '启动主变1和主变2各自的冷却风机'
    first = operation(query); first.update(target_text='主变1的冷却风机', owner_id='SIM-TRANSFORMER-01')
    second = operation(query, device='SIM-MB-FAN-01'); second.update(target_text='主变2的冷却风机', owner_id='SIM-TRANSFORMER-02')
    app, params, before, calls = planned_app(monkeypatch, query, [first, second])
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert result.status == 'generated'
    assert {row['device_id'] for row in result.data['simulation_batch']['items']} == {'SIM-IEC-FAN-01', 'SIM-MB-FAN-01'}
    assert len(calls) == 1
    assert app.simulation_runtime.snapshot(before['session_id']) == before


def test_operation_and_standard_query_use_one_understanding_and_one_advice_call(monkeypatch):
    from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService
    from test_grounded_advice import setup, Client
    query = '启动主变1的冷却风机，同时说明DL/T 664的温度要求'
    op = operation('启动主变1的冷却风机'); op['owner_id'] = 'SIM-TRANSFORMER-01'
    questions = [{'device_id': '', 'target_text': 'DL/T 664', 'owner_id': '',
                  'query_kind': 'standard_query', 'source_text': '说明DL/T 664的温度要求', 'clarification': ''}]
    app, params, before, calls = planned_app(monkeypatch, query, [op], questions)
    knowledge, _, proposal, _ = setup()
    from types import SimpleNamespace
    class Retriever:
        repository = knowledge.retriever.repository
        def match(self, *_):
            rule = self.repository.unit_for_rule('r1').rules[0]
            return SimpleNamespace(rules=[SimpleNamespace(rule=rule, rank=1, combined_score=1)], warnings=[], matched_entities=[])
    app.retriever = Retriever()
    proposal['instruction'] = None
    advice_calls = []
    client = Client(proposal)
    def complete(*args):
        advice_calls.append(args)
        from semantic_fixture_helpers import approve_review_packet
        packet = json.loads(args[1])
        return json.dumps({'operation_review': approve_review_packet(packet['operation_review_request']), 'advice': json.loads(client.complete(*args))}, ensure_ascii=False)
    app.advisor = GroundedAdviceService(type('AdviceClient', (), {'complete': staticmethod(complete)})())
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert result.data['simulation_preview']['status'] == 'generated'
    assert len(calls) == len(advice_calls) == 1
    assert app._test_review_calls == [], "Review must share the advice call"
    assert result.data['query_results'][0]['data'].get('advice') is not None
    assert app.simulation_runtime.snapshot(before['session_id']) == before


def test_length_finished_response_is_rejected_even_when_json_is_parseable(monkeypatch):
    query = '启动主变1的冷却风机'
    app, params, _, _ = planned_app(monkeypatch, query, [operation(query)])
    content = app.decomposer.complete('', '')
    from standard_knowledge_service_v2.decomposition.remote_model_decomposer import RemoteModelDecomposer
    monkeypatch.setattr(app.decomposer, 'complete', RemoteModelDecomposer.complete.__get__(app.decomposer))
    monkeypatch.setenv('MODEL_API_KEY', 'local-test-key')
    class Response:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def read(self):
            return json.dumps({'choices': [{'finish_reason': 'length', 'message': {'content': content}}]}).encode()
    requests = []
    def urlopen(request, **_):
        requests.append(request)
        return Response()
    monkeypatch.setattr('standard_knowledge_service_v2.decomposition.remote_model_decomposer.urlopen', urlopen)
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert result.data['model_understanding']['status'] == 'failed'
    assert not result.data.get('simulation_preview')
    assert json.loads(requests[0].data)['max_tokens'] >= 4096


@pytest.mark.parametrize('mutation', ['missing_query_list', 'missing_negation', 'invalid_order', 'query_kind'])
def test_incomplete_or_mistyped_semantic_schema_fails_closed(monkeypatch, mutation):
    query = '启动主变1的冷却风机'
    app, params, _, _ = planned_app(monkeypatch, query, [operation(query)])
    original = app.decomposer.complete
    def complete(*args):
        data = json.loads(original(*args))
        if mutation == 'missing_query_list': data.pop('queries')
        elif mutation == 'missing_negation': data['operations'][0].pop('negated')
        elif mutation == 'invalid_order': data['operations'][0]['order'] = True
        else:
            data['operations'] = []
            data['scenario']['query_kind'] = 'device_status'
            data['queries'] = [{'device_id':'SIM-IEC-FAN-01','target_text':query,'owner_id':'',
                'source_text':query,'query_kind':'execute','clarification':''}]
        return json.dumps(data)
    monkeypatch.setattr(app.decomposer, 'complete', complete)
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert result.data['model_understanding']['status'] == 'failed'


def test_model_resolved_pronoun_must_match_the_previous_user_device(monkeypatch):
    query = '请让刚才查询的设备开始转动'
    app, params, _, calls = planned_app(monkeypatch, query, [operation(query)])
    result = app.analyze(AnalysisRequest(query, parameters=params,
        conversation_context=[{'role':'user','content':'查询主变1冷却风机'}]))
    assert result.status == 'generated'
    assert len(calls) == 1
    result = app.analyze(AnalysisRequest(query, parameters=params,
        conversation_context=[{'role':'user','content':'查询主变2冷却风机'}]))
    assert not result.data.get('simulation_preview')


@pytest.mark.parametrize('join', ['和', '与', '以及', '、'])
def test_shared_parent_in_coordinate_status_query(monkeypatch, join):
    query = f'二号主变的风机{join}油泵现在都在运行吗？'
    questions = [dict(device_id=key, target_text='二号主变的'+name,
                      owner_id='SIM-TRANSFORMER-02', query_kind='device_status',
                      requested_action='', requested_fields=['running'], source_text=query,
                      clarification='') for name,key in [('风机','SIM-MB-FAN-01'),('油泵','SIM-MB-PUMP-01')]]
    app, params, before, calls = planned_app(monkeypatch, query, [], questions)
    result = app.analyze(AnalysisRequest(query, parameters=params))
    assert result.status == 'answered'
    assert {d['device_id'] for d in result.data['devices']} == {q['device_id'] for q in questions}
    assert len(calls) == 1 and app.simulation_runtime.snapshot(before['session_id']) == before


@pytest.mark.parametrize('text', [
    '二号主变的风机和一号主变的油泵',
    '二号主变的风机运行吗？油泵呢？',
    '二号主变的风机和油泵1',
    '二号主变的风机和断路器',
    '只启动二号主变的风机，不要启动油泵',
    '二号主变的风机和不要启动的油泵',
])
def test_shared_parent_cannot_borrow_an_unrelated_child(text):
    from standard_knowledge_service_v2.application.semantic_operations import bind_target
    catalog = SimulationRuntime(event_path=None).catalog
    row = operation(text, device='SIM-MB-PUMP-01')
    row.update(owner_id='SIM-TRANSFORMER-02', target_text='二号主变的油泵')
    key, reason = bind_target(row, text, list(catalog.devices.values()), catalog.scenarios['all_devices'])
    assert not key and reason


def test_shared_parent_rejects_mismatched_owner_and_child_ids():
    from standard_knowledge_service_v2.application.semantic_operations import bind_target
    catalog = SimulationRuntime(event_path=None).catalog
    text = '启动二号主变的风机和油泵'
    row = operation(text, device='SIM-MB-PUMP-01')
    row.update(owner_id='SIM-TRANSFORMER-02', target_text='二号主变的油泵')
    def bind(item):
        return bind_target(item, text, list(catalog.devices.values()), catalog.scenarios['all_devices'])
    assert bind(row) == ('SIM-MB-PUMP-01', '')
    assert not bind(dict(row, device_id='SIM-IEC-PUMP-01'))[0]
    assert not bind(dict(row, owner_id='SIM-TRANSFORMER-01'))[0]


@pytest.mark.parametrize('clarified', [False, True])
def test_independent_device_survives_conflict_without_issuing_conflicting_ids(monkeypatch, clarified):
    parts = ['启动模拟冷却油泵2', '停止模拟冷却油泵2', '启动模拟冷却风机1']
    query = '，'.join(parts)
    ops = [operation(parts[0], 'SIM-MB-PUMP-01'), operation(parts[1], 'SIM-MB-PUMP-01', 'stop'),
           operation(parts[2])]
    if clarified:
        for op in ops[:2]:
            op.update(clarification='启动与停止冲突，请确认', clarification_kind='other')
    app, params, before, calls = planned_app(monkeypatch, query, ops)
    result = app.analyze(AnalysisRequest(query, parameters=params))
    batch = result.data['simulation_batch']
    assert batch['status'] == 'partial'
    assert batch['generated_count'] == 1 and batch['blocked_count'] == 2
    assert result.data['answer']['text'].count('模拟冷却油泵2：') == 1
    first, second, fan = [row['preview'] for row in batch['items']]
    for blocked in (first, second):
        assert blocked['reason_code'] == 'operation_conflict'
        assert not blocked['command_id'] and not blocked['candidate']
    assert fan['candidate']['target'] == 'SIM-IEC-FAN-01'
    assert len(app.simulation_runtime._sessions[before['session_id']].commands) == 1
    assert app.simulation_runtime.snapshot(before['session_id']) == before


def test_summary_accepts_prohibited_action_but_still_detects_missing_action():
    from standard_knowledge_service_v2.application.semantic_operations import plan_coverage
    from standard_knowledge_service_v2.decomposition.models import DecompositionResult
    query = '不要停止模拟冷却油泵2，启动模拟冷却风机1'
    runtime = SimulationRuntime(event_path=None)
    devices = list(runtime.catalog.devices.values())
    plan = DecompositionResult(intent='instruction', actions=['stop', 'start'], queries=[],
        operations=[operation('启动模拟冷却风机1')],
        prohibitions=[operation('不要停止模拟冷却油泵2', 'SIM-MB-PUMP-01', 'stop')])
    assert not plan_coverage(plan, query, devices, {})
    plan.actions.append('alarm')
    assert '动作摘要' in plan_coverage(plan, query, devices, {})


def test_short_numbered_reference_needs_explicit_family():
    from standard_knowledge_service_v2.application.device_references import question_aliases
    devices = list(SimulationRuntime(event_path=None).catalog.devices.values())
    assert not question_aliases('查一下油泵2的运行状态', devices)
    assert not question_aliases('模拟冷却油泵2，查一下油泵22的运行状态', devices)
    aliases = question_aliases('不要停止模拟冷却油泵2，查一下油泵2的运行状态', devices)
    assert '油泵2' in aliases['SIM-MB-PUMP-01']
