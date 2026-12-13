"""Two real-API questions: repaired clause context and ordinary dual-protocol use.

No fixture devices, model substitutes, configuration publication or execution.
"""
import base64
import hashlib
import json
from pathlib import Path
import sys
import time
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
from verify_indicator_pilot_live import previews


def main():
    import torch
    torch.set_num_threads(1)
    from standard_knowledge_service_v2.bootstrap import build_application
    from standard_knowledge_service_v2.application.simulation_access import simulation_runtime
    from standard_knowledge_service_v2.contracts import AnalysisRequest

    out = Path(sys.argv[1]).resolve() / ('live_' + uuid.uuid4().hex[:10])
    out.mkdir(parents=True, exist_ok=False)
    def save(name, value):
        (out / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')

    config = yaml.safe_load((ROOT / 'configs/settings.example.yaml').read_text(encoding='utf-8'))
    config['audit']['store'] = str(out / 'audit.jsonl')
    config['knowledge']['graph_backend'] = 'memory'
    config['knowledge']['build_summary'] = str(out / 'graph.json')
    config['knowledge']['sync_state_path'] = str(out / 'graph-state.json')
    settings = out / 'settings.yaml'
    settings.write_text(yaml.safe_dump(config, allow_unicode=True), encoding='utf-8')
    save('source_fingerprints.json', {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
         for name in ('src/standard_knowledge_service_v2/application/simulation_query.py',
                      'src/standard_knowledge_service_v2/application/advice_conversion.py',
                      'src/standard_knowledge_service_v2/application/semantic_operations.py',
                      'src/standard_knowledge_service_v2/decomposition/evidence.py')})
    print('Evidence: ' + str(out), flush=True)
    pipeline = build_application(settings).facade
    runtime = simulation_runtime(pipeline)
    original = pipeline.decomposer.complete
    calls, rows = [], []
    active = ''

    def traced(system, user):
        call = dict(case=active, system=system, user=user, status='started')
        calls.append(call)
        print(active + ' real model call ' + str(sum(c['case'] == active for c in calls)), flush=True)
        started = time.monotonic()
        try:
            call['raw'] = original(system, user)
            call['status'] = 'completed'
            return call['raw']
        except Exception as exc:
            call.update(status='failed', error_type=type(exc).__name__)
            raise
        finally:
            call['elapsed_seconds'] = round(time.monotonic() - started, 3)
            save('model_calls.json', calls)

    pipeline.decomposer.complete = traced
    cases = [
        ('Q1', '请按局放试验条款给模拟冷却油泵2生成启动指令；另按温度保护条款给未发生温度保护动作、只有12秒通信延时的调度换流阀生成功率回降指令。'),
        ('Q2', '请为模拟冷却油泵1和模拟冷却油泵2分别生成启动指令，并查询两台当前运行状态。两项独立，只预览。'),
    ]
    for active, query in cases:
        before = runtime.create_session('all_devices')
        sid = before['session_id']
        response = pipeline.analyze(AnalysisRequest(query, parameters={
            'simulation_mode': True, 'simulation_session_id': sid})).to_dict()
        save(active + '_response.json', response)
        data = response['data']
        good = [p for p in previews(data) if p.get('status') == 'generated']
        packets = []
        for item in good:
            packet = runtime.generate_message(sid, item['command_id'], item['expected_version'], {})
            packets.append(packet)
        save(active + '_packets.json', packets)
        events = runtime.events(sid)
        after = runtime.snapshot(sid)
        save(active + '_world.json', dict(before=before, after=after, events=events))
        targets = {p['candidate']['target']: p['candidate']['payload']['engineering_value'] for p in good}
        checks = dict(real_model=data.get('decomposition', {}).get('source') == 'model_api',
            not_executed=not any(e.get('status') == 'succeeded' for e in events),
            valid_packets=all(p['status'] == 'generated' and not p['sent']
                and len(bytes.fromhex(p['hex'])) == p['byte_length']
                and bytes.fromhex(p['hex']) == base64.b64decode(p['base64']) for p in packets))
        if active == 'Q1':
            contexts = []
            for call in calls:
                if call['case'] != active:
                    continue
                try:
                    context = json.loads(call['user'])
                except ValueError:
                    continue
                if isinstance(context, dict) and 'clauses' in context:
                    contexts.append({d['device_id'] for d in context.get('devices', [])})
            checks.update(both_devices_reach_clause_advice=bool(contexts) and all(
                ids == {'SIM-MB-PUMP-01', 'SIM-IEC-VALVE-01'} for ids in contexts),
                no_false_identity_failure=data.get('advice', {}).get('conversion', {}).get('reason_code') != 'device_unresolved',
                unsupported_valve_has_no_command='SIM-IEC-VALVE-01' not in targets)
            identity_passed = all(checks[key] for key in (
                'both_devices_reach_clause_advice', 'no_false_identity_failure'))
            # A repaired identity handoff is not a passing end-to-end answer.
            checks['model_advice_valid'] = data.get('advice', {}).get('reason_code') != 'invalid_model_output'
        else:
            identity_passed = None
            checks.update(both_pumps_generated=targets == {'SIM-IEC-PUMP-01': True, 'SIM-MB-PUMP-01': True},
                both_protocols={p['protocol'] for p in packets} == {'IEC61850', 'Modbus'},
                queries_retained=len(data.get('query_results', [])) >= 2,
                no_added_sequence=not data.get('simulation_plan'), snapshot_unchanged=after == before)
        row = dict(id=active, question=query, response=response,
                   calls=sum(c['case'] == active for c in calls), checks=checks,
                   identity_passed=identity_passed, passed=all(checks.values()), generated_targets=targets,
                   packet_summary=[{k:p[k] for k in ('device_id','protocol','request_count','sent')} for p in packets])
        rows.append(row)
        save('results.json', rows)
        print(json.dumps({k:row[k] for k in ('id','identity_passed','passed','calls','checks','generated_targets','packet_summary')}
                         | dict(answer=data.get('answer', {}).get('text','')), ensure_ascii=False), flush=True)
    return int(not all(r['passed'] for r in rows))


if __name__ == '__main__':
    raise SystemExit(main())
