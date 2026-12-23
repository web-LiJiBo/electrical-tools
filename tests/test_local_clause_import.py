from copy import deepcopy
from types import SimpleNamespace
import pytest

from standard_knowledge_service_v2.data_ingestion import local_clauses as c
from standard_knowledge_service_v2.retrieval_engine.clause_retriever import JsonClauseRepository
from standard_knowledge_service_v2.retrieval_engine.lunwen_adapter import LocalLunwenRetrievalAdapter
from standard_knowledge_service_v2.knowledge_graph.current_graph import CurrentKnowledgeGraph
from standard_knowledge_service_v2.retrieval import LunwenMatchingInput


def clause(**changes):
    return dict(standard_id='LOCAL-TEST',standard_name='导入验收文件',version='2026',clause_number='4.2',
                content='专用校验柜的备用照明每月巡检一次，并记录检查日期。',subject='专用校验柜',keywords=['备用照明'],**changes)


@pytest.fixture
def pipeline(tmp_path,monkeypatch):
    monkeypatch.setattr(c,'STORE_PATH',tmp_path/'clauses.json')
    retriever=LocalLunwenRetrievalAdapter(JsonClauseRepository())
    return SimpleNamespace(retriever=retriever,knowledge_graph=CurrentKnowledgeGraph([]),reasoner=SimpleNamespace(semantic_reasoner=None),config=None)


def publish(p,rows):
    checked=c.process(p,{'clauses':rows})
    assert checked['status']=='validated',checked
    return c.process(p,{'clauses':rows,'revision':checked['revision']},publish=True)


def test_publish_immediate_search_deduplication_and_reload(pipeline):
    p=pipeline
    checked=c.process(p,{'clauses':[clause()]});assert checked['status']=='validated'
    assert not c.STORE_PATH.exists() and not p.retriever.repository.units
    assert c.process(p,{'clauses':[clause()],'revision':'old'},publish=True)['status']=='invalid'
    saved=publish(p,[clause()]);assert saved['status']=='published' and saved['added']==1
    u=p.retriever.repository.units[0];assert u.standard_id=='LOCAL-TEST' and u.chapter_path=='4.2'
    assert p.retriever.repository.unit_for_rule(u.rules[0].rule_id).text==clause()['content']
    assert p.knowledge_graph.evidence_path(u.rules[0].rule_id)['quote']==clause()['content']
    found=p.retriever.match(LunwenMatchingInput('专用校验柜备用照明巡检',{'intent':'search','entities':[{'name':'专用校验柜','type':'设备'}]}))
    assert u.rules[0].rule_id in {hit.rule.rule_id for hit in found.rules}
    assert len(c.load_units())==1
    before=p.retriever;stamp=c.STORE_PATH.stat().st_mtime_ns
    repeat=publish(p,[clause(),clause()]);assert repeat['added']==0 and repeat['unchanged']==2
    assert p.retriever is before and c.STORE_PATH.stat().st_mtime_ns==stamp
    other_metadata=dict(clause(),subject='',keywords=['新关键词'])
    preview=c.process(p,{'clauses':[other_metadata]})
    assert preview['unchanged']==0 and preview['updates'][0]['changed']==['keywords']
    assert publish(p,[other_metadata])['status']=='invalid'
    assert c.STORE_PATH.stat().st_mtime_ns==stamp
    saved=c.process(p,dict(clauses=[other_metadata],revision=preview['revision'],confirm_updates=True),publish=True)
    assert saved['status']=='published' and saved['changed']
    assert c.read_records()[0]['keywords']==['备用照明','新关键词']
    assert c.read_records()[0]['subject']=='专用校验柜'


def test_conflicting_batch_is_atomic(pipeline):
    publish(pipeline,[clause()]);before=c.STORE_PATH.read_bytes();index=pipeline.retriever
    different=clause();different['content']='另一个要求'
    result=c.process(pipeline,{'clauses':[dict(clause(),clause_number='4.3'),different]})
    assert result['status']=='conflicts' and result['conflicts'][0]['clause_number']=='4.2'
    assert c.STORE_PATH.read_bytes()==before and pipeline.retriever is index


@pytest.mark.parametrize('change',[{'standard_id':''},{'version':''},{'clause_number':''},{'content':''},{'keywords':'not-a-list'},{'content':42}])
def test_invalid_import_does_not_modify_storage(pipeline,change):
    row=clause();row.update(change)
    assert c.process(pipeline,{'clauses':[row]})['status']=='invalid'
    assert not c.STORE_PATH.exists()


def test_failed_index_preparation_leaves_file_and_runtime_unchanged(pipeline,monkeypatch):
    checked=c.process(pipeline,{'clauses':[clause()]});before=pipeline.retriever
    monkeypatch.setattr(c,'prepare_runtime',lambda *_:(_ for _ in ()).throw(ValueError('index failure')))
    result=c.process(pipeline,{'clauses':[clause()],'revision':checked['revision']},publish=True)
    assert result['status']=='invalid' and not c.STORE_PATH.exists() and pipeline.retriever is before


def test_http_import_and_size_limit(pipeline):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from standard_knowledge_service_v2.api.clause_import_routes import register_clause_import_routes
    app=FastAPI();register_clause_import_routes(app,SimpleNamespace(facade=pipeline));client=TestClient(app)
    assert client.get('/knowledge/local-clauses').json()['clauses']==[]
    assert client.post('/knowledge/local-clauses/preview',json={'clauses':[clause()]},headers={'origin':'https://unrelated.example'}).status_code==403
    payload={'clauses':[clause()]};review=client.post('/knowledge/local-clauses/preview',json=payload).json()
    assert review['status']=='validated'
    saved=client.post('/knowledge/local-clauses/import',json={**payload,'revision':review['revision']}).json()
    assert saved['status']=='published' and len(client.get('/knowledge/local-clauses').json()['clauses'])==1
    assert client.post('/knowledge/local-clauses/preview',content=b' '*(c.MAX_REQUEST+1)).status_code==413


def test_file_failure_cannot_modify_existing_graph(pipeline,monkeypatch):
    checked=c.process(pipeline,{'clauses':[clause()]});graph=pipeline.knowledge_graph
    monkeypatch.setattr(c,'replace_file',lambda *_:(_ for _ in ()).throw(OSError('disk full')))
    result=c.process(pipeline,{'clauses':[clause()],'revision':checked['revision']},publish=True)
    assert result['status']=='invalid' and pipeline.knowledge_graph is graph
    assert graph.summary()['documents']==0 and not c.STORE_PATH.exists()


def test_external_graph_is_not_synchronized_or_closed_during_local_import(pipeline):
    original=pipeline.knowledge_graph
    closed=[]
    external=SimpleNamespace(summary=original.summary,neighbors=original.neighbors,evidence_path=original.evidence_path,close=lambda:closed.append(True))
    pipeline.knowledge_graph=external
    publish(pipeline,[clause()])
    graph=pipeline.knowledge_graph;rule=pipeline.retriever.repository.units[0].rules[0]
    assert graph.base is external and graph.evidence_path(rule.rule_id)['quote']==clause()['content']
    assert graph.summary()['documents']==1
    publish(pipeline,[dict(clause(),clause_number='4.3')]);assert pipeline.knowledge_graph.base is external
    assert pipeline.knowledge_graph.summary()['documents']==2
    assert closed==[]
    pipeline.knowledge_graph.close();assert closed==[True]


def test_incremental_indexes_match_a_fresh_build_without_mutating_old_indexes(pipeline):
    publish(pipeline,[clause()]);old=pipeline.retriever;old_graph=pipeline.knowledge_graph
    publish(pipeline,[dict(clause(),clause_number='4.3',content='专用校验柜通风过滤网每两周检查一次，并记录压差。')])
    fresh=LocalLunwenRetrievalAdapter(JsonClauseRepository(pipeline.retriever.repository.units))
    q=LunwenMatchingInput('专用校验柜通风过滤网检查压差',{'intent':'search','entities':[{'name':'专用校验柜','type':'设备'}]})
    assert [h.rule.rule_id for h in pipeline.retriever.match(q).rules]==[h.rule.rule_id for h in fresh.match(q).rules]
    assert len(old.repository.units)==1 and old_graph.summary()['documents']==1


def test_edit_replaces_evidence_and_preserves_unrelated_changes(pipeline):
    assert publish(pipeline, [clause()])['changed']
    original = c.read_records()[0]
    updated = dict(original, content='校验柜的照明应每周检查。', subject='校验柜', keywords=[], action='检查')
    payload = dict(original=original, updated=updated)
    preview = c.edit(pipeline, payload)
    assert set(preview['changed']) == {'subject', 'keywords', 'content', 'action'}
    assert c.read_records() == [original]
    publish(pipeline, [dict(clause(), clause_number='5')])
    assert c.edit(pipeline, dict(payload, revision=preview['revision']), publish=True)['status'] == 'published'
    units = pipeline.retriever.repository.units
    assert len(units) == 2
    assert units[0].text == updated['content'] == c.load_units()[0].text
    assert pipeline.knowledge_graph.evidence_path(units[0].rules[0].rule_id)['quote'] == updated['content']
    assert c.edit(pipeline, payload)['current'] == updated
    assert c.edit(pipeline, dict(original=updated, updated=dict(updated, version='2027')))['status'] == 'invalid'


def test_edit_failed_write_keeps_old_evidence(pipeline, monkeypatch):
    publish(pipeline, [clause()])
    original = c.read_records()[0]
    payload = dict(original=original, updated=dict(original, subject='更新主体'))
    preview = c.edit(pipeline, payload)
    old = pipeline.retriever
    def fail_write(content):
        raise OSError('disk full')
    monkeypatch.setattr(c, 'replace_file', fail_write)
    result = c.edit(pipeline, dict(payload, revision=preview['revision']), publish=True)
    assert result['status'] == 'invalid'
    assert pipeline.retriever is old and c.read_records() == [original]


def test_multiple_rules_keep_one_source_and_refresh_after_edit(pipeline):
    parts = ['样例柜温度超过40℃时，应告警。', '样例柜温度低于30℃时，应解除告警。']
    row = dict(clause(), content='\n'.join(parts), rules=[
        dict(content=part, subject='样例柜', action=action)
        for part, action in zip(parts, ['告警', '解除告警'])
    ])
    assert publish(pipeline, [row])['added'] == 1
    unit, = c.load_units()
    assert unit.metadata['source']['source_text'] == row['content']
    assert [r.content for r in unit.rules] == parts
    assert len({r.rule_id for r in unit.rules}) == 2
    original = c.read_records()[0]
    updated = deepcopy(original)
    updated['rules'][1]['condition'] = '温度低于30℃时'
    payload = dict(original=original, updated=updated)
    preview = c.edit(pipeline, payload)
    assert preview['changed'] == ['rules']
    assert c.edit(pipeline, dict(payload, revision=preview['revision']), publish=True)['status'] == 'published'
    assert pipeline.retriever.repository.units[0].rules[1].condition == '温度低于30℃时'
    for fragments in [parts[:1], parts[::-1], [parts[0].replace('40', '41'), parts[1]]]:
        bad = dict(row, rules=[dict(content=text) for text in fragments])
        assert c.process(pipeline, {'clauses': [bad]})['status'] == 'invalid'
    assert c.read_records() == [updated]


def test_confirmed_supplement_replaces_rules_and_preserves_omitted_values(pipeline):
    publish(pipeline,[clause()])
    rules=[dict(content=clause()['content'],action='巡检')]
    row=dict(clause(),rules=rules,keywords=[])
    batch=[row,dict(clause(),clause_number='4.3')]
    check=c.process(pipeline,dict(clauses=batch))
    assert check['updates'][0]['changed']==['rules'] and check['added']==1
    payload=dict(clauses=batch,revision=check['revision'],confirm_updates=True)
    assert c.process(pipeline,payload,publish=True)['status']=='published'
    assert c.process(pipeline,payload,publish=True)['status']=='invalid'
    assert len(pipeline.retriever.repository.units)==2
    assert c.read_records()[0]['rules'][0]['action']=='巡检'
    assert c.load_units()[0].rules[0].action=='inspect'
    assert pipeline.retriever.repository.unit_for_rule(c.load_units()[0].rules[0].rule_id).rules[0].action=='inspect'
    old=c.read_records()[0]
    assert old['keywords']==['备用照明']
    assert c.edit(pipeline,dict(original=old,updated=dict(old,action='无效更改')))['status']=='invalid'
    assert c.process(pipeline,dict(clauses=[dict(clause(),action='无效更改')]))['status']=='invalid'
    updated=dict(old,rules=[dict(rules[0],action='记录检查日期')])
    edit=dict(original=old,updated=updated)
    edit['revision']=c.edit(pipeline,edit)['revision']
    assert c.edit(pipeline,edit,publish=True)['status']=='published'
    assert c.read_records()[0]['rules'][0]['action']=='记录检查日期'
    assert c.load_units()[0].rules[0].action!='inspect'


def test_same_batch_cannot_overwrite_two_versions_of_metadata(pipeline):
    check=c.process(pipeline,dict(clauses=[clause(),dict(clause(),subject='其他设备')]))
    assert check['status']=='invalid' and not c.STORE_PATH.exists()


def test_batch_complementary_keywords_rules_and_empty_fields(pipeline):
    first=clause(rules=[dict(content=clause()['content'],action='巡检')])
    second=dict(first,keywords=['照明'],rules=[dict(content=first['content'],subject='专用校验柜')])
    result=publish(pipeline,[first,second])
    assert result['added']==1 and result['merged_count']==1
    saved=c.read_records()[0]
    assert saved['keywords']==['备用照明','照明']
    assert saved['rules'][0]['action']=='巡检' and saved['rules'][0]['subject']=='专用校验柜'
    assert publish(pipeline,[second])['unchanged']==1
    assert c.read_records()[0]==saved


def test_split_and_whole_same_batch_never_lose_action(pipeline):
    from itertools import permutations
    text='风机应启动。记录保存十天。'
    base=dict(clause(),content=text,subject='',keywords=[])
    rows=[dict(base,action='启动',keywords=['风机']),
          dict(base,rules=[dict(content='风机应启动。',subject='风机'),dict(content='记录保存十天。')]),
          dict(base,constraint='十天',keywords=['保存'])]
    previews=[c.process(pipeline,dict(clauses=list(items))) for items in permutations(rows)]
    assert all(r['status']=='validated' and r['clauses']==previews[0]['clauses'] for r in previews)
    assert publish(pipeline,rows)['added']==1
    first,second=c.read_records()[0]['rules']
    assert first['subject']=='风机' and first['action']=='启动' and not second['action']
    assert second['constraint']=='十天' and not first['constraint']
    assert c.load_units()[0].rules[0].action
    assert publish(pipeline,rows[::-1])['changed'] is False


def test_shared_fragment_conflict_stays_atomic_in_either_order(pipeline):
    base=dict(clause(),content='甲应启动。乙应启动。',subject='')
    plain=dict(base,action='启动')
    split=dict(base,rules=[dict(content='甲应启动。'),dict(content='乙应启动。')])
    for rows in ([plain,split],[split,plain]):
        check=c.process(pipeline,dict(clauses=rows))
        assert check['status']=='invalid' and '无法唯一' in check['errors'][0]['message']
    assert not c.STORE_PATH.exists()
