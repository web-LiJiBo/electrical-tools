"""Validate one model-authored semantic plan, then create local previews only."""
from copy import deepcopy
import re

from .action_parameters import resolve_operation_parameters
from ..decomposition.evidence import reference_text, catalog_spans
from .action_request import action_request_restriction
from .simulation_access import simulation_runtime
from .request_controls import analysis_only_requested, control_source_text, request_controls_error


def _compact(value):
    return re.sub(r'\s+', '', str(value)).casefold()


def _diagnostic_condition(context, rows, scope, expression, devices, query):
    # A rejected independent operation remains in the review, not the executable plan.
    if not context or not context.get('unsupported_operations') or not isinstance(scope, str) or not scope:
        return False
    label = reference_text(scope)
    ids = {key for key, start, end in catalog_spans(scope, devices)
           if start == 0 and end == len(label)}
    if len(ids) != 1 or any(row['device_id'] in ids for row in rows):
        return False
    from .advice_outcomes import independent
    review = context.get('review_operations') or []
    if not independent(review):
        return False
    for op in review:
        if op.get('review_role') != 'diagnostic_only' or op.get('device_id') not in ids:
            continue
        for evidence in op.get('condition_evidence') or []:
            text = evidence.get('source_text') or ''
            if (text and text in query and label in reference_text(text)
                    and _compact(evidence.get('expression')) == _compact(expression)
                    and evidence.get('expression') in (op.get('conditions') or [])):
                return True
    return False


def catalog_context(pipeline, request):
    """Identity and capabilities only: model understanding never reads live state."""
    runtime = simulation_runtime(pipeline)
    catalog = runtime.catalog
    scene = catalog.scenarios.get(request.parameters.get('simulation_scenario_id'), {})
    ids = scene.get('device_ids', list(catalog.devices))
    if request.parameters.get('simulation_session_id'):
        from .simulation_access import view_snapshot
        snapshot = view_snapshot(pipeline, request, runtime.snapshot(request.parameters['simulation_session_id']))
        scene = catalog.scenarios.get(snapshot.get('scenario_id'), {})
        ids = [row['device_id'] for row in snapshot['devices']]
    ownership = []
    for profile in catalog.scenarios.values():
        groups = profile.get('groups', {})
        for group in groups.values() if isinstance(groups, dict) else groups:
            for role, device_id in group.items():
                link = {'owner_id': group.get('transformer', ''), 'device_id': device_id, 'role': role}
                if role != 'transformer' and device_id in ids and link not in ownership:
                    ownership.append(link)
    from ..instruction_engine.simulation_inputs import fact_schema
    devices = [catalog.devices[key] for key in ids]
    history = next((message.get('content', '') for message in reversed(request.conversation_context)
                    if message.get('role') == 'user'), '')
    mentioned = _explicit_targets(history, devices, scene) if history else set()
    pools = {}
    for device in devices:
        pools.setdefault(device['device_type'], set()).add(device['device_id'])
    alternatives = [{'device_type': kind, 'previous_device_id': next(iter(pool & mentioned)),
                     'other_device_id': next(iter(pool - mentioned))}
                    for kind, pool in pools.items() if len(pool) == 2 and len(pool & mentioned) == 1]
    from .target_groups import catalog_group_evidence
    collective = catalog_group_evidence(request.query, devices, scene, role_names=_ROLES)
    return {'collective_references': [{'reference_text': reference_text(request.query)[left:right],
                 'device_ids': sorted(members), 'verified_by': 'visible_catalog_membership'}
                for (left,right),members in collective.items() if members],
            'reference_context': {'source_text': history, 'mentioned_device_ids': sorted(mentioned),
                                 'unique_alternatives': alternatives},
            'business_parameters': {'action_parameters': deepcopy(request.parameters.get('action_parameters', {}))},
            'devices': [{key: deepcopy(device.get(key, '')) for key in
            ('device_id', 'display_name', 'device_type', 'device_type_name', 'aliases', 'business_scenario', 'protocol')}
            | {'actions': {action: {key: deepcopy(template.get(key)) for key in
                ('display_name', 'parameter', 'parameter_label', 'parameter_type', 'unit', 'minimum', 'maximum',
                 'value_source', 'value', 'result_field', 'unit_definitions', 'simulation_effects', 'condition', 'constraints')}
                for action, template in device.get('actions', {}).items()},
               'fact_fields': sorted(set(device.get('initial_state', {})) | set(device.get('runtime_facts', {}))),
               'fact_schema': fact_schema(device),
               'fact_units': deepcopy(device.get('fact_units', {}))}
            for device_id in ids for device in [catalog.devices[device_id]]], 'ownership': ownership}


def _mention_spans(text, devices):
    return catalog_spans(text, devices)


def _mentions(text, devices, *, nested=False):
    return {key for key, _, _ in catalog_spans(text, devices, nested=nested)}


_ROLES = {'cooling_fan': r'风机|风扇', 'oil_pump': r'(?:冷却)?油泵', 'tap_changer': r'调压|档位',
          'breaker': r'断路器', 'disconnector': r'隔离开关', 'earthing_switch': r'接地开关',
          'inverter': r'逆变器', 'battery_pcs': r'储能(?:变流器)?'}


_ACCESSORY_NAMES = {**_ROLES, 'cooling_fan': r'(?:冷却)?(?:风机|风扇)',
                    'tap_changer': r'(?:有载)?调压装置'}


def _accessory_roles(text, patterns, *, literals=None):
    """Read a consecutive noun list, without crossing another owner or action."""
    prefix = re.match(r'的?(?:(?:那|这|该)台|各自的?|分别的?)?', text)
    tail = text[prefix.end():]
    roles = set()
    while True:
        matches = [(kind, match) for kind, pattern in patterns.items()
                   if (match := re.match('(?:' + pattern + ')', tail))]
        if not matches:
            return roles
        kind, match = max(matches, key=lambda pair: pair[1].end())
        if literals is not None:
            # A numbered child must be bound by its own explicit identity.
            if re.match(r'(?:#?\d|[一二三四五六七八九十]+号|[(（])', tail[match.end():]):
                return roles
            literals.add((kind, match.group()))
        roles.add(kind)
        tail = tail[match.end():]
        join = re.match(r'(?:以及|和|与|及|、)(?:其|它的)?', tail)
        if not join:
            return roles
        tail = tail[join.end():]


def _explicit_targets(query, devices, profile, *, require_ownership=False):
    """Check explicit identities per occurrence without choosing model targets."""
    text = reference_text(query)
    spans = sorted(_mention_spans(query, devices), key=lambda span: span[1:])
    owners = {device['device_id'] for device in devices if device['device_type'] == 'transformer'}
    groups = profile.get('groups', {})
    groups = list(groups.values()) if isinstance(groups, dict) else groups
    roles = _ACCESSORY_NAMES
    from .target_groups import catalog_group_evidence
    collective = catalog_group_evidence(query, devices, profile, role_names=_ROLES)
    required = set()
    for key, start, end in spans:
        if key not in owners:
            required.add(key)
            continue
        if any(members and key not in members and left <= start and end <= right
               for (left, right), members in collective.items()):
            continue  # The owner describes the collective accessories here.
        # Coordinated owners can share the accessory suffix. Follow only
        # consecutive, explicitly named catalog owners joined by conjunctions.
        suffix, coordinated_owners = end, {key}
        for other, left, right in spans:
            if left < suffix:
                continue
            if (other in owners and other not in coordinated_owners
                    and re.fullmatch(r'和|与|及|、|以及', text[suffix:left])):
                suffix = right
                coordinated_owners.add(other)
            else:
                break
        possessive = _accessory_roles(text[suffix:], roles)
        coordinated = {role for role, pattern in roles.items()
            if re.match(r'(?:以及|和|与|及|、)(?:其|它的)(?:' + pattern + ')', text[end:])}
        if not possessive:
            required.add(key)
        for role in possessive | coordinated:
            children = {group[role] for group in groups
                        if group.get('transformer') == key and group.get(role)}
            if require_ownership and not children:
                raise ValueError('设备归属关系未登记，请明确附属设备编号')
            required.update(children)
    for members in collective.values():
        if members:
            required.update(members)
    return required


def _accessory_reference_members(target, source, devices, profile):
    """Prove the members of one owner/accessory phrase before sharing its span."""
    owners = [d for d in devices if d['device_type'] == 'transformer']
    named_owners = _mentions(target, owners, nested=True)
    if len(named_owners) != 1:
        return set()
    groups = profile.get('groups', {})
    groups = list(groups.values()) if isinstance(groups, dict) else groups
    children = {value for group in groups if group.get('transformer') in named_owners
                for role, value in group.items() if role != 'transformer'}
    targets = _explicit_targets(target, devices, profile)
    return targets if len(targets) > 1 and targets <= children and targets <= _explicit_targets(source, devices, profile) else set()


def _shared_accessory_target(item, source, devices, profile):
    """Prove a missing span using one coordinated owner/accessory phrase."""
    owners = [d for d in devices if d['device_type'] == 'transformer']
    target = reference_text(item['target_text'])
    owner = item.get('owner_id', '').upper()
    key = item.get('device_id', '').upper()
    targets = catalog_spans(target, owners)
    if len(targets) != 1:
        return False
    parent, start, end = next(iter(targets))
    if start or (owner and parent != owner):
        return False
    name = target[end:].removeprefix('的')
    groups = profile.get('groups', {})
    groups = list(groups.values()) if isinstance(groups, dict) else groups
    text = reference_text(source)
    spans = sorted(catalog_spans(source, owners), key=lambda s: s[1:])
    for index, (candidate, left, right) in enumerate(spans):
        if candidate != parent or text[left:right] != target[:end]:
            continue
        suffix = right
        for _, begin, finish in spans[index + 1:]:
            if not re.fullmatch(r'和|与|及|、|以及', text[suffix:begin]):
                break
            suffix = finish
        literals = set()
        roles = _accessory_roles(text[suffix:], _ACCESSORY_NAMES, literals=literals)
        previous_owner = index > 0 and re.fullmatch(
            r'和|与|及|、|以及', text[spans[index-1][2]:left])
        if suffix == right and not previous_owner and len(roles) < 2:
            continue
        for role, literal in literals:
            if literal != name:
                continue
            children = {g[role] for g in groups if g.get('transformer') == parent and g.get(role)}
            if children == {key} and any(d['device_id'] == key and d['device_type'] == role for d in devices):
                return True
    return False


def _protocol_reference(target, query, devices):
    """Resolve a shared type only within one sentence and the visible catalog."""
    from .model_catalog import _base
    label = reference_text(target)
    match = re.fullmatch(r'\(?(iec61850|modbus)\)?(?:的)?(?:那|这)(?:一|1)?(?:台|条|个|套|路)', label)
    if not match:
        return None
    question = reference_text(query)
    if question.count(label) != 1:
        return set()
    prefix = re.split(r'[。！？!?\n]', question.split(label)[0])[-1]
    names = {}
    for device in devices:
        for name in [device.get('display_name'), device.get('device_type_name'), *(device.get('aliases') or [])]:
            if name and len(base := _base(name)) >= 2 and base in prefix:
                names.setdefault(base, set()).add(device['device_type'])
    # Ignore nested names only at the same occurrence, never elsewhere.
    kinds = set()
    spans = [(m.start(), m.end(), base) for base in names for m in re.finditer(re.escape(base), prefix)]
    for left, right, base in spans:
        if not any(i <= left and right <= j and outer != base for i,j,outer in spans):
            kinds.update(names[base])
    if len(kinds) != 1:
        return set()
    protocol = match[1]
    return {d['device_id'] for d in devices if d['device_type'] in kinds and
            (str(d.get('protocol') or '').casefold() == protocol if d.get('protocol') else
             reference_text(d['display_name']).endswith(('('+protocol+')', '·'+protocol)))}


def bind_target(item, query, devices, profile, *, previous=None, conversation_context=()):
    """Reject invented evidence, unknown IDs, and contradicted owner/child pairs."""
    if item.get('clarification'):
        return '', item['clarification']
    source, target = item.get('source_text', ''), item.get('target_text', '')
    if not source or _compact(source) not in _compact(query):
        return '', '模型提供的原文证据未出现在本次问题中，请重新明确请求。'
    from .target_groups import validate_group_evidence
    try:
        collective = bool(validate_group_evidence([item], query, devices, profile, role_names=_ROLES))
    except ValueError as exc:
        return '', str(exc)
    # A source span can include an earlier explicit target in the same request;
    # it cannot choose among multiple devices or rewrite the original wording.
    if (reference_text(target) in reference_text(query)
            and _explicit_targets(query, devices, profile) == {item.get('device_id', '').upper()}):
        source = query
    if not target or (reference_text(target) not in reference_text(source)
            and not collective and not _shared_accessory_target(item, source, devices, profile)):
        return '', '设备目标缺少对应原文证据，请明确设备。'
    key = item.get('device_id', '').upper()
    by_id = {device['device_id']: device for device in devices}
    if key not in by_id:
        return '', '当前场景未登记所请求的设备，请核对编号或名称。'
    device = by_id[key]
    mentioned = _mentions(target, devices)
    owner = item.get('owner_id', '').upper()
    owners = {d['device_id'] for d in devices if d['device_type'] == 'transformer'}
    stated_owners = mentioned & owners
    if owner and owner not in owners:
        return '', '设备所属关系没有对应原文或目录依据，请明确目标。'
    if len(stated_owners) == 1 and not collective:
        stated_owner = next(iter(stated_owners))
        if owner and owner != stated_owner:
            return '', '设备所属关系与原文不一致，请明确目标。'
        owner = stated_owner if device['device_type'] != 'transformer' else owner
    groups = profile.get('groups', {})
    groups = list(groups.values()) if isinstance(groups, dict) else groups
    if owner and device['device_type'] != 'transformer':
        if not any(group.get('transformer') == owner and group.get(device['device_type']) == key for group in groups):
            return '', '设备编号与所属主设备相矛盾，请明确要操作哪台设备。'
    if collective:
        return key, ''
    same_type = {value for value in mentioned if by_id[value]['device_type'] == device['device_type']}
    if same_type and key not in same_type:
        return '', '原文设备名称与识别编号不一致，请明确目标。'
    owner_grounded = (device['device_type'] != 'transformer' and owner
                      and (_mentions(source, devices, nested=True) & owners) == {owner})
    if len(same_type) > 1 and not owner_grounded:
        return '', '原文存在多个同名候选设备，请使用完整名称或唯一编号。'
    role = next((kind for kind, pattern in _ROLES.items() if re.search(pattern, target)), None)
    if key in _accessory_reference_members(target, source, devices, profile):
        role = device['device_type']
    if role is None and owner and 'action' not in item:
        source_roles = {kind for kind, pattern in _ROLES.items() if re.search(pattern, source)}
        if len(source_roles) == 1:
            role = next(iter(source_roles))
    if device['device_type'] == 'transformer' and role:
        return '', '原文请求附属设备，但识别为主设备，请明确所属设备。'
    direct_relation = (owner and role == device['device_type']
                       and owner in _mentions(source, devices, nested=True))
    if not mentioned and not direct_relation:
        matches = _protocol_reference(target, query, devices)
        if matches is not None:
            return (key, '') if matches == {key} else ('', '请明确该协议对应的设备名称或编号。')
    if key not in mentioned and not direct_relation:
        referenced = role is not None or re.search(r'其|它|该(?:设备|冷却风机|风机|油泵|断路器|开关|装置)|刚才|另(?:一)?台|另一个', target)
        contextual = set()
        if referenced:
            for message in reversed(conversation_context):
                if message.get('role') == 'user':
                    contextual = _mentions(message.get('content', ''), devices)
                    context_roles = {kind for kind, pattern in _ROLES.items() if re.search(pattern, message.get('content', ''))}
                    if context_roles:
                        contextual = {value for value in contextual if by_id[value]['device_type'] in context_roles}
                        if not contextual:
                            groups = profile.get('groups', {})
                            for group in groups.values() if isinstance(groups, dict) else groups:
                                if group.get('transformer') in _mentions(message.get('content', ''), devices):
                                    contextual.update(group[kind] for kind in context_roles if kind in group)
                    # Resolve an explicit owner/accessory reference through the
                    # same catalog relation, without consulting live state.
                    if contextual:
                        break
        from .device_references import reference_candidates
        preceding = (reference_candidates(target, previous, devices, profile, _ROLES)
                     if previous is not None else None)
        contextual = reference_candidates(target, contextual, devices, profile, _ROLES)
        current = set()
        if referenced:
            question, fragment, label = reference_text(query), reference_text(source), reference_text(target)
            start = question.find(fragment)
            if start >= 0:
                for match in re.finditer(re.escape(label), fragment):
                    candidates = _explicit_targets(question[:start + match.start()], devices, profile)
                    current.update(reference_candidates(target, candidates, devices, profile, _ROLES))
        # A current-sentence reference takes precedence over older messages.
        # More than one preceding target remains ambiguous, even when history
        # happens to mention the model's selected device.
        stated = _mentions(source, devices)
        resolved = (current == {key} if current else stated == {key} or
                    (preceding == {key} if preceding is not None else contextual == {key}))
        implicit = (_explicit_targets(query, devices, profile) == {key}
                    and _mentions(source, devices) == {key})
        if not (referenced and resolved or implicit):
            return '', '设备编号缺少唯一的原文或归属依据，请提供完整目标。'
    return key, ''


def clarification(base, reason):
    data = {'devices': [], **base, 'answer': {'text': reason}, 'control_block_reason': reason,
            'clarification_required': True, 'clarification_questions': [reason]}
    return 'uncertain', data, [], []


def reconcile_targets(query, devices, profile, rows, explicit, pinned=()):
    """Reconcile catalog mentions with proven child bindings, preserving other targets."""
    required = set(explicit)
    named_targets = {row.get('device_id') for row in rows} | set(pinned)
    owner_mentions = set(explicit)
    spans = _mention_spans(query, devices)
    owners = {d['device_id'] for d in devices if d['device_type'] == 'transformer'}
    for row in rows:
        owner = row.get('owner_id')
        if not owner or owner not in owner_mentions or owner in named_targets:
            continue
        # A second mention can be a separate request about the parent.
        if sum(key == owner for key, _, _ in spans) != 1:
            continue
        source = row.get('source_text', '')
        if not isinstance(source, str) or (_mentions(source, devices, nested=True) & owners) != {owner}:
            continue
        key, error = bind_target(row, query, devices, profile)
        if error or key == owner or key in owner_mentions:
            continue
        role = next((d['device_type'] for d in devices if d['device_id'] == key), '')
        if role not in _ROLES or not re.search(_ROLES[role], source):
            continue
        required.discard(owner)
        required.add(key)
    return required


def plan_coverage(understanding, query, devices, profile):
    """Cross-check explicit catalog claims and original source coverage."""
    error = request_controls_error(understanding, query)
    if error:
        return error
    rows = [*understanding.operations, *understanding.queries, *understanding.prohibitions]
    covered = {row.get('device_id', '').upper() for row in rows}
    known = {reference_text(alias) for device in devices for alias in
        [device['device_id'], device.get('display_name', ''), *device.get('aliases', [])] if alias}
    if any(token not in known for token in re.findall(r'sim-[a-z0-9-]+', reference_text(query))):
        return '正文包含当前场景未登记的设备名称或编号，请核对。'
    uncovered = list(reference_text(query))
    for _, start, end in catalog_spans(query, devices):
        uncovered[start:end] = ' ' * (end - start)
    explicit = re.findall(r'SIM-[A-Z0-9-]+|(?:主变(?:压器)?|变压器|冷却风机|风机|油泵|断路器|隔离开关|接地开关|调压装置)\s*\d+', ''.join(uncovered), re.I)
    if explicit:
        return '正文包含当前场景未登记的设备名称或编号，请核对。'
    # Resolve ownership per occurrence: the owner in "主变1的风机" is
    # descriptive, while "主变1和主变1的风机" asks about two targets.
    required = reconcile_targets(query, devices, profile, rows, _explicit_targets(query, devices, profile))
    if required - covered:
        return '语义清单未覆盖正文中的全部明确设备，请补充或核对目标。'
    summary = set(understanding.actions) - {'inspect'}
    planned = {row['action'] for row in understanding.operations}
    # The historic summary code uses regulate_voltage for a tap assignment.
    if planned & {'set_tap', 'raise', 'lower', 'raise_tap', 'lower_tap'}:
        planned.add('regulate_voltage')
    # A negated action may still appear in the model's whole-sentence summary.
    # Prohibitions are bound separately and never become executable operations.
    prohibited = {row.get('action') for row in understanding.prohibitions}
    if summary - planned - prohibited and understanding.operations:
        return '整句动作摘要与逐项清单不完整一致，请明确所有操作。'
    sources = {_compact(row.get('source_text', '')) for row in rows}
    control_source = control_source_text(understanding, query)
    if control_source:
        sources.add(_compact(control_source))
    sources = sorted(sources, key=len, reverse=True)
    for source in sources:
        if not source or source not in _compact(query):
            return '清单来源未对应本次原文，请重新明确请求。'
    # Source spans prove provenance, not verbatim coverage of presentation text.
    # Explicit device coverage stays deterministic; operation intent/omissions
    # are checked against the entire request by the independent review.
    return ''


def untraced_text(understanding, query):
    """Unquoted prose is a completeness notice, never an execution decision."""
    remaining = _compact(query)
    sources = [row.get('source_text', '') for row in
               [*understanding.operations, *understanding.queries]]
    sources.append(control_source_text(understanding, query))
    for source in sorted({_compact(text) for text in sources if text}, key=len, reverse=True):
        remaining = remaining.replace(source, '')
    return re.sub(r'同时|并且|以及|谢谢(?:你|您)?|麻烦了|辛苦了|[，；;。?？、,！!\s]', '', remaining)


def _bind_plan_targets(understanding, request, devices, profile):
    # Bind in textual order so a query may refer to an earlier operation or
    # query. Targets coordinated in one source remain a set, never last-wins.
    from .semantic_resolution import local_operation_clarifications
    local = local_operation_clarifications(understanding, request.query, devices, profile, request.conversation_context)
    diagnostic_ids = {id(understanding.operations[index]) for index in local}
    rows = [*understanding.operations, *understanding.queries]
    rows = [item for item in rows if 'action' in item or item['query_kind'] in ('device_status', 'device_capability', 'device_readiness')]
    rows.sort(key=lambda item: _compact(request.query).find(_compact(item['source_text'])))
    from .target_groups import validate_group_evidence, group_for_item
    try:
        collective = validate_group_evidence(rows, request.query, devices, profile, role_names=_ROLES)
    except ValueError as exc:
        return {}, str(exc)
    covered = {}
    for item in rows:
        proof = group_for_item(item,request.query,collective,devices=devices,profile=profile,role_names=_ROLES)
        if proof:
            task = ('action',item['action']) if 'action' in item else ('query',item['query_kind'],tuple(sorted(item.get('requested_fields',[]))))
            covered.setdefault((proof[0],task),set()).add(item['device_id'].upper())
    if any(collective[span] - members for (span,task),members in covered.items()):
        return {}, '语义清单未完整覆盖原文设备集合，请核对全部成员。'
    source, group, previous = None, set(), None
    references, bindings = {}, {}
    for item in rows:
        if item['source_text'] != source:
            previous = group or previous
            source, group = item['source_text'], set()
        question, fragment, target = (reference_text(value) for value in
                                      (request.query, item['source_text'], item['target_text']))
        offset = question.find(fragment)
        occurrences = [(offset + match.start(), offset + match.end())
                       for match in re.finditer(re.escape(target), fragment)] if offset >= 0 and target else []
        # Source windows can differ while citing the same original occurrence.
        # "another" must use its original antecedent, not the previous row's result.
        identity = ((occurrences[0] if len(occurrences) == 1 else (fragment, target)),
                    item.get('owner_id', ''))
        if (group_for_item(item, request.query, collective)
                or item['device_id'].upper() in _accessory_reference_members(item['target_text'], item['source_text'], devices, profile)):
            identity = (*identity, item['device_id'].upper())
        if identity in references:
            key = references[identity]
            reason = '' if item['device_id'].upper() == key else '同一处设备指代对应多个编号，请明确目标。'
        else:
            identity_item = {**item, 'clarification':''} if id(item) in diagnostic_ids else item
            key, reason = bind_target(identity_item, request.query, devices, profile, previous=group or previous,
                                      conversation_context=request.conversation_context)
        if reason:
            return {}, reason
        references[identity] = key
        bindings[id(item)] = key
        group.add(key)
    return bindings, ''


def factual_plan_queries(understanding, request, snapshot, devices, profile, *, bindings=None):
    results = []
    if bindings is None:
        bindings, reason = _bind_plan_targets(understanding, request, devices, profile)
        if reason:
            return [], reason
    for item in (understanding.queries or []):
        if id(item) not in bindings:
            continue
        key = bindings[id(item)]
        if 'action' in item:
            continue
        device = next(device for device in devices if device['device_id'] == key)
        fields = ('device_id', 'display_name', 'device_type', 'state', 'runtime_facts')
        entry = {name: deepcopy(device.get(name)) for name in fields}
        from .simulation_query import _query_labels
        entry.update(_query_labels(device))
        # Normalize only the query copy. Runtime facts still take precedence.
        for field, value in (entry.get('runtime_facts') or {}).items():
            if (type((entry.get('state') or {}).get(field)) is bool
                    and type(value) is int and value in (0, 1)):
                entry['runtime_facts'][field] = bool(value)
        if item['query_kind'] == 'device_capability':
            entry['actions'] = list(device.get('actions', {}))
        result = {'query_kind': item['query_kind'], 'source_query': item['source_text'], 'devices': [entry], 'requested_fields': item.get('requested_fields', [])}
        if item['query_kind'] == 'device_readiness':
            from .device_readiness import evaluate_device_readiness
            from .analysis_facts import readiness_assumptions
            try:
                assumptions = readiness_assumptions(understanding, item, device, devices, profile)
                result['readiness'] = evaluate_device_readiness(
                    device, item['requested_action'], devices=devices, profile=profile,
                    source_text=item['source_text'], assumptions=assumptions)
            except ValueError as exc:
                return [], str(exc)
        results.append(result)
    return results, ''


def identity_resolution(pipeline, request, understanding):
    """Give the semantic reviewer the actual scene's verified identity evidence."""
    from .simulation_access import default_session, view_snapshot
    runtime = simulation_runtime(pipeline)
    sid = request.parameters.get('simulation_session_id')
    snapshot = view_snapshot(pipeline, request, runtime.snapshot(sid) if sid else default_session(pipeline))
    from .device_references import with_question_aliases
    devices = with_question_aliases([runtime.catalog.devices[row['device_id']] for row in snapshot['devices']], understanding)
    if (understanding.clause_context or {}).get('unsupported_operations'):
        understanding = deepcopy(understanding)
        understanding.operations = understanding.clause_context['review_operations']
    bindings, reason = _bind_plan_targets(understanding, request, devices,
                                         runtime.catalog.scenarios.get(snapshot.get('scenario_id'), {}))
    if reason:
        return {'status': 'unresolved', 'reason': reason, 'items': []}
    return {'status': 'verified', 'items': [
        {'device_id': bindings[id(row)], 'target_text': row['target_text'],
         'source_text': row['source_text'], 'owner_id': row.get('owner_id', ''),
         'same_type_candidates': [device['device_id'] for device in devices if device['device_type']
                                  == runtime.catalog.devices[bindings[id(row)]]['device_type']]}
        for row in [*understanding.operations, *understanding.queries] if id(row) in bindings]}


def append_independent_readings(pipeline, request, plan, data):
    """Recover explicit current-state questions even when clause advice was withdrawn."""
    from .device_references import with_question_aliases
    from .simulation_access import default_session, view_snapshot
    from .advice_outcomes import independent

    if not independent(plan.operations or []):
        return False
    done = {row.get('source_query') for row in data.get('query_results', [])}
    pending = []
    for row in plan.queries:
        if row.get('query_kind') not in ('device_status', 'device_capability', 'device_readiness'):
            continue
        source = row.get('source_text', '')
        if not source or source in done or source not in request.query or row.get('clarification'):
            continue
        # Never substitute a present snapshot for a requested future observation.
        prefix = re.split(r'[。；;！？]', request.query.split(source, 1)[0])[-1]
        if re.search(r'之后|完成后|成功后|执行后|启动后|停机后|然后|随后|再查|再看|届时|若.*则|如果.*就', prefix + source):
            continue
        pending.append(row)
    if not pending:
        return False
    runtime = simulation_runtime(pipeline)
    sid = request.parameters.get('simulation_session_id')
    snap = view_snapshot(pipeline, request, runtime.snapshot(sid) if sid else default_session(pipeline))
    profile = runtime.catalog.scenarios.get(snap['scenario_id'], {})
    devices = with_question_aliases([{**runtime.catalog.devices[d['device_id']], **d,
        'actions': runtime.catalog.devices[d['device_id']].get('actions', {})} for d in snap['devices']], plan)
    results = []
    for row in pending:
        scoped = deepcopy(plan)
        scoped.operations, scoped.queries = [], [row]
        scoped_request = deepcopy(request)
        scoped_request.query = row['source_text']
        rows, error = factual_plan_queries(scoped, scoped_request, snap, devices, profile)
        if not error:
            results.extend(rows)
    if not results:
        return False
    data.setdefault('query_results', []).extend(results)
    answer = data.setdefault('answer', {})
    answer['text'] = '\n\n'.join(filter(None, [answer.get('text'), '当前模拟设备查询\n' + factual_answer(results)]))
    return True


def factual_answer(results):
    from .simulation_query import ACTION_NAMES, _readiness_state_summary, _status_answer
    lines = []
    status_entries = []
    for item in results:
        if item['query_kind'] in ('device_capability', 'device_readiness'):
            continue
        for device in item.get('devices', []):
            values = {**device.get('state', {}), **device.get('runtime_facts', {})}
            requested = item.get('requested_fields') or list(device.get('state', {}))
            requested = [key.split('.')[-1] for key in requested]
            status_entries.append((device, {key: values.get(key) for key in requested}))
    status_written = False
    for item in results:
        for device in item.get('devices', []):
            name = device.get('display_name') or device['device_id']
            if item['query_kind'] == 'device_capability':
                lines.append(name + '可用操作：' + '、'.join(device.get('action_labels', {}).get(a) or ACTION_NAMES.get(a, a) for a in device.get('actions', [])))
            elif item['query_kind'] == 'device_readiness':
                readiness = item['readiness']
                if readiness.get('assumptions'):
                    from .device_readiness import assumption_summary
                    lines.extend(assumption_summary(readiness, device))
                    continue
                if readiness.get('target_check'):
                    lines.append(name + '：' + readiness['target_check']['message'])
                lines.append(name + '前置条件：' + {'ready':'已满足','blocked':'不满足','unknown':'待核验'}[readiness['status']])
                lines.append(_readiness_state_summary(device.get('state')))
                lines.extend(check.get('reason', '') for check in readiness.get('checks', []))
            else:
                if not status_written:
                    lines.append(_status_answer(status_entries))
                    status_written = True
    return '\n'.join(lines)


def validate_operation_rows(pipeline, request, snapshot, devices, profile, understanding, *, allow_restrictions=False, isolate_parameter_errors=False):
    """Validate bindings and parameters without issuing server-owned commands.

    Restriction compilation is a separate server responsibility. Enabling it here
    retains each condition/order for that compiler, never grants execution.
    """
    from .device_references import with_question_aliases
    devices = with_question_aliases(devices, understanding)
    rows = understanding.operations
    def blocked(reason):
        return [], [], reason
    error = request_controls_error(understanding, request.query)
    if error:
        return blocked(error)
    if analysis_only_requested(understanding):
        return blocked('本次请求仅限分析，不生成操作指令或计划预览。')
    if not rows:
        return blocked('未识别到明确操作，请说明设备和所需动作。')
    from .operation_review import order_evidence_error
    provenance_error = order_evidence_error(rows, request.query)
    if provenance_error:
        return blocked(provenance_error)
    orders = [item.get('order') for item in rows]
    feedback_sequence = (allow_restrictions and 2 <= len(rows) <= 8
        and all(item.get('negated') is False for item in rows)
        and all(type(value) is int for value in orders)
        and sorted(orders) == list(range(1, len(rows) + 1)))
    runtime = simulation_runtime(pipeline)
    condition_guard = False
    cited = understanding.clause_context
    if cited and (snapshot['session_id'] != cited['session_id'] or snapshot['version'] != cited['snapshot_version']
                  or runtime._catalog_version() != cited['catalog_version']):
        return blocked('条款分析期间设备状态或配置已变化，请重新分析。')
    if allow_restrictions and any(item.get('conditions') for item in rows):
        from ..instruction_engine.operation_conditions import compile_conditions
        try:
            for item in rows:
                compile_conditions(item.get('conditions', []), runtime.catalog.devices.get(item['device_id'], {}))
        except (ValueError, TypeError) as exc:
            return blocked(str(exc))
        condition_guard = all(item.get('negated') is False for item in rows)
    from ..decomposition.intent_classifier import IntentClassifier
    online = understanding.source == 'model_api'
    from .context_facts import context_error, background_only, describes_observation
    context_reason = context_error(understanding, request.query, devices)
    if context_reason:
        return blocked(context_reason)
    reason = ('用户否定或取消操作，只保留回答，不生成操作预览'
              if not online and not (feedback_sequence or condition_guard) and IntentClassifier.action_is_negated(request.query) else '') if allow_restrictions else ('' if online else action_request_restriction(request.query))
    if not online and not allow_restrictions and not reason and (understanding.scenario.get('operating_condition') and not background_only(understanding)
            or re.search(r'假如|假设|仅在|前提|一旦|除非|否则|直到|先.+(?:再|然后)', request.query)):
        reason = '请求带有执行条件或顺序要求，当前不能编排，请拆分后逐步核对。'
    if reason:
        return blocked(reason)
    if not online and allow_restrictions and understanding.scenario.get('operating_condition') and not background_only(understanding) and not any(item['conditions'] for item in rows):
        return blocked('整句运行前提未保留到逐项执行条件，不能仅凭顺序支持生成预览。')
    if len(rows) > 8:
        return blocked('一次最多预览8条明确操作，请分批提交。')
    for prohibition in understanding.prohibitions:
        key, error = bind_target(prohibition, request.query, devices, profile, conversation_context=request.conversation_context)
        if error:
            return blocked(error)
        if any(row['device_id'] == key and row['action'] == prohibition['action'] for row in rows):
            return blocked('同一设备动作同时被要求和禁止，请明确所需操作。')
    previews, previous = [], None
    reason = plan_coverage(understanding, request.query, devices, profile)
    if reason:
        return blocked(reason)
    bindings, reason = _bind_plan_targets(understanding, request, devices, profile)
    if reason:
        return blocked(reason)
    factual_results, reason = factual_plan_queries(understanding, request, snapshot, devices, profile, bindings=bindings)
    if reason:
        return blocked(reason)
    from .action_parameters import scoped_business_parameters
    try:
        business_bindings = scoped_business_parameters(rows, runtime.catalog.devices,
            request.parameters.get('action_parameters', {}),
            full_operations=(understanding.clause_context or {}).get('review_operations'))
    except ValueError as exc:
        return blocked(str(exc))
    # Constraints apply to the full bound plan, not once per device.
    from .mixed_operation_preview import _assignment_scope
    from .analysis_facts import describes_analytical_value
    for constraint in understanding.constraints:
        if describes_analytical_value(constraint, understanding):
            continue
        if describes_observation(constraint, understanding, devices=devices, scenario=profile):
            continue
        if not any(constraint.get(field) not in (None, '') for field in ('operator', 'value', 'condition')):
            continue
        if _assignment_scope(constraint, request.query, devices, rows, bindings):
            continue
        comparison = constraint.get('operator', '')
        comparison = '==' if comparison == '=' else comparison
        expression = f"{constraint.get('parameter', '')} {comparison} {constraint.get('value', '')}{constraint.get('unit', '')}"
        unit = constraint.get('unit')
        if unit and all(runtime.catalog.devices[op['device_id']].get('fact_units', {}).get(
                constraint.get('parameter')) == unit for op in rows):
            expression = f"{constraint.get('parameter', '')} {comparison} {constraint.get('value', '')}"
        scope = constraint.get('condition') or ''
        scope_targets = _explicit_targets(scope, devices, profile) if isinstance(scope, str) else set()
        retained = allow_restrictions and any(_compact(expression) == _compact(condition)
            and (not scope or isinstance(scope, str)
                 and (scope_targets == {operation['device_id']} if scope_targets
                      else _compact(scope) in _compact(operation['source_text'])))
            for operation in rows for condition in operation['conditions'])
        if not retained and _diagnostic_condition(
                getattr(understanding, 'clause_context', None), rows, scope, expression, devices, request.query):
            continue
        if not retained:
            return blocked('整句包含未保留到执行校验的附加条件，未生成无条件预览。')
    for index, item in enumerate(rows):
        if item['negated'] or not allow_restrictions and (item['conditions'] or item['order'] is not None):
            return blocked('操作包含否定、执行条件或先后要求，当前不生成省略限制的预览。')
        if (not online or understanding.intent != 'instruction') and IntentClassifier().classify(item['source_text'], 'instruction', [item['action']], query_kind='operation',
                                       feedback_sequence=feedback_sequence, condition_guard=condition_guard).intent != 'instruction':
            return blocked('原文为疑问或咨询表达，未明确要求执行操作。')
        device_id = bindings[id(item)]
        available = runtime.catalog.devices[device_id]['actions']
        action = item['action']
        unsupported = not action or action not in available
        supplied_action = request.parameters.get('action')
        if supplied_action and supplied_action != action:
            return blocked('业务动作参数与正文理解不一致，请明确所需操作；未覆盖正文动作。')
        template = available.get(action, {})
        supplied = business_bindings[index]
        device = next(device for device in devices if device['device_id'] == device_id)
        parameters, parameter_sources, reason = resolve_operation_parameters(
            item['source_text'], template, item['parameters'], supplied, item, device, operations=rows)
        reason = item.get('clarification') or reason
        if reason:
            from .advice_outcomes import independent
            if not isolate_parameter_errors or not independent(rows):
                return blocked(reason)
        previews.append({'device_id': device_id, 'display_name': runtime.catalog.devices[device_id]['display_name'],
            'protocol': runtime.catalog.devices[device_id]['protocol'], 'action': action,
            'action_name': template.get('display_name', action), 'parameter_unit': template.get('unit', ''),
            'parameters': parameters, 'parameter_sources': parameter_sources,
            'parameter_error':reason,
            'clarification_error':item.get('clarification', ''),
            'source_query': item['source_text'], 'scoped_query': item['source_text'],
            'decomposition': understanding.to_dict(), 'semantic_operation': deepcopy(item), 'unsupported': unsupported})
        previous = device_id
    supplied_ids = request.parameters.get('device_ids') or ([request.parameters['device_id']] if request.parameters.get('device_id') else [])
    expected_ids = {row['device_id'] for row in previews}
    expected_ids.update(row['device_id'] for row in (understanding.clause_context or {}).get('unsupported_operations', []))
    if supplied_ids and (not isinstance(supplied_ids, list) or any(not isinstance(value, str) for value in supplied_ids)
            or {value.upper() for value in supplied_ids} != expected_ids):
        return blocked('业务参数设备与正文涉及多台设备或目标不一致，请核对；未增加或覆盖设备。')
    from .mixed_operation_preview import conflicting_devices, CONFLICT_REASON
    from .advice_outcomes import independent
    # Ordered plans belong to the plan compiler. Never split conditional plans.
    if not any(item['order'] is not None for item in rows):
        conflicts = conflicting_devices(previews, runtime.catalog.devices)
        if conflicts:
            if (not isolate_parameter_errors or not independent(rows)
                    or any(item.get('conditions') for item in rows)
                    or not any(row['device_id'] not in conflicts for row in previews)):
                return blocked(CONFLICT_REASON)
            for row in previews:
                if row['device_id'] in conflicts:
                    row['conflict_error'] = CONFLICT_REASON
    return previews, factual_results, ''


def operation_previews(pipeline, request, snapshot, devices, profile, understanding, *, allow_restrictions=False):
    base = {'simulation_factual': True, 'simulation_session_id': snapshot['session_id'],
            'context': {'scenario': snapshot['scenario_id']}, 'candidate_instruction': None,
            'devices': [], 'dispatch_allowed': False, 'semantic_plan': True}
    previews, factual_results, reason = validate_operation_rows(pipeline, request, snapshot, devices, profile, understanding,
                                                              allow_restrictions=allow_restrictions,isolate_parameter_errors=True)
    if reason:
        return clarification(base, reason)
    runtime = simulation_runtime(pipeline)
    # All semantic checks finish before issuing any server-owned command IDs.
    from .clause_proposals import operation_evidence
    try:
        citations = [operation_evidence(understanding.clause_context, row['semantic_operation']) for row in previews]
    except ValueError as exc:
        return clarification(base, str(exc))
    for row, evidence in zip(previews, citations):
        diagnostic=next((d for d in understanding.generation_diagnostics if d.get('device_id')==row['device_id']
            and d.get('action')==row['action'] and d.get('order')==row['semantic_operation'].get('order')),None)
        if diagnostic:
            row['preview']={'status':'blocked','candidate':None,'command_id':None,'simulation_execution_allowed':False,
                'reason_code':diagnostic['reason_code'],'explanation':diagnostic['reason']}
            continue
        if row.get('conflict_error'):
            row['preview'] = {'status': 'blocked', 'candidate': None, 'command_id': None,
                'simulation_execution_allowed': False, 'reason_code': 'operation_conflict',
                'explanation': row['conflict_error']}
            continue
        if row.get('parameter_error'):
            row['preview']={'status':'blocked','candidate':None,'command_id':None,'simulation_execution_allowed':False,
                'reason_code':'parameter_unresolved','explanation':row['parameter_error']}
            continue
        row['preview'] = ({'status': 'blocked', 'candidate': None, 'command_id': None,
            'simulation_execution_allowed': False, 'reason_code':'action_not_configured',
            'explanation': '该设备尚未配置所请求的动作，请在自定义模块补充动作及报文映射。'}
            if row.pop('unsupported') else runtime.preview(snapshot['session_id'], row['device_id'], row['action'], row['parameters'],
                expected_version=snapshot['version'], parameter_sources=row['parameter_sources'],
                conditions=row['semantic_operation'].get('conditions', []), evidence=evidence))
    ids = {row['device_id'] for row in previews}
    base['devices'] = [{key: deepcopy(device.get(key)) for key in
        ('device_id', 'display_name', 'device_type', 'protocol', 'state', 'runtime_facts')}
        for device in devices if device['device_id'] in ids]
    count = sum(row['preview']['status'] == 'generated' for row in previews)
    if len(previews) == 1:
        base['simulation_preview'] = previews[0]['preview']
        base['candidate_instruction'] = previews[0]['preview']['candidate']
        base['semantic_operation'] = previews[0]['semantic_operation']
    else:
        base['simulation_batch'] = {'status': 'generated' if count == len(previews) else 'partial' if count else 'blocked',
            'items': previews, 'generated_count': count, 'blocked_count': len(previews) - count,
            'device_count': len(ids), 'execution_mode': 'individual_confirmation', 'simulation_only': True}
    from .answer_summary import blocked_preview_summary
    failures = [(row.get('display_name') or row['device_id']) + '：'
                + blocked_preview_summary(row['preview'], runtime.catalog.devices[row['device_id']])
                for row in previews if row['preview']['status'] != 'generated']
    text = f'已识别{len(ids)}台设备、{len(previews)}条操作，{count}条可预览；尚未执行。' if count else ''
    # Keep both blocked rows in the batch, but explain identical failures once.
    base['answer'] = {'text': '\n'.join([*([text] if text else []), *dict.fromkeys(failures)])}
    if factual_results:
        import json
        base['query_results'] = factual_results
        base['answer']['text'] += '\n' + factual_answer(factual_results)
    return ('generated' if count else 'uncertain'), base, [], []
