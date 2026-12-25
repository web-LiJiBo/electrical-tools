from standard_knowledge_service_v2.decomposition.remote_model_decomposer import _empty_observation
from pathlib import Path

import pytest
from standard_knowledge_service_v2.application.analysis_pipeline import AnalysisPipeline
from standard_knowledge_service_v2.application.clause_review import adopted_facts, suggested_target
from standard_knowledge_service_v2.retrieval_engine import JsonClauseRepository, LocalLunwenRetrievalAdapter
from standard_knowledge_service_v2.contracts import AnalysisRequest


def test_empty_observations_are_not_measurements():
    query = '最高直流运行电压下运行时间尚未测量'
    assert _empty_observation(dict(source_text=query, value=''), query)
    for value in (False, 0, 1):
        assert not _empty_observation(dict(source_text=query, value=value), query)
    assert not _empty_observation(dict(source_text='缺测', value=''), query)
    fact = dict(source_text='最高直流运行电压', value='', parameter='运行电压', value_text='最高直流运行电压')
    assert _empty_observation(fact, query)
    assert not _empty_observation(dict(fact, value_text='220'), query)


def test_serial_and_chapter_are_not_years():
    unit = JsonClauseRepository._from_payload(Path('x.json'), dict(
        standard_id='GB/T 20260', chapter_path='4.2.1', version='4.2.1'))
    assert not unit.version
    refs = [dict(version='4.2.1')]
    assert not AnalysisPipeline._requested_version(AnalysisRequest('查第4.2.1条'), refs)
    assert AnalysisPipeline._requested_version(AnalysisRequest('查2026版第4.2.1条'), refs) == '2026'
    assert not LocalLunwenRetrievalAdapter._version_matches(unit, '2026')
    assert not AnalysisPipeline._requested_version(AnalysisRequest('查第4.2.1条'),
        [dict(standard_id='GB/T 20260', version='4.2.1', chapter_path='4.2.1')])
    unit.standard_id='GB/T 20260—2019'
    assert LocalLunwenRetrievalAdapter._version_matches(unit, '2019版')
    assert not LocalLunwenRetrievalAdapter._version_matches(unit, '2026')


def proposal(text, supported=True):
    op=dict(device_id='SIM-A', action='limit_power', source_text='按条款限功率', order=None)
    advice=dict(operation_assessments=[dict(**op,supported=supported,rule_ids=['r'])],
                rule_ids=['r'],support_assessments=[dict(rule_id='r',supports_answer=True,support_kind='direct_action')])
    packet=dict(understanding=dict(operations=[op]),
        resolved_parameters=[dict(**op,status='unresolved',reason='尚无可用的操作目标值')],
        clauses=[dict(rule_id='r',action='limit_power',standard_id='A',version='2026',chapter_path='3.1',
                      source_text=text,quote=text)])
    profiles={'SIM-A':dict(actions=dict(limit_power=dict(parameter='limit_mw',minimum=0,maximum=10,unit='MW')))}
    return suggested_target(advice,packet,profiles)


def test_suggest_only_an_explicit_target():
    text='风机应将有功功率上限设为6 MW。'
    result=proposal(text)
    assert result['value']==6 and result['quote']==text and result['device_id']=='SIM-A'
    assert not proposal(text,False)


@pytest.mark.parametrize('text', ['风机不得设为6 MW。','风机应将上限设为6 MW/s。','风机应将上限设为11 MW。',
    '风机应将上限设为6 kW。','风机应将上限设为6 MW或8 MW。','风机应将上限设为不大于6 MW。',
    '若风机正常，应将上限设为6 MW。','风机额定功率为6 MW。'])
def test_no_unconfirmed_inference(text):
    assert not proposal(text)


def test_known_values_are_device_scoped():
    applied=[dict(device_id='A',field='state.running',value=False),
             dict(device_id='A',field='state.power',value=0),
             dict(device_id='B',field='state.running',value=True)]
    assert adopted_facts(dict(applied=applied),[dict(device_id='A')])==applied[:2]
