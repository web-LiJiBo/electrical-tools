from copy import deepcopy
import pytest
from test_customization import sample
from standard_knowledge_service_v2.instruction_engine import customization as c, device_import
from standard_knowledge_service_v2.instruction_engine.simulation_control import SimulationControlSession
from standard_knowledge_service_v2.instruction_engine.customization_merge import preview


@pytest.mark.parametrize('name',['1号冷却风机','一号冷却风机','冷却风机一'])
def test_custom_configuration_reports_existing_device_before_save(name):
    state=sample();state['devices'][0]['display_name']=name
    with pytest.raises(ValueError,match='SIM-IEC-FAN-01'):
        c._prepare(state,deepcopy(c.EMPTY))


def test_same_device_equivalent_aliases_are_accepted():
    state=sample();state['devices'][0].update(display_name='隔离试验风机7',aliases=['七号隔离试验风机','隔离试验风机七'])
    c._prepare(state,deepcopy(c.EMPTY))


def test_custom_alias_also_reports_the_other_device():
    state=sample();state['devices'][0]['aliases']=['一号冷却风机']
    with pytest.raises(ValueError,match='SIM-IEC-FAN-01'):
        c._prepare(state,deepcopy(c.EMPTY))


def test_prefixed_registered_name_and_suffixed_question_share_the_same_key():
    from standard_knowledge_service_v2.decomposition.evidence import catalog_spans,device_name_key
    device=dict(device_id='SIM-TEST-07',display_name='七号试验风机',aliases=[])
    assert device_name_key(device['display_name'])==device_name_key('试验风机7')
    assert {key for key,_,_ in catalog_spans('试验风机7现在什么状态',[device])}=={'SIM-TEST-07'}


def test_historical_collision_can_be_opened_for_repair_without_loading_or_overwriting(tmp_path,monkeypatch):
    path=tmp_path/'customization.json';monkeypatch.setattr(c,'CUSTOM_PATH',path)
    state=sample();state['devices'][0]['display_name']='一号冷却风机'
    content=c._encode(dict(schema_version=1,simulation_only=True,state=state));path.write_bytes(content)
    session=SimulationControlSession();before=set(session.service.devices)
    c.load_customization(session.service)
    assert not session.service.customization_load_error
    assert 'SIM-IEC-FAN-01' in session.service.customization_load_warning
    assert set(session.service.devices)==before
    assert path.read_bytes()==content


def test_legacy_batch_reports_conflicting_catalog_device():
    session=SimulationControlSession()
    row=dict(device_id='SIM-IMPORT-FAN-NAME',display_name='一号冷却风机',scenario_id=device_import.SCENARIO,
             template_id=device_import.BLUEPRINT,initial_values={k:True for k in device_import.FACT_LABELS},actions=['start'])
    errors,*_=device_import._prepare(session.service,[row])
    assert any('SIM-IEC-FAN-01' in e['message'] for e in errors)


def test_merge_preview_reports_collision_between_different_imported_ids():
    current=dict(devices=[dict(device_id='D1',display_name='试验风机7')],instructions=[],bindings=[])
    incoming=dict(devices=[dict(device_id='D2',display_name='七号试验风机')])
    result=preview(current,incoming)
    assert result['status']=='invalid'
    assert 'D1' in result['errors'][0]['message']


def test_merge_can_resolve_a_rename_before_name_collision_check():
    current=dict(devices=[dict(device_id='D1',display_name='试验风机7')],instructions=[],bindings=[])
    incoming=dict(devices=[dict(device_id='D1',display_name='试验风机8'),dict(device_id='D2',display_name='七号试验风机')])
    result=preview(current,incoming)
    assert result['status']=='conflicts'
    assert preview(current,incoming,{'devices:D1':'incoming'})['status']=='merged'


def test_merge_endpoint_compares_incoming_names_with_preset_devices(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from standard_knowledge_service_v2.api.customization_routes import register_customization_routes
    from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
    from standard_knowledge_service_v2.instruction_engine.simulation_catalog import SimulationCatalog
    monkeypatch.setattr(c,'CUSTOM_PATH',tmp_path/'customization.json')
    session=SimulationControlSession();runtime=SimulationRuntime(SimulationCatalog(legacy_service=session.service))
    snapshot=c.snapshot(session,runtime)
    state=sample();state['devices'][0]['display_name']='1号冷却风机'
    app=FastAPI();register_customization_routes(app,SimpleNamespace(facade=SimpleNamespace(simulation_session=session,simulation_runtime=runtime)))
    with TestClient(app) as client:
        response=client.post('/simulation/customization/merge-preview',json=dict(state=c.EMPTY,incoming=state,base_revision=snapshot['base_revision']))
    assert response.status_code==200
    assert response.json()['status']=='invalid'
    assert 'SIM-IEC-FAN-01' in response.json()['errors'][0]['message']
    assert not (tmp_path/'customization.json').exists()
