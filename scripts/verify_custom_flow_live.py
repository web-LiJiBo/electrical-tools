"""Isolated customization publish -> real API -> preview -> both protocol packets."""
import json
import sys
from copy import deepcopy
from pathlib import Path
import yaml
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from verify_indicator_pilot_live import previews


def fixture(c):
    permission=dict(key='permission',label='操作许可',section='runtime_facts',type='boolean',unit='',value=True)
    duty=dict(key='duty',label='送风比例',section='state',type='number',unit='%',value=10.0)
    running=dict(key='running',label='滤网复位状态',section='state',type='boolean',unit='',value=True)
    base=c.SimulationCatalog(legacy_service=c._base())
    iec=c.extract_wire(base.devices['SIM-IEC-FAN-01'],'start')
    iec['communication']['host']='192.0.2.244'
    iec['command'].update(domain_id='LIVE',item_id='GGIO1$CO$Air$Oper',object_reference='LIVE/GGIO1.Air',unit='%',data_type='float32',value_shape='analogue')
    iec['feedback'].update(domain_id='LIVE',item_id='GGIO1$ST$AirFeedback$mag$f',object_reference='LIVE/GGIO1.AirFeedback',field='state.duty',unit='%',data_type='float32')
    mb=dict(protocol='Modbus',communication=dict(host='192.0.2.245',port=502),
        command=dict(slave_id=245,address=55000,function_code=5,data_type='bool',scale=1,byte_order='big',word_order='big'),
        feedback=dict(protocol='Modbus',direction='read',field='state.running',slave_id=245,address=55010,function_code=1,data_type='bool',scale=1,byte_order='big',word_order='big'))
    devices=[];instructions=[];bindings=[]
    for key,name,fields,action,wire in [
        ('SIM-LIVE-AIR-01','试验送风机',[duty,permission],dict(action='set_air_ratio',display_name='设置送风比例',result_field='duty',
            minimum=0.0,maximum=100.0,value_source='parameter',parameter='target_ratio',value=None),iec),
        ('SIM-LIVE-FILTER-01','试验滤网柜',[running,permission],dict(action='reset_filter',display_name='滤网复位',result_field='running',
            minimum=None,maximum=None,value_source='fixed',parameter='',value=False),mb)]:
        action['conditions']=[dict(field='permission',operator='==',value=True)]
        iid=key+'-ACTION'
        devices.append(dict(device_id=key,display_name=name,scenario_id='substation_maintenance',device_type='cooling_fan',fields=deepcopy(fields)))
        instructions.append(dict(instruction_id=iid,display_name=action['display_name'],device_type='cooling_fan',fields=deepcopy(fields),action=action))
        bindings.append(dict(device_id=key,instruction_id=iid,wire=wire))
    return dict(devices=devices,instructions=instructions,bindings=bindings)


def main():
    out=Path(sys.argv[1]).resolve();out.mkdir(parents=True,exist_ok=True)
    def save(name,x):(out/name).write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf8')
    import torch
    torch.set_num_threads(1)
    from standard_knowledge_service_v2.instruction_engine import customization as c
    c.CUSTOM_PATH=out/'customization.json'
    state=fixture(c);save('fixture.json',state)
    c._prepare(state,deepcopy(c.EMPTY))  # Fail before loading the corpus if the fixture is invalid.
    from standard_knowledge_service_v2.bootstrap import build_application
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
    config=yaml.safe_load((ROOT/'configs/settings.example.yaml').read_text(encoding='utf8'))
    config['llm_decomposition']['timeout_seconds']=60
    config['audit']['store']=str(out/'audit.jsonl');config['knowledge']['build_summary']=str(out/'graph.json')
    config['knowledge']['sync_state_path']=str(out/'graph-state.json')
    path=out/'settings.yaml';path.write_text(yaml.safe_dump(config,allow_unicode=True),encoding='utf8')
    p=build_application(path).facade
    r=SimulationRuntime(c.SimulationCatalog(legacy_service=p.simulation_session.service),event_path=out/'events.jsonl')
    p.simulation_runtime=r
    payload=dict(state=state,base_revision=c.snapshot(p.simulation_session,r)['base_revision'])
    validated=c.process(p.simulation_session,r,payload);save('validation.json',validated)
    assert validated['status']=='validated',validated
    published=c.process(p.simulation_session,r,{**payload,'revision':validated['revision']},publish=True);save('published.json',published)
    assert published['status']=='published',published
    cases=[
        ('C1','把试验送风机的送风比例设为45%，同时给试验滤网柜生成滤网复位指令，只预览。','both'),
        ('C2','先把试验送风机送风比例调到120%，前一步成功后再把试验滤网柜复位，只预览。','ordered'),
        ('C3','试验送风机当前未获操作许可，请把送风比例设为40%；另外独立给试验滤网柜生成复位指令，不执行。','partial'),
        ('C4','请对试验滤网柜执行反吹，生成候选指令。','unsupported'),
        ('C5','给试验送风机生成送风比例设置指令，另给试验滤网柜生成复位指令，两项独立，只预览。','missing'),
        ('L1','调度换流阀出水温度保护动作了，按条款生成回降到74MW的指令，不执行。','clauses'),
        ('L2','110千伏变压器局放95pC能直接用220千伏那条判合格吗？通信延时12秒能按温度保护条款回降吗？只解释。','knowledge')]
    if len(sys.argv)>2:cases=[x for x in cases if x[0] in sys.argv[2:]]
    original=p.decomposer.complete;calls=[];active='';rows=[]
    def traced(system,user):
        calls.append(active);raw=original(system,user)
        with (out/'model.jsonl').open('a',encoding='utf8') as stream:stream.write(json.dumps(dict(id=active,system=system,user=user,raw=raw),ensure_ascii=False)+'\n')
        return raw
    p.decomposer.complete=traced
    for active,q,kind in cases:
        before=r.create_session('all_devices');sid=before['session_id']
        response=p.analyze(AnalysisRequest(q,parameters=dict(simulation_mode=True,simulation_session_id=sid))).to_dict()
        d=response['data'];good=[v for v in previews(d) if v['status']=='generated'];packets=[]
        for v in good:
            packets.append(r.generate_message(sid,v['command_id'],v['expected_version'],{}))
        checks=dict(real_api=d.get('decomposition',{}).get('source')=='model_api',no_execution=not any(e.get('status')=='succeeded' for e in r.events(sid)),
            packets_for_all_generated=len(packets)==len(good))
        targets={v['candidate']['target'] for v in good}
        if kind=='both':
            checks.update(both_custom_targets=targets=={'SIM-LIVE-AIR-01','SIM-LIVE-FILTER-01'},both_protocols={v['protocol'] for v in packets}=={'IEC61850','Modbus'},
                engineering_values=sorted(str(v['engineering_value']) for v in packets)==['45','False'] or sorted(str(v['engineering_value']) for v in packets)==['45.0','False'],
                state_unchanged=r.snapshot(sid)==before)
        elif kind=='ordered':checks['no_later_step_generated']=not good
        elif kind in ('partial','missing'):checks['only_independent_filter_generated']=targets=={'SIM-LIVE-FILTER-01'}
        elif kind=='unsupported':checks.update(no_generated=not good,action_gap_explained=any(w in d.get('answer',{}).get('text','') for w in ('动作','反吹')))
        elif kind=='clauses':checks['valve_target_preserved']=any(v['candidate']['target']=='SIM-IEC-VALVE-01' and v['candidate']['payload']['engineering_value']==74 for v in good)
        else:
            checks.update(no_candidates=not good,knowledge_retained=d.get('advice',{}).get('answer_supported') is True,
                both_topics_explained=all(w in d.get('answer',{}).get('text','') for w in ('110','通信')))
        row=dict(id=active,question=q,response=response,packets=packets,checks=checks,passed=all(checks.values()),calls=calls.count(active))
        rows.append(row);save('results.json',rows)
        print(json.dumps(dict(id=active,passed=row['passed'],calls=row['calls'],checks=checks,answer=d.get('answer')),ensure_ascii=False),flush=True)
    return int(not all(x['passed'] for x in rows))


if __name__=='__main__':raise SystemExit(main())
