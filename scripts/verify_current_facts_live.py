"""Focused real-API validation of current-state adoption; never execute."""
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
        ('F1','1号主变的冷却风机现在有故障，只有无故障时才启动，请按这个条件生成指令。'),
        ('F2','2号主变的冷却风机现在有故障，只有无故障时才启动，请按这个条件生成指令。'),
        ('F3','1号主变的冷却风机现在有故障，只有无故障时才启动；同时启动2号主变的冷却油泵，并查询它们的状态。'),
        ('F4','1号主变的冷却风机已经排除故障，目前无故障，请启动。')]
    def save(name,data): (out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    save('cases.json',cases)
    config=yaml.safe_load((ROOT/'configs/settings.example.yaml').read_text(encoding='utf8'))
    config['llm_decomposition']['timeout_seconds']=60
    config['audit']['store']=str(out/'audit.jsonl')
    config['knowledge']['build_summary']=str(out/'graph.json')
    config['knowledge']['sync_state_path']=str(out/'graph-state.json')
    path=out/'settings.yaml';path.write_text(yaml.safe_dump(config,allow_unicode=True),encoding='utf8')
    pipeline=build_application(path).facade;r=simulation_runtime(pipeline)
    original=pipeline.decomposer.complete;calls=[];active='';rows=[];first_sid=None
    def traced(system,user):
        calls.append(dict(id=active,model=pipeline.decomposer.config.model))
        raw=original(system,user)
        with (out/'model.jsonl').open('a',encoding='utf8') as stream:
            stream.write(json.dumps(dict(id=active,system=system,user=user,raw=raw),ensure_ascii=False)+'\n')
        return raw
    pipeline.decomposer.complete=traced
    for active,query in cases:
        if active=='F4': sid=first_sid
        else:
            sid=r.create_session('all_devices')['session_id']
            if active=='F1':first_sid=sid
        response=pipeline.analyze(AnalysisRequest(query,scenario_hint='substation_maintenance',
            parameters=dict(simulation_mode=True,simulation_session_id=sid))).to_dict()
        data=response['data'];ps=previews(data);good=[p for p in ps if p['status']=='generated']
        targets={(p['candidate']['target'],p['candidate']['payload']['requested_action']) for p in good}
        values={d['device_id']:d['runtime_facts'].get('device_fault') for d in r.snapshot(sid)['devices']}
        checks=dict(real_api=data.get('decomposition',{}).get('source')=='model_api',no_execution=not any(e.get('status')=='succeeded' for e in r.events(sid)))
        applied=data.get('simulation_inputs',{}).get('applied',[])
        wanted='SIM-MB-FAN-01' if active=='F2' else 'SIM-IEC-FAN-01'
        checks['current_fact_adopted']=values.get(wanted)==(0 if active=='F4' else 1) and any(a['device_id']==wanted and a['field']=='runtime_facts.device_fault' for a in applied)
        if active in ('F1','F2'):checks['blocked']=not good and bool(ps) and all(p['status']=='blocked' for p in ps)
        elif active=='F3':
            checks['independent_pump_generated']=targets=={('SIM-MB-PUMP-01','start')}
            checks['fan_blocked']=any(p['candidate']['target']=='SIM-IEC-FAN-01' and p['status']=='blocked' for p in ps)
            checks['queries_preserved']=len(data.get('query_results',[]))==2
        else:checks['normal_fan_generated']=targets=={('SIM-IEC-FAN-01','start')}
        packets=[]
        for i,p in enumerate(good):
            packet=r.generate_message(sid,p['command_id'],p['expected_version'],{})
            save(f'packet-{active}-{i}.json',packet)
            packets.append(dict(protocol=packet['protocol'],requests=packet['request_count'],sent=packet['sent']))
        checks['packets_not_sent']=all(p['sent'] is False for p in packets)
        row=dict(id=active,question=query,response=response,checks=checks,passed=all(checks.values()),packets=packets,calls=sum(c['id']==active for c in calls))
        rows.append(row);save('results.json',rows);save('calls.json',calls)
        print(json.dumps(dict(id=active,passed=row['passed'],checks=checks,calls=row['calls'],answer=data.get('answer')),ensure_ascii=False),flush=True)
    return int(not all(x['passed'] for x in rows))


if __name__=='__main__':raise SystemExit(main())
