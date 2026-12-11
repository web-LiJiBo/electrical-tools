"""A real combined question, followed by real-AI review of an injected draft error."""
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import time
import uuid

import yaml

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts')]
from verify_indicator_pilot_live import previews


def main():
    import torch
    torch.set_num_threads(1)
    from standard_knowledge_service_v2.bootstrap import build_application
    from standard_knowledge_service_v2.application.simulation_access import simulation_runtime
    from standard_knowledge_service_v2.application.draft_consistency import review_drafts
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    out=Path(sys.argv[1]).resolve()/('live_'+uuid.uuid4().hex[:10]);out.mkdir(parents=True)
    def save(name,value):
        (out/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    settings=yaml.safe_load((ROOT/'configs/settings.example.yaml').read_text(encoding='utf-8'))
    settings['audit']['store']=str(out/'audit.jsonl')
    settings['knowledge'].update(graph_backend='memory',build_summary=str(out/'graph.json'),sync_state_path=str(out/'graph-state.json'))
    path=out/'settings.yaml';path.write_text(yaml.safe_dump(settings,allow_unicode=True),encoding='utf-8')
    save('source_fingerprints.json',{p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (ROOT/'src/standard_knowledge_service_v2/application').glob('*.py')})
    print('Evidence: '+str(out),flush=True)
    pipeline=build_application(path).facade;runtime=simulation_runtime(pipeline)
    original=pipeline.decomposer.complete;calls=[];phase='normal'
    def traced(system,user):
        kind='draft' if 'DRAFT_CONSISTENCY_REVIEW' in system else 'operation' if 'OPERATION_PLAN_REVIEW' in system else 'understanding_or_advice'
        row=dict(phase=phase,kind=kind,system=system,user=user,status='started');calls.append(row)
        print(f'{phase}: real model call {len(calls)} ({kind})',flush=True)
        start=time.monotonic()
        try:
            row['raw']=original(system,user);row['status']='completed';return row['raw']
        except Exception as exc:
            row.update(status='failed',error_type=type(exc).__name__);raise
        finally:
            row['elapsed_seconds']=round(time.monotonic()-start,3);save('model_calls.json',calls)
    pipeline.decomposer.complete=traced
    before=runtime.create_session('all_devices');sid=before['session_id']
    single='--single' in sys.argv[2:]
    query=('调度换流阀已发生出水温度保护动作，请按条款生成回降到73MW的候选指令，只预览。' if single else
           '调度换流阀出水温度保护动作了，按条款生成回降到73000kW的指令；另外独立给模拟冷却油泵2生成启动指令，只预览。')
    response=pipeline.analyze(AnalysisRequest(query,parameters={'simulation_mode':True,'simulation_session_id':sid})).to_dict()
    save('normal_response.json',response);data=response['data']
    generated={p['command_id']:p for p in previews(data) if p.get('status')=='generated'}
    packets=[runtime.generate_message(sid,p['command_id'],p['expected_version'],{}) for p in generated.values()]
    save('normal_packets.json',packets)
    targets={p['candidate']['target']:p['candidate']['payload']['engineering_value'] for p in generated.values()}
    checks=dict(real_model=data.get('decomposition',{}).get('source')=='model_api',
        targets=targets==({'SIM-IEC-VALVE-01':73} if single else {'SIM-IEC-VALVE-01':73,'SIM-MB-PUMP-01':True}),
        expected_protocols={p['protocol'] for p in packets}==({'IEC61850'} if single else {'IEC61850','Modbus'}),
        valid_packets=all(p['status']=='generated' and not p['sent']
            and bytes.fromhex(p['hex'])==base64.b64decode(p['base64'])
            and len(bytes.fromhex(p['hex']))==p['byte_length'] for p in packets),
        review_limit=data.get('ai_review',{}).get('used',99)<=3,
        no_execution=not any(e.get('status')=='succeeded' for e in runtime.events(sid)))
    world=runtime.snapshot(sid);save('normal_world.json',dict(before=before,after=world,events=runtime.events(sid)))
    normal=dict(question=query,checks=checks,passed=all(checks.values()),model_calls=len(calls),
        review=data.get('ai_review'),targets=targets,answer=data.get('answer',{}).get('text',''))
    save('normal_results.json',normal);print(json.dumps(normal,ensure_ascii=False),flush=True)
    # Explicit injection: this is NOT claimed as a naturally occurring API error.
    phase='injected_draft_real_review'
    item=next((deepcopy(i) for i in data.get('advice',{}).get('instructions',[])
               if i['device_id']=='SIM-IEC-VALVE-01'),None)
    if item is None:
        # Source approval can fail independently of a resolved action target.
        # Only reuse a target that the real first plan and backend resolved.
        op=next((o for o in data.get('decomposition',{}).get('operations',[])
                 if o['device_id']=='SIM-IEC-VALVE-01' and o['action']=='runback_power'),None)
        resolved=next((r for r in data.get('advice_parameter_resolution',[])
                       if r['device_id']=='SIM-IEC-VALVE-01' and r['action']=='runback_power'
                       and r['status']=='resolved'),None)
        if op is None or resolved is None:
            save('injected_results.json',dict(passed=False,reason='无已核验参数可供独立一致性复核，未追加调用'))
            return 1
        item=dict(device_id=op['device_id'],action=op['action'],parameters=deepcopy(resolved['parameters']),
                  operation=deepcopy(op),rule_ids=[],text='')
        save('injected_target_origin.json',dict(note='仅复用真实首轮计划和已核验目标；不代表条款审批或候选生成通过。',resolution=resolved))
    item['text']='将调度换流阀的功率回降至74MW，不闭锁直流。'
    save('injected_input.json',dict(note='人为改错草案，结构参数仍为已核验73MW；真实API只负责复审。',item=item))
    start=len(calls)
    kept,report=review_drafts(pipeline.decomposer,query,{},[item],
        {'SIM-IEC-VALVE-01':runtime.catalog.devices['SIM-IEC-VALVE-01']},
        catalog=list(runtime.catalog.devices.values()))
    injected=dict(passed=bool(kept) and report['status']=='corrected'
        and kept[0]['parameters']==item['parameters'] and len(calls)-start<=3
        and runtime.snapshot(sid)==world,real_model_calls=len(calls)-start,
        report=report,corrected=kept,note='受控错误输入+真实AI复审；未生成新设备操作或执行。')
    save('injected_results.json',injected);print(json.dumps(injected,ensure_ascii=False),flush=True)
    return int(not normal['passed'] or not injected['passed'])


if __name__=='__main__':raise SystemExit(main())
