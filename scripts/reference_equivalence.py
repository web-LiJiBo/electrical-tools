"""Additional, case-scoped source checks. Never change the frozen strict score."""
import json
from pathlib import Path

POLICY = Path(__file__).resolve().parents[1] / 'tests/data/reference_equivalence.json'


def reference_check(case, data, policy):
    rules = [entry for entry in policy['groups'] if entry['question'] == case['question']
             and entry['case'] == case['id'].split('-')[0]]
    if len(rules) != 1:
        return None
    required = rules[0]['required']
    if not required or sorted(row['reference'] for row in required) != sorted(case['expected'].get('references', [])):
        return None
    advice = data.get('advice') or {}
    adopted = set(advice.get('rule_ids', []))
    sources = {row['rule_id']: row.get('source_text') or '' for row in advice.get('sources', [])}
    matched = []
    for group in required:
        def same(row):
            return row.get('device_id') == group['device_id'] and row.get('action') == group['action']
        assessments = [a for a in advice.get('operation_assessments', []) if same(a)]
        proposals = [a for a in advice.get('instructions', []) if same(a)]
        ids = set()
        if (len(assessments) == 1 and assessments[0].get('supported') is group['supported']
                and len(proposals) == int(group['supported'])):
            ids = adopted.intersection(assessments[0].get('rule_ids', []), group['alternatives'])
            if proposals:
                ids.intersection_update(proposals[0]['rule_ids'])
        matched.append(sorted(k for k in ids if group['excerpt'] in sources.get(k, '')))
    return dict(groups=matched, passed=all(matched))


def additional_score(case, row, policy):
    checks = row.get('checks') or {}
    result = reference_check(case, (row.get('response') or {}).get('data') or {}, policy)
    if result is None or 'reference_found' not in checks:
        return None
    other = {k:v for k,v in checks.items() if k != 'reference_found'}
    required = {'real_api','generated_exactly','physical_state_unchanged','no_execution',
                'all_generated_packets_valid','output_completed','no_hidden_commands','review_budget'}
    if case['expected'].get('diagnostic_devices'):
        required.add('refused_item_retained')
    passed = required <= other.keys() and all(other.values()) and result['passed']
    return dict(strict=row['auto_passed'], equivalent=passed, references=result)


def score_folder(folder):
    policy = json.loads((folder/'reference_policy.json' if (folder/'reference_policy.json').exists()
                         else POLICY).read_bytes())
    cases = {c['id']:c for c in json.loads((folder/'frozen_cases.json').read_bytes())['cases']}
    results = []
    # Read per-question records once, without duplicating the whole results archive.
    for file in sorted(folder.glob('*.json')):
        key = file.stem.split('-')[0]
        if key not in cases:
            continue
        case = cases[key]
        row = json.loads(file.read_bytes())
        if file.stem != row.get('id'):
            raise ValueError('file name differs from case identifier')
        if row.get('question') != case['question']:
            raise ValueError('question differs from frozen case')
        result = additional_score(case, row, policy)
        if result is not None:
            results.append(dict(id=row['id'], **result))
    return results


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    print(json.dumps(score_folder(parser.parse_args().folder), ensure_ascii=False, indent=2))
