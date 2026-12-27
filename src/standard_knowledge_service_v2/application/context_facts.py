"""User observations can explicitly supplement the local simulation world."""
import re
from copy import deepcopy


def scoped_inputs(profiles, understanding, business, query, scenario):
    """Reuse literal task scope for identity only, not for number/unit evidence."""
    from .semantic_operations import _explicit_targets, _mentions, bind_target
    from .advice_outcomes import independent
    from ..instruction_engine.simulation_inputs import collect_inputs
    if not any(f.get('usage') == 'current' for f in understanding.context_facts):
        return collect_inputs(profiles, understanding.context_facts, business, query, scenario)
    from .device_references import with_question_aliases
    devices = with_question_aliases(list(profiles.values()), understanding)
    profiles = {d['device_id']: d for d in devices}
    ops = understanding.operations or []
    tasks = [*ops, *(understanding.queries or [])]
    scopes = {}
    for task in tasks:
        text = task.get('source_text', '')
        key = task.get('device_id')
        if (key in profiles and text and query.count(text) == 1
                and _explicit_targets(text, devices, scenario) == {key}
                and not bind_target(task, query, devices, scenario)[1]):
            scopes[text] = key
    facts = deepcopy(understanding.context_facts)
    local = set()
    for fact in facts:
        fact.pop('_identity_scope', None)
        source = fact.get('source_text', '')
        if not source or query.count(source) != 1:
            continue
        matches = [t for t in tasks if source in t.get('source_text', '')]
        if len(matches) != 1:
            continue
        text = matches[0]['source_text']
        if scopes.get(text) != fact.get('device_id') or text not in scopes:
            continue
        local.add(id(fact))
        if not _mentions(source, devices):
            fact['_identity_scope'] = text
    try:
        return collect_inputs(profiles, facts, business, query, scenario)
    except ValueError:
        # Split only after a failure. Shared inputs and dependent steps remain atomic.
        if (len(ops) < 2 or not independent(ops) or business or understanding.queries
                or len({op.get('device_id') for op in ops}) != len(ops)
                or any(op.get('conditions') or op.get('clarification') or op.get('negated') for op in ops)
                or any(id(f) not in local for f in facts if f.get('usage') == 'current')):
            raise
        updates, skipped, failures = [], [], []
        for op in ops:
            key = op['device_id']
            group = [f for f in facts if f.get('device_id') == key]
            try:
                accepted, ignored = collect_inputs(profiles, group, {}, query, scenario)
            except ValueError as exc:
                failures.append((op, str(exc)))
                continue
            updates.extend(accepted)
            skipped.extend(ignored)
        if not failures or len(failures) == len(ops):
            raise
        for op, reason in failures:
            op.update(clarification=reason, clarification_kind='state_unresolved')
            skipped.append(dict(device_id=op['device_id'], status='blocked_input', reason=reason))
        return updates, skipped


def apply_user_inputs(pipeline, request, understanding):
    """Resolve the whole input set first; never partially apply conflicting values."""
    from .simulation_access import simulation_runtime, default_session, view_snapshot
    runtime = simulation_runtime(pipeline)
    sid = request.parameters.get('simulation_session_id')
    snapshot = runtime.snapshot(sid) if sid else default_session(pipeline)
    snapshot = view_snapshot(pipeline, request, snapshot)
    profiles = {d['device_id']: runtime.catalog.devices[d['device_id']] for d in snapshot['devices']}
    operations = understanding.operations or []
    supplied_action = request.parameters.get('action')
    if supplied_action and any(row['action'] != supplied_action for row in operations):
        raise ValueError('提问与业务参数中的动作冲突；未更新模拟状态')
    supplied_ids = request.parameters.get('device_ids') or ([request.parameters['device_id']]
                    if request.parameters.get('device_id') else [])
    targets = {row['device_id'] for row in operations}
    if not targets:
        targets = {row['device_id'] for row in (understanding.queries or []) if row.get('device_id')}
    if supplied_ids and (not isinstance(supplied_ids, list)
            or any(not isinstance(value, str) for value in supplied_ids)
            or {value.upper() for value in supplied_ids} != targets):
        raise ValueError('提问与业务参数中的设备冲突；未更新模拟状态')
    supplied = request.parameters.get('action_parameters', {})
    if not isinstance(supplied, dict):
        raise ValueError('action_parameters须为字段对象')
    if supplied:
        from .action_parameters import bind_business_parameters, resolve_operation_parameters
        bindings = bind_business_parameters(operations, profiles, supplied)
        for operation, values in zip(operations, bindings):
            if not values:
                continue
            device = profiles[operation['device_id']]
            template = device['actions'][operation['action']]
            _, _, reason = resolve_operation_parameters(operation['source_text'], template,
                operation['parameters'], values, operation, device, operations=operations)
            if reason:
                raise ValueError(reason)
    updates, skipped = scoped_inputs(profiles, understanding,
        request.parameters.get('device_facts', {}), request.query,
        runtime.catalog.scenarios.get(snapshot.get('scenario_id'), {}))
    pending = [row for row in skipped if row.get('status') == 'unresolved_current']
    from .analysis_facts import analytical_control_uncertainties
    pending += analytical_control_uncertainties(understanding, profiles,
        runtime.catalog.scenarios.get(snapshot.get('scenario_id'), {}))
    adopted={(row['device_id'],row['field']) for row in updates}
    pending=[row for row in pending if (row['device_id'],row['field']) not in adopted]
    report = runtime.apply_fact_inputs(snapshot['session_id'], updates, expected_version=snapshot['version'], unresolved=pending)
    report['skipped'] = skipped
    report['analysis_facts'] = deepcopy(getattr(understanding,'analysis_facts',[]))
    return report


def context_error(understanding, query, devices):
    compact = lambda value: re.sub(r'\s+', '', str(value)).casefold()
    ids = {row['device_id'] for row in devices}
    for fact in understanding.context_facts:
        if fact['device_id'] not in ids or compact(fact['source_text']) not in compact(query):
            return '背景事实缺少当前设备或原文依据，请明确其来源。'
    if understanding.scenario.get('context_kind') == 'uncertain':
        return '尚不能区分背景说明与执行前提，请明确哪些条件必须在操作前满足。'
    return ''


def background_only(understanding):
    return understanding.scenario.get('context_kind') == 'background' and bool(understanding.context_facts)


def describes_observation(constraint, understanding, *, devices=(), scenario=None):
    """Match typed observations, without discarding a condition or device scope."""
    if not background_only(understanding) or constraint.get('condition'):
        return False
    from .action_parameters import _number, _convert
    from ..instruction_engine.simulation_inputs import resolve_field
    profiles = {device['device_id']: device for device in devices}
    device_id = str(constraint.get('device_id') or '').upper()
    owner_id = str(constraint.get('owner_id') or '').upper()
    groups = (scenario or {}).get('groups', {})
    groups = list(groups.values()) if isinstance(groups, dict) else groups
    candidates = []
    for fact in understanding.context_facts:
        key = fact.get('device_id', '')
        if device_id and key.upper() != device_id:
            continue
        profile = profiles.get(key, {})
        if owner_id and not any(group.get('transformer') == owner_id
                and group.get(profile.get('device_type')) == key for group in groups):
            continue
        field, spec = resolve_field(profile, fact.get('parameter', ''))
        other, _ = resolve_field(profile, constraint.get('parameter', ''))
        if (field or fact.get('parameter')) != (other or constraint.get('parameter')):
            continue
        candidates.append((fact, spec or {}, profile))
    # A global constraint must not borrow a value from one of several devices.
    if len({fact['device_id'] for fact, _, _ in candidates}) != 1:
        return False
    operator = lambda row: '==' if row.get('operator') == '=' else row.get('operator')
    for fact, spec, profile in candidates:
        if not operator(constraint) or operator(constraint) != operator(fact):
            continue
        left, right = constraint.get('value'), fact.get('value')
        source = str(constraint.get('unit') or spec.get('unit') or '').strip()
        target = str(fact.get('unit') or spec.get('unit') or '').strip()
        if type(left) is bool or type(right) is bool or spec.get('type') == 'boolean':
            if type(left) is type(right) is bool and left is right and source == target:
                return True
            continue
        if spec.get('type') == 'enum':
            if type(left) is type(right) is str and left == right and source == target:
                return True
            continue
        try:
            number = _convert(left, source, target, profile.get('unit_definitions'))
            if number == _number(right):
                return True
        except ValueError:
            if (source == target and type(left) is type(right) is str and left == right
                    and spec.get('type') not in ('number', 'integer')):
                return True
    return False


def annotate_context(data):
    facts = data.get('decomposition', {}).get('context_facts') or []
    report = data.get('simulation_inputs') or {}
    applied = list(report.get('applied', []))
    def visit(value):
        if isinstance(value, dict):
            for row in value.get('parameter_comparison', []):
                if row not in applied:
                    applied.append(deepcopy(row))
            for key in ('simulation_preview', 'simulation_batch', 'simulation_plan', 'items', 'steps', 'preview'):
                if key in value:
                    visit(value[key])
        elif isinstance(value, list):
            for row in value:
                visit(row)
    visit(data)
    if report.get('unresolved'):
        notice = '部分当前状态仍待核实，相关操作不能沿用模拟预设判为满足条件；详情见“系统理解”。'
        text = data.setdefault('answer', {}).setdefault('text', '')
        if notice not in text:
            data['answer']['text'] = text + '\n' + notice
    if applied:
        data['simulation_inputs'] = {**report, 'applied': applied}
        conflicts = [row for row in applied if row.get('conflict')]
        if conflicts:
            notice = f'补充输入与模拟数据有{len(conflicts)}处冲突，已优先采用补充输入；详情见“系统理解”。'
            text = data.setdefault('answer', {}).setdefault('text', '')
            if notice not in text:
                data['answer']['text'] = text + '\n' + notice
    if not facts:
        return
    devices = {row['device_id']: row for row in data.get('devices', [])}
    rows = []
    for fact in facts:
        device = devices.get(fact['device_id'], {})
        current = {**device.get('state', {}), **device.get('runtime_facts', {})}
        rows.append({**fact, 'origin': 'user_statement', 'current_value': current.get(fact['parameter']),
                     'field_status': ('not_matched' if fact['parameter'] not in current
                         else 'unavailable' if current[fact['parameter']] is None else 'unverified'),
                     'comparison': 'not_verified', 'notice': '已匹配的当前值可用于模拟校验；参考值、范围和未匹配字段仍作为背景。'})
    data['context_fact_comparison'] = rows
    data.setdefault('answer', {}).setdefault('text', '')
    notice = '未采用的背景数据仍保留来源，详情见“系统理解”。'
    if applied or report.get('unresolved'):
        return
    if notice not in data['answer']['text']:
        data['answer']['text'] += '\n' + notice
