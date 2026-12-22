"""Failure patterns observed in independent simulation conversations."""
from types import SimpleNamespace as NS
import pytest

from standard_knowledge_service_v2.application.context_facts import scoped_inputs
from standard_knowledge_service_v2.application.advice_evidence import separate_conditions, check_claims, UnsupportedCondition
from standard_knowledge_service_v2.application.clause_proposals import verify_state_effect
from standard_knowledge_service_v2.instruction_engine.simulation_catalog import SimulationCatalog


def context():
    pump = dict(device_id='SIM-MB-PUMP-01', target_text='二号主变的冷却油泵', owner_id='SIM-TRANSFORMER-02',
                source_text='启动二号主变的冷却油泵', action='start')
    valve = dict(device_id='SIM-IEC-VALVE-01', target_text='调度换流阀', owner_id='',
                 source_text='调度换流阀温度保护没动作、只有通信延时，回降到72MW', action='runback_power')
    fact = dict(device_id=valve['device_id'], parameter='communication_delay', usage='current',
                value=1, value_text='只有通信延时', source_text='只有通信延时', unit='')
    return NS(operations=[pump,valve], queries=[], context_facts=[fact])


def resolve(plan):
    catalog = SimulationCatalog()
    query = '；'.join(op['source_text'] for op in plan.operations)
    return scoped_inputs(catalog.devices, plan, {}, query, catalog.scenarios['all_devices'])


def test_single_verified_owner_recovers_background_without_writing_it():
    plan = context()
    updates, skipped = resolve(plan)
    assert not updates and '背景' in skipped[0]['reason']
    assert all(not op.get('clarification') for op in plan.operations)
    assert '_identity_scope' not in plan.context_facts[0]


def test_different_device_cannot_borrow_local_subject():
    plan = context()
    plan.context_facts[0]['device_id'] = plan.operations[0]['device_id']
    with pytest.raises(ValueError):
        resolve(plan)


@pytest.mark.parametrize('dependent', [True,False])
def test_bad_local_state_blocks_only_independent_target(dependent):
    plan = context()
    plan.context_facts[0].update(parameter='outlet_temperature_protection_operated',
                                 value_text='99', value=99)
    if dependent:
        plan.operations[0]['order'] = 1
        with pytest.raises(ValueError):
            resolve(plan)
    else:
        updates, skipped = resolve(plan)
        assert not updates and skipped[0]['status'] == 'blocked_input'
        assert not plan.operations[0].get('clarification')
        assert plan.operations[1]['clarification_kind'] == 'state_unresolved'


def test_metadata_is_not_a_quote_or_a_blanket_exemption():
    sources = [dict(rule_id='a', condition='变压器运行中', quote='平均温升70K')]
    claim = dict(rule_id='a', supports_answer=True, reason='仅比较读数',
                 condition_quotes=['变压器运行中','平均温升70K','虚构条件'])
    advice = dict(support_assessments=[claim], suggestions=[], summary='未核实范围',rule_ids=['a'])
    separate_conditions(advice, sources)
    assert claim['condition_quotes'] == ['平均温升70K','虚构条件']
    assert advice['unverified_conditions'][0]['verified'] is False
    with pytest.raises(UnsupportedCondition):
        check_claims(advice, sources, '')
    claim['condition_quotes'].pop()
    check_claims(advice, sources, '')


@pytest.mark.parametrize('section,key,value', [('state','running',True), ('runtime_facts','mode','auto')])
def test_effect_uses_real_template_field_and_type(section,key,value):
    required = dict(field=section+'.'+key, value=value)
    template = {'simulation_effects':{section:{key:value}}}
    verify_state_effect(required,template)
    for wrong in (False,1,None,'manual'):
        with pytest.raises(ValueError):
            verify_state_effect(dict(required,value=wrong),template)


def test_legacy_boolean_assignment_is_checked_not_assumed():
    from standard_knowledge_service_v2.application.clause_proposals import state_claim
    template = {'simulation_effects': {'state': {'running': True}}}
    def verify(reason):
        verify_state_effect(state_claim({'reason': reason}, template), template)
    verify('动作直接达到running=true。')
    for reason in ('没有给出效果', 'running=false', 'running=true或running=false', 'other=true'):
        with pytest.raises(ValueError):
            verify(reason)


def test_malformed_model_condition_cannot_establish_independence():
    from standard_knowledge_service_v2.application.advice_outcomes import independent
    assert not independent([{'condition_evidence': ['试验环境']}])


@pytest.mark.parametrize('text,wrong', [
    ('模拟启动二号主变冷却油泵（状态准备候选，不表示全部油泵已启动）。', False),
    ('为二号主变的冷却油泵生成启动模拟候选。', False),
    ('启动一号主变的冷却油泵', True),
    ('启动二号主变的冷却风机', True),
    ('启动二号主变的冷却油泵和风机', True),
    ('启动二号主变', True),
])
def test_draft_reuses_verified_owner_accessory_relation(text, wrong):
    from standard_knowledge_service_v2.application.draft_consistency import draft_issues
    catalog = SimulationCatalog()
    key = 'SIM-MB-PUMP-01'
    issues = draft_issues(dict(text=text, action='start', device_id=key, parameters={}),
                          catalog.devices[key], list(catalog.devices.values()), catalog.scenarios['all_devices'])
    assert ('device_mismatch' in issues) is wrong


@pytest.mark.parametrize('change', ['same','negated','number','ambiguous','command','wrong_subject'])
def test_only_unique_repeated_subject_can_be_restored(change):
    from standard_knowledge_service_v2.application.advice_evidence import restore_diagnostic_quotes
    quote = '温度保护按二取二原则出口，动作后延时3秒告警'
    source = quote.replace('，动作', '，保护动作')
    expected = source if change == 'same' else quote
    if change == 'negated':
        source = source.replace('保护动作', '不得动作')
    if change == 'number':
        source = source.replace('3秒','5秒')
    if change == 'ambiguous':
        source += '。' + source
    if change == 'wrong_subject':
        source = source.replace('保护动作', '开关动作')
    row = dict(rule_id='a', support_kind='answer_only', condition_quotes=[quote])
    scope = dict(rule_id='a', quote=quote)
    raw = dict(support_assessments=[row], scope_assessments=[scope],
               instructions=[dict(rule_ids=['a'])] if change == 'command' else [])
    restore_diagnostic_quotes(raw, [dict(rule_id='a', source_text=source)])
    assert row['condition_quotes'] == [expected] and scope['quote'] == expected
