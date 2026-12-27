"""Read-only arithmetic proofs, independent of retrieval and model wording."""
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest


def understanding():
    queries = [dict(query_kind='assessment', source_text='热点温升至少78K能判超限吗？', device_id='', clarification=''),
               dict(query_kind='assessment', source_text='如果高于95K却低于70K呢？', device_id='', clarification='条件矛盾，需确认实际值', clarification_kind='hypothesis')]
    facts = [dict(parameter='热点温升', subject='变压器', operator=op, value=value, unit='K', usage='reference',
        device_id='', value_text=str(value), unit_text='K', source_text=queries[index]['source_text'])
        for index, op, value in [(0,'>=',78), (1,'>',95), (1,'<',70)]]
    return NS(operations=[], queries=queries, analysis_facts=facts, clarifications=[queries[1]['clarification']],
              scenario={'instruction_basis':'none'}, requested_output={'kind':'answer'})


def test_independent_hypotheses_are_separate_intervals():
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups
    groups = analysis_groups(vars(understanding()))
    assert len(groups) == 2
    assert groups[0]['conflicting'] is False and groups[0]['lower'] == '78'
    assert groups[1]['conflicting'] is True


def test_hypothesis_explanation_does_not_request_an_actual_value():
    from standard_knowledge_service_v2.application.semantic_resolution import clarification_questions
    plan = understanding()
    before = deepcopy(vars(plan))
    assert clarification_questions(plan, NS(devices={}, scenarios={}), query='热点温升至少78K能判超限吗？如果高于95K却低于70K呢？') == []
    assert vars(plan) == before
    plan.operations = [dict(device_id='', action='start', clarification='设备不明')]
    assert clarification_questions(plan, NS(devices={}, scenarios={}), query='生成启动指令')


@pytest.mark.parametrize('operator,value,expected', [('=',78,'within'),('>',78,'outside'),('>=',78,'mixed'),
    ('<',78,'within'),('<=',78,'within'),('!=',78,'mixed')])
def test_inclusive_upper_limit_has_exact_open_closed_boundary(operator,value,expected):
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups, compare_interval
    plan = understanding()
    plan.analysis_facts = [{**plan.analysis_facts[0], 'operator':operator, 'value':value}]
    group = analysis_groups(vars(plan))[0]
    assert compare_interval(group, '<=', 78) == expected


@pytest.mark.parametrize('limit_operator,operator,value,expected', [('<','=',78,'outside'),('>=','=',78,'within'),
    ('>','>=',78,'mixed'),('>=','<',78,'outside'),('==','=',78,'within'),('==','!=',78,'outside')])
def test_other_comparison_directions(limit_operator,operator,value,expected):
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups, compare_interval
    plan = understanding()
    plan.analysis_facts = [{**plan.analysis_facts[0], 'operator':operator, 'value':value}]
    assert compare_interval(analysis_groups(vars(plan))[0], limit_operator, value) == expected


def test_numeric_comparison_requires_literal_bound_and_cannot_use_bare_limit():
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups, verify_numeric_assessments
    groups = analysis_groups(vars(understanding()))
    claim = dict(analysis_index=0, rule_id='r', quote='热点温升不应超过78K', operator='<=', value=78, unit='K')
    clauses = [dict(rule_id='r', quote=claim['quote'])]
    checked = verify_numeric_assessments([claim], groups, clauses, ['r'])
    assert checked[0]['result'] == 'mixed' and checked[1]['result'] == 'conflicting'
    for changed in [dict(quote='热点温升限值78K'),dict(operator='<'),dict(value=77),dict(unit='℃'),dict(rule_id='other')]:
        bad = {**claim, **changed}
        with pytest.raises(ValueError):
            verify_numeric_assessments([bad], groups, [dict(rule_id='r', quote=bad['quote'])], ['r'])


def test_hypothesis_units_can_be_converted_without_converting_absolute_temperature_to_rise():
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups, verify_numeric_assessments
    plan = understanding()
    plan.queries[0]['source_text']='电压至少11kV能判超限吗？'
    plan.analysis_facts = [{**plan.analysis_facts[0], 'parameter':'电压', 'unit':'kV', 'value':11,
        'source_text':plan.queries[0]['source_text']}]
    group = analysis_groups(vars(plan))
    claim = dict(analysis_index=0,rule_id='r',quote='电压不得高于11000V',operator='<=',value=11000,unit='V')
    checked = verify_numeric_assessments([claim], group, [dict(rule_id='r',quote=claim['quote'])], ['r'])
    assert checked[0]['result'] == 'mixed'


def test_equivalent_source_bounds_do_not_repeat_the_same_user_explanation():
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups, numeric_summary
    groups = analysis_groups(vars(understanding()))
    base = dict(analysis_index=0, operator='<=', value=78, unit='K', result='mixed')
    checks = [{**base,'quote':'热点温升不超过78K'}, {**base,'quote':'绕组热点温升不应超过78K'},
              dict(analysis_index=1,result='conflicting',source_text=groups[1]['source_text'])]
    text = numeric_summary(checks, groups)
    assert text.count('等于78K') == 1 and '矛盾' in text


@pytest.mark.parametrize('quote,operator,value', [('超过78K','>',78),('绕组平均温升不超过80K','<=',80),
    ('热点温升不超过78K，绕组平均温升不超过80K','<=',80)])
def test_source_quote_cannot_cut_negation_or_borrow_another_quantity(quote,operator,value):
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups, verify_numeric_assessments
    plan=understanding();plan.analysis_facts=[{**plan.analysis_facts[0],'operator':'=','value':79}]
    source='热点温升不应超过78K；热点温升不超过78K，绕组平均温升不超过80K'
    claim=dict(analysis_index=0,rule_id='r',quote=quote,operator=operator,value=value,unit='K')
    with pytest.raises(ValueError):
        verify_numeric_assessments([claim],analysis_groups(vars(plan)),[dict(rule_id='r',quote=source)],['r'])


def test_mixed_compatible_units_in_one_hypothesis_are_intersected():
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups
    plan=understanding()
    plan.analysis_facts=[{**plan.analysis_facts[0],'parameter':'电压','operator':'>','value':11,'unit':'kV'},
        {**plan.analysis_facts[0],'parameter':'电压','operator':'<','value':10000,'unit':'V'}]
    groups=analysis_groups(vars(plan))
    assert len(groups)==1 and groups[0]['conflicting']


def test_readonly_hypothesis_keeps_source_scope_and_independent_clarifications():
    from standard_knowledge_service_v2.application.semantic_resolution import clarification_questions
    plan=understanding();plan.clarifications=['适用标准版本尚不明确']
    plan.queries[0].update(clarification='要判断哪台变压器的适用等级？',clarification_kind='source_scope')
    questions=clarification_questions(plan,NS(devices={},scenarios={}),query='假设问题')
    assert '适用标准版本尚不明确' in questions and '要判断哪台变压器的适用等级？' in questions
    assert '条件矛盾，需确认实际值' not in questions


def test_fully_proved_arithmetic_uses_program_output_without_fabricating_a_clause_citation():
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups, prepare_numeric_advice
    plan=understanding()
    claim=dict(analysis_index=0,rule_id='r',quote='热点温升不应超过78K',operator='<=',value=78,unit='K')
    raw=dict(rule_ids=['r'],numeric_assessments=[claim],suggestions=[
        dict(text='纯数学矛盾，无需来源',purpose='support',rule_ids=[]),
        dict(text='有来源的范围说明',purpose='support',rule_ids=['r'])])
    before=deepcopy(raw)
    cleaned,checks,text=prepare_numeric_advice(raw,analysis_groups(vars(plan)),[dict(rule_id='r',quote=claim['quote'])])
    assert len(cleaned['suggestions'])==1 and cleaned['suggestions'][0]['rule_ids']==['r']
    assert '矛盾' in text and len(checks)==2 and raw==before


def test_temperature_difference_units_are_equal_only_for_a_proved_difference_quantity():
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups,verify_numeric_assessments
    plan=understanding()
    claim=dict(analysis_index=0,rule_id='r',quote='热点温升不超过78℃',operator='<=',value=78,unit='℃')
    checked=verify_numeric_assessments([claim],analysis_groups(vars(plan)),[dict(rule_id='r',quote=claim['quote'])],['r'])
    assert checked[0]['result']=='mixed'
    plan.analysis_facts=[{**plan.analysis_facts[0],'parameter':'温度','source_text':'温度至少78K'}]
    plan.queries[0]['source_text']='温度至少78K'
    claim['quote']='温度不超过78℃'
    with pytest.raises(ValueError):
        verify_numeric_assessments([claim],analysis_groups(vars(plan)),[dict(rule_id='r',quote=claim['quote'])],['r'])


def test_unparsed_negative_requirement_cannot_prove_a_positive_comparison():
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups,verify_numeric_assessments
    plan=understanding()
    claim=dict(analysis_index=0,rule_id='r',quote='不允许热点温升超过78K',operator='>',value=78,unit='K')
    with pytest.raises(ValueError):
        verify_numeric_assessments([claim],analysis_groups(vars(plan)),[dict(rule_id='r',quote=claim['quote'])],['r'])


def scoped_groups(parameter='过电流运行时间'):
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups
    source = '链式STATCOM在1.2倍额定电流下运行时间为1.8s'
    facts = [dict(parameter='过电流倍数', value=1.2, unit='倍额定电流', operator='=', source_text=source),
             dict(parameter=parameter, value=1.8, unit='s', operator='=', source_text=source)]
    return analysis_groups(dict(queries=[dict(source_text=source)], analysis_facts=facts))


@pytest.mark.parametrize('parameter', ['过电流运行时间', '运行时间'])
def test_quantity_is_grounded_in_source_not_model_prefix(parameter):
    from standard_knowledge_service_v2.application.analysis_intervals import verify_numeric_assessments
    groups = scoped_groups(parameter)
    assert groups[1]['labels'] == ['运行时间']
    assert groups[1]['measurement_scope'] == ('1.2倍额定电流','运行时间')
    source = '链式STATCOM在1.2倍额定电流下运行时间应不低于2s'
    claim = dict(analysis_index=1, rule_id='r', quote=source, operator='>=', value=2, unit='s')
    assert verify_numeric_assessments([claim],groups,[dict(rule_id='r',quote=source)],['r'])[0]['result']=='outside'


@pytest.mark.parametrize('source', [
    '在1.1倍额定电流下运行时间应不低于2s',
    '在11.2倍额定电流下运行时间应不低于2s',
    '在1.2倍额定电流下停机时间应不低于2s',
    '在1.2倍额定电流下运行时间应不低于2min',
    '在1.2倍额定电流下运行时间应不低于3s，在1.1倍额定电流下运行时间应不低于2s'])
def test_other_conditions_and_other_quantities_cannot_authorize_bound(source):
    from standard_knowledge_service_v2.application.analysis_intervals import verify_numeric_assessments
    claim=dict(analysis_index=1,rule_id='r',quote=source,operator='>=',value=2,unit='s')
    with pytest.raises(ValueError) as caught:
        verify_numeric_assessments([claim],scoped_groups(),[dict(rule_id='r',quote=source)],['r'])
    assert caught.value.detail['literal_labels']==['运行时间']


def test_distinct_conditions_keep_separate_measurements():
    from standard_knowledge_service_v2.application.analysis_intervals import analysis_groups
    facts = [dict(parameter='运行工况振动幅值',value=v,unit='mm',operator='=',
                  source_text=f'设备在{n}倍额定转速下振动幅值为{v}mm') for n,v in [(1,2),(2,3)]]
    groups=analysis_groups(dict(queries=[dict(source_text='，'.join(x['source_text'] for x in facts))],
                                analysis_facts=facts))
    assert [g['labels'] for g in groups]==[['振动幅值'],['振动幅值']]
    assert [g['lower'] for g in groups]==['2','3']


@pytest.mark.parametrize('actual,operator,limit,verdict,expected', [
    (94,'<=',78,'outside','高于条款上限 78 K（相差 16 K），不满足'),
    (72,'<=',78,'within','低于条款上限 78 K（相差 6 K），满足'),
    (72,'>=',78,'outside','低于条款下限 78 K（相差 6 K），不满足'),
])
def test_single_value_summary_compares_input_with_verified_limit(actual,operator,limit,verdict,expected):
    from standard_knowledge_service_v2.application.analysis_intervals import numeric_summary
    groups = [dict(parameter='绕组热点温升', unit='K', assumptions=[dict(operator='=',value=actual)])]
    checks = [dict(analysis_index=0,operator=operator,value=limit,unit='K',result=verdict)]
    text = numeric_summary(checks,groups)
    assert f'绕组热点温升 {actual} K' in text and expected in text
