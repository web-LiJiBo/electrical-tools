"""Literal collective references, checked against the visible catalog only."""
import re

from ..decomposition.evidence import CHINESE, catalog_spans, device_name_key, number_text, reference_text


_NUM = r'[0-9' + CHINESE + r']+'
_JOIN = r'(?:以及|和|与|及|、)'


def _labels(device):
    result = {reference_text(device.get('device_type_name', '')), device.get('device_type', '')}
    for value in [device.get('display_name', ''), *device.get('aliases', [])]:
        value = re.sub(r'[（(](?:IEC61850|Modbus)[）)]$', '', value, flags=re.I)
        value = re.sub(r'\d+$', '', device_name_key(value))
        result.add(value)
        result.add(value.removeprefix('模拟'))
    return {s for s in result if len(s) > 1 and not s.startswith('sim-')}


def catalog_group_evidence(query, devices, profile, *, role_names=None):
    """Map collective spans to members; None means a stated group is unresolved."""
    text = reference_text(query)
    pools, labels, registered_types, literal_names, label_members = {}, {}, {}, {}, {}
    for d in devices:
        kind = d['device_type']
        pools.setdefault(kind, set()).add(d['device_id'])
        names = _labels(d)
        labels.setdefault(kind, set()).update(names)
        for name in names:
            label_members.setdefault((kind,name),set()).add(d['device_id'])
        registered_types.setdefault(kind,set()).update({reference_text(d.get('device_type_name','')),kind})
        for name in [d.get('display_name',''),*d.get('aliases',[])]:
            if name:literal_names.setdefault(reference_text(name),set()).add(d['device_id'])
    candidates = {}
    def record(span, members):
        candidates.setdefault(span, []).append(frozenset(members) if members else None)
    for kind, names in labels.items():
        patterns = [re.escape(s) for s in sorted(names, key=len, reverse=True)]
        if kind in (role_names or {}):
            patterns.append(role_names[kind])
        noun = '(?:' + '|'.join(patterns) + ')'
        for m in re.finditer(r'(?:(?P<count>' + _NUM + r')台|(?:所有|全部))(?P<noun>' + noun + r')(?![a-z0-9])', text):
            if m.start() and text[m.start()-1] in '这那某选':
                continue
            generic = (m['noun'] in registered_types[kind]
                       or re.fullmatch((role_names or {}).get(kind,r'(?!)'),m['noun']) is not None)
            scope = (pools[kind] if generic else pools[kind] & literal_names[m['noun']]
                     if m['noun'] in literal_names else label_members.get((kind,m['noun']),set()))
            count = int(number_text(m['count'])) if m['count'] else len(scope)
            record(m.span(), scope if count >= 1 and count == len(scope) else None)
    owners = [d for d in devices if d['device_type'] == 'transformer']
    owner_names = {}
    for d in owners:
        for alias in [d.get('display_name', ''), *d.get('aliases', [])]:
            m = re.fullmatch(r'([\u4e00-\u9fff]+?)(\d+)', device_name_key(alias))
            if m:
                owner_names.setdefault(m[1], {}).setdefault(int(m[2]), set()).add(d['device_id'])
    groups = profile.get('groups', {})
    groups = list(groups.values()) if isinstance(groups, dict) else groups
    for name, numbers in owner_names.items():
        suffix_numbers = _NUM + '(?:' + _JOIN + '(?:' + re.escape(name) + ')?' + _NUM + ')+'
        patterns = [r'(?P<nums>' + _NUM + '(?:' + _JOIN + _NUM + ')+)' + re.escape(name),
                    re.escape(name) + r'(?P<nums>' + suffix_numbers + ')']
        for pattern in patterns:
            for m in re.finditer(pattern, text):
                ordinals = [int(number_text(s)) for s in re.split(_JOIN, m['nums'].replace(name, ''))]
                identified = [numbers.get(n, set()) for n in ordinals]
                for kind, role_pattern in (role_names or {}).items():
                    tail = re.match(r'的?(?:各自的?|分别的?)?(?:' + role_pattern + r')(?![a-z0-9])', text[m.end():])
                    if not tail:
                        continue
                    members = set()
                    valid = len(set(ordinals)) >= 2 and all(len(s) == 1 for s in identified)
                    for ids in identified:
                        children = {g[kind] for g in groups if g.get('transformer') in ids and g.get(kind) in pools.get(kind, set())}
                        valid &= len(children) == 1
                        members.update(children)
                    record((m.start(), m.end()+tail.end()), members if valid else None)
    # A longer registered description owns its span; don't infer nested groups.
    result = {}
    for span, choices in candidates.items():
        if any(other[0] <= span[0] and span[1] <= other[1] and other != span for other in candidates):
            continue
        unique = set(choices)
        result[span] = next(iter(unique)) if len(unique) == 1 else None
    return result


def group_for_item(item, query, evidence, *, devices=None, profile=None, role_names=None):
    text, source, target = (reference_text(v) for v in (query, item.get('source_text',''), item.get('target_text','')))
    if not source or not target or source not in text:
        return None
    start = text.find(source)
    if target not in source:
        if devices is None:
            return None
        key = item.get('device_id','').upper()
        spans = catalog_spans(target, devices)
        direct = any(k==key and left==0 and right==len(target) for k,left,right in spans)
        owners = [d for d in devices if d['device_type']=='transformer']
        groups = (profile or {}).get('groups',{})
        groups = list(groups.values()) if isinstance(groups,dict) else groups
        shared = False
        for owner,left,right in catalog_spans(target,owners):
            if left or item.get('owner_id','').upper() not in ('',owner):
                continue
            for role,pattern in (role_names or {}).items():
                if re.fullmatch(r'的?(?:'+pattern+')',target[right:]):
                    shared |= any(g.get('transformer')==owner and g.get(role)==key for g in groups)
        if not (direct or shared):
            return None
        matches = {span:members for span,members in evidence.items() if members and key in members
                   and start <= span[0] and span[1] <= start+len(source)}
        return next(iter(matches.items())) if len(matches)==1 else None
    matches = [(start+m.start(), start+m.end()) for m in re.finditer(re.escape(target), source)]
    overlaps = {span:members for span,members in evidence.items()
                if any(span[0] < right and left < span[1] for left,right in matches)}
    if len(overlaps) != 1:
        return None
    span, members = next(iter(overlaps.items()))
    if members is None:
        raise ValueError('设备集合的台数、成员或主从归属未能唯一核实，请明确设备。')
    return span, members


def validate_group_evidence(items, query, devices, profile, *, role_names=None):
    evidence = catalog_group_evidence(query, devices, profile, role_names=role_names)
    used = {}
    for item in items:
        proof = group_for_item(item, query, evidence, devices=devices,profile=profile,role_names=role_names)
        if proof:
            span, members = proof
            if item.get('device_id', '').upper() not in members:
                raise ValueError('设备编号不属于原文明确的设备集合，请核对。')
            used[span] = members
    return used
