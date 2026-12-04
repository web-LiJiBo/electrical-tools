from types import SimpleNamespace
from standard_knowledge_service_v2.application.semantic_resolution import clarification_questions


def test_same_missing_parameter_is_not_repeated_in_global_and_operation_messages():
    catalog=SimpleNamespace(devices={'D':{'actions':{'runback':{'parameter':'target_power_mw'}}}})
    understanding=SimpleNamespace(operations=[dict(device_id='D',action='runback',clarification='未给出target_power_mw，请确认目标值')],
        queries=[],clarifications=['需要补充target_power_mw，无法确定回降目标'],scenario={})
    assert len(clarification_questions(understanding,catalog)) == 1


def test_parameter_dedup_does_not_hide_another_missing_field():
    catalog=SimpleNamespace(devices={'D':{'actions':{'runback':{'parameter':'target_power_mw'}}}})
    understanding=SimpleNamespace(operations=[dict(device_id='D',action='runback',clarification='缺少target_power_mw')],
        queries=[],clarifications=['请明确标准版本'],scenario={})
    assert len(clarification_questions(understanding,catalog)) == 2


def test_clause_route_is_reached_before_early_parameter_clarification(monkeypatch):
    from standard_knowledge_service_v2.application.analysis_pipeline import AnalysisPipeline
    from standard_knowledge_service_v2.decomposition.remote_model_decomposer import RemoteModelDecomposer,RemoteModelConfig
    from standard_knowledge_service_v2.decomposition.models import DecompositionResult
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
    pipeline=AnalysisPipeline(SimpleNamespace(),decomposer=RemoteModelDecomposer(RemoteModelConfig('https://api.deepseek.com','deepseek-flash')))
    pipeline.simulation_runtime=SimulationRuntime()
    snap=pipeline.simulation_runtime.create_session('all_devices')
    query='调度换流阀出水温度保护动作了，按规定回降功率。'
    row=dict(device_id='SIM-IEC-VALVE-01',target_text='调度换流阀',owner_id='',action='runback_power',parameters={},parameter_evidence=[],condition_evidence=[],source_text=query,negated=False,conditions=[],order=None,order_evidence='',clarification='缺少target_power_mw')
    parsed=DecompositionResult(intent='instruction',source='model_api',valid=True,operations=[row],queries=[],scenario=dict(query_kind='operation',instruction_basis='clauses'))
    monkeypatch.setattr(pipeline.decomposer,'decompose',lambda *a,**kw:parsed)
    seen=[]
    def reached(request,decomposed,**kwargs):
        seen.append(decomposed);return 'clause-analysis-reached'
    monkeypatch.setattr(pipeline,'_analyze_decomposed',reached)
    assert pipeline.analyze(AnalysisRequest(query,parameters=dict(simulation_mode=True,simulation_session_id=snap['session_id']))) == 'clause-analysis-reached'
    assert seen[0].operations[0]['clarification'] == '缺少target_power_mw'
