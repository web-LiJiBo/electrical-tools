"""Focused real API verification: analysis values do not become device state."""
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
        ('H1','220千伏变压器局放验收测到95pC，能判合格吗？','analysis'),
        ('H2','110千伏变压器局放95pC，能直接套用220千伏及以上那条判合格吗？','analysis'),
        ('H3','OD冷却主变绕组平均温升68K，按条款算超限吗？','analysis'),
        ('H4','ON冷却主变绕组平均温升68K，按条款算超限吗？','analysis'),
        ('H5','2号主变的冷却风机现在有故障，只有无故障时才启动，请按这个条件生成指令。','fault'),
        ('H6','启动2号主变的冷却油泵，同时按条款判断220千伏变压器局放95pC能否合格。','mixed')]
    if len(sys.argv)>2:cases=[c for c in cases if c[0] in sys.argv[2:]]
    def save(name,data):(out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    save('cases.json',cases)
    config=yaml.safe_load((ROOT/'configs/settings.example.yaml').read_text(encoding='utf8'))
    config['llm_decomposition']['timeout_seconds']=60
    config['audit']['store']=str(out/'audit.jsonl')
    config['knowledge']['build_summary']=str(out/'graph.json')
    config['knowledge']['sync_state_path']=str(out/'graph-state.json')
    path=out/'settings.yaml';path.write_text(yaml.safe_dump(config,allow_unicode=True),encoding='utf8')
    p=build_application(path).facade;r=simulation_runtime(p)
    original=p.decomposer.complete;calls=[];active='';rows=[]
    def traced(system,user):
        calls.append(dict(id=active,model=p.decomposer.config.model));raw=original(system,user)
        with (out/'model.jsonl').open('a',encoding='utf8') as stream:stream.write(json.dumps(dict(id=active,system=system,user=user,raw=raw),ensure_ascii=False)+'\n')
        return raw
    p.decomposer.complete=traced
    for active,q,kind in cases:
        before=r.create_session('all_devices');sid=before['session_id']
        response=p.analyze(AnalysisRequest(q,scenario_hint='substation_maintenance',parameters=dict(simulation_mode=True,simulation_session_id=sid))).to_dict()
        d=response['data'];good=[x for x in previews(d) if x['status']=='generated']
        checks=dict(real_api=d.get('decomposition',{}).get('source')=='model_api',
            no_execution=not any(e.get('status')=='succeeded' for e in r.events(sid)))
        if kind=='analysis':
            checks.update(analysis_values_preserved=bool(d.get('decomposition',{}).get('analysis_facts')),
                simulation_unchanged=r.snapshot(sid)==before,no_candidates=not good and not d.get('candidate_instruction'),
                no_hidden_commands=not r._sessions[sid].commands,
                knowledge_answer=response['status'] in ('answered','uncertain') and d.get('advice',{}).get('status') in ('generated','unsupported'))
        elif kind=='fault':
            checks.update(fault_adopted=any(x['field']=='runtime_facts.device_fault' and x['value']==1 for x in d.get('simulation_inputs',{}).get('applied',[])),
                fault_blocks=not good and bool(previews(d)))
        else:
            checks.update(only_pump_generated={(x['candidate']['target'],x['candidate']['payload']['requested_action']) for x in good}=={('SIM-MB-PUMP-01','start')},
                knowledge_preserved=any(x.get('query_kind')=='knowledge' for x in d.get('query_results',[])),
                no_analytical_state_write=not d.get('simulation_inputs',{}).get('applied'))
        row=dict(id=active,question=q,response=response,checks=checks,passed=all(checks.values()),calls=sum(c['id']==active for c in calls))
        rows.append(row);save('results.json',rows);save('calls.json',calls)
        print(json.dumps(dict(id=active,passed=row['passed'],calls=row['calls'],checks=checks,answer=d.get('answer')),ensure_ascii=False),flush=True)
    return int(not all(x['passed'] for x in rows))


if __name__=='__main__':raise SystemExit(main())
