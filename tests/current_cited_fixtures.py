"""Explicit first-plan and reviewed-pipeline setup for cited-action tests."""
import json

from standard_knowledge_service_v2.application.analysis_pipeline import AnalysisPipeline
from standard_knowledge_service_v2.application.simulation_access import simulation_runtime
from standard_knowledge_service_v2.decomposition import RemoteModelConfig, RemoteModelDecomposer
from standard_knowledge_service_v2.decomposition.models import DecompositionResult
from semantic_fixture_helpers import approve_review_packet


def authorize_candidate(base, data, request, *, device_id, action, owner_id=''):
    """The test supplies the intended action; the advice must not invent it."""
    model = RemoteModelDecomposer(RemoteModelConfig('https://example.test', 'controlled-review'))
    model.complete = lambda system, user: json.dumps(approve_review_packet(json.loads(user)))
    pipeline = AnalysisPipeline(base.retriever, decomposer=model)
    pipeline.simulation_session = base.simulation_session
    pipeline.simulation_runtime = simulation_runtime(base)
    row = dict(device_id=device_id, action=action, owner_id=owner_id,
               source_text=request.query, target_text=request.query, parameters={},
               parameter_evidence=[], condition_evidence=[], conditions=[], order=None,
               order_evidence='', negated=False, clarification='', instruction_basis='clauses')
    data['decomposition'] = DecompositionResult(source='model_api', valid=True, intent='instruction',
        scenario={'instruction_basis':'clauses','context_kind':'none'}, operations=[row], queries=[],
        requested_output={'kind':'candidate','source_text':request.query},
        request_controls={'analysis_only':False,'source_text':''}).to_dict()
    return pipeline
