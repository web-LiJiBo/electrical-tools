"""Program selection from state evidence, with no authority to add an action."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import pytest

from standard_knowledge_service_v2.application.state_requirements import bind_state_requirements, state_targets
from standard_knowledge_service_v2.application.advice_output_review import _unchanged


def example():
    profiles = {'D': dict(display_name='测试设备', actions={
        'on': dict(simulation_effects={'state':{'enabled': True}}),
        'off': dict(simulation_effects={'state':{'enabled': False}})})}
    op = dict(device_id='D', action='on', parameters={}, target_text='测试设备', source_text='开启测试设备',
              owner_id='', order=2, order_evidence='第二步', conditions=['ready == 1'],
              condition_evidence=[dict(source_text='已就绪')], parameter_evidence=[])
    packet = dict(instruction_requested=True, understanding=dict(operations=[op]),
                  state_targets=state_targets([op],profiles,[]))
    raw = dict(answer_supported=True, state_requirements=[dict(index=0, device_id='D',
        rule_id='r', quote='测试设备应开启', applicable=True, field='state.enabled', value=True)],
        rule_ids=['r'], support_assessments=[dict(rule_id='r',support_kind='required_state',supports_answer=True)],
        operation_assessments=[], instructions=[])
    return raw,packet,profiles


def test_directory_effect_match_preserves_control_evidence():
    raw,packet,profiles=example()
    assert bind_state_requirements(raw,packet,profiles)[0]['status']=='matched'
    item,=raw['instructions']
    assert item['action']=='on' and item['device_id']=='D'
    assert item['operation']['order']==2 and item['operation']['conditions']==['ready == 1']
    assert item['support']['quotes']==[dict(rule_id='r',quote='测试设备应开启')]


@pytest.mark.parametrize('field,value', [('device_id','other'),('field','state.other'),
    ('value',False),('value',1),('applicable',False),('index',3),('rule_id','other')])
def test_cannot_reverse_or_expand_authority(field,value):
    raw,packet,profiles=example()
    raw['state_requirements'][0][field]=value
    bind_state_requirements(raw,packet,profiles)
    assert not raw['instructions']


def test_explicit_refusal_and_review_are_protected():
    raw,packet,profiles=example()
    changed=deepcopy(raw)
    changed['state_requirements'][0]['value']=False
    assert not _unchanged(raw,changed,{'r'})
    raw['operation_assessments']=[dict(device_id='D',action='on',supported=False)]
    bind_state_requirements(raw,packet,profiles)
    assert not raw['instructions']


def test_equivalence_needs_both_groups_and_adopted_evidence():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
    from reference_equivalence import POLICY, reference_check
    policy=json.loads(POLICY.read_bytes())
    entry=next(x for x in policy['groups'] if x['case']=='N09')
    a,b=entry['required']
    case=dict(id='N09',question=entry['question'],expected=dict(references=[a['reference'],b['reference']]))
    ids=[a['alternatives'][1],b['alternatives'][0]]
    rows=[dict(device_id=g['device_id'],action=g['action'],supported=g['supported'],rule_ids=[k])
          for g,k in zip([a,b],ids)]
    data=dict(advice=dict(rule_ids=ids, operation_assessments=rows, instructions=[deepcopy(rows[0])],
        sources=[dict(rule_id=k,source_text=g['excerpt']) for g,k in zip([a,b],ids)]))
    data['advice']['instructions'][0]['support'] = dict(quotes=[dict(rule_id=ids[0], quote=a['excerpt'])])
    data['advice']['support_assessments'] = [dict(rule_id=ids[1], supports_answer=True, condition_quotes=[b['excerpt']])]
    assert reference_check(case,data,policy)['passed']
    for name in ['missing','text','device','decision','candidate_only']:
        c=deepcopy(data)
        advice=c['advice']
        if name=='missing': advice['rule_ids'].pop()
        if name=='text': advice['sources'][0]['source_text']='未提到启动'
        if name=='device': advice['instructions'][0]['device_id']='other'
        if name=='decision': advice['operation_assessments'][1]['supported']=True
        if name=='candidate_only': advice['rule_ids']=[]
        assert not reference_check(case,c,policy)['passed']
