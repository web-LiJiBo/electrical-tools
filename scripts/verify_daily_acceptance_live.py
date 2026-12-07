"""Small real-API acceptance set. Never invokes simulation execute or dispatch.

Run from the repository with DEEPSEEK_API_KEY set. Output is isolated from the
normal application audit/knowledge files. Fixtures affect fresh test sessions.
Each record keeps the full response, original question, checks and call count;
failed cases are recorded and cause a non-zero exit, not silently retried.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def preview_rows(data):
    if data.get('simulation_batch'):
        return data['simulation_batch']['items']
    if data.get('simulation_plan'):
        return [r for r in data['simulation_plan']['steps'] if r.get('preview')]
    if data.get('simulation_preview'):
        candidate = data['simulation_preview'].get('candidate') or {}
        return [dict(device_id=candidate.get('target'), preview=data['simulation_preview'])]
    return []


def checks_for(case, response, events):
    data = response['data']
    rows = preview_rows(data)
    generated = [r for r in rows if r['preview']['status'] == 'generated']
    checks = dict(real_model=data.get('decomposition', {}).get('source') == 'model_api',
                  no_execution=not any(e.get('status') == 'succeeded' for e in events))
    expect = case['expect']
    if expect == 'readonly':
        checks.update(answered=response['status'] == 'answered', no_candidate=not generated,
                      correct_device={d['device_id'] for d in data.get('devices', [])} == set(case['devices']), factual_answer=bool(data.get('query_results')))
    elif expect == 'clarification':
        checks.update(no_candidate=not generated and not data.get('candidate_instruction'),
                      needs_clarification=data.get('clarification_required') is True)
    elif expect == 'missing_target':
        checks.update(no_candidate=not generated, retrieved=bool(data.get('matching', {}).get('rules')),
                      action_advice='回降' in data.get('answer', {}).get('text', ''),
                      asks_for_target='补充' in data.get('answer', {}).get('text', ''),
                      no_invented_target=not data.get('candidate_instruction'))
    elif expect == 'partial_with_query':
        checks.update(one_generated=len(generated) == 1,
                      correct_generated={r['device_id'] for r in generated} == {case['devices'][1]},
                      fan_blocked=any(r['device_id'] == case['devices'][0] and r['preview']['status'] == 'blocked' for r in rows),
                      factual_answer=bool(data.get('query_results')))
    else:
        sources = [s for r in rows for s in r['preview'].get('parameter_sources', [])]
        target_sources = [s for s in sources if s.get('value') == case['target']]
        checks.update(generated=bool(generated), approved=data.get('operation_review', {}).get('status') == 'approved',
                      correct_device={r['device_id'] for r in generated} == set(case['devices']),
                      target=bool(target_sources) and all(r['preview']['candidate']['payload'].get('engineering_value') == case['target'] for r in generated),
                      target_origin=any(s.get('origin') == {'cited_config_target':'device_configuration', 'explicit_target':'question', 'business_target':'business_parameters'}[expect] for s in target_sources))
        if expect == 'cited_config_target':
            checks['clause_link'] = bool(data.get('advice', {}).get('conversion', {}).get('rule_ids'))
            checks['condition_retained'] = any(r['preview'].get('conditions') for r in generated)
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--ids', nargs='*', help='Run only these case IDs, preserving other results in separate output directories.')
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    cases = json.loads((ROOT / 'tests/data/daily_live_acceptance.json').read_text(encoding='utf8'))
    if args.ids:
        cases = [c for c in cases if c['id'] in args.ids]
        if {c['id'] for c in cases} != set(args.ids):
            parser.error('Unknown case ID')
    # Initialize the locally configured classifier before loading the app.
    import torch
    torch.set_num_threads(1)
    from standard_knowledge_service_v2.bootstrap import build_application
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    from standard_knowledge_service_v2.application.simulation_access import simulation_runtime
    config = yaml.safe_load((ROOT / 'configs/settings.example.yaml').read_text(encoding='utf8'))
    config['llm_decomposition']['timeout_seconds'] = 60
    config['audit']['store'] = str(out / 'audit.jsonl')
    config['knowledge']['build_summary'] = str(out / 'graph.json')
    config['knowledge']['sync_state_path'] = str(out / 'graph-state.json')
    path = out / 'settings.yaml'
    path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding='utf8')
    facade = build_application(path).facade
    runtime = simulation_runtime(facade)
    original = facade.decomposer.complete
    calls, results, active = [], [], ''

    def traced(system, user):
        calls.append(dict(id=active, model=facade.decomposer.config.model))
        try:
            raw = original(system, user)
        except Exception as exc:
            with (out / 'model.jsonl').open('a', encoding='utf8') as stream:
                stream.write(json.dumps(dict(id=active, error_type=type(exc).__name__), ensure_ascii=False) + '\n')
            raise
        with (out / 'model.jsonl').open('a', encoding='utf8') as stream:
            stream.write(json.dumps(dict(id=active, system=system, user=user, raw=raw), ensure_ascii=False) + '\n')
        return raw

    facade.decomposer.complete = traced
    for case in cases:
        active = case['id']
        snap = runtime.create_session(case.get('session_scene', 'all_devices'))
        if case.get('fixture') == 'remove_runback_target':
            # Test-only missing-data fixture; default catalog files are untouched.
            entry = runtime._sessions[snap['session_id']].devices['SIM-IEC-VALVE-01']
            entry['runtime_facts'].pop('runback_target_mw', None)
            entry['runtime_facts']['runback_target_configured'] = 0
        started = time.monotonic()
        response = facade.analyze(AnalysisRequest(case['question'], scenario_hint=case['scene'],
            parameters=dict(simulation_mode=True, simulation_session_id=snap['session_id'],
                            **case.get('business_parameters', {})))).to_dict()
        checks = checks_for(case, response, runtime.events(snap['session_id']))
        row = dict(**case, response=response, checks=checks, passed=all(checks.values()),
                   calls=sum(c['id'] == active for c in calls), elapsed_seconds=round(time.monotonic() - started, 1))
        results.append(row)
        (out / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf8')
        print(json.dumps(dict(id=active, status=response['status'], passed=row['passed'], checks=checks,
                              calls=row['calls'], answer=response['data'].get('answer')), ensure_ascii=False), flush=True)
    (out / 'calls.json').write_text(json.dumps(calls, ensure_ascii=False, indent=2), encoding='utf8')
    return 0 if all(r['passed'] for r in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
