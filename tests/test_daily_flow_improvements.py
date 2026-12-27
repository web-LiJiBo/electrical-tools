import pytest
from standard_knowledge_service_v2.application import action_parameters as a


def template():
    return dict(parameter='target_power_mw',unit='MW',configured_parameter_fact='runback_target_mw')


def test_configured_target_is_used_only_when_request_has_no_target():
    values,sources,error=a.resolve_operation_parameters('回降功率',template(),{}, {}, {},{'runtime_facts':{'runback_target_mw':80}})
    assert not error and values=={'target_power_mw':80}
    assert sources[0]['origin']=='device_configuration'
    assert sources[0]['field']=='runtime_facts.runback_target_mw'


def test_business_target_overrides_configuration_but_not_explicit_question():
    device={'runtime_facts':{'runback_target_mw':80}}
    values,sources,error=a.resolve_operation_parameters('回降功率',template(),{}, {'target_power_mw':70}, {},device)
    assert not error and values['target_power_mw']==70
    assert sources[0]['origin']=='business_parameters'
    _,_,error=a.resolve_operation_parameters('回降到60MW',template(),{}, {'target_power_mw':70}, {},device)
    assert error


def test_missing_target_is_a_user_question_instead_of_template_error():
    _,_,error=a.resolve_operation_parameters('回降功率',template(),{}, {}, {},{'runtime_facts':{}})
    assert '补充' in error and 'MW' in error
    assert 'target_power_mw' not in error


def test_model_target_without_evidence_cannot_replace_configuration():
    _,_,error=a.resolve_operation_parameters('回降功率',template(),{'target_power_mw':60}, {}, {},{'runtime_facts':{'runback_target_mw':80}})
    assert error


def test_literal_current_value_is_not_target_or_configuration_provenance():
    values, sources, error = a.resolve_operation_parameters(
        '当前功率60MW，请回降功率', template(), {'target_power_mw':60}, {}, {},
        {'runtime_facts':{'runback_target_mw':80}})
    assert error and not values and not sources


def test_clause_answer_does_not_repeat_detailed_support_suggestions():
    from standard_knowledge_service_v2.application.grounded_advice import concise_advice_text
    assert concise_advice_text('条款建议回降，目标尚未配置。',[dict(text='回降目标尚未配置',purpose='support')])=='条款建议回降，目标尚未配置。'


def test_answer_omits_code_assignment_but_keeps_meaningful_qualifiers():
    from standard_knowledge_service_v2.application.grounded_advice import concise_advice_text
    original = '目标尚未配置（runback_target_configured=0），请补充目标（MW）；范围（0至100 MW）仍须核对。'
    assert concise_advice_text(original, []) == '目标尚未配置，请补充目标（MW）；范围（0至100 MW）仍须核对。'


def test_multi_concept_focus_is_stronger_than_one_generic_match():
    from standard_knowledge_service_v2.retrieval_engine.lunwen_adapter import focus_coverage
    assert focus_coverage([1,1,0])>focus_coverage([1,0,0])
    assert focus_coverage([1])==1


def test_blocked_answer_explains_condition_without_internal_field():
    from standard_knowledge_service_v2.application.answer_summary import blocked_preview_summary
    preview = dict(candidate=dict(precondition_trace=[dict(status='fail', evidence=dict(field='runback_target_configured', actual=0))]))
    text = blocked_preview_summary(preview, {})
    assert '回降目标配置' in text and '不满足' in text
    assert 'runback_target_configured' not in text


def test_custom_fact_label_is_kept_and_unknown_detail_is_not_discarded():
    from standard_knowledge_service_v2.application.answer_summary import blocked_preview_summary
    preview = dict(candidate=dict(precondition_trace=[dict(status='fail', evidence=dict(field='custom_permission', actual=0))]), explanation='custom_permission当前值0')
    assert '自定义许可' in blocked_preview_summary(preview, dict(runtime_fact_fields=dict(custom_permission=dict(display_name='自定义许可'))))
    assert '核验详情' in blocked_preview_summary(preview, {})
    assert preview['explanation'] == 'custom_permission当前值0'


def test_cooling_oil_pump_owner_is_not_an_extra_unhandled_main_device():
    from standard_knowledge_service_v2.application.semantic_operations import _explicit_targets
    from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
    runtime = SimulationRuntime()
    devices = list(runtime.catalog.devices.values())
    profile = runtime.catalog.scenarios['all_devices']
    query = '1号主变的冷却风机没有供电了，帮我启动它和2号主变的冷却油泵，并查询它们的状态。'
    assert _explicit_targets(query, devices, profile) == {'SIM-IEC-FAN-01', 'SIM-MB-PUMP-01'}


def test_overall_state_answer_does_not_dump_all_internal_permissions():
    from standard_knowledge_service_v2.application.semantic_operations import factual_answer
    device = dict(device_id='D', display_name='风机', state=dict(running=False), runtime_facts=dict(power_available=0, custom_permission=1))
    row = dict(query_kind='device_status', devices=[device], requested_fields=[])
    text = factual_answer([row])
    assert '风机' in text and '运行状态：未运行' in text
    assert all(label not in text for label in ('power_available', '供电可用', 'custom_permission'))


@pytest.mark.parametrize('value, expected', [(0, '不可用'), (1, '可用')])
def test_requested_power_availability_uses_chinese_status(value, expected):
    from standard_knowledge_service_v2.application.semantic_operations import factual_answer
    device = dict(device_id='D', display_name='风机', state=dict(running=False),
                  runtime_facts=dict(power_available=value, custom_permission=1))
    row = dict(query_kind='device_status', devices=[device], requested_fields=['power_available'])
    text = factual_answer([row])
    statuses = [line.strip(' •') for line in text.splitlines() if '供电可用' in line]
    assert statuses == [f'供电可用：{expected}']
    assert 'power_available' not in text and 'custom_permission' not in text
