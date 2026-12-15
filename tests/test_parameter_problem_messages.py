from copy import deepcopy

import pytest

from standard_knowledge_service_v2.application.action_parameters import resolve_operation_parameters
from standard_knowledge_service_v2.instruction_engine.simulation_catalog import SimulationCatalog


def test_conflict_message_contains_both_values_and_sources_without_choosing():
    template=dict(parameter='power_kw',parameter_label='有功功率',unit='kW')
    before=deepcopy(template)
    values,sources,error=resolve_operation_parameters('有功设为180kW',template,{'power_kw':180},{'power_kw':190},{},{})
    assert values=={} and sources==[]
    assert all(s in error for s in ('180','190','kW','正文','业务','明确'))
    assert template==before


@pytest.mark.parametrize('actual,words', [(-12,('-12','0','1000','kW')), (1001,('1001','0','1000')), (None,('缺少',)), ('bad',('数字',)), (True,('数字',)), (float('nan'),('有限',))])
def test_invalid_parameter_explains_the_specific_problem(actual,words):
    service=SimulationCatalog().make_service();key='SIM-MB-INVERTER-01';template=service.devices[key]['actions']['adjust_active_power']
    before=deepcopy(service.states)
    result=service.generate(key,'adjust_active_power',{'control_permission':1},{'power_kw':actual})
    assert not result.payload
    assert all(s in result.explanation for s in words), result.explanation
    assert service.states==before


def test_custom_unit_and_negative_range_are_used_in_the_error():
    service=SimulationCatalog().make_service();key='SIM-MB-INVERTER-01'
    template=service.devices[key]['actions']['adjust_active_power'];template.update(unit='自定义单位',minimum=-40,maximum=80,parameter_label='流量目标')
    bad=service.generate(key,'adjust_active_power',{'control_permission':1},{'power_kw':-41})
    assert all(s in bad.explanation for s in ('流量目标','-41','-40','80','自定义单位'))
    good=service.generate(key,'adjust_active_power',{'control_permission':1},{'power_kw':-12})
    assert good.payload and good.payload['engineering_value']==-12


def test_integer_parameter_reports_integer_requirement():
    service=SimulationCatalog().make_service();key='SIM-MB-TAP-01'
    service.devices[key]['actions']['set_tap']['parameter_type']='integer'
    facts=service.devices[key]['runtime_facts']
    result=service.generate(key,'set_tap',facts,{'tap_position':8.5})
    assert not result.payload and '整数' in result.explanation
