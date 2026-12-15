from copy import deepcopy

from current_cited_fixtures import authorize_candidate
from test_grounded_advice import setup, Client
from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService


def test_state_requirement_advice_receives_real_action_effects():
    p,d,proposal,r=setup(action='start')
    unit=p.retriever.repository.unit_for_rule('r1')
    unit.rules[0].content='合成验收条件：油泵应处于运行状态。'
    r.query='按测试验收要求给模拟冷却油泵1生成启动候选'
    p=authorize_candidate(p,d,r,device_id='SIM-IEC-PUMP-01',action='start')
    proposal.update(summary='状态要求转为模拟候选，实际许可由后端核验。',answer_supported=True,unable_reason='',
                    support_assessments=[dict(rule_id='r1',supports_answer=True,support_kind='required_state',reason='目录启动动作直接达到运行状态')])
    proposal['instruction'].update(text='建议启动模拟冷却油泵1',device_id='SIM-IEC-PUMP-01',action='start')
    client=Client(proposal)
    GroundedAdviceService(client).enrich(p,r,d)
    assert d['simulation_preview']['status']=='generated'
    template=client.packet['devices'][0]['action_templates']['start']
    assert template['simulation_effects']=={'state':{'running':True}}
    assert client.packet['action_templates']['start']['simulation_effects']==template['simulation_effects']


def test_answer_only_source_still_cannot_propose_an_operation():
    p,d,proposal,r=setup()
    r.query='按测试条款给模拟断路器1生成分闸指令'
    p=authorize_candidate(p,d,r,device_id='SIM-IEC-BREAKER-01',action='trip')
    proposal.update(answer_supported=True,unable_reason='',support_assessments=[dict(rule_id='r1',supports_answer=True,support_kind='answer_only',reason='仅作知识解释')])
    before=deepcopy(p.simulation_session.service.states)
    GroundedAdviceService(Client(proposal)).enrich(p,r,d)
    assert not (d.get('candidate_instruction') or {}).get('payload')
    assert p.simulation_session.service.states==before
