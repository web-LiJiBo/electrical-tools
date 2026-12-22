"""Balance independent operation sources without changing match scores or selection."""
import re
from dataclasses import replace

from .advice_outcomes import independent
from .simulation_query import ACTION_NAMES


def task_sources(retriever, request, operations):
    if not 2 <= len(operations) <= 8 or not independent(operations):
        return []
    parsed = request.parsed_json
    groups = {}
    for index, op in enumerate(operations):
        text = (op.get('source_text') or '').strip()
        if not text or text not in request.clause_text or op.get('negated'):
            continue
        groups.setdefault(text, []).append(index)
    if len(groups) < 2:
        return []
    results = []
    for text, indices in groups.items():
        # Keep explicit filters. Whole-question scenario and numeric constraints
        # can describe a different device, so do not carry them into the focus.
        local = {k: v for k, v in parsed.items() if k.startswith('requested_') or k == 'standard_refs'}
        entities = [e for e in parsed.get('entities', []) if isinstance(e, dict)
                    and e.get('name') and e['name'] in text]
        terms = [t for t in parsed.get('retrieval_terms') or parsed.get('keywords', [])
                 if isinstance(t, str) and t and t in text]
        # A device name alone also matches generic definitions. Include the
        # requested function as a concept, retaining the user's original scope.
        labels = list(dict.fromkeys(ACTION_NAMES[operations[i]['action']] for i in indices
                                    if operations[i].get('action') in ACTION_NAMES))
        if labels:
            entities = [dict(name=label, type='动作') for label in labels]
        terms.extend(labels)
        local.update(intent='search', entities=entities, actions=[], constraints=[],
                     retrieval_terms=list(dict.fromkeys(filter(None, terms))))
        hits = retriever.match(replace(request, clause_text=text, parsed_json=local))
        results.append(dict(operation_indices=indices, rule_ids=[hit.rule.rule_id for hit in hits.rules]))
    return results


def balanced_ids(groups, general):
    """Give each task a turn for a fresh candidate, then one to the shared pool."""
    pools = [iter(group['rule_ids']) for group in groups] + [iter(general)]
    seen = set()
    while pools:
        active = []
        for pool in pools:
            for rid in pool:
                if rid not in seen:
                    seen.add(rid)
                    yield rid
                    active.append(pool)
                    break
        pools = active


def _pairs(text):
    """Distinct adjacent letters within words; numbers alone do not establish relevance."""
    return {word[i:i+2] for word in re.findall(r'[一-鿿A-Za-z]+', text.casefold())
            for i in range(len(word) - 1)}


def prioritize_shared(ordered, groups, operations, general, limit):
    """Protect each pool's leaders and one strong whole-query result per task.

    Only break the round-robin cutoff. Never infer authorization from word overlap.
    """
    if len(ordered) <= limit or not groups or not operations:
        return ordered
    visible = set(ordered[:limit])
    eligible = set(ordered)
    shared = {rid: (body, _pairs(body)) for rid, body in general.items() if rid in eligible and body}
    protected = set(ordered[:len(groups) + 1])
    protected.update(next((rid for rid in group['rule_ids'] if rid in eligible), None) for group in groups)
    promote = []
    for group in groups:
        scores = {}
        for index in group['operation_indices']:
            op = operations[index]
            label = ACTION_NAMES.get(op.get('action'))
            if not label:
                continue
            terms = _pairs(op['source_text']) - _pairs(label)
            for rid, (body, words) in shared.items():
                if label not in body:
                    continue
                overlap = len(terms & words)
                if overlap >= 2:
                    # Prefer coverage, then the more focused passage. Ties retain search order.
                    scores[rid] = max(scores.get(rid, (0, 0)), (overlap, -len(body)))
        if scores:
            best = max(scores, key=scores.get)
            if best not in visible and best not in protected:
                promote.append(best)
            protected.add(best)
    if not promote:
        return ordered
    slots = [i for i in reversed(range(limit)) if ordered[i] not in protected]
    result = ordered.copy()
    for rid, slot in zip(promote, slots):
        index = ordered.index(rid)
        result[slot], result[index] = rid, result[slot]
    return result
