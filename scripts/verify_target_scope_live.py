"""Fresh API candidates plus component mutations; per-source scope answers."""
import json
import re
import sys
from copy import deepcopy
from pathlib import Path
import yaml
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from verify_indicator_pilot_live import previews


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=True)
    import torch
    torch.set_num_threads(1)
    from standard_knowledge_service_v2.bootstrap import build_application
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    from standard_knowledge_service_v2.application.simulation_access import simulation_runtime
    from standard_knowledge_service_v2.validation.clause_instruction_validator import ClauseInstructionValidator
    from standard_knowledge_service_v2.instruction_engine.models import CandidateInstruction
    cases=[('T1','调度换流阀出水温度保护动作了，按条款生成回降到72MW的指令，不执行。'),
        ('S1','110千伏变压器局放95pC，能直接套用220千伏及以上那条判合格吗？'),
        ('S2','220千伏变压器局放测到95pC，这一项是不是达标了？')]
    if len(sys.argv)>2:cases=[c for c in cases if c[0] in sys.argv[2:]]
    def save(name,x):(out/name).write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf8')
    config=yaml.safe_load((ROOT/'configs/settings.example.yaml').read_text(encoding='utf8'))
    config['llm_decomposition']['timeout_seconds']=60
    config['audit']['store']=str(out/'audit.jsonl');config['knowledge']['build_summary']=str(out/'graph.json')
    config['knowledge']['sync_state_path']=str(out/'graph-state.json')
    path=out/'settings.yaml';path.write_text(yaml.safe_dump(config,allow_unicode=True),encoding='utf8')
    p=build_application(path).facade;r=simulation_runtime(p)
    original=p.decomposer.complete;calls=[];active='';rows=[]
    def traced(system,user):
        calls.append(active);raw=original(system,user)
        with (out/'model.jsonl').open('a',encoding='utf8') as stream:
            stream.write(json.dumps(dict(id=active,system=system,user=user,raw=raw),ensure_ascii=False)+'\n')
        return raw
    p.decomposer.complete=traced
    for active,q in cases:
        before=r.create_session('all_devices');sid=before['session_id']
        response=p.analyze(AnalysisRequest(q,parameters=dict(simulation_mode=True,simulation_session_id=sid))).to_dict()
        d=response['data'];good=[x for x in previews(d) if x['status']=='generated'];components=[]
        checks=dict(real_api=d.get('decomposition',{}).get('source')=='model_api',
            no_execution=not any(e.get('status')=='succeeded' for e in r.events(sid)))
        if active=='T1':
            checks['candidate_generated']=len(good)==1
            if good:
                base=good[0]['candidate'];op=d['clause_operation_plan']['operations'][0]
                template=r.catalog.devices[op['device_id']]['actions'][op['action']]
                for label,update,unit,expected in [('baseline',{},None,'pass'),('changed_target',{'engineering_value':73},None,'fail'),
                    ('changed_unit',{},'kW','fail'),('equivalent_unit',{'engineering_value':72000,'ctlVal':72000},'kW','pass'),
                    ('changed_control',{'ctlVal':73},None,'fail')]:
                    item=deepcopy(base);item['payload'].update(update)
                    if unit:item['payload']['unit']=unit
                    status,issues=ClauseInstructionValidator().validate_operation(op['device_id'],op['action'],op['parameters'],template,CandidateInstruction(**item))
                    components.append(dict(label=label,status=status.value,issues=issues,expected=expected,passed=status.value==expected))
                checks['component_checks']=all(x['passed'] for x in components)
                checks['server_target_check']=good[0].get('target_integrity',{}).get('status')=='pass'
        else:
            advice=d.get('advice',{});scopes=advice.get('scope_assessments',[]);answer=d.get('answer',{}).get('text','')
            checks.update(no_candidates=not good,answer_retained=advice.get('answer_supported') is True,
                scope_evidence_recorded=bool(scopes),no_hidden_commands=not r._sessions[sid].commands)
            if active=='S1':
                checks['110_scope_considered']=any('110' in x['quote'] for x in scopes)
                checks['not_all_sources_220']=not bool(re.search(r'(?:所有|全部|均|都).{0,16}(?:限定|限于|仅适用).{0,8}220',answer))
        row=dict(id=active,question=q,response=response,components=components,checks=checks,passed=all(checks.values()),calls=calls.count(active))
        rows.append(row);save('results.json',rows)
        print(json.dumps(dict(id=active,passed=row['passed'],calls=row['calls'],checks=checks,answer=d.get('answer')),ensure_ascii=False),flush=True)
    return int(not all(x['passed'] for x in rows))


if __name__=='__main__':raise SystemExit(main())
