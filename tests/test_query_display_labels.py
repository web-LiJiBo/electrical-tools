from copy import deepcopy

from standard_knowledge_service_v2.application.simulation_query import _query_labels, _status_answer, _query_value
from standard_knowledge_service_v2.application.semantic_operations import factual_answer


def test_registered_labels_and_units_do_not_change_field_keys_or_values():
    profile = {'state_fields': {'custom_flow': {'display_name': '循环流量', 'unit': 'm3/h'}},
               'runtime_fact_fields': {'control_mode': {'display_name': '控制模式', 'unit': ''}},
               'actions': {'custom_flush': {'display_name': '循环冲洗'}, 'adjust_active_power': {'display_name': 'adjust_active_power'}}}
    before = deepcopy(profile)
    device = {'device_id': 'CUSTOM-PUMP', 'display_name': '自定义循环泵', **_query_labels(profile)}
    text = _status_answer([(device, {'custom_flow': 0, 'control_mode': 'remote'})])
    assert '循环流量(m3/h)：0' in text and '控制模式：远方控制' in text
    assert 'custom_flow' not in text and 'remote' not in text
    assert profile == before
    assert device['action_labels'] == {'custom_flush': '循环冲洗', 'adjust_active_power': '调整有功功率'}


def test_custom_capability_name_is_used_while_the_action_code_is_preserved():
    rows = [{'query_kind': 'device_capability', 'devices': [{'device_id': 'CUSTOM-PUMP',
             'display_name': '自定义循环泵', 'actions': ['custom_flush'], 'action_labels': {'custom_flush': '循环冲洗'}}]}]
    before = deepcopy(rows)
    assert factual_answer(rows) == '自定义循环泵可用操作：循环冲洗'
    assert rows == before


def test_unknown_enum_is_preserved_and_known_position_has_a_readable_value():
    device = {'device_id': 'CUSTOM-SWITCH', 'display_name': '自定义开关'}
    text = _status_answer([(device, {'position': 'open', 'control_mode': 'vendor_mode'})])
    assert '分合位置：分位' in text and '控制模式：vendor_mode' in text
    assert _query_value('start_permission', False) == '否'
    assert _query_value('custom_counter', 0) == 0
