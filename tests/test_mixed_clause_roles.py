"""Regression checks for operation citations with additional context."""
from types import SimpleNamespace

import pytest

from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService


def validate(primary='应启动油泵。', extra='允许范围为0%至100%。',
             kind='direct_action', auxiliary='answer_only', quote=None):
    sources = {rid: (SimpleNamespace(), SimpleNamespace(content=text))
               for rid, text in [('a', primary), ('b', extra)]}
    ids = ['a', 'b']
    raw = dict(summary='试验', answer_supported=True, unable_reason='', suggestions=[], rule_ids=ids,
               support_assessments=[dict(rule_id=rid, supports_answer=True, support_kind=role, reason='试验')
                                    for rid, role in zip(ids, [kind, auxiliary])],
               instructions=[dict(text='启动油泵', device_id='SIM-PUMP', action='start', parameters={},
                                  rule_ids=ids, support=dict(reason='试验',
                                    quotes=[dict(rule_id='a', quote=primary),
                                            dict(rule_id='b', quote=quote or extra)]))])
    return GroundedAdviceService._validate(raw, sources, {'SIM-PUMP': {'start': {}}})['instruction']


def test_preserves_both_quotes_and_separates_authority():
    item = validate()
    assert item['rule_ids'] == ['a', 'b']
    assert item['action_rule_ids'] == ['a']
    assert item['auxiliary_rule_ids'] == ['b']
    assert [q['rule_id'] for q in item['support']['quotes']] == ['a', 'b']


@pytest.mark.parametrize('kwargs', [
    dict(kind='answer_only'), dict(auxiliary='none'),
    dict(quote='允许范围为0%至120%。'),
    dict(primary='不得启动油泵。', extra='启动油泵时应记录时间。'),
    dict(kind='required_state'),
])
def test_context_cannot_grant_authority_or_bypass_evidence(kwargs):
    with pytest.raises(ValueError):
        validate(**kwargs)


def test_only_rejected_devices_explicit_local_condition_is_isolated():
    from standard_knowledge_service_v2.application.semantic_operations import _diagnostic_condition
    devices = [dict(device_id='SIM-A', display_name='试验送风机', device_type='cooling_fan')]
    expr = 'permission == false'
    source = '试验送风机无操作许可'
    evidence = dict(expression=expr, source_text=source)
    rejected = dict(device_id='SIM-A', review_role='diagnostic_only',
                    conditions=[expr], condition_evidence=[evidence])
    active = dict(device_id='SIM-B', review_role='candidate')
    context = dict(unsupported_operations=[rejected], review_operations=[rejected, active])

    def isolated(scope='试验送风机', expression=expr):
        return _diagnostic_condition(context, [active], scope, expression, devices, source)

    assert isolated()
    assert not isolated('')
    assert not isolated('试验送风机无操作许可时')
    assert not isolated(expression='permission == true')
    active['device_id'] = 'SIM-A'
    assert not isolated()
    active.update(device_id='SIM-B', order=1)
    assert not isolated()
    active.update(order=None, condition_evidence=[evidence])
    assert not isolated()


def test_repeated_equal_decisions_merge_quotes_without_granting_ambiguous_roles():
    from standard_knowledge_service_v2.application.clause_proposals import unique_assessments, citation_roles
    a=dict(rule_id='a',supports_answer=True,support_kind='direct_action',reason='动作',condition_quotes=['条件一'])
    rows=[a,dict(a,condition_quotes=['条件二']),a]
    assert unique_assessments(rows)==[dict(a,condition_quotes=['条件一','条件二'])]
    assert citation_roles(['a'],rows,True)=={}
    with pytest.raises(ValueError):
        citation_roles(['a'],rows+[dict(a,support_kind='answer_only')],True)
