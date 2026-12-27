"""路由注册独立于应用工厂，便于测试和后续扩展。"""

from __future__ import annotations

from .schemas import analysis_request_from_json, query_request_from_json
from ..retrieval import LunwenMatchingInput
from ..instruction_engine.simulation_runtime import SimulationSessionExpired


def register_routes(app, application) -> None:
    from fastapi import HTTPException
    from .simulation_routes import register_simulation_routes
    register_simulation_routes(app, application)
    from .customization_routes import register_customization_routes
    register_customization_routes(app, application)
    from .clause_import_routes import register_clause_import_routes
    register_clause_import_routes(app, application)

    def analyze_payload(payload: object):
        try:
            return application.facade.analyze(analysis_request_from_json(payload))
        except SimulationSessionExpired as exc:
            raise HTTPException(status_code=410,
                                detail='模拟会话已失效，请手动刷新页面后重新问答。') from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def query_payload(payload: object) -> tuple[str, str]:
        try:
            return query_request_from_json(payload)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "dispatch_allowed": False,
            "consistency_backend": application.facade.consistency.backend,
        }

    @app.get("/knowledge/summary")
    def knowledge_summary():
        return application.facade.knowledge_graph.summary()

    @app.get("/knowledge/questions")
    def knowledge_questions():
        from ..knowledge_graph.question_catalog import available_questions
        return available_questions(application.facade)

    @app.get("/simulation/state")
    def simulation_state():
        return application.facade.simulation_session.snapshot()

    @app.get('/simulation/templates')
    def simulation_templates():
        from copy import deepcopy
        session = application.facade.simulation_session
        with session.lock:
            return {'simulation_only': True, 'devices': deepcopy(list(session.service.devices.values())),
                    'template_load_errors': list(getattr(session.service, 'template_load_errors', []))}

    @app.post('/simulation/templates/test')
    def test_simulation_template(payload: dict):
        from ..instruction_engine.template_editor import test_template
        session = application.facade.simulation_session
        try:
            with session.lock:
                return test_template(session.service, payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post('/simulation/templates')
    def save_simulation_template(payload: dict):
        from ..instruction_engine.template_editor import save_custom
        session = application.facade.simulation_session
        try:
            with session.lock:
                from ..application.simulation_access import simulation_runtime
                runtime = simulation_runtime(application.facade)
                saved = save_custom(session.service, payload, publish=runtime.refresh_catalog)
                from ..application.simulation_access import invalidate_simulation_sessions
                return {**saved, 'runtime_refreshed': True,
                        **invalidate_simulation_sessions(application.facade),
                        'notice': '配置已保存；旧会话及预览已失效，请刷新页面后重新问答。'}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/analyze")
    def analyze(payload: dict):
        return analyze_payload(payload).to_dict()

    @app.post("/decompose")
    def decompose(payload: dict):
        query, scenario_hint = query_payload(payload)
        return application.facade.decomposer.decompose(query, scenario_hint).to_dict()

    @app.post("/search")
    def search(payload: dict):
        query, _ = query_payload(payload)
        parsed = application.facade.decomposer.decompose(query).to_lunwen_parsed_json()
        parsed["intent"] = "search"
        result = application.facade.retriever.match(LunwenMatchingInput(query, parsed))
        return {"entities": [item.__dict__ if hasattr(item, "__dict__") else {"name": item.name, "similarity": item.similarity} for item in result.matched_entities], "rules": [{"rule_id": item.rule.rule_id, "rank": item.rank, "score": item.combined_score} for item in result.rules], "warnings": result.warnings}

    @app.post("/generate-instruction")
    def generate_instruction(payload: dict):
        response = analyze_payload(payload)
        return {"status": response.status, "candidate_instruction": response.data.get("candidate_instruction"),
                "simulation_preview": response.data.get("simulation_preview"),
                "simulation_batch": response.data.get("simulation_batch"),
                "simulation_session_id": response.data.get("simulation_session_id"), "missing_fields": response.data.get("missing_fields", []),
                "processing": response.data.get("processing", {}), "advice": response.data.get("advice", {}), "warnings": response.warnings}

    @app.post("/validate")
    def validate(payload: dict):
        response = analyze_payload(payload)
        return {"status": response.status, "validation": response.data.get("validation"), "evidence": response.evidence}

    @app.post("/generate-report")
    def generate_report(payload: dict):
        response = analyze_payload(payload)
        return {"status": response.status, "report": response.data.get("report"), "warnings": response.warnings}

    @app.get("/audit/{request_id}")
    def audit(request_id: str):
        record = application.audit_store.get(request_id)
        if not record:
            raise HTTPException(status_code=404, detail="审计记录不存在")
        return record.to_dict()
