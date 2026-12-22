from types import SimpleNamespace as NS

import pytest

from standard_knowledge_service_v2.application.task_sources import balanced_ids, prioritize_shared, task_sources
from standard_knowledge_service_v2.retrieval import LunwenMatchingInput


def test_shared_matches_do_not_consume_another_turn():
    groups = [dict(rule_ids=['a', 'b', 'c']), dict(rule_ids=['a', 'x', 'y'])]
    assert list(balanced_ids(groups, ['a', 'z', 'b'])) == ['a', 'x', 'z', 'b', 'y', 'c']
    assert list(balanced_ids([dict(rule_ids=[])], ['a', 'b'])) == ['a', 'b']


def test_local_inputs_preserve_filters_and_separate_conditions():
    requests = []
    def match(req):
        requests.append(req)
        return NS(rules=[NS(rule=NS(rule_id=req.clause_text))])
    ops = [dict(source_text='甲设备启动', action='start'), dict(source_text='乙设备温度保护回降', action='runback_power')]
    parsed = dict(requested_standard_id='A', requested_version='2020', requested_chapter_path='5',
                  constraints=[dict(parameter='target_power')], retrieval_terms=['温度保护', '甲设备'],
                  entities=[dict(name='甲设备'), dict(name='乙设备')])
    original = LunwenMatchingInput('甲设备启动，乙设备温度保护回降', parsed, top_k_rules=6)
    groups = task_sources(NS(match=match), original, ops)
    assert [g['operation_indices'] for g in groups] == [[0], [1]]
    assert requests[0].parsed_json['entities'] == [dict(name='启动', type='动作')]
    assert requests[1].parsed_json['entities'] == [dict(name='功率回降', type='动作')]
    assert requests[0].parsed_json['retrieval_terms'] == ['甲设备', '启动']
    assert requests[1].parsed_json['retrieval_terms'] == ['温度保护', '功率回降']
    for req in requests:
        assert req.top_k_rules == 6
        assert all(req.parsed_json[k] == v for k, v in parsed.items() if k.startswith('requested_'))
        assert not req.parsed_json['constraints']
    assert parsed['constraints']


@pytest.mark.parametrize('ops', [
    [dict(source_text='甲')],
    [dict(source_text='甲'), dict(source_text='甲')],
    [dict(source_text='甲'), dict(source_text='丙')],
    [dict(source_text='甲', order=1), dict(source_text='乙', order=2)],
    [dict(source_text=s, condition_evidence=[dict(source_text='共享')]) for s in '甲乙'],
])
def test_no_extra_retrieval_without_independent_source_spans(ops):
    assert task_sources(None, LunwenMatchingInput('甲乙'), ops) == []


def test_hyphenated_case_id_is_not_a_repeat_of_another_question(tmp_path):
    import json
    import sys
    from pathlib import Path
    from unittest.mock import patch
    with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[1] / 'scripts'), *sys.path]):
        from reference_equivalence import score_folder
    cases = [dict(id='A', question='甲'), dict(id='A-alt', question='乙')]
    (tmp_path / 'frozen_cases.json').write_text(json.dumps(dict(cases=cases)), encoding='utf8')
    (tmp_path / 'A-alt.json').write_text(json.dumps(cases[1]), encoding='utf8')
    assert score_folder(tmp_path) == []


def test_shared_evidence_survives_cutoff_without_displacing_task_leaders():
    groups = [dict(operation_indices=[0], rule_ids=['x', 'tail']),
              dict(operation_indices=[1], rule_ids=['y', 'also'])]
    ops = [dict(action='start', source_text='检查供水后启动备用水泵'),
           dict(action='alarm', source_text='线路异常时发出告警')]
    general = {'first': '供水说明', 'noise': '启动时间',
               'water': '供水正常时启动备用水泵', 'line': '线路异常应发出告警'}
    ordered = list(balanced_ids(groups, general))
    result = prioritize_shared(ordered, groups, ops, general, 5)
    assert result[:3] == ['x', 'y', 'first']
    assert set(result[:5]) == {'x', 'y', 'first', 'water', 'line'}
    assert sorted(result) == sorted(ordered)
    assert prioritize_shared(ordered, groups, ops, general, 3) == ordered
    assert prioritize_shared(ordered, groups, ops, general, len(ordered)) == ordered


@pytest.mark.parametrize('action,body', [('start','启动'), ('start','备用水泵停止'),
                                         ('custom_action','启动备用水泵')])
def test_no_promotion_from_action_alone_or_wrong_direction(action, body):
    groups = [dict(operation_indices=[0], rule_ids=['a'])]
    ops = [dict(action=action, source_text='启动备用水泵')]
    order = ['a', 'b', 'c', 'd']
    shared = {'d': body, 'filtered': '启动备用水泵'}
    assert prioritize_shared(order, groups, ops, shared, 3) == order


def test_already_visible_best_match_does_not_take_another_slot():
    groups = [dict(operation_indices=[0], rule_ids=['a'])]
    ops = [dict(action='start', source_text='启动备用水泵')]
    shared = {'a': '启动备用水泵', 'd': '启动备用水泵的要求与运行记录'}
    order = ['a', 'b', 'c', 'd']
    assert prioritize_shared(order, groups, ops, shared, 3) == order
