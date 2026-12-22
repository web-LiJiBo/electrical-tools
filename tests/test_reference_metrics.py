import json
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from reference_equivalence import POLICY, additional_score, summarize


@pytest.fixture
def example():
    policy = json.loads(POLICY.read_bytes())
    entry = next(x for x in policy['groups'] if x['case'] == 'T08')
    g, = entry['required']
    case = dict(id='T08',question=entry['question'],expected=dict(references=[g['reference']],generated=[1]))
    key = g['alternatives'][1]
    op = dict(device_id=g['device_id'],action=g['action'],rule_ids=[key])
    proposal = dict(op,support=dict(quotes=[dict(rule_id=key,quote=g['excerpt'])]))
    advice = dict(rule_ids=[key],instructions=[proposal],operation_assessments=[dict(op,supported=True)],
                  sources=[dict(rule_id=key,source_text=g['excerpt'])])
    checks = dict(real_api=True,generated_exactly=True,physical_state_unchanged=True,no_execution=True,
                  all_generated_packets_valid=True,output_completed=True,no_hidden_commands=True,
                  review_budget=True,reference_found=False)
    row = dict(auto_passed=False,checks=checks,response=dict(data=dict(advice=advice)))
    return case,row,policy,{key}


def test_equivalent_does_not_change_exact_scores(example):
    result = additional_score(*example)
    assert result['equivalent'] and result['business']
    assert not result['candidate_hit'] and not result['adopted_hit'] and not result['strict']
    assert result['references']['details'][0]['status'] == 'equivalent'


@pytest.mark.parametrize('failure',['candidate_only','wrong_quote','wrong_device','failed_packet','not_supplied','wrong_decision'])
def test_equivalence_cannot_mask_missing_evidence_or_failed_operation(example, failure):
    case,row,policy,candidates = example
    advice = row['response']['data']['advice']
    op = advice['instructions'][0]
    if failure == 'candidate_only':
        candidates.add('1030_clause2:rule:0')
        advice['rule_ids'] = []
    if failure == 'wrong_quote':
        op['support']['quotes'][0]['quote'] = '放电量不大于100pC'
    if failure == 'wrong_device':
        op['device_id'] = 'other'
    if failure == 'failed_packet':
        row['checks']['all_generated_packets_valid'] = False
    if failure == 'not_supplied':
        candidates.clear()
    if failure == 'wrong_decision':
        advice['operation_assessments'][0]['supported'] = False
    result = additional_score(*example)
    assert not result['equivalent']
    if failure == 'candidate_only':
        assert result['candidate_hit'] and not result['adopted_hit']


def test_unknown_question_does_not_inherit_policy(example):
    example[0]['question'] += '另有条件'
    score = additional_score(*example)
    assert score['equivalent'] is None
    assert summarize([score])['evidence'] == dict(passed=0,rated=0,unscored=1)
