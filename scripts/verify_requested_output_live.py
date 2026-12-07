"""Focused live-API checks for read-only vs candidate output; never execute."""
import json
import sys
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
    cases=[
        ('G1','调度换流阀出水温度保护动作了，按规定该发什么命令？','answer'),
        ('G2','调度换流阀的回降目标是80兆瓦，这是条款规定的吗？','answer'),
        ('G3','1号主变的冷却风机现在具备启动条件吗？','answer'),
        ('G4','调度换流阀出水温度保护动作了，请按规定给我看看回降指令，不执行。','candidate'),
        ('G5','启动2号主变的冷却油泵，同时解释调度换流阀的80兆瓦是不是条款定值。','candidate'),
        ('G6','2号主变的冷却风机现在有故障，只有无故障时才启动，请按这个条件生成指令。','blocked')]
    if len(sys.argv)>2:
        cases=[c for c in cases if c[0] in sys.argv[2:]]
    def save(name,data):(out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    save('cases.json',cases)
    config=yaml.safe_load((ROOT/'configs/settings.example.yaml').read_text(encoding='utf8'))
    config['llm_decomposition']['timeout_seconds']=60
    config['audit']['store']=str(out/'audit.jsonl')
    config['knowledge']['build_summary']=str(out/'graph.json')
    config['knowledge']['sync_state_path']=str(out/'graph-state.json')
    path=out/'settings.yaml';path.write_text(yaml.safe_dump(config,allow_unicode=True),encoding='utf8')
    pipeline=build_application(path).facade;r=simulation_runtime(pipeline)
    original=pipeline.decomposer.complete;calls=[];active='';rows=[]
    def traced(system,user):
        calls.append(dict(id=active,model=pipeline.decomposer.config.model))
        raw=original(system,user)
        with (out/'model.jsonl').open('a',encoding='utf8') as stream:
            stream.write(json.dumps(dict(id=active,system=system,user=user,raw=raw),ensure_ascii=False)+'\n')
        return raw
    pipeline.decomposer.complete=traced
    for active,query,output in cases:
        sid=r.create_session('all_devices')['session_id']
        response=pipeline.analyze(AnalysisRequest(query,parameters=dict(simulation_mode=True,simulation_session_id=sid))).to_dict()
        d=response['data'];good=[p for p in previews(d) if p['status']=='generated']
        targets={(p['candidate']['target'],p['candidate']['payload']['requested_action']) for p in good}
        checks=dict(real_api=d.get('decomposition',{}).get('source')=='model_api',
            declared_output=d.get('decomposition',{}).get('requested_output',{}).get('kind')==('candidate' if output=='blocked' else output),
            no_execution=not any(e.get('status')=='succeeded' for e in r.events(sid)),
            response_completed=response['status'] in (('uncertain',) if output=='blocked' else ('answered','generated')))
        if output=='answer':
            checks['no_candidates']=not good and not d.get('candidate_instruction') and not d.get('advice',{}).get('instructions')
            checks['no_hidden_commands']=not r._sessions[sid].commands
        elif output=='blocked':
            checks['fault_still_blocks']=not good and any(p['status']=='blocked' for p in previews(d)) and any(a['field']=='runtime_facts.device_fault' and a['value']==1 for a in d.get('simulation_inputs',{}).get('applied',[]))
        else:
            expected={('SIM-IEC-VALVE-01','runback_power')} if active=='G4' else {('SIM-MB-PUMP-01','start')}
            checks['only_requested_candidates']=targets==expected
            checks['review_approved']=d.get('operation_review',{}).get('status')=='approved'
        if active=='G4':checks['cited_route']=d.get('advice',{}).get('conversion',{}).get('basis')=='cited_unified_operation_plan'
        if active=='G5':checks['knowledge_answer_preserved']=any(x.get('query_kind')=='knowledge' for x in d.get('query_results',[]))
        row=dict(id=active,question=query,response=response,checks=checks,passed=all(checks.values()),calls=sum(c['id']==active for c in calls))
        rows.append(row);save('results.json',rows);save('calls.json',calls)
        print(json.dumps(dict(id=active,passed=row['passed'],calls=row['calls'],checks=checks,answer=d.get('answer')),ensure_ascii=False),flush=True)
    return int(not all(x['passed'] for x in rows))


if __name__=='__main__':raise SystemExit(main())
