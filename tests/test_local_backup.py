from copy import deepcopy
from test_local_clause_import import pipeline, clause
from test_customization import setup, sample
from standard_knowledge_service_v2.api.local_backup import export_local, restore_local, FORMAT
from standard_knowledge_service_v2.data_ingestion import local_clauses as lc
from standard_knowledge_service_v2.instruction_engine import customization as c


def test_archive(setup, pipeline, monkeypatch):
    pipeline.simulation_session, pipeline.simulation_runtime = setup
    archive = dict(format=FORMAT, state=sample(), clauses=[dict(clause(), clause_number=str(n)) for n in range(101)])
    payload = dict(archive=archive)
    check = restore_local(pipeline, payload)
    assert check['status']=='validated', check
    assert check['counts']['clauses']==101 and not c.CUSTOM_PATH.exists() and not lc.STORE_PATH.exists()
    assert restore_local(pipeline,payload,True)['status']=='invalid'
    payload['revision']=check['revision']
    with monkeypatch.context() as patch:
        def fail(*args): raise OSError('test failure')
        patch.setattr(c,'_replace',fail)
        assert restore_local(pipeline,payload,True)['status']=='invalid'
        assert not lc.STORE_PATH.exists() and not pipeline.retriever.repository.units
    saved=restore_local(pipeline,payload,True)
    assert saved['status']=='published',saved
    data=export_local(pipeline)
    assert data['state']==archive['state'] and len(data['clauses'])==101
    assert restore_local(pipeline,payload,True)['status']=='invalid'
    preview=restore_local(pipeline,dict(archive=data))
    assert not any(preview['counts'].values()),preview
    other=deepcopy(data)
    other['clauses'][0]['content']='变更'
    other['state']['devices'][0]['display_name']='新设备'
    assert len(restore_local(pipeline,dict(archive=other))['conflicts'])==2
    assert export_local(pipeline)==data
