from copy import deepcopy
import pytest
from standard_knowledge_service_v2.decomposition.evidence import catalog_spans
from standard_knowledge_service_v2.application.semantic_operations import bind_target
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime


@pytest.mark.parametrize('name',['1号主变','一号主变','主变1','主变一','第一号主变'])
def test_daily_ordinals_share_catalog_identity_for_facts_and_operations(name):
    r=SimulationRuntime();devices=list(r.catalog.devices.values())
    query=name+'油温高报警了'
    assert {key for key,_,_ in catalog_spans(query,devices)} == {'SIM-TRANSFORMER-01'}
    key,reason=bind_target(dict(device_id='SIM-TRANSFORMER-01',target_text=name,source_text=query,owner_id=''),query,devices,{})
    assert key=='SIM-TRANSFORMER-01',reason


def test_ordinal_collision_keeps_both_candidates_instead_of_selecting_model_id():
    r=SimulationRuntime();d=deepcopy(r.catalog.devices['SIM-TRANSFORMER-01'])
    other=deepcopy(d);other.update(device_id='SIM-OTHER-01',display_name='其他主变',aliases=['主变1'])
    devices=[d,other];q='一号主变油温高报警了'
    assert {key for key,_,_ in catalog_spans(q,devices)}=={d['device_id'],other['device_id']}
    assert bind_target(dict(device_id=d['device_id'],target_text='一号主变',source_text=q,owner_id=''),q,devices,{})[1]
    assert bind_target(dict(device_id=d['device_id'],target_text='一号主变',source_text=q,owner_id=d['device_id']),q,devices,{})[1]


def test_normalization_does_not_mix_distinct_ordinals_or_invent_business_aliases():
    devices=list(SimulationRuntime().catalog.devices.values())
    assert {key for key,_,_ in catalog_spans('11号主变油温高',devices)}==set()
    assert {key for key,_,_ in catalog_spans('东区主变油温高',devices)}==set()
    assert {key for key,_,_ in catalog_spans('2号主变油温高',devices)}=={'SIM-TRANSFORMER-02'}


def test_owner_reference_uses_catalog_relation_and_rejects_wrong_parent():
    r=SimulationRuntime();devices=list(r.catalog.devices.values())
    scenario=r.catalog.scenarios['substation_maintenance']
    query='一号主变的冷却风机现在什么状态？'
    row=dict(device_id='SIM-IEC-FAN-01',target_text='一号主变的冷却风机',source_text=query,owner_id='SIM-TRANSFORMER-01')
    assert bind_target(row,query,devices,scenario)==('SIM-IEC-FAN-01','')
    assert bind_target(dict(row,owner_id='SIM-TRANSFORMER-02'),query,devices,scenario)[1]


def test_observation_and_operation_binding_share_the_same_daily_name():
    from standard_knowledge_service_v2.instruction_engine.simulation_inputs import collect_inputs
    r=SimulationRuntime();query='1号主变油温高报警了'
    fact=dict(device_id='SIM-TRANSFORMER-01',parameter='alarm_active',operator='=',value=True,
              unit='',value_text='油温高报警',unit_text='',usage='current',source_text=query)
    updates,skipped=collect_inputs(r.catalog.devices,[fact],{},query,r.catalog.scenarios['substation_maintenance'])
    assert updates[0]['device_id']=='SIM-TRANSFORMER-01'
    assert updates[0]['value'] in (True,1)
    assert not skipped


def test_unresolved_clause_request_still_queries_general_sources_without_device_actions():
    from types import SimpleNamespace
    from standard_knowledge_service_v2.application.semantic_resolution import unresolved_response
    from standard_knowledge_service_v2.decomposition.models import DecompositionResult
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    r=SimulationRuntime();sid=r.create_session()['session_id'];seen=[]
    def knowledge(request,understanding,questions):
        seen.extend(questions)
        return SimpleNamespace(status='answered',data={'answer':{'text':'检索条款处理原则'}},evidence=[])
    p=SimpleNamespace(simulation_runtime=r,_question_response=knowledge)
    parsed=DecompositionResult(intent='instruction',operations=[],queries=[],scenario={'instruction_basis':'clauses'})
    query='主变油温高了，按规程怎么处理？帮我生成指令。'
    before=r.snapshot(sid)
    data=unresolved_response(p,AnalysisRequest(query,parameters={'simulation_session_id':sid}),parsed,['请确认具体主变'])
    assert seen and all(not q['device_id'] for q in seen)
    assert data['answer']['text'].startswith('检索条款处理原则')
    assert data['candidate_instruction'] is None
    assert data['clarification_required'] is True
    assert r.snapshot(sid)==before


def test_knowledge_subrequest_does_not_inherit_instruction_authority(monkeypatch):
    from types import SimpleNamespace
    from standard_knowledge_service_v2.application.analysis_pipeline import AnalysisPipeline
    from standard_knowledge_service_v2.decomposition.models import DecompositionResult
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    p=AnalysisPipeline(SimpleNamespace());seen=[]
    def analyze(request,parsed,**kwargs):seen.append(parsed);return 'knowledge-only'
    monkeypatch.setattr(p,'_analyze_decomposed',analyze)
    parsed=DecompositionResult(intent='instruction',operations=[],queries=[],scenario={'instruction_basis':'clauses'})
    q=dict(device_id='',target_text='',owner_id='',source_text='按规程处理',query_kind='standard_query',requested_action='',requested_fields=[],clarification='')
    assert p._question_response(AnalysisRequest('按规程处理'),parsed,[q])=='knowledge-only'
    assert seen[0].operations==[]
    assert seen[0].scenario['instruction_basis']=='none'


def test_ambiguous_identity_prompts_after_knowledge_instead_of_disappearing(monkeypatch):
    from types import SimpleNamespace
    from standard_knowledge_service_v2.application.analysis_pipeline import AnalysisPipeline
    from standard_knowledge_service_v2.decomposition.remote_model_decomposer import RemoteModelDecomposer,RemoteModelConfig
    from standard_knowledge_service_v2.decomposition.models import DecompositionResult
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    p=AnalysisPipeline(SimpleNamespace(),decomposer=RemoteModelDecomposer(RemoteModelConfig('https://api.deepseek.com','deepseek-flash')))
    r=p.simulation_runtime=SimulationRuntime();sid=r.create_session()['session_id']
    query='主变油温高了，按规程怎么处理？帮我生成指令。'
    row=dict(device_id='',target_text='主变',owner_id='',source_text=query,query_kind='standard_query',requested_action='',requested_fields=[],clarification='请确认具体主变')
    parsed=DecompositionResult(source='model_api',valid=True,intent='search',operations=[],queries=[row],scenario={'query_kind':'standard_query','instruction_basis':'clauses'})
    monkeypatch.setattr(p.decomposer,'decompose',lambda *a,**kw:parsed)
    monkeypatch.setattr(p,'_question_response',lambda *a,**kw:SimpleNamespace(status='answered',data={'answer':{'text':'一般条款说明'}},evidence=[]))
    monkeypatch.setattr(p,'_respond',lambda request,status,data,*a,**kw:(status,data))
    status,data=p.analyze(AnalysisRequest(query,parameters={'simulation_mode':True,'simulation_session_id':sid}))
    assert status=='uncertain' and data['candidate_instruction'] is None
    assert data['answer']['text'].startswith('一般条款说明')
    assert data['clarification_questions']==['请确认具体主变']
