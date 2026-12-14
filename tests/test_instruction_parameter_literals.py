"""Instruction-side guards must preserve the complete user quantity."""
from copy import deepcopy

import pytest

from standard_knowledge_service_v2.application.action_parameters import resolve_action_parameters


def resolve(query, value_text='120', unit_text='kW', value=120, source=None, unit='kW'):
    evidence = dict(parameter='target', role='target', value_text=value_text,
                    unit_text=unit_text, source_text=query if source is None else source)
    understanding = dict(parameter_evidence=[evidence], model_parameters={'target': value})
    before = deepcopy(understanding)
    result = resolve_action_parameters(query, {'parameter': 'target', 'unit': unit},
                                       {'target': value}, understanding)
    assert understanding == before
    return result


@pytest.mark.parametrize('query,source', [
    ('功率设为−120kW', None), ('功率设为－120kW', None),
    ('功率设为负120kW', None), ('功率设为−120kW', '120kW'),
    ('功率设为120kW/s', None), ('功率设为120kW/s', '120kW'),
    ('功率设为120kW／s', None), ('功率设为120kW∕s', None),
    ('功率设为120kW⁄s', None), ('功率设为120kW＊h', None),
    ('功率设为120kW.h', None),
    ('功率设为120kW·h', None), ('功率设为120kW²', None),
    ('功率设为1120kW', None), ('功率设为0.120kW', None),
    ('功率设为120e2kW', None), ('功率设为120kWh', None),
])
def test_a_model_cannot_drop_sign_digits_or_unit_suffix(query, source):
    result, error = resolve(query, source=source)
    assert error and not result, (query, result, error)


@pytest.mark.parametrize('query,text,source_unit,value,template_unit', [
    ('功率设为120kW', '120', 'kW', 120, 'kW'),
    ('功率设为+120kW', '120', 'kW', 120, 'kW'),
    ('功率设为−120kW', '−120', 'kW', -120, 'kW'),
    ('功率设为－120kW', '－120', 'kW', -120, 'kW'),
    ('功率设为0.12MW', '0.12', 'MW', 120, 'kW'),
    ('功率设为1.2e2kW', '1.2e2', 'kW', 120, 'kW'),
    ('功率设为一百二十千瓦', '一百二十', '千瓦', 120, 'kW'),
    ('功率设为120，单位是kW', '120', 'kW', 120, 'kW'),
    ('功率设为120（kW）', '120', 'kW', 120, 'kW'),
    ('功率设为 0.12 MW', '0.12', 'MW', 120, 'kW'),
    ('输出比例设为35%', '35', '%', 35, '%'),
    ('容积设为2m³', '2', 'm³', 2, 'm³'),
    ('Set power to 120kW. Next, verify the preview.', '120', 'kW', 120, 'kW'),
    ('Set power to 120kW and verify the preview.', '120', 'kW', 120, 'kW'),
    ('Set power to 120kW then verify the preview.', '120', 'kW', 120, 'kW'),
    ('能量设为120kW.h', '120', 'kW.h', 120, 'kW.h'),
])
def test_valid_quantities_and_custom_units_remain_usable(query, text, source_unit, value, template_unit):
    result, error = resolve(query, text, source_unit, value, unit=template_unit)
    assert not error and result == {'target': value}, (query, result, error)


def test_a_complete_second_target_is_not_rejected_by_a_different_first_quantity():
    result, error = resolve('当前功率−120kW，目标设为120kW', source='目标设为120kW')
    assert not error and result == {'target': 120}


def test_an_omitted_unit_cannot_hide_a_different_explicit_dimension():
    result, error = resolve('功率设为120V', unit_text='')
    assert error and not result
