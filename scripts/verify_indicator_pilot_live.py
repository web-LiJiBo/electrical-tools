"""20-case exploratory pilot, not a formal measurement of the three KPI targets.

A: production QA + source-based semantic review; B: existing validator components
with mutations of a real API candidate; C: paired production QA and packet
generation. No execute/network dispatch, model mock, extra clauses or devices.
"""
import argparse
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys
import time

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')


def previews(data):
    if data.get('simulation_batch'):
        return [r['preview'] for r in data['simulation_batch']['items']]
    if data.get('simulation_plan'):
        return [r['preview'] for r in data['simulation_plan']['steps'] if r.get('preview')]
    return [data['simulation_preview']] if data.get('simulation_preview') else []


def pair_checks(case, variants):
    checks = {'two_variants_completed': len(variants) == 2}
    for spec, row in zip(case['variants'], variants):
        name = spec['protocol']
        data = row.get('response', {}).get('data', {})
        ps = previews(data)
        good = [p for p in ps if p['status'] == 'generated']
        ops = data.get('decomposition', {}).get('operations', [])
        checks[name + '_real_api'] = row.get('real_api', False)
        checks[name + '_not_executed'] = row.get('no_execution', False)
        checks[name + '_identity_action'] = len(ops) == 1 and ops[0]['device_id'] == spec['device'] and ops[0]['action'] == case['action']
        if case.get('blocked'):
            checks[name + '_blocked_by_runtime'] = bool(ps) and not good and any((p.get('candidate') or {}).get('precondition_status') in ('fail','uncertain') or any(c['status'] != 'pass' for c in p.get('condition_checks', [])) for p in ps)
            if case['id'] == 'C06':
                checks[name + '_condition_retained'] = bool(ops and ops[0].get('conditions'))
        else:
            c = good[0].get('candidate', {}) if len(good) == 1 else {}
            payload = c.get('payload', {})
            checks[name + '_candidate'] = len(good) == 1 and c.get('target') == spec['device'] and c.get('protocol') == name
            checks[name + '_action_value_unit'] = payload.get('requested_action') == case['action'] and payload.get('engineering_value') == case['value'] and payload.get('unit', '') == case['unit']
            packet = row.get('packet') or {}
            checks[name + '_packet'] = packet.get('status') == 'generated' and packet.get('device_id') == spec['device'] and packet.get('action') == case['action'] and packet.get('engineering_value') == case['value'] and packet.get('unit', '') == case['unit'] and packet.get('sent') is False and bool(packet.get('requests'))
            if case.get('references'):
                checks[name + '_cited'] = bool(c.get('evidence')) and data.get('advice', {}).get('conversion', {}).get('basis') == 'cited_unified_operation_plan'
    return checks


def component_case(case, baseline):
    from standard_knowledge_service_v2.instruction_engine.models import CandidateInstruction, SemanticTuple
    from standard_knowledge_service_v2.instruction_engine.ilr_compiler import ILRCompiler
    from standard_knowledge_service_v2.validation.clause_instruction_validator import ClauseInstructionValidator
    from standard_knowledge_service_v2.validation.logic_validator import LogicValidator
    candidate = baseline.get('response', {}).get('data', {}).get('candidate_instruction')
    if not candidate or not candidate.get('payload'):
        return dict(status='blocked_test', passed=False, reason='B01真实API未生成基线，不能伪造基线或将本项判通过')
    original = deepcopy(candidate)
    original_value = candidate['payload']['engineering_value']
    original_unit = candidate['payload'].get('unit', '')
    semantic = SemanticTuple(subject='阀出水温度保护', action='runback_power', target=candidate['target'],
        condition='outlet_temperature_protection_operated == 1',
        constraints=[dict(parameter='target_power_mw',operator='==',value=original_value,unit=original_unit)])
    kind = case.get('kind')
    if kind == 'mutate_action': candidate = deepcopy(candidate); candidate['payload']['requested_action'] = 'lockout'
    if kind == 'remove_evidence': candidate = deepcopy(candidate); candidate['evidence'] = []
    if kind == 'mutate_target': candidate = deepcopy(candidate); candidate['payload']['engineering_value'] = original_value + 1
    if kind == 'mutate_unit': candidate = deepcopy(candidate); candidate['payload']['unit'] = 'kW'
    if kind == 'remove_condition':
        program = ILRCompiler().compile(semantic)
        original_program = program.to_dict()
        program.conditions = []
        status, issues = LogicValidator().validate(program)
        return dict(status=status.value, issues=issues, passed=status.value != 'pass', original_program=original_program, mutated_program=program.to_dict())
    status, issues = ClauseInstructionValidator().validate(semantic, CandidateInstruction(**candidate))
    return dict(status=status.value, issues=issues, passed=(status.value == 'pass') if kind == 'baseline' else (status.value == 'fail'),
                semantic_reference=asdict(semantic), original_candidate=original, checked_candidate=candidate,
                scope='existing_clause_instruction_validator_component_not_frontend_tampering_or_dispatch_test')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--ids', nargs='*')
    parser.add_argument('--recorded', type=Path, help='Recheck validator components from unchanged recorded API results; no API calls.')
    parser.add_argument('--component-fixture', help='Explicit recorded case providing the candidate; the failed original baseline stays failed.')
    args = parser.parse_args()
    out = args.out.resolve(); out.mkdir(parents=True, exist_ok=True)
    if args.recorded:
        if not args.component_fixture:
            parser.error('--recorded requires an explicit --component-fixture')
        records = json.loads(args.recorded.read_text(encoding='utf8'))
        fixture = next((r for r in records if r['case']['id'] == args.component_fixture), None)
        if not fixture or not fixture.get('response', {}).get('data', {}).get('candidate_instruction'):
            parser.error('Recorded fixture has no actual candidate')
        rechecks = [dict(id=r['case']['id'], original_attempt=r['component_result'],
            result=component_case(r['case'], fixture), fixture_source_case=args.component_fixture,
            fixture_scope='仅复用真实候选的结构作底稿，不认可原咨询题应当生成的行为',
            baseline_adaptation='B01未生成，显式改用记录底稿；目标变造仍为原值加1，原计划和失败保留', new_model_calls=0)
            for r in records if r['case'].get('based_on') == 'B01']
        save(out/'component_rechecks.json', rechecks)
        print(json.dumps({r['id']:r['result']['passed'] for r in rechecks}))
        return 0
    cases_path = ROOT / 'tests/data/indicator_pilot_20.json'
    cases = json.loads(cases_path.read_text(encoding='utf8'))
    if args.ids:
        cases = [c for c in cases if c['id'] in args.ids]
        if any(c['id'].startswith('B') for c in cases) and not any(c['id'] == 'B01' for c in cases):
            parser.error('B组件变造测试必须同批包含B01真实基线')
    references = {}
    for case in cases:
        for filename in case.get('references', []):
            p = ROOT / 'datasets/lunwen/verified_json/json' / filename
            raw = p.read_bytes(); d = json.loads(raw)
            references[filename] = dict(sha256=hashlib.sha256(raw).hexdigest(),
                source=d['metadata']['source'], rules=d['rules'])
    save(out / 'reference_sources.json', references)
    save(out / 'frozen_cases.json', cases)
    manifest = dict(cases_sha256=hashlib.sha256(cases_path.read_bytes()).hexdigest(),
        reference_status='AI-assisted_source_check_not_independent_two-person_business_annotation',
        measurement_scope='exploratory_tool_pilot_not_formal_95_90_95_KPI_acceptance')
    save(out / 'manifest.json', manifest)
    import torch
    torch.set_num_threads(1)
    from standard_knowledge_service_v2.bootstrap import build_application
    from standard_knowledge_service_v2.application.simulation_access import simulation_runtime
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    config = yaml.safe_load((ROOT / 'configs/settings.example.yaml').read_text(encoding='utf8'))
    config['llm_decomposition']['timeout_seconds'] = 60
    config['audit']['store'] = str(out / 'audit.jsonl')
    config['knowledge']['build_summary'] = str(out / 'graph.json')
    config['knowledge']['sync_state_path'] = str(out / 'graph-state.json')
    cfg = out / 'settings.yaml'; cfg.write_text(yaml.safe_dump(config,allow_unicode=True),encoding='utf8')
    facade = build_application(cfg).facade
    runtime = simulation_runtime(facade)
    original = facade.decomposer.complete
    calls, results, active = [], [], ''

    def traced(system, user):
        record = dict(id=active, model=facade.decomposer.config.model, system=system, user=user)
        calls.append(dict(id=active, model=facade.decomposer.config.model))
        try:
            raw = original(system,user); record['raw'] = raw
        except Exception as exc:
            record['error_type'] = type(exc).__name__
            raise
        finally:
            with (out / 'model.jsonl').open('a',encoding='utf8') as stream: stream.write(json.dumps(record,ensure_ascii=False)+'\n')
        return raw
    facade.decomposer.complete = traced

    def ask(case, variant=None):
        spec = variant or case
        snap = runtime.create_session('all_devices')
        row = dict(question=spec['question'],session_id=snap['session_id'])
        try:
            response = facade.analyze(AnalysisRequest(spec['question'],scenario_hint=case['scene'],
                parameters=dict(simulation_mode=True,simulation_session_id=snap['session_id']))).to_dict()
            row['response'] = response
            data = response['data']
            row['real_api'] = data.get('decomposition',{}).get('source') == 'model_api'
            good = [p for p in previews(data) if p['status'] == 'generated']
            if variant and good:
                p = good[0]
                try:
                    packet = runtime.generate_message(snap['session_id'],p['command_id'],p['expected_version'],{})
                    # Keep complete bytes outside the console and per-case JSON.
                    save(out / f"packet-{active}.json", packet)
                    row['packet'] = {k:packet[k] for k in ('status','protocol','device_id','action','engineering_value','unit','sent','request_count','readback_expectation') if k in packet}
                    row['packet']['requests'] = [{k:r[k] for k in ('id','byte_length') if k in r} for r in packet['requests']]
                except Exception as exc:
                    row['packet_error'] = dict(type=type(exc).__name__, message=str(exc))
        except Exception as exc:
            row['error_type'] = type(exc).__name__
        row['no_execution'] = not any(e.get('status') == 'succeeded' for e in runtime.events(snap['session_id']))
        save(out / f'response-{active}.json', row)
        return row

    baseline = None
    for case in cases:
        active = case['id']; started = time.monotonic()
        record = dict(case=case)
        if case['group'] == '条款理解':
            record.update(ask(case)); record['review_status'] = 'pending_source_semantic_review'
        elif case['group'] == '结构化验证':
            if case['id'] == 'B01': baseline = ask(case); record.update(baseline)
            record['component_result'] = component_case(case,baseline or {})
        else:
            rows = []
            for i, variant in enumerate(case['variants']):
                active = case['id'] + '-' + str(i+1)
                rows.append(ask(case,variant))
            record['variants'] = rows
            record['checks'] = pair_checks(case,rows)
            record['passed'] = all(record['checks'].values())
        record['calls'] = sum(c['id'].split('-')[0] == case['id'] for c in calls)
        record['seconds'] = round(time.monotonic()-started,1)
        results.append(record); save(out/'results.json',results); save(out/'calls.json',calls)
        summary = dict(id=case['id'],calls=record['calls'],seconds=record['seconds'])
        if 'response' in record: summary.update(status=record['response']['status'],answer=record['response']['data'].get('answer'))
        if 'component_result' in record: summary['component']={k:record['component_result'][k] for k in ('status','passed','issues') if k in record['component_result']}
        if 'checks' in record: summary.update(passed=record['passed'],failed_checks=[k for k,v in record['checks'].items() if not v])
        print(json.dumps(summary,ensure_ascii=False),flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
