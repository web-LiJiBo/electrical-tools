import pytest
from standard_knowledge_service_v2.application.semantic_operations import bind_target
from standard_knowledge_service_v2.application.analysis_facts import verify_analysis_facts
from standard_knowledge_service_v2.application.device_readiness import evaluate_device_readiness


def test_shared_protocol_reference():
    devices = [dict(device_id=k, device_type='cable', display_name='海缆（'+name+'）', aliases=[])
               for k,name in [('A','IEC61850'),('B','Modbus')]]
    def match(prefix, key='B'):
        target = 'Modbus那条'
        item = dict(source_text=target+'改成145秒', target_text=target, device_id=key)
        return bind_target(item, prefix+item['source_text'], devices, {})[0]
    assert match('两条海缆，IEC61850那条改成85秒，') == 'B'
    assert not match('两条海缆，', 'A')
    assert not match('海缆。')
    assert not match('')
    devices.append(dict(devices[1], device_id='C'))
    assert not match('两条海缆，')


@pytest.mark.parametrize('literal,ok',[('开了',True),('没开了',False),('不确定开了',False),('关闭了',False)])
def test_state_evidence(literal,ok):
    fact = dict(source_text='油泵都'+literal, value='开启', value_text='开了', unit='')
    if ok:
        verify_analysis_facts([fact],fact['source_text'])
    else:
        with pytest.raises(ValueError):
            verify_analysis_facts([fact],fact['source_text'])


@pytest.mark.parametrize('text,valid',[('调到19档',False),('调到17档',True),('调到1档',True),('调到1.5档',False),('目前8档',None)])
def test_readiness_target(text,valid):
    template = dict(parameter='tap_position', parameter_type='integer', unit='档', minimum=1, maximum=17,
                    condition='enabled == 1', constraints=[])
    device = dict(device_id='D', actions={'set_tap':template},state={'enabled':1})
    result = evaluate_device_readiness(device,'set_tap',source_text=text)
    assert result['status']=='ready' and not result['dispatch_allowed']
    assert result.get('target_check',{}).get('valid') is valid
    if text=='调到19档':
        assert '1～17档' in result['target_check']['message']


@pytest.mark.parametrize('question',['油泵没开了','开关断开了','不确定油泵开了','油泵开了吗？'])
def test_short_excerpt_cannot_hide_negation(question):
    fact = dict(source_text='开了', value='开启', value_text='开了', unit='')
    with pytest.raises(ValueError):
        verify_analysis_facts([fact], question)


def test_compact_catalog_preserves_device_specific_fields():
    from types import SimpleNamespace
    from standard_knowledge_service_v2.application.model_catalog import project
    from standard_knowledge_service_v2.application.semantic_operations import catalog_context
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    query = '两条海缆的测温周期'
    full = catalog_context(SimpleNamespace(), AnalysisRequest(query))
    packet = project(query, full)
    assert packet['shared_fields']
    for row in packet['devices']:
        ref = row['fields_ref']
        fields = dict(packet['field_sets'][ref])
        for group, common in packet['shared_fields'].items():
            if ref in group.split(','):
                assert fields.keys().isdisjoint(common)
                fields.update(common)
        device = next(d for d in full['devices'] if d['device_id']==row['device_id'])
        for name,spec in device['fact_schema'].items():
            keys = ('type','display_name','unit','values')
            assert {k:v for k,v in zip(keys,fields[name]) if v is not None} == {
                k:spec[k] for k in keys if spec.get(k) not in ('',None,[],{})}
