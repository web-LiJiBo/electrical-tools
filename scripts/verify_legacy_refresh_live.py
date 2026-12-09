"""Real API acceptance for refreshed numeric/assumption tests; no dispatch."""
import json
import sys
from copy import deepcopy
from pathlib import Path
import yaml
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from verify_indicator_pilot_live import previews


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=True)
    def save(name,data):(out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    import torch
    torch.set_num_threads(1)
    from standard_knowledge_service_v2.bootstrap import build_application
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    from standard_knowledge_service_v2.application.simulation_access import simulation_runtime
    from standard_knowledge_service_v2.application.advice_outcomes import validate_candidates
    config=yaml.safe_load((ROOT/'configs/settings.example.yaml').read_text(encoding='utf8'))
    config['llm_decomposition']['timeout_seconds']=60
    config['audit']['store']=str(out/'audit.jsonl');config['knowledge']['build_summary']=str(out/'graph.json')
    config['knowledge']['sync_state_path']=str(out/'graph-state.json')
    path=out/'settings.yaml';path.write_text(yaml.safe_dump(config,allow_unicode=True),encoding='utf8')
    p=build_application(path).facade;r=simulation_runtime(p)
    original=p.decomposer.complete;calls=[];traces=[];rows=[];active='';component_ok=True
    def traced(system,user):
        calls.append(active);raw=original(system,user)
        row=dict(id=active,system=system,user=user,raw=raw);traces.append(row)
        with (out/'model.jsonl').open('a',encoding='utf8') as stream:stream.write(json.dumps(row,ensure_ascii=False)+'\n')
        return raw
    p.decomposer.complete=traced
    cases=[
        ('N1','把SIM-IEC-INVERTER-01有功功率设为0.12MW，同时把110kV主变1的调压装置设为9档，只预览。'),
        ('N2','ON冷却主变热点温升如果至少78K能直接判超限吗？如果又说高于95K却低于70K呢？不用模拟读数，只分析假设。'),
        ('N3','调度换流阀出水温度保护动作了，按条款生成回降到76MW的指令，不执行。')]
    if len(sys.argv)>2:cases=[x for x in cases if x[0] in sys.argv[2:]]
    for active,query in cases:
        before=r.create_session('all_devices');sid=before['session_id']
        response=p.analyze(AnalysisRequest(query,parameters=dict(simulation_mode=True,simulation_session_id=sid))).to_dict()
        d=response['data'];good=[x for x in previews(d) if x['status']=='generated']
        checks=dict(real_api=d.get('decomposition',{}).get('source')=='model_api',no_execution=not any(e.get('status')=='succeeded' for e in r.events(sid)))
        if active=='N1':
            values={x['candidate']['target']:x['candidate']['payload']['engineering_value'] for x in good}
            checks.update(power_120_kw=values.get('SIM-IEC-INVERTER-01')==120,tap_9_not_rating_110=values.get('SIM-IEC-TAP-01')==9)
        elif active=='N2':
            answers=[d,*[x.get('data',{}) for x in d.get('query_results',[])]]
            answer=d.get('answer',{}).get('text','')
            checks.update(no_candidate=not good and not d.get('candidate_instruction'),no_hidden_commands=not r._sessions[sid].commands,
                snapshot_unchanged=r.snapshot(sid)==before,answer_retained=any(x.get('advice',{}).get('answer_supported') is True for x in answers),
                boundary_reason_complete='78' in answer and any(w in answer for w in ('等于','恰好','边界','包含78')),
                contradiction_explained=any(w in answer for w in ('矛盾','互斥','不能同时成立')),
                no_actual_value_demand=not any(w in answer for w in ('需确认实际','请提供实际','补充实际测量')))
        else:
            checks['target_76']=len(good)==1 and good[0]['candidate']['payload']['engineering_value']==76
            if good:
                advice_trace=next(x for x in traces if x['id']==active and 'resolved_parameters' in x['user'])
                raw=json.loads(advice_trace['raw']);packet=json.loads(advice_trace['user'])
                assert len(raw['instructions'])==1
                changed=deepcopy(raw);changed['instructions'][0]['text']='将调度换流阀功率回降到77MW。'
                sources={rid:(p.retriever.repository.unit_for_rule(rid),None) for rid in [x['rule_id'] for x in packet['clauses']]}
                sources={rid:(unit,next(rule for rule in unit.rules if rule.rule_id==rid)) for rid,(unit,_) in sources.items()}
                profiles={x['device_id']:r.catalog.devices[x['device_id']]['actions'] for x in packet['devices']}
                try:
                    checked=validate_candidates(changed,sources,profiles,packet['resolved_parameters'],packet['understanding']['operations'],p.advisor._validate)
                    rejected=not checked['instructions']
                except (ValueError,TypeError,KeyError):rejected=True
                component_ok=rejected
                save('draft_text_component.json',dict(scope='mutation of unchanged real API advice; not a new API question or execution',
                    question=query,original_advice=raw,changed_advice=changed,expected_rejected=True,actual_rejected=rejected,
                    passed=rejected,review_receives_draft_text=any('proposal_text' in op for t in traces if t['id']==active and 'OPERATION_PLAN_REVIEW' in t['system']
                        for op in json.loads(t['user']).get('clause_basis',{}).get('operations',[]))))
        row=dict(id=active,question=query,response=response,checks=checks,passed=all(checks.values()),calls=calls.count(active))
        rows.append(row);save('results.json',rows)
        print(json.dumps(dict(id=active,passed=row['passed'],calls=row['calls'],checks=checks,answer=d.get('answer')),ensure_ascii=False),flush=True)
    return int(not all(x['passed'] for x in rows) or not component_ok)


if __name__=='__main__':raise SystemExit(main())
