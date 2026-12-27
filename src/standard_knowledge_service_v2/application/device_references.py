"""Resolve references through catalog relations, never by nearest device names."""
import re


def question_aliases(query, devices):
    """Short numbered forms require an earlier, explicit member of the same family."""
    from ..decomposition.evidence import catalog_spans, device_name_key, reference_text

    text = reference_text(query)
    spans = catalog_spans(text, devices)
    if not spans or len(devices) < 2:
        return {}
    by_id = {d['device_id']: d for d in devices}

    def base(d):
        return re.sub(r'[（(](?:IEC61850|Modbus)[）)]$', '', d.get('display_name', ''), flags=re.I)

    # Group numbered siblings by registered type, scene and full name stem.
    families = {}
    for d in devices:
        for label in [d.get('display_name', ''), *d.get('aliases', [])]:
            match = re.fullmatch(r'([\u4e00-\u9fff]+?)(\d+)', device_name_key(label))
            if match:
                stem, ordinal = match.groups()
                family = d['device_type'], d.get('business_scenario') or d.get('scenario'), stem
                families.setdefault(family, {}).setdefault(ordinal, set()).add(d['device_id'])

    choices = {}
    for (_, _, stem), members in families.items():
        family_ids = set().union(*members.values())
        ends = [end for key, _, end in spans if key in family_ids]
        if not ends or len(members) < 2:
            continue
        for offset in range(1, len(stem)):
            noun = stem[offset:]
            if noun not in text:
                continue
            for number, ids in members.items():
                for token in (noun + number, number + noun):
                    if len(noun) == 1 and (token != number + noun or number + '号' + noun not in query):
                        continue
                    start = text.find(token, min(ends))
                    if start < 0 or any(left <= start < right for _, left, right in spans):
                        continue
                    if re.match(r'[a-z0-9.-]', text[start+len(token):]):
                        continue
                    if not re.search(r'(?:[，,、。；;：:和与及给对]|启动|停止|检查|查询|查看|核对|查|看|开启|关闭)(?:一下|下)?$', text[:start]):
                        continue
                    if any(other not in family_ids and base(by_id[other]).rstrip('0123456789').endswith(noun)
                           for other, _, _ in spans):
                        continue
                    choices.setdefault(token, set()).update(ids)

    # Protocol-labelled pairs can be referred to by their common noun.
    for match in re.finditer(r'另一[条台个座]', text):
        for key, _, end in spans:
            noun = base(by_id[key])
            if end > match.start() or not noun or not text.startswith(noun, match.end()):
                continue
            pool = {d['device_id'] for d in devices if base(d) == noun}
            if (len(pool) == 2 and len({k for k, _, _ in spans} & pool) == 1
                    and len({by_id[k]['device_type'] for k in pool}) == 1
                    and len({by_id[k].get('business_scenario') or by_id[k].get('scenario') for k in pool}) == 1):
                choices.setdefault(match[0] + noun, set()).update(pool - {key})
    aliases = {}
    for token, ids in choices.items():
        if len(ids) == 1:
            aliases.setdefault(next(iter(ids)), []).append(token)
    return aliases


def with_question_aliases(devices, plan):
    aliases = getattr(plan, 'question_aliases', {})
    if not aliases:
        return devices
    return [{**d, 'aliases': list(dict.fromkeys([*d.get('aliases', []), *aliases[d['device_id']]]))}
            if d['device_id'] in aliases else d for d in devices]



def reference_candidates(target, previous, devices, profile, roles):
    known = {device['device_id']: device for device in devices}
    candidates = {previous} if isinstance(previous, str) else set(previous or ())
    candidates &= known.keys()
    requested = {role for role, pattern in roles.items() if re.search(pattern, target)}
    if len(requested) != 1:
        return candidates
    role = next(iter(requested))
    groups = profile.get('groups', {})
    groups = groups.values() if isinstance(groups, dict) else groups
    expanded = {key for key in candidates if known[key]['device_type'] == role}
    for group in groups:
        if group.get('transformer') in candidates and group.get(role) in known:
            expanded.add(group[role])
    if re.search(r'另(?:一)?台|另一个', target) and len(expanded) == 1:
        pool = {key for key, device in known.items() if device['device_type'] == role}
        # The complement is meaningful only when the active scene has two candidates.
        return pool - expanded if len(pool) == 2 else set()
    return expanded
