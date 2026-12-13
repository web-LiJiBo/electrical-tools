from copy import deepcopy

import pytest
from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService
from standard_knowledge_service_v2.instruction_engine.simulation import SimulationInstructionService

DEVICE = 'SIM-IEC-VALVE-01'
RID = '1626_clause2:rule:1'





@pytest.mark.parametrize('field,value', [('outlet_temperature_protection_operated', 0),
    ('runback_permission', 0), ('runback_target_configured', 0), ('runback_applied', 1),
    ('runback_target_mw', 90), ('runback_target_mw', None), ('dc_blocked', 1)])
def test_invalid_runback_facts_no_payload(field, value):
    service = SimulationInstructionService()
    facts = deepcopy(service.devices[DEVICE]['runtime_facts'])
    facts[field] = value
    candidate = service.generate(DEVICE, 'runback_power', facts, {'target_power_mw': 80})
    assert not candidate.payload
    assert service.states[DEVICE]['active_power_mw'] == 100


def test_runback_does_not_increase_power():
    service = SimulationInstructionService()
    service.states[DEVICE]['active_power_mw'] = 70
    assert not service.generate(DEVICE, 'runback_power', service.devices[DEVICE]['runtime_facts'], {'target_power_mw': 80}).payload


@pytest.mark.parametrize('text', ['功率回降至90MW', '功率回降至80MW并直流闭锁'])
def test_runback_text_mismatch_rejected(text):
    import json
    from standard_knowledge_service_v2.application.draft_consistency import review_drafts
    from standard_knowledge_service_v2.instruction_engine.simulation_catalog import SimulationCatalog
    item={'text':text,'device_id':DEVICE,'action':'runback_power','parameters':{'target_power_mw':80},'rule_ids':[RID]}
    class IncorrectReviewer:
        def __init__(self):self.calls=0
        def complete(self,*args):
            self.calls+=1
            return json.dumps({'items':[{'index':0,'status':'consistent','text':text,'reason':'故意未修正文案'}]})
    client=IncorrectReviewer()
    kept,report=review_drafts(client,'生成回降到80MW的指令',{},[item],{DEVICE:SimulationCatalog().devices[DEVICE]})
    assert not kept and client.calls==3 and report['failed_indexes']==[0]
    assert item['parameters']=={'target_power_mw':80}
