from copy import deepcopy
import pytest

from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
from standard_knowledge_service_v2.instruction_engine.simulation_inputs import collect_inputs


def fixture(parameter='device_fault', value=0, operator='!=', text='有故障'):
    r = SimulationRuntime()
    s = r.create_session('all_devices')
    profiles = {k: deepcopy(v) for k,v in r.catalog.devices.items()}
    query = '1号主变的冷却风机现在' + text
    fact = dict(device_id='SIM-IEC-FAN-01',parameter=parameter,operator=operator,value=value,
                usage='current',unit='',value_text=text,unit_text='',source_text=query)
    return r,s,profiles,query,fact


def test_original_fault_predicate_is_adopted_and_blocks_only_faulty_fan():
    r,s,profiles,q,f = fixture()
    u,skipped = collect_inputs(profiles,[f],{},q,r.catalog.scenarios['all_devices'])
    assert u[0]['value'] == 1 and not skipped
    assert u[0]['sources'][0]['supplied_operator'] == '!='
    r.apply_fact_inputs(s['session_id'],u,expected_version=0)
    assert r.preview(s['session_id'],'SIM-IEC-FAN-01','start')['status'] == 'blocked'
    assert r.preview(s['session_id'],'SIM-MB-PUMP-01','start')['status'] == 'generated'


def test_continuous_comparison_is_unknown_not_a_guessed_number_or_default():
    r,s,profiles,q,f = fixture('temperature',30,'>','温度高于30')
    f['value_text']='30'
    profile=profiles[f['device_id']]
    profile['runtime_facts']['temperature']=20
    profile.setdefault('runtime_fact_fields',{})['temperature']=dict(type='number',unit='')
    u,skipped=collect_inputs(profiles,[f],{},q,r.catalog.scenarios['all_devices'])
    assert not u and skipped[0]['status']=='unresolved_current'


def test_non_unique_finite_domain_is_unknown_and_can_be_resolved_later():
    r,s,profiles,q,f=fixture()
    profiles[f['device_id']]['runtime_fact_fields']['device_fault']['allowed_values']=[0,1,2]
    u,skipped=collect_inputs(profiles,[f],{},q,r.catalog.scenarios['all_devices'])
    assert not u and skipped[0]['status']=='unresolved_current'
    r.apply_fact_inputs(s['session_id'],[],expected_version=0,unresolved=skipped)
    snap=r.snapshot(s['session_id'])
    entry=next(d for d in snap['devices'] if d['device_id']==f['device_id'])
    assert entry['runtime_facts']['device_fault'] is None
    assert r.preview(s['session_id'],f['device_id'],'start')['status']=='blocked'
    assert r.preview(s['session_id'],'SIM-MB-PUMP-01','start')['status']=='generated'
    r.apply_fact_inputs(s['session_id'],[dict(device_id=f['device_id'],field='runtime_facts.device_fault',value=0)],expected_version=1)
    assert r.preview(s['session_id'],f['device_id'],'start')['status']=='generated'


def test_reference_predicate_does_not_update_or_invalidate_current_state():
    r,s,profiles,q,f=fixture();f['usage']='reference'
    u,skipped=collect_inputs(profiles,[f],{},q,r.catalog.scenarios['all_devices'])
    assert not u and not skipped


def test_normalized_user_business_conflict_still_rejects_atomically():
    r,s,profiles,q,f=fixture()
    with pytest.raises(ValueError):
        collect_inputs(profiles,[f],{f['device_id']:{'device_fault':0}},q,r.catalog.scenarios['all_devices'])
    assert r.snapshot(s['session_id'])==s


def test_numeric_predicate_keeps_original_boundary_evidence():
    r,s,profiles,q,f=fixture(value=0,text='故障标志不等于0')
    f['value_text']='0'
    u,skipped=collect_inputs(profiles,[f],{},q,r.catalog.scenarios['all_devices'])
    assert u[0]['value']==1 and u[0]['sources'][0]['supplied_value']==0


def test_exact_business_value_must_satisfy_current_range():
    r,s,profiles,q,f=fixture('temperature',30,'>','温度高于30');f['value_text']='30'
    p=profiles[f['device_id']];p['runtime_facts']['temperature']=20
    p['runtime_fact_fields']['temperature']=dict(type='number',unit='')
    u,skipped=collect_inputs(profiles,[f],{f['device_id']:{'temperature':35}},q,r.catalog.scenarios['all_devices'])
    assert u[0]['value']==35 and len(u[0]['sources'])==2 and not skipped
    with pytest.raises(ValueError):
        collect_inputs(profiles,[f],{f['device_id']:{'temperature':25}},q,r.catalog.scenarios['all_devices'])


def test_uncertain_current_state_expires_old_preview_and_is_persistent():
    r,s,profiles,q,f=fixture()
    p=r.preview(s['session_id'],f['device_id'],'start')
    pending=dict(device_id=f['device_id'],field='runtime_facts.device_fault',status='unresolved_current')
    r.apply_fact_inputs(s['session_id'],[],expected_version=0,unresolved=[pending])
    with pytest.raises(ValueError):r.generate_message(s['session_id'],p['command_id'],p['expected_version'],{})
    assert r.preview(s['session_id'],f['device_id'],'start')['status']=='blocked'
    assert r.snapshot(s['session_id'])['version']==1


def test_closed_domain_does_not_accept_an_invalid_exact_fault_value():
    r,s,profiles,q,f=fixture(value=2,operator='==',text='故障标志是2');f['value_text']='2'
    with pytest.raises(ValueError):collect_inputs(profiles,[f],{},q,r.catalog.scenarios['all_devices'])
