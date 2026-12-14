"""Focused real-API acceptance; controlled draft corruption is labeled separately."""
import base64
from copy import deepcopy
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
    from standard_knowledge_service_v2.application.draft_consistency import review_drafts
    from standard_knowledge_service_v2.contracts import AnalysisRequest

    out = Path(sys.argv[1]).resolve() / ('live_' + uuid.uuid4().hex[:10])
    out.mkdir(parents=True)
    def save(name, value):
        (out / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    settings = yaml.safe_load((ROOT / 'configs/settings.example.yaml').read_text(encoding='utf-8'))
    settings['audit']['store'] = str(out / 'audit.jsonl')
    settings['knowledge'].update(graph_backend='memory', build_summary=str(out / 'graph.json'),
                                 sync_state_path=str(out / 'graph-state.json'))
    path = out / 'settings.yaml'
    path.write_text(yaml.safe_dump(settings, allow_unicode=True), encoding='utf-8')
    save('source_fingerprints.json', {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
         for p in (ROOT / 'src').rglob('*.py')})
    print('Evidence: ' + str(out), flush=True)
    pipeline = build_application(path).facade
    runtime = simulation_runtime(pipeline)
    original = pipeline.decomposer.complete
    calls, results = [], []
    phase = 'normal'
    def traced(system, user):
        kind = 'draft' if 'DRAFT_CONSISTENCY_REVIEW' in system else 'operation' if 'OPERATION_PLAN_REVIEW' in system else 'understanding_or_advice'
        row = dict(phase=phase, kind=kind, system=system, user=user, status='started')
        calls.append(row)
        print(f'{phase}: real call {len(calls)} ({kind})', flush=True)
        started = time.monotonic()
        try:
            row['raw'] = original(system, user)
            row['status'] = 'completed'
            return row['raw']
        except Exception as exc:
            row.update(status='failed', error_type=type(exc).__name__)
            raise
        finally:
            row['elapsed_seconds'] = round(time.monotonic() - started, 3)
            save('model_calls.json', calls)
    pipeline.decomposer.complete = traced
    specs = [
        ('normal', '请将SIM-IEC-INVERTER-01的有功功率设为0.125MW，并查询它当前的有功功率，只预览不执行。'),
        ('invalid_quantities', '请将SIM-IEC-INVERTER-01的有功功率设为−18kW；另给SIM-MB-INVERTER-01生成有功功率90kW/s的设定指令。只预览，不执行。'),
    ]
    if '--symbols-only' in sys.argv[2:]:
        specs = [('symbols', '请将SIM-IEC-INVERTER-01的有功功率设为0.137MW；另外给SIM-MB-INVERTER-01生成有功功率90kW／s的设定指令。两项独立，只预览，不执行。')]
    first = None
    for phase, query in specs:
        before = runtime.create_session('all_devices')
        sid, start = before['session_id'], len(calls)
        response = pipeline.analyze(AnalysisRequest(query, parameters=dict(simulation_mode=True,
                                    simulation_session_id=sid))).to_dict()
        save(phase + '_response.json', response)
        data = response['data']
        generated = {p['command_id']: p for p in previews(data) if p.get('status') == 'generated'}
        packets = [runtime.generate_message(sid, p['command_id'], p['expected_version'], {}) for p in generated.values()]
        save(phase + '_packets.json', packets)
        targets = {p['candidate']['target']: p['candidate']['payload']['engineering_value'] for p in generated.values()}
        expected_value = 125 if phase == 'normal' else 137 if phase == 'symbols' else None
        checks = dict(real_api=data.get('decomposition', {}).get('source') == 'model_api',
                      targets=targets == ({'SIM-IEC-INVERTER-01': expected_value} if expected_value is not None else {}),
                      review_limit=data.get('ai_review', {}).get('used', 99) <= 3,
                      review_completed=data.get('operation_review', {}).get('status') != 'failed',
                      state_unchanged=runtime.snapshot(sid) == before,
                      no_execution=not runtime.events(sid))
        if expected_value is not None:
            if phase == 'normal':
                checks['state_query_retained'] = bool(data.get('query_results'))
            checks['packet'] = len(packets) == 1 and all(p['status'] == 'generated' and not p['sent']
                and bytes.fromhex(p['hex']) == base64.b64decode(p['base64'])
                and len(bytes.fromhex(p['hex'])) == p['byte_length'] for p in packets)
            op = next((o for o in data.get('decomposition', {}).get('operations', [])
                       if o.get('device_id') == 'SIM-IEC-INVERTER-01'), None)
            if phase == 'normal' and op and checks['targets']:
                first = (query, deepcopy(op))
        row = dict(phase=phase, question=query, checks=checks, passed=all(checks.values()),
                   targets=targets, model_calls=len(calls)-start, answer=data.get('answer', {}).get('text', ''))
        results.append(row)
        save('results.json', results)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    if first:
        phase = 'controlled_error_real_ai_review'
        query, op = first
        item = dict(device_id=op['device_id'], action=op['action'], parameters={'power_kw': 125},
                    operation=op, rule_ids=[], text='将有功功率调整为126kW')
        start = len(calls)
        kept, report = review_drafts(pipeline.decomposer, query, {}, [item],
            {op['device_id']: runtime.catalog.devices[op['device_id']]}, reserve=1,
            catalog=list(runtime.catalog.devices.values()))
        row = dict(phase=phase, passed=bool(kept) and report['status'] == 'corrected'
                   and kept[0]['parameters'] == item['parameters'] and len(calls)-start <= 2,
                   report=report, corrected=kept, model_calls=len(calls)-start,
                   note='人为修改草案为126kW、保持已核验参数125kW，再用真实AI复核；不算自然问法。')
        results.append(row)
        save('results.json', results)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    return int(not all(r['passed'] for r in results))


if __name__ == '__main__':
    raise SystemExit(main())
