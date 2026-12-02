from copy import deepcopy
from types import SimpleNamespace
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from standard_knowledge_service_v2.api.simulation_routes import register_simulation_routes
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime


def setup():
    r = SimulationRuntime()
    sid = r.create_session()['session_id']
    p = r.preview(sid, 'SIM-MB-FAN-01', 'start', conditions=['stop_permission == 1'],
                  evidence=[{'rule_id': 'review-test'}], parameter_sources=[{'source': 'user'}])
    return r, sid, p


def test_repreview_preserves_reviewed_fields_and_uses_current_conditions():
    r, sid, p = setup()
    r.apply_fact_inputs(sid, [dict(device_id='SIM-MB-FAN-01',field='runtime_facts.stop_permission',
                                  value=0,unit='',sources=[])], expected_version=0)
    before = r.snapshot(sid)
    events = r.events(sid)
    new = r.repreview(sid, p['command_id'])
    assert new['status'] == 'blocked'
    assert new['conditions'] == p['conditions']
    assert new['analysis_evidence'] == p['analysis_evidence']
    assert new['parameter_sources'] == p['parameter_sources']
    assert new['expected_version'] == 1
    assert r.snapshot(sid) == before
    assert r.events(sid) == events


def test_retry_reuses_new_candidate_and_old_candidate_cannot_execute():
    r, sid, p = setup()
    new = r.repreview(sid, p['command_id'])
    assert new['status'] == 'generated'
    assert new['command_id'] != p['command_id']
    assert r.repreview(sid, p['command_id']) == new
    with pytest.raises(ValueError, match='新候选'):
        r.message_parameters(sid, p['command_id'], 0)
    assert r.execute(sid, p['command_id'], 0)['status'] == 'blocked'
    assert r.execute(sid, new['command_id'], 0)['status'] == 'succeeded'
    with pytest.raises(ValueError):
        r.repreview(sid, new['command_id'])


def test_config_change_and_ordered_commands_require_new_analysis():
    r, sid, p = setup()
    r._sessions[sid].commands[p['command_id']]['catalog_version'] = 'old'
    with pytest.raises(ValueError, match='配置'):
        r.repreview(sid, p['command_id'])
    plan = r.create_plan(sid, [dict(device_id='SIM-IEC-FAN-01',action='start',parameters={},order=1)], expected_version=0)
    with pytest.raises(ValueError, match='顺序'):
        r.repreview(sid, plan['steps'][0]['preview']['command_id'])


def test_executed_replacement_cannot_be_replayed_from_original_command_after_version_change():
    r, sid, p = setup()
    new = r.repreview(sid, p['command_id'])
    assert r.execute(sid, new['command_id'], 0)['status'] == 'succeeded'
    with pytest.raises(ValueError, match='已执行'):
        r.repreview(sid, p['command_id'])


def test_http_repreview_never_accepts_replacement_conditions_or_foreign_command():
    r, sid, p = setup()
    app = FastAPI()
    register_simulation_routes(app, SimpleNamespace(facade=SimpleNamespace(simulation_runtime=r)))
    route = f"/simulation/sessions/{sid}/commands/{p['command_id']}/repreview"
    with TestClient(app) as client:
        assert client.post(route, json={'conditions': []}).status_code == 422
        assert client.post(route, json={}).status_code == 200
        other = r.create_session()['session_id']
        assert client.post(route.replace(sid,other),json={}).status_code == 404
        r.invalidate_sessions()
        assert client.post(route,json={}).status_code == 404
