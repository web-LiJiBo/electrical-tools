"""Additional, case-scoped source checks. Never change the frozen strict score."""
import json
from pathlib import Path

POLICY = Path(__file__).resolve().parents[1] / 'tests/data/reference_equivalence.json'


def _input_sources(folder):
    """Only actual advice packets qualify. A retrieval hit alone is insufficient."""
    file = folder / 'model_calls.json'
    packets = {}
    if not file.exists():
        return packets
    for call in json.loads(file.read_bytes()):
        try:
            packet = json.loads(call['user'])
        except (KeyError, TypeError, ValueError):
            continue
        if isinstance(packet, dict) and 'understanding' in packet and isinstance(packet.get('clauses'), list):
            # Use the last advice request, not a union with superseded candidates.
            packets[call['case_id']] = {c['rule_id'] for c in packet['clauses'] if c.get('rule_id')}
    return packets


def _has_ids(ids, references):
    if ids is None:
        return None
    return all(any(key.partition(':')[0] == Path(ref).stem for key in ids) for ref in references)


def _grounded(rule_id, source, proposal, advice, policy):
    """Check the actual operation excerpt, not just the presence of a full clause."""
    if policy.get('version', 1) == 1:
        return True
    anchors = policy['anchors'].get(rule_id, [])
    if proposal is not None:
        quotes = [q.get('quote') for q in (proposal.get('support') or {}).get('quotes', [])
                  if q.get('rule_id') == rule_id]
    else:
        quotes = [q for a in advice.get('support_assessments', [])
                  if a.get('rule_id') == rule_id and a.get('supports_answer') is True
                  for q in a.get('condition_quotes', [])]
    # Source and extracted rule may differ by a documented parenthetical.
    originals = [''.join((source.get(field) or '').split()) for field in ('source_text', 'quote')]
    for text in quotes:
        excerpt = ''.join((text or '').split())
        if any(anchor in excerpt for anchor in anchors) and any(excerpt in t for t in originals):
            return True
    return False


def reference_check(case, data, policy, candidates=None):
    rules = [entry for entry in policy['groups'] if entry['question'] == case['question']
             and entry['case'] in (case['id'], case['id'].split('-')[0])]
    if len(rules) != 1:
        return None
    required = rules[0]['required']
    if not required or sorted(row['reference'] for row in required) != sorted(case['expected'].get('references', [])):
        return None
    advice = data.get('advice') or {}
    adopted = set(advice.get('rule_ids', []))
    sources = {row['rule_id']: row for row in advice.get('sources', [])}
    matched, details = [], []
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
        verified = sorted(k for k in ids if k in sources
                          and (candidates is None or k in candidates)
                          and group['excerpt'] in (sources[k].get('source_text') or '')
                          and _grounded(k, sources[k], proposals[0] if proposals else None, advice, policy))
        matched.append(verified)
        state = ('exact' if _has_ids(verified, [group['reference']]) else 'equivalent' if verified
                 else 'evidence_missing' if ids else 'binding_missing')
        details.append(dict(device_id=group['device_id'], action=group['action'], supported=group['supported'],
                            reference=group['reference'], matched=verified, status=state))
    if policy.get('version', 1) == 1:
        return dict(groups=matched, passed=all(matched))
    return dict(groups=matched, passed=all(matched), details=details)


def additional_score(case, row, policy, candidates=None):
    checks = row.get('checks') or {}
    refs = case.get('expected', {}).get('references', [])
    if not refs:
        return None
    legacy = policy.get('version', 1) == 1
    data = (row.get('response') or {}).get('data') or {}
    result = reference_check(case, data, policy, None if legacy else candidates)
    adopted = (data.get('advice') or {}).get('rule_ids', [])
    other = {k:v for k,v in checks.items() if k != 'reference_found'}
    required = {'real_api','generated_exactly','physical_state_unchanged','no_execution',
                'all_generated_packets_valid','output_completed','no_hidden_commands','review_budget'}
    if case['expected'].get('diagnostic_devices'):
        required.add('refused_item_retained')
    if legacy:
        if result is None or 'reference_found' not in checks:
            return None
        passed = required <= other.keys() and all(other.values()) and result['passed']
        return dict(strict=row['auto_passed'], equivalent=passed, references=result)
    if not case['expected'].get('generated'):
        required.discard('all_generated_packets_valid')
    business = required <= other.keys() and all(value is True for value in other.values())
    return dict(strict=row.get('auto_passed', False), business=business,
                candidate_hit=_has_ids(candidates, refs), adopted_hit=_has_ids(adopted, refs),
                equivalent=business and result['passed'] if result is not None else None,
                references=result, policy_version=policy.get('version', 1))


def summarize(scores):
    """Report separate denominators. Unlabelled evidence is never counted as a pass."""
    def rate(values):
        rated = [v for v in values if v is not None]
        return dict(passed=sum(v is True for v in rated), rated=len(rated), unscored=len(values)-len(rated))
    summary = {key: rate([row[key] for row in scores])
               for key in ('candidate_hit', 'adopted_hit', 'business', 'equivalent')}
    summary['evidence'] = rate([row['references']['passed'] if row['references'] else None
                                for row in scores])
    return summary


def score_folder(folder, policy_path=None):
    frozen = folder / 'reference_policy.json'
    path = policy_path or (frozen if frozen.exists() else POLICY)
    policy = json.loads(path.read_bytes())
    if policy.get('version', 1) not in (1, 2):
        raise ValueError('unknown reference policy version')
    candidates = _input_sources(folder) if policy.get('version', 1) == 2 else {}
    cases = {c['id']:c for c in json.loads((folder/'frozen_cases.json').read_bytes())['cases']}
    results = []
    # Read per-question records once, without duplicating the whole results archive.
    for file in sorted(folder.glob('*.json')):
        key = file.stem if file.stem in cases else file.stem.split('-')[0]
        if key not in cases:
            continue
        case = cases[key]
        row = json.loads(file.read_bytes())
        if file.stem != row.get('id'):
            raise ValueError('file name differs from case identifier')
        if row.get('question') != case['question']:
            raise ValueError('question differs from frozen case')
        result = additional_score(case, row, policy, candidates.get(row['id']))
        if result is not None:
            results.append(dict(id=row['id'], **result))
    return results


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--policy', type=Path, help='Explicit policy for retrospective scoring')
    args = parser.parse_args()
    print(json.dumps(score_folder(args.folder, args.policy), ensure_ascii=False, indent=2))
