"""Session loss is an actionable API error, before any model request."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from standard_knowledge_service_v2.api.routes import register_routes
from standard_knowledge_service_v2.application.analysis_pipeline import AnalysisPipeline
from standard_knowledge_service_v2.decomposition.remote_model_decomposer import (
    RemoteModelConfig, RemoteModelDecomposer,
)
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime


@pytest.mark.parametrize('route', ['/analyze', '/generate-instruction', '/validate', '/generate-report'])
def test_expired_session_returns_recovery_notice_before_model_call(route):
    pipeline = AnalysisPipeline(SimpleNamespace(), decomposer=RemoteModelDecomposer(
        RemoteModelConfig('https://api.deepseek.com', 'deepseek-flash')))
    runtime = pipeline.simulation_runtime = SimulationRuntime(event_path=None)
    sid = runtime.create_session('all_devices')['session_id']
    runtime.invalidate_sessions()
    app = FastAPI()
    register_routes(app, SimpleNamespace(facade=pipeline))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post(route, json={
            'query': '查询SIM-MB-PUMP-01当前状态',
            'parameters': {'simulation_mode': True, 'simulation_session_id': sid},
        })
        assert response.status_code == 410, response.text
        assert response.json()['detail'] == '模拟会话已失效，请手动刷新页面后重新问答。'
        # Existing simulation endpoints retain their missing-resource response.
        assert client.get('/simulation/sessions/' + sid).status_code == 404
    assert not runtime._sessions


def test_unrelated_key_error_is_not_reported_as_expired_session():
    class BrokenFacade:
        def analyze(self, request):
            raise KeyError('unrelated data defect')

    app = FastAPI()
    register_routes(app, SimpleNamespace(facade=BrokenFacade()))
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.post('/analyze', json={'query': '查询设备'}).status_code == 500
