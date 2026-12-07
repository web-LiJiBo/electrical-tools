from copy import deepcopy
import pytest
from standard_knowledge_service_v2.application import request_controls as controls
from standard_knowledge_service_v2.decomposition.models import DecompositionResult


def test_clause_basis_does_not_authorize_generation():
    assert not controls.candidate_requested(dict(intent='search',operations=[],scenario={'instruction_basis':'clauses'}))


def test_explicit_output_overrules_routing_summary_in_both_directions():
    assert not controls.candidate_requested(dict(intent='instruction',operations=[{}],requested_output=dict(kind='answer',source_text='这是条款规定的吗？')))
    assert controls.candidate_requested(dict(intent='search',operations=[],requested_output=dict(kind='candidate',source_text='请按条款给我指令。')))


def test_candidate_requires_current_literal_request_evidence():
    p=dict(requested_output=dict(kind='candidate',source_text='请生成另一台的指令'),request_controls=None)
    assert controls.request_controls_error(p,'80MW是条款规定的吗？')
    p['requested_output']['source_text']=''
    assert controls.request_controls_error(p,'请生成')


def test_analysis_only_still_wins_over_candidate_output():
    p=dict(request_controls=dict(analysis_only=True,source_text='不要生成'),requested_output=dict(kind='candidate',source_text='生成'))
    assert not controls.candidate_requested(p)


def test_readonly_output_may_drop_unused_nonliteral_authorization_excerpt(monkeypatch):
    import json
    from standard_knowledge_service_v2.decomposition import RemoteModelConfig,RemoteModelDecomposer
    raw=dict(intent='search',entities=[],actions=[],constraints=[],standard_refs=[],keywords=['咨询'],confidence=.9,
        scenario=dict(query_kind='standard_query',instruction_basis='none'),operations=[],queries=[],context_facts=[],analysis_facts=[],
        requested_output=dict(kind='answer',source_text='第一问……第二问'),request_controls=dict(analysis_only=False,source_text=''))
    model=RemoteModelDecomposer(RemoteModelConfig('https://example.test','test'))
    monkeypatch.setattr(model,'_request',lambda *a:json.dumps(raw))
    result=model.decompose('第一问？第二问？')
    assert result.source=='model_api' and result.requested_output['source_text']==''
    assert json.loads(result.raw_output)['requested_output']['source_text']=='第一问……第二问'
    raw['requested_output']['kind']='candidate'
    assert model.decompose('第一问？第二问？').source!='model_api'


def test_readonly_operation_is_projected_to_query_without_losing_task():
    row=dict(device_id='D',owner_id='',target_text='阀',source_text='阀该发什么命令？',action='runback_power',clarification='',conditions=[],parameters={})
    p=DecompositionResult(intent='instruction',operations=[row],queries=[],scenario={'instruction_basis':'clauses'},requested_output=dict(kind='answer',source_text='阀该发什么命令？'))
    original=deepcopy(p)
    controls.project_requested_output(p)
    assert not p.operations and p.queries[0]['source_text']==row['source_text']
    assert p.queries[0]['query_kind']=='standard_query'
    assert original.operations==[row]


def test_no_generation_data_is_left_in_readonly_response():
    d=dict(candidate_instruction={'payload':{'value':80}},simulation_preview={'command_id':'x'},advice={'instructions':[{}],'instruction':{},'summary':'保留的解释'})
    controls.withhold_candidates(d)
    assert d['candidate_instruction'] is None and 'simulation_preview' not in d
    assert d['advice']['instructions']==[] and d['advice']['summary']=='保留的解释'


@pytest.mark.parametrize('output,valid',[(dict(kind='answer',source_text='这是条款规定的吗？'),True),
    (dict(kind='candidate',source_text=''),False),(None,False)])
def test_fresh_remote_results_require_an_explicit_output_declaration(monkeypatch,output,valid):
    import json
    from standard_knowledge_service_v2.decomposition.remote_model_decomposer import RemoteModelDecomposer,RemoteModelConfig
    d=RemoteModelDecomposer(RemoteModelConfig('https://example.test','structural-test'))
    parsed=dict(intent='search',entities=[],actions=[],constraints=[],standard_refs=[],
        scenario=dict(instruction_basis='none',device_type='pole_controller'),keywords=['条款规定'],confidence=.9,
        operations=[],queries=[])
    if output is not None:parsed['requested_output']=output
    monkeypatch.setattr(d,'_request',lambda *a:json.dumps(parsed,ensure_ascii=False))
    result=d.decompose('这是条款规定的吗？')
    assert (result.source=='model_api') is valid
