"""One real mixed question for presentation feedback; never executes devices."""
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
    out.mkdir(parents=True)
    def save(name, value):
        (out / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    settings = yaml.safe_load((ROOT / 'configs/settings.example.yaml').read_text(encoding='utf-8'))
    settings['audit']['store'] = str(out / 'audit.jsonl')
    settings['knowledge'].update(graph_backend='memory', build_summary=str(out / 'graph.json'),
                                 sync_state_path=str(out / 'graph-state.json'))
    config = out / 'settings.yaml'
    config.write_text(yaml.safe_dump(settings, allow_unicode=True), encoding='utf-8')
    save('fingerprints.json', {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
         for folder in ('src', 'frontend') for p in (ROOT / folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts})
    print('Evidence: ' + str(out), flush=True)
    pipeline = build_application(config).facade
    runtime = simulation_runtime(pipeline)
    original, calls = pipeline.decomposer.complete, []
    def traced(system, user):
        row = dict(system=system, user=user, status='started')
        calls.append(row)
        print(f'Real model call {len(calls)}', flush=True)
        started = time.monotonic()
        try:
            row['raw'] = original(system, user)
            row['status'] = 'completed'
            return row['raw']
        except Exception as exc:
            row.update(status='failed', error_type=type(exc).__name__)
            raise
        finally:
            row['elapsed_seconds'] = round(time.monotonic()-started, 3)
            save('model_calls.json', calls)
    pipeline.decomposer.complete = traced
    before = runtime.create_session('all_devices')
    query = '请给SIM-MB-PUMP-01生成启动预览，同时把SIM-IEC-INVERTER-01有功调低一点，两项独立，暂不执行。'
    response = pipeline.analyze(AnalysisRequest(query, parameters=dict(simulation_mode=True,
                                simulation_session_id=before['session_id']))).to_dict()
    save('response.json', response)
    data = response['data']
    generated = {p['command_id']: p for p in previews(data) if p.get('status') == 'generated'}
    targets = [p['candidate']['target'] for p in generated.values()]
    packets = [runtime.generate_message(before['session_id'], p['command_id'], p['expected_version'], {}) for p in generated.values()]
    save('packets.json', packets)
    blocked = [r for r in data.get('simulation_batch', {}).get('items', []) if r['device_id'] == 'SIM-IEC-INVERTER-01']
    checks = dict(real_api=data.get('decomposition', {}).get('source') == 'model_api',
        independent_generated=targets == ['SIM-MB-PUMP-01'],
        missing_target_retained=bool(blocked) and all(r.get('parameter_error') for r in blocked),
        packet=len(packets) == 1 and all(p['status'] == 'generated' and not p['sent']
            and bytes.fromhex(p['hex']) == base64.b64decode(p['base64'])
            and len(bytes.fromhex(p['hex'])) == p['byte_length'] for p in packets),
        state_unchanged=runtime.snapshot(before['session_id']) == before,
        no_execution=not runtime.events(before['session_id']),
        review_limit=data.get('ai_review', {}).get('used', 99) <= 3)
    result = dict(question=query, checks=checks, passed=all(checks.values()), model_calls=len(calls),
                  answer=data.get('answer', {}).get('text', ''))
    save('results.json', result)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return int(not result['passed'])


if __name__ == '__main__':
    raise SystemExit(main())
