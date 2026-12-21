from types import SimpleNamespace as NS

import pytest

from standard_knowledge_service_v2.application.advice_evidence import check_claims
from standard_knowledge_service_v2.application.semantic_resolution import _correct_catalog_identity
from standard_knowledge_service_v2.application.simulation_query import _status_answer


def test_single_target_conflicts_and_ambiguity():
    devices = [dict(device_id='SIM-A', display_name='逆变器（Modbus）'),
               dict(device_id='SIM-B', display_name='逆变器（IEC61850）')]
    for name, suffix, expected in [('逆变器（Modbus）', '', 'SIM-A'), ('逆变器', '', 'SIM-B'),
                                   ('逆变器（Modbus）', ' SIM-B', 'SIM-B')]:
        query = name + suffix + '有功多少'
        row = dict(device_id='SIM-B', target_text=name, source_text=query)
        plan = NS(operations=[], queries=[row], context_facts=[], prohibitions=[], normalization_notes=[])
        _correct_catalog_identity(plan, query, devices)
        assert row['device_id'] == expected


def test_display_keeps_measurements():
    text = _status_answer([({'device_id':'VALVE'}, {'dc_blocked':0, 'active_power_mw':1})])
    assert '未闭锁' in text and '有功功率(MW)：1' in text


def test_grounded_condition_and_extra_trigger():
    clauses = [dict(rule_id='r',quote='出口保护动作后回降')]
    advice = dict(rule_ids=['r'], summary='保护动作后应回降。', suggestions=[],
                  support_assessments=[dict(rule_id='r',supports_answer=True,reason='出口保护动作',
                                            condition_quotes=['出口保护动作'])])
    check_claims(advice, clauses, '需要回降吗')
    for addition in ['或温差超过厂家规定值', '或电压高于500V']:
        with pytest.raises(ValueError, match='unsupported condition'):
            check_claims({**advice,'summary':advice['summary']+addition}, clauses, '需要回降吗')
    advice['support_assessments'][0]['condition_quotes'] = ['其他保护动作']
    with pytest.raises(ValueError):
        check_claims(advice, clauses, '需要回降吗')


def test_no_unsupported_claim_after_review_exhaustion():
    from standard_knowledge_service_v2.application.grounded_advice import _advice_failure

    data = {'advice': {'error_code': 'invalid_model_output'},
            'advice_output_review': {'validation_error': 'unsupported condition',
                                     'verified_excerpt': '保护动作后回降。'},
            'answer': {'text': '错误结论'}, 'candidate_instruction': {'payload': {}}}
    _advice_failure(data)
    assert '错误结论' not in data['answer']['text']
    assert '保护动作后回降。' in data['answer']['text']
    assert not data['candidate_instruction'] and not data['answer']['adopted']
