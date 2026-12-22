"""Bind quoted state requirements to explicit user operations, never infer a new target."""
from copy import deepcopy


def effect_matches(template, required):
    if not isinstance(required, dict) or set(required) != {'field', 'value'}:
        return False
    section, _, field = str(required['field']).partition('.')
    effects = (template.get('simulation_effects') or {}).get(section, {})
    value = required['value']
    return (section in ('state', 'runtime_facts') and bool(field) and isinstance(effects, dict)
            and field in effects and type(value) in (bool, int, float, str)
            and type(value) is type(effects[field]) and value == effects[field])


def state_targets(operations, profiles, groups):
    """Expose candidate fields separately from desired values and effects."""
    targets = []
    for index, op in enumerate(operations):
        key = op.get('device_id')
        profile = profiles.get(key, {})
        template = profile.get('actions', {}).get(op.get('action'), {})
        if not template or op.get('negated') or op.get('clarification') or template.get('parameter'):
            continue
        fields = [section + '.' + name for section, values in (template.get('simulation_effects') or {}).items()
                  if section in ('state','runtime_facts') and isinstance(values, dict)
                  for name, value in values.items() if type(value) in (bool, int, float, str)]
        if fields:
            targets.append(dict(index=index, device_id=key, target=op.get('target_text'), owner=op.get('owner_id'),
                                fields=fields, catalog_groups=[
                                    {'role': role, 'transformer': group.get('transformer')}
                                    for group in groups for role, member in group.items() if member == key]))
    return targets


def bind_state_requirements(raw, packet, profiles):
    """Only program-generated operation metadata may supply a missing draft."""
    claims = raw.pop('state_requirements', [])
    if not claims or not packet.get('instruction_requested') or raw.get('answer_supported') is not True:
        return []
    if not isinstance(claims, list) or len(claims) > 32:
        raise ValueError('invalid state requirements')
    operations = packet['understanding']['operations']
    targets = {t['index']: t for t in packet.get('state_targets', [])}
    items = raw.get('instructions')
    assessments = raw.get('operation_assessments')
    if not isinstance(items, list) or not isinstance(assessments, list):
        raise ValueError('operation assessment schema')
    diagnostics = []
    for index, target in targets.items():
        rows = [c for c in claims if isinstance(c, dict) and type(c.get('index')) is int and c['index']==index]
        if not rows:
            continue
        op = operations[index]
        key, action = op['device_id'], op['action']
        pair = (key, action)
        def same(row):
            return isinstance(row, dict) and (row.get('device_id'), row.get('action')) == pair
        if sum(map(same, operations)) != 1:
            continue
        # Never let a parallel model draft bypass a contradictory state claim.
        items[:] = [item for item in items if not same(item)]
        related = [a for a in assessments if same(a)]
        if any(a.get('supported') is not True for a in related):
            continue
        profile = profiles[key]
        required = {k: rows[0].get(k) for k in ('field','value')}
        matches = [name for name, template in profile['actions'].items() if effect_matches(template, required)]
        ids = list(dict.fromkeys(c.get('rule_id') for c in rows))
        supports = raw.get('support_assessments', [])
        allowed = {s['rule_id'] for s in supports if s.get('supports_answer') is True
                   and s.get('support_kind') == 'required_state'}
        excluded = {s['rule_id'] for s in raw.get('scope_assessments', []) if s.get('applicability') == 'not_applicable'}
        if (not ids or not set(ids) <= (allowed & set(raw.get('rule_ids', []))) - excluded
                or any(c.get('device_id') != key or c.get('applicable') is not True
                       or c.get('field') != required['field'] or type(c.get('value')) is not type(required['value'])
                       or c.get('value') != required['value'] for c in rows)
                or required['field'] not in target['fields'] or action not in matches
                or op.get('parameters') or op.get('negated') or op.get('clarification')):
            diagnostics.append(dict(device_id=key, action=action, status='unconfirmed'))
            continue
        if related and (len(related)!=1 or not set(ids) <= set(related[0].get('rule_ids', []))):
            continue
        reason = '所引条款要求的状态与用户指定动作的模拟效果一致，仅预览该设备，不代表整组达标或现场许可。'
        metadata = {k: deepcopy(op[k]) for k in ('target_text','owner_id','source_text','parameter_evidence',
                                                  'condition_evidence','conditions','order','order_evidence')}
        if related:
            if related[0].get('order') != op['order']:
                continue
            metadata['source_text'] = related[0]['source_text']
        else:
            assessments.append(dict(device_id=key, action=action, source_text=op['source_text'],
                                    order=op['order'], supported=True, reason=reason, rule_ids=ids))
        quotes = [dict(rule_id=c['rule_id'], quote=c.get('quote')) for c in rows]
        items.append(dict(device_id=key, action=action, parameters={}, operation=metadata, rule_ids=ids,
                          text=f"{profile.get('display_name', key)}：{profile['actions'][action].get('display_name', action)}（模拟预览）",
                          support=dict(required_state=required, reason=reason, quotes=quotes)))
        diagnostics.append(dict(device_id=key, action=action, status='matched', required_state=required, rule_ids=ids))
    return diagnostics
