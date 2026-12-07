"""Representative real-API checks for target provenance and negative explanations."""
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
        ('P1','按出水温度保护条款，为调度换流阀生成回降到75MW的指令。',{},75),
        ('P2','调度换流阀通信延时超过12秒，就该按温度保护条款回降功率吗？',{},None),
        ('P3','调度换流阀出水温度保护动作了，按条款给我看看回降指令，不执行。',{},80),
        ('P4','按出水温度保护条款，为调度换流阀生成回降到75MW的指令。',{'action_parameters':{'target_power_mw':70}},None),
        ('P5','按出水温度保护条款，为调度换流阀生成回降到130MW的指令。',{},None)]
    if len(sys.argv)>2:cases=[c for c in cases if c[0] in sys.argv[2:]]
    def save(name,obj):(out/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf8')
    config=yaml.safe_load((ROOT/'configs/settings.example.yaml').read_text(encoding='utf8'))
    config['llm_decomposition']['timeout_seconds']=60
    config['audit']['store']=str(out/'audit.jsonl')
    config['knowledge']['build_summary']=str(out/'graph.json')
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
    for active,q,extra,target in cases:
        before=r.create_session('all_devices');sid=before['session_id']
        response=p.analyze(AnalysisRequest(q,parameters=dict(simulation_mode=True,simulation_session_id=sid,**extra))).to_dict()
        d=response['data'];good=[x for x in previews(d) if x['status']=='generated']
        checks=dict(real_api=d.get('decomposition',{}).get('source')=='model_api',
            no_execution=not any(e.get('status')=='succeeded' for e in r.events(sid)))
        if target is not None:
            checks['candidate_generated']=len(good)==1
            checks['target_preserved']=bool(good) and all(x['candidate']['target']=='SIM-IEC-VALVE-01'
                and x['candidate']['payload'].get('engineering_value')==target
                and x['candidate']['payload'].get('ctlVal')==target
                and x['candidate']['payload'].get('unit')=='MW' for x in good)
        else: checks['no_candidate']=not good
        if active=='P2':checks['negative_explanation_retained']=d.get('advice',{}).get('answer_supported') is True
        if active=='P5':checks['range_block_explained']=any(word in d.get('answer',{}).get('text','')
            for word in ('范围','上限','超过最大')) and d.get('advice',{}).get('status')!='unavailable'
        row=dict(id=active,question=q,response=response,checks=checks,passed=all(checks.values()),calls=calls.count(active))
        rows.append(row);save('results.json',rows)
        print(json.dumps(dict(id=active,passed=row['passed'],calls=row['calls'],checks=checks,answer=d.get('answer')),ensure_ascii=False),flush=True)
    return int(not all(x['passed'] for x in rows))


if __name__=='__main__':raise SystemExit(main())
