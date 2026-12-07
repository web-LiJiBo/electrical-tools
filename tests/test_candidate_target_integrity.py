from copy import deepcopy
import pytest
from standard_knowledge_service_v2.instruction_engine.models import CandidateInstruction,SemanticTuple
from standard_knowledge_service_v2.validation.clause_instruction_validator import ClauseInstructionValidator


def candidate():
    return CandidateInstruction(target='d',protocol='IEC61850',precondition_status='pass',evidence=[{'rule_id':'r'}],
        payload=dict(requested_action='runback_power',engineering_value=75,unit='MW',ctlVal=75))


@pytest.mark.parametrize('change',[{'engineering_value':76},{'unit':'kW'},{'ctlVal':76}])
def test_changed_target_or_unit_fails_against_semantic_reference(change):
    semantic=SemanticTuple('阀','runback_power','d',constraints=[dict(parameter='target_power_mw',operator='==',value=75,unit='MW')])
    item=candidate();item.payload.update(change)
    assert ClauseInstructionValidator().validate(semantic,item)[0].value=='fail'


def test_equivalent_units_preserve_engineering_meaning():
    semantic=SemanticTuple('阀','runback_power','d',constraints=[dict(parameter='target_power_mw',operator='==',value=75,unit='MW')])
    item=candidate();item.payload.update(engineering_value=75000,ctlVal=75000,unit='kW')
    assert ClauseInstructionValidator().validate(semantic,item)[0].value=='pass'


def test_custom_target_is_checked_using_server_template():
    item=candidate();item.payload['requested_action']='custom'
    template=dict(parameter='custom_target',unit='MW')
    check=ClauseInstructionValidator().validate_operation
    assert check('d','custom',{'custom_target':75},template,item)[0].value=='pass'
    changed=deepcopy(item);changed.target='other'
    assert check('d','custom',{'custom_target':75},template,changed)[0].value=='fail'


def test_parameterless_binary_action_does_not_require_unit():
    item=candidate();item.payload.update(requested_action='start',engineering_value=True,ctlVal=True,unit='')
    assert ClauseInstructionValidator().validate_operation('d','start',{},dict(value=True),item)[0].value=='pass'


def test_runtime_does_not_store_a_command_with_changed_control_value(monkeypatch):
    from standard_knowledge_service_v2.instruction_engine.simulation import SimulationInstructionService
    from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
    original=SimulationInstructionService.generate
    def corrupt(self,*args,**kwargs):
        item=original(self,*args,**kwargs)
        if item.payload:item.payload['ctlVal']=0
        return item
    monkeypatch.setattr(SimulationInstructionService,'generate',corrupt)
    runtime=SimulationRuntime(event_path=None);session=runtime.create_session('all_devices');sid=session['session_id']
    preview=runtime.preview(sid,'SIM-IEC-VALVE-01','runback_power',{'target_power_mw':75})
    assert preview['status']=='blocked' and preview['target_integrity']['status']=='fail'
    assert not runtime._sessions[sid].commands and not preview['candidate']['payload']
