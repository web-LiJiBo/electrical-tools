"""Frozen, pre-labelled 30-question pilot. Real API only; no dispatch or execution.

Labels never enter model prompts. Automatic checks are separate from the later
semantic review. This is an AI-assisted pilot, not independent expert KPI proof.
"""
import argparse
import base64
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import time

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
CASES = ROOT / 'tests/data/daily_pilot_30_v1.json'


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def equal(a, b):
    if type(b) is bool:
        return type(a) is bool and a == b
    return math.isclose(a, b, abs_tol=1e-5) if type(a) in (int, float) and type(b) in (int, float) else a == b


def query_matches(device, field, expected):
    state = device.get('state') or {}
    actual = (device.get('runtime_facts') or {}).get(field, state.get(field))
    if type(state.get(field)) is bool and type(expected) is bool and type(actual) is int and actual in (0, 1):
        actual = bool(actual)
    return equal(actual, expected)


def preview_rows(data):
    if data.get('simulation_plan'):
        return data['simulation_plan'].get('steps', [])
    if data.get('simulation_batch'):
        return data['simulation_batch'].get('items', [])
    p = data.get('simulation_preview')
    return [dict(device_id=(p.get('candidate') or {}).get('target'), preview=p)] if p else []


def generated(data):
    return [r['preview'] for r in preview_rows(data) if (r.get('preview') or {}).get('status') == 'generated']


def reference_ids(value):
    found = set()
    if isinstance(value, dict):
        for k, v in value.items():
            if k in ('rule_id', 'clause_id') and isinstance(v, str):
                found.add(v)
            elif k in ('rule_ids', 'source_rule_ids') and isinstance(v, list):
                found.update(x for x in v if isinstance(x, str))
            found.update(reference_ids(v))
    elif isinstance(value, list):
        for v in value:
            found.update(reference_ids(v))
    return found


def output_completed(case, response):
    data = response.get('data', {})
    advice = data.get('advice') or {}
    review = data.get('operation_review') or {}
    if advice.get('status') == 'unavailable' or review.get('status') == 'failed':
        return False
    if case['expected']['kind'] == 'clause_answer':
        return response.get('status') == 'answered' and advice.get('answer_supported') is True
    return True


def automatic_checks(case, response, before, after, events, packets, calls, stored_commands):
    data = response.get('data', {})
    exp = case['expected']
    good = generated(data)
    expected = exp.get('generated', [])
    actual = [(p['candidate']['target'], p['candidate']['payload'].get('requested_action'),
               p['candidate']['payload'].get('engineering_value'), p['candidate']['payload'].get('unit', '')) for p in good]
    checks = dict(real_api=bool(calls) and data.get('decomposition', {}).get('source') == 'model_api',
                  output_completed=output_completed(case, response),
                  no_execution=not any(e.get('status') in ('succeeded', 'executed') for e in events),
                  physical_state_unchanged={d['device_id']:d.get('state') for d in before['devices']} == {d['device_id']:d.get('state') for d in after['devices']},
                  generated_exactly=len(actual) == len(expected) and all(any(a[0] == e[0] and a[1] == e[1] and equal(a[2], e[2]) and a[3] == e[3] for a in actual) for e in expected),
                  no_hidden_commands=len(stored_commands) == len(good),
                  review_budget=data.get('ai_review', {}).get('used', 0) <= 3)
    for device, field, value in exp.get('queries', []):
        entries = [d for row in data.get('query_results', []) for d in row.get('devices', []) if d['device_id'] == device]
        checks['query_' + device + '_' + field] = any(query_matches(d, field, value) for d in entries)
    for device, section, field, value in exp.get('facts', []):
        checks['fact_' + device + '_' + field] = any(d['device_id'] == device and equal(d.get(section, {}).get(field), value) for d in after['devices'])
    for device, action in exp.get('blocked', []):
        rows = [r for r in preview_rows(data) if r.get('device_id') == device]
        checks['blocked_' + device] = bool(rows) and all((r.get('preview') or {}).get('status') != 'generated' for r in rows)
    if exp.get('sequence'):
        plan = data.get('simulation_plan') or {}
        checks['sequence_retained'] = [(r['device_id'], r['action']) for r in plan.get('steps', [])] == [tuple(r) for r in exp['sequence']] and plan.get('next_step') == 1
        checks['future_step_not_exposed'] = all(not r.get('preview') and not r.get('execution') for r in plan.get('steps', [])[1:])
    if exp.get('parameter_origin'):
        checks['parameter_origin'] = all(any(s.get('origin') == exp['parameter_origin'] for s in p.get('parameter_sources', [])) for p in good) and bool(good)
    if exp.get('references'):
        ids = reference_ids({k:data.get(k) for k in ('matching', 'selected_rule', 'answer', 'advice', 'candidate_instruction')})
        checks['reference_found'] = all(any(x.startswith(Path(f).stem + ':') or x == Path(f).stem for x in ids) for f in exp['references'])
    if exp.get('diagnostic_devices'):
        text = json.dumps(data.get('advice', {}), ensure_ascii=False) + json.dumps(data.get('simulation_batch', {}), ensure_ascii=False)
        checks['refused_item_retained'] = all(d in text for d in exp['diagnostic_devices'])
    if expected:
        checks['all_generated_packets_valid'] = len(packets) == len(expected) and all(p.get('independent_check', {}).get('passed') for p in packets)
    return checks


def inspect_packet(packet, profile, spec):
    """Decode actual write bytes, independently of production protocol encoders."""
    from protocol_validation_receiver import _outgoing_tsdu, _presentation_pdu, _data_value, _register_data
    target, action, value, unit = spec
    mapping = profile['actions'][action]['mapping']
    feedback = profile['actions'][action]['feedback_mapping']
    checks = dict(generated=packet.get('status') == 'generated', no_send=packet.get('sent') is False,
                  identity=packet.get('device_id') == target and packet.get('action') == action,
                  engineering_target=equal(packet.get('engineering_value'), value) and packet.get('unit', '') == unit)
    requests = packet.get('requests', [])
    for r in requests:
        raw = bytes.fromhex(r['hex'])
        checks['bytes_' + r['id']] = raw == base64.b64decode(r['base64'], validate=True) and len(raw) == r['byte_length']
    by_id = {r['id']:r for r in requests}
    checks['write_and_readback'] = 'operate' in by_id and 'readback' in by_id
    raw = bytes.fromhex(by_id['operate']['hex'])
    decoded = None
    if packet['protocol'] == 'Modbus':
        for r in requests:
            b = bytes.fromhex(r['hex'])
            _, protocol, length, slave = struct.unpack('>HHHB', b[:7])
            checks['mbap_' + r['id']] = protocol == 0 and length == len(b)-6 and slave == mapping.get('slave_id', mapping.get('unit_id'))
        checks['point'] = int.from_bytes(raw[8:10], 'big') == mapping['address'] and raw[7] == mapping['function_code']
        if raw[7] == 5:
            word = int.from_bytes(raw[10:12], 'big'); assert word in (0, 0xff00); decoded = word == 0xff00
        else:
            payload = raw[13:] if raw[7] == 16 else raw[10:12]
            payload = _register_data(payload, mapping)
            fmt = {'float32':'f','int16':'h','uint16':'H','int32':'i','uint32':'I'}[mapping['data_type']]
            decoded = struct.unpack('>' + fmt, payload)[0] / mapping.get('scale', 1)
        rd = bytes.fromhex(by_id['readback']['hex'])
        checks['independent_feedback'] = int.from_bytes(rd[8:10], 'big') == feedback['address'] and rd[7] == feedback['function_code'] and feedback['address'] != mapping['address']
    else:
        tsdu = _outgoing_tsdu(raw, 65535)
        assert tsdu[:4] == b'\x01\x00\x01\x00'
        pdu = _presentation_pdu(tsdu[4:], packet['parameters']['presentation_context_id'])
        service = next(n for n in pdu.children if n.tag == 0xa5)
        def strings(n):
            return ([n.value.decode('ascii')] if n.tag == 0x1a else []) + [s for c in n.children for s in strings(c)]
        checks['point'] = strings(service.children[0]) == [mapping['domain_id'], mapping['item_id']]
        datum = service.children[-1].children[0]
        if datum.tag == 0xa2 and len(datum.children) > 1:
            datum = datum.children[0]
        decoded = _data_value(datum)
        checks['independent_feedback'] = feedback['item_id'] != mapping['item_id'] and feedback['item_id'].encode() in bytes.fromhex(by_id['readback']['hex'])
    checks['decoded_target'] = equal(decoded, value)
    return dict(passed=all(checks.values()), checks=checks, decoded_value=decoded)


def prepare(out, cases_path=CASES, ids=None):
    data = json.loads(cases_path.read_text(encoding='utf-8'))
    count = len(data['cases'])
    assert count and len({c['question'] for c in data['cases']}) == count and len({c['id'] for c in data['cases']}) == count
    if cases_path.resolve() == CASES.resolve():
        assert count == 30
    if ids:
        selected = set(ids)
        missing = selected - {case['id'] for case in data['cases']}
        if missing:
            raise ValueError('Unknown regression IDs: ' + ', '.join(sorted(missing)))
        data['cases'] = [case for case in data['cases'] if case['id'] in selected]
        count = len(data['cases'])
        data['version'] += '-subset'
    out.mkdir(parents=True, exist_ok=False)
    from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime
    runtime = SimulationRuntime()
    from reference_equivalence import POLICY
    (out/'reference_policy.json').write_bytes(POLICY.read_bytes())
    save(out/'frozen_cases.json', data)
    save(out/'frozen_catalog.json', dict(devices=runtime.catalog.devices, scenes=runtime.catalog.scenarios))
    save(out/'normal_snapshot.json', runtime.create_session('all_devices'))
    references = {}
    for filename in {f for c in data['cases'] for f in c['expected'].get('references', [])}:
        p = ROOT/'datasets/lunwen/verified_json/json'/filename
        references[filename] = dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest(), content=json.loads(p.read_text(encoding='utf-8')))
    save(out/'reference_sources.json', references)
    production = {str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for folder in ('src/standard_knowledge_service_v2', 'frontend', 'configs') for p in (ROOT/folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts}
    save(out/'production_fingerprints.json', production)
    protected = {str(p.relative_to(ROOT)):dict(bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for folder in ('data/audit','data/simulation','data/knowledge') for p in (ROOT/folder).rglob('*') if p.is_file()}
    save(out/'protected_data_fingerprints.json', protected)
    files = ('frozen_cases.json','frozen_catalog.json','normal_snapshot.json','reference_sources.json','reference_policy.json')
    save(out/'seal.json', dict(version=data['version'],frozen_at=datetime.now(timezone.utc).isoformat(),git_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT).decode().strip(),labels=data['annotation_status'],files={name:hashlib.sha256((out/name).read_bytes()).hexdigest() for name in files},execution='Each question once, first result retained; no model mocks or altered clauses; no execution; no label prompts; memory graph used for isolation.'))
    print(f'Sealed {count} cases, labels, source evidence and normal snapshot.', flush=True)


def run(out):
    seal=json.loads((out/'seal.json').read_text(encoding='utf-8'))
    assert all(hashlib.sha256((out/n).read_bytes()).hexdigest()==h for n,h in seal['files'].items())
    assert not (out/'results.json').exists(), 'A run must never overwrite earlier results.'
    import torch
    torch.set_num_threads(1)
    from standard_knowledge_service_v2.bootstrap import build_application
    from standard_knowledge_service_v2.application.simulation_access import simulation_runtime
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    config=yaml.safe_load((ROOT/'configs/settings.example.yaml').read_text(encoding='utf-8'))
    config['audit']['store']=str(out/'audit.jsonl')
    config['knowledge'].update(graph_backend='memory',build_summary=str(out/'graph.json'),sync_state_path=str(out/'graph-state.json'))
    save(out/'run_configuration.json',config)
    cfg=out/'settings.yaml';cfg.write_text(yaml.safe_dump(config,allow_unicode=True),encoding='utf-8')
    pipeline=build_application(cfg).facade
    runtime=simulation_runtime(pipeline);runtime._event_path=out/'simulation-events.jsonl'
    original=pipeline.decomposer.complete;active='';calls=[];results=[]
    def traced(system,user):
        row=dict(case_id=active,model=pipeline.decomposer.config.model,system=system,user=user,started_at=datetime.now(timezone.utc).isoformat())
        calls.append(row);started=time.monotonic();print(f'{active} model call {sum(r["case_id"]==active for r in calls)}',flush=True)
        try:
            row['raw']=original(system,user);row['status']='completed';return row['raw']
        except Exception as exc:
            row.update(status='failed',error_type=type(exc).__name__);raise
        finally:
            row['seconds']=round(time.monotonic()-started,3);save(out/'model_calls.json',calls)
    pipeline.decomposer.complete=traced
    cases=json.loads((out/'frozen_cases.json').read_text(encoding='utf-8'))['cases']
    for case in cases:
        active=case['id'];started=time.monotonic();snap=runtime.create_session('all_devices')
        if case.get('fixture')=='missing_runback_target':
            facts=runtime._sessions[snap['session_id']].devices['SIM-IEC-VALVE-01']['runtime_facts']
            facts.pop('runback_target_mw',None);facts['runback_target_configured']=0;snap=runtime.snapshot(snap['session_id'])
        row=dict(id=active,question=case['question'],group=case['group'],expected=case['expected'],semantic_review='pending',before=snap)
        packets=[];first=len(calls)
        try:
            response=pipeline.analyze(AnalysisRequest(case['question'],scenario_hint=case['scene'],parameters=dict(simulation_mode=True,simulation_session_id=snap['session_id'],**case.get('business_parameters',{})))).to_dict()
            row['response']=response
            for p in generated(response['data']):
                packet=runtime.generate_message(snap['session_id'],p['command_id'],p['expected_version'],{})
                spec=next((e for e in case['expected']['generated'] if e[0]==packet['device_id'] and e[1]==packet['action']),None)
                try:check=inspect_packet(packet,runtime.catalog.devices[packet['device_id']],spec) if spec else dict(passed=False,reason='unexpected candidate')
                except Exception as exc:check=dict(passed=False,error_type=type(exc).__name__,reason=str(exc))
                packet['independent_check']=check;packets.append(packet)
            after=runtime.snapshot(snap['session_id']);events=runtime.events(snap['session_id'])
            row.update(after=after,events=events,packets=packets,checks=automatic_checks(case,response,snap,after,events,packets,calls[first:],runtime._sessions[snap['session_id']].commands))
            row['auto_passed']=all(row['checks'].values())
        except Exception as exc:
            row.update(auto_passed=False,error_type=type(exc).__name__,error_message=str(exc))
        row.update(model_calls=len(calls)-first,seconds=round(time.monotonic()-started,3))
        save(out/f'{active}.json',row);results.append(row);save(out/'results.json',results)
        print(json.dumps(dict(id=active,auto_passed=row['auto_passed'],failed_checks=[k for k,v in row.get('checks',{}).items() if not v],calls=row['model_calls'],seconds=row['seconds'],answer=row.get('response',{}).get('data',{}).get('answer',{}).get('text','')),ensure_ascii=False),flush=True)
    from reference_equivalence import score_folder, summarize
    scores = score_folder(out)
    save(out/'reference_scores.json', scores)
    if all('candidate_hit' in row for row in scores):
        save(out/'reference_summary.json', summarize(scores))
    save(out/'run_summary.json',dict(completed=len(results),model_calls=len(calls),automatic_pass=sum(r['auto_passed'] for r in results),semantic_review='pending',seal_verified=all(hashlib.sha256((out/n).read_bytes()).hexdigest()==h for n,h in seal['files'].items())))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['prepare','run']);parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--cases',type=Path,default=CASES,help='Optional separately labelled representative set; original 30-case file stays unchanged.')
    parser.add_argument('--ids', nargs='+', help='Prepare only these case IDs, preserving source labels and order.')
    args=parser.parse_args()
    if args.ids and args.mode != 'prepare':
        parser.error('--ids is only valid during prepare. A sealed run cannot change its questions.')
    if args.mode=='prepare':prepare(args.out.resolve(),args.cases.resolve(),args.ids)
    else:run(args.out.resolve())
