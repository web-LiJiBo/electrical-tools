"""Normalize representations and expose ordinary business clarification early."""
from copy import deepcopy
import json
import re

from ..decomposition.evidence import literal, reference_text, target_evidence
from .action_parameters import _convert, _instruction_target_evidence, bind_business_parameters
from ..instruction_engine.operation_conditions import compile_conditions


def _correct_catalog_identity(plan, query, devices):
    """Only repair an unambiguous, literal single target before binding parameters."""
    from ..decomposition.evidence import catalog_spans
    rows = [*plan.operations, *plan.queries]
    if len(rows) != 1 or plan.prohibitions:
        return
    row = rows[0]
    target = reference_text(row.get('target_text', ''))
    source = reference_text(row.get('source_text', ''))
    if (not target or target not in source or source not in reference_text(query)
            or row.get('owner_id') or row.get('clarification') or row.get('negated')):
        return
    old = row.get('device_id')
    current = next((d for d in devices if d['device_id'] == old), None)
    if not old or (current and any(reference_text(name) == target for name in
            [old, current.get('display_name', ''), *current.get('aliases', [])])):
        return
    matches = {key for key, start, end in catalog_spans(target, devices)
               if start == 0 and end == len(target)}
    if len(matches) != 1:
        return
    key = next(iter(matches))
    if old == key:
        return
    if {k for k, _, _ in catalog_spans(query, devices)} != matches:
        return
    if any(f.get('device_id') == old for f in plan.context_facts):
        return  # Never transfer a model-bound state to a different device.
    row['device_id'] = key
    plan.normalization_notes.append(f'按原文唯一目录匹配校正设备编号：{old} → {key}')


def _local_operation_span(row, operations, query):
    """Recover a literal operation span only for a duplicated preview footer."""
    source = row.get('source_text', '')
    if not source or source in query or len(operations) < 2:
        return source
    match = re.search(r'[；;。！？]\s*((?:各项|两项|两条|以上|均|都|分别|独立|仅|只|做|生成)*预览[。！]?)$', source)
    if not match or not query.endswith(match[1]):
        return source
    prefix = source[:match.start()]
    if (not prefix or query.count(prefix) != 1 or not row.get('target_text')
            or row['target_text'] not in prefix or source[:match.start()+1] not in query
            or not any(other is not row and other.get('source_text', '').endswith(match[1])
                       and other['source_text'] in query for other in operations)):
        return source
    return prefix


def _merge_step_feedback(operations, query, notes):
    """Represent an exact success dependency once, as an ordered step."""
    from .simulation_query import ACTION_NAMES
    if len(operations) < 2 or any(type(op.get('order')) is not int for op in operations):
        return
    steps = sorted(operations, key=lambda op: op['order'])
    if [op['order'] for op in steps] != list(range(1, len(steps) + 1)):
        return
    for prev, row in zip(steps, steps[1:]):
        proof = row.get('order_evidence') or ''
        target = prev.get('target_text')
        action = ACTION_NAMES.get(prev.get('action'))
        if not target or not action or not proof or proof not in query or prev.get('clarification'):
            continue
        for part in list(row.get('condition_evidence', [])):
            expr = part.get('expression')
            if (expr not in (target + action + '成功', action + target + '成功')
                    or expr not in row.get('conditions', [])
                    or part.get('source_text') not in (proof, expr)
                    or not proof.startswith(expr + '后')
                    or not row.get('target_text') or row['target_text'] not in proof[len(expr):]):
                continue
            row['conditions'].remove(expr)
            row['condition_evidence'].remove(part)
            notes.append('前一步成功反馈由顺序计划校验：' + expr)


def normalize_plan(understanding, query, catalog, business_parameters=None, conversation_context=()):
    result = deepcopy(understanding)
    if result.operations is None or result.queries is None:
        return result
    from .request_controls import project_requested_output
    project_requested_output(result)
    bases={row.get('instruction_basis') for row in result.operations}
    if bases == {'direct', 'clauses'}:
        result.scenario['instruction_basis'] = 'clauses'
    if result.operations and len(bases)==1 and bases <= {'direct','clauses'}:
        result.scenario['instruction_basis']=next(iter(bases))
    for row in [*result.operations, *result.queries, *result.prohibitions, *result.context_facts]:
        for key in ('device_id', 'owner_id'):
            if isinstance(row.get(key), str):
                row[key] = row[key].strip().upper()
    from .device_references import question_aliases
    scene = (business_parameters or {}).get('simulation_scenario_id', 'all_devices')
    ids = getattr(catalog, 'scenarios', {}).get(scene, {}).get('device_ids', catalog.devices)
    visible = [catalog.devices[k] for k in ids if k in catalog.devices]
    result.question_aliases = question_aliases(query, visible)
    current = []
    for fact in result.context_facts:
        source = literal(fact.get('source_text', ''))
        if source and source not in literal(query) and any(
                source in literal(message.get('content', '')) for message in conversation_context):
            result.historical_facts.append({**fact, 'usage': 'reference', 'source_kind': 'conversation_history'})
            result.normalization_notes.append('历史对话中的状态仅保留作参考，不作为本次新补充状态；按当前快照校验')
        else:
            current.append(fact)
    result.context_facts = current
    positive = []
    for operation in result.operations:
        if operation.get('negated') is True:
            result.prohibitions.append({key: deepcopy(operation.get(key, ''))
                for key in ('device_id', 'target_text', 'owner_id', 'action', 'source_text', 'clarification')})
        else:
            positive.append(operation)
    result.operations = positive
    from .operation_review import order_evidence_error
    for operation in positive:
        if isinstance(operation.get('order_evidence'), str):
            operation['order_evidence'] = operation['order_evidence'].strip()
        error = order_evidence_error([operation], query)
        if error and not operation.get('clarification'):
            operation['clarification'] = error
    _correct_catalog_identity(result, query, list(catalog.devices.values()))
    _merge_step_feedback(positive, query, result.normalization_notes)
    for row in positive:
        local = _local_operation_span(row, positive, query)
        if local != row.get('source_text', ''):
            row['source_text'] = local
            result.normalization_notes.append('操作引用已定位到原文连续片段，公共预览要求仍按完整问题核对')
    supplied = (business_parameters or {}).get('action_parameters', {})
    supplied = supplied if isinstance(supplied, dict) else {}
    try:
        supplied_rows = bind_business_parameters(positive, catalog.devices, supplied)
    except ValueError:
        # Leave ambiguous/unmatched fields for the existing binding error;
        # normalization must not broadcast one value or hide that ambiguity.
        supplied_rows = [{} for _ in positive]
    for operation, bound_supplied in zip(positive, supplied_rows):
        template = catalog.devices.get(operation['device_id'], {}).get('actions', {}).get(operation['action'], {})
        template_parameter = template.get('parameter')
        convert = lambda value, source, target: _convert(value, source, target, template.get('unit_definitions'))
        evidence = []
        for item in operation.get('parameter_evidence', []):
            parameter = item.get('parameter')
            valid_literal = (item.get('source_text') and literal(item['source_text']) in literal(query)
                             and item.get('value_text') and literal(item['value_text']) in literal(item['source_text']))
            if valid_literal and parameter == template_parameter and item.get('role', 'target') == 'target':
                try:
                    valid_literal = bool(_instruction_target_evidence(query, [item], parameter, convert, template.get('unit', '')))
                except ValueError:
                    valid_literal = False
            if (not valid_literal and item.get('role', 'target') == 'target'
                    and parameter in bound_supplied and operation['parameters'].get(parameter) == bound_supplied[parameter]):
                result.normalization_notes.append('动作目标采用用户业务参数，不伪造正文数字引用')
            else:
                evidence.append(item)
        operation['parameter_evidence'] = evidence
        parameter = template.get('parameter')
        try:
            values = target_evidence(query, evidence, parameter, convert, template.get('unit', '')) if parameter else []
        except ValueError:
            values = []  # Keep invalid evidence for the validation layer to reject.
        if values and len(set(values)) == 1:
            value = values[0]
            canonical = int(value) if value == value.to_integral_value() else float(value)
            if operation['parameters'].get(parameter) != canonical:
                result.normalization_notes.append('按原文数值和单位规范化目标参数：' + parameter)
            operation['parameters'][parameter] = canonical
    for row in [*result.operations, *result.queries, *result.prohibitions]:
        source = row.get('source_text', '')
        if source and literal(source) not in literal(query) and reference_text(source) in reference_text(query):
            row['source_text'] = query
            result.normalization_notes.append('编号规范化引用已关联原始问题，未修改原问题')
        target = row.get('target_text', '')
        if (source and target and reference_text(target) not in reference_text(row['source_text'])
                and literal(source) in literal(query) and reference_text(target) in reference_text(query)):
            windows = [(min(left.start(), right.start()), max(left.end(), right.end()))
                       for left in re.finditer(re.escape(source), query, re.I)
                       for right in re.finditer(re.escape(target), query, re.I)]
            if windows:
                left, right = min(windows, key=lambda bounds: bounds[1] - bounds[0])
                row['source_text'] = query[left:right]
                result.normalization_notes.append('同句省略目标的来源窗口已补回原文设备片段，未改写原句')
        # A model may copy a catalog label rather than the user's identifier.
        # Link that alias back only when both name and original request prove
        # the same unique identity; retain literal evidence for later review.
        from .semantic_operations import _explicit_targets, _mentions
        devices = list(catalog.devices.values())
        key, target = row.get('device_id'), row.get('target_text', '')
        short = [alias for alias in result.question_aliases.get(key, [])
                 if reference_text(alias) in reference_text(source)]
        if (len(short) == 1 and target and reference_text(target) not in reference_text(query)
                and _mentions(target, visible) == {key}):
            row['target_text'] = short[0]
            result.normalization_notes.append('按本次问题中的同类设备及序号核对简称：' + short[0])
            continue
        if (target and reference_text(target) not in reference_text(query)
                and _mentions(target, devices) == {key}
                and _explicit_targets(query, devices, {}) == {key}):
            device = catalog.devices[key]
            spans = [match for alias in [key, device.get('display_name', ''), *device.get('aliases', [])]
                     if alias for match in re.finditer(re.escape(alias), query, re.I)]
            if spans:
                row['target_text'] = max(spans, key=lambda match: len(match[0]))[0]
                row['source_text'] = query
                result.normalization_notes.append('目录同一设备别名已关联到问题中的原始编号或名称')
    # Conditions belong to individual tasks; a second task's prerequisite must
    # not prevent normalization of the first task's background/template facts.
    if result.operations:
        for row in result.operations:
            profile = catalog.devices.get(row['device_id'], {})
            template = profile.get('actions', {}).get(row['action'], {})
            intrinsic = [template.get('condition', '')]
            intrinsic += [f"{c.get('parameter')} {c.get('operator')} {json.dumps(c.get('value'))}"
                          for c in template.get('constraints', []) if c.get('role') != 'compliance']
            facts = [f"{f['parameter']} == {json.dumps(f['value'])}" for f in result.context_facts
                     if f['device_id'] == row['device_id'] and f.get('usage') == 'current'
                     and f.get('operator') in ('=', '==')]
            signatures = set()
            def signature(expression):
                try:
                    item = compile_conditions([expression], profile)[0]
                    return item['section'], item['field'], item['operator'], json.dumps(item['value'], sort_keys=True)
                except (ValueError, KeyError, TypeError):
                    return None
            for expression in [*intrinsic, *facts]:
                value = signature(expression)
                if value:
                    signatures.add(value)
            explicit = {e['expression'] for e in row.get('condition_evidence', [])
                        if e.get('kind') == 'user_condition' and e.get('source_text')
                        and literal(e['source_text']) in literal(query)}
            explicit_signatures = {value for expression in explicit if (value := signature(expression))}
            kept = []
            for expression in row.get('conditions', []):
                if (expression not in explicit and signature(expression) not in explicit_signatures
                        and signature(expression) in signatures):
                    result.normalization_notes.append('背景或模板条件不重复记为用户前提：' + expression)
                else:
                    kept.append(expression)
            row['conditions'] = kept
    from .task_projection import project_tasks
    project_tasks(result)
    return result


def local_operation_clarifications(understanding, query, devices, profile, conversation_context=()):
    """Only an independently bound operation can retain a local diagnostic gap."""
    from .advice_outcomes import independent
    from .semantic_operations import bind_target
    operations = understanding.operations or []
    if not query or not independent(operations):
        return set()
    if understanding.clarifications:
        return set()
    from .mixed_operation_preview import conflicting_devices
    catalog = {d['device_id']: d for d in devices}
    conflicts = set()
    if (len(operations) > 1 and any(op.get('clarification_kind') == 'other' for op in operations)
            and all(not op.get('conditions') and not op.get('negated')
                    and op.get('action') in catalog.get(op.get('device_id'), {}).get('actions', {})
                    for op in operations)):
        conflicts = conflicting_devices(operations, catalog)
    local = set()
    for index, row in enumerate(operations):
        kind = row.get('clarification_kind')
        local_conflict = (kind == 'other' and row.get('device_id') in conflicts
                          and any(op['device_id'] not in conflicts for op in operations))
        if (not row.get('clarification') or row.get('negated')
                or not local_conflict and kind not in ('action_not_configured','parameter_unresolved','state_unresolved')):
            continue
        _, error = bind_target({**row, 'clarification':''}, query, devices, profile,
                               conversation_context=conversation_context)
        if not error:
            local.add(index)
    return local


def clarification_questions(understanding, catalog, *, query=None, parameters=None, conversation_context=()):
    if understanding.operations is None or understanding.queries is None:
        return []
    from .analysis_intervals import readonly_hypothesis, analysis_groups
    numerical_reasons = set()
    if readonly_hypothesis(understanding):
        data = understanding.to_dict() if hasattr(understanding,'to_dict') else vars(understanding)
        indices = {g['query_index'] for g in analysis_groups(data)}
        numerical_reasons = {row.get('clarification') for index,row in enumerate(understanding.queries)
            if index in indices and row.get('clarification_kind') == 'hypothesis'}
    scenario = (parameters or {}).get('simulation_scenario_id') or understanding.scenario.get('scenario_type') or 'all_devices'
    local = local_operation_clarifications(understanding, query, list(catalog.devices.values()),
        getattr(catalog,'scenarios',{}).get(scenario, {}), conversation_context)
    questions = [reason for reason in understanding.clarifications if reason not in numerical_reasons]
    for row in [*(understanding.operations or []), *(understanding.queries or [])]:
        if any(row is understanding.operations[index] for index in local):
            continue
        if row.get('clarification') in numerical_reasons:
            continue
        if row.get('clarification'):
            questions.append(row['clarification'])
        elif row.get('device_id') not in catalog.devices and (row.get('device_id') or 'action' in row
                or row.get('query_kind') in ('device_status', 'device_capability', 'device_readiness')):
            name = row.get('target_text') or row.get('device_id') or '设备'
            questions.append(f'请明确{name}对应的已登记设备；当前没有选择或替换设备。')
    if (understanding.scenario.get('query_kind') == 'operation' and not understanding.operations
            and not understanding.queries and not understanding.prohibitions and not questions):
        names = '、'.join(row.get('name', '') for row in understanding.entities)
        questions.append(f'未形成明确的可用操作，请核对设备{names or "名称/编号"}及所需动作。')
    questions = list(dict.fromkeys(q for q in questions if q))
    # Only merge repeated questions about one parameter of one operation.
    if len(understanding.operations) == 1:
        row = understanding.operations[0]
        parameter = catalog.devices.get(row.get('device_id'), {}).get('actions', {}).get(row.get('action'), {}).get('parameter')
        if parameter:
            seen = False
            unique = []
            for question in questions:
                same = re.search(r'(?<![A-Za-z0-9_])' + re.escape(parameter) + r'(?![A-Za-z0-9_])', question)
                if same and seen:
                    continue
                seen = seen or bool(same)
                unique.append(question)
            questions = unique
    return questions


def shared_target_questions(plan, catalog, parameters, pending):
    """Ask only for targets common to every candidate. Never bind a device here."""
    from ..decomposition.evidence import device_name_key
    from .action_parameters import _target_tokens
    if parameters.get('action_parameters'):
        return []
    extra = []
    for row in plan.operations:
        if (row.get('device_id') or row.get('negated') or not row.get('clarification')
                or row.get('parameters') or row.get('parameter_evidence')
                or row.get('instruction_basis') == 'clauses'):
            continue
        target = device_name_key(row.get('target_text', ''))
        if not target:
            continue
        candidates = []
        for device in catalog.devices.values():
            base = re.sub(r'[（(](?:IEC61850|Modbus)[）)]$', '', device.get('display_name', ''), flags=re.I)
            if target in {device_name_key(name) for name in [base, *device.get('aliases', [])]}:
                candidates.append(device.get('actions', {}).get(row.get('action'), {}))
        if len(candidates) < 2 or any(t.get('configured_parameter_fact') for t in candidates):
            continue
        required = {(t.get('parameter'), t.get('unit')) for t in candidates}
        if len(required) != 1:
            continue
        key, unit = required.pop()
        if not key or any(_target_tokens(row.get('source_text', ''), key)):
            continue
        template = candidates[0]
        label = template.get('parameter_label') or template.get('display_name') or '操作'
        question = row['clarification']
        if any(term in question for term in ('目标值', '目标功率', '目标有功', '目标无功', '调至', '调整到', key, unit or key)):
            continue
        suffix = f'（{unit}）' if unit else ''
        extra.append(f"请补充{row['target_text']}的“{label}”目标值{suffix}。")
    return [q for q in dict.fromkeys(extra) if q not in pending]


def unresolved_response(pipeline, request, understanding, questions):
    from .simulation_access import simulation_runtime, default_session, view_snapshot
    from .semantic_operations import factual_plan_queries, factual_answer
    runtime = simulation_runtime(pipeline)
    sid = request.parameters.get('simulation_session_id')
    snapshot = view_snapshot(pipeline, request, runtime.snapshot(sid) if sid else default_session(pipeline))
    known = deepcopy(understanding)
    known.operations = []
    known.queries = [row for row in known.queries if row.get('device_id') in runtime.catalog.devices
                     and not row.get('clarification') and row['query_kind'] in
                     ('device_status', 'device_capability', 'device_readiness')]
    devices = [{**runtime.catalog.devices[d['device_id']], **d} for d in snapshot['devices']]
    results, error = factual_plan_queries(known, request, snapshot, devices,
        runtime.catalog.scenarios.get(snapshot.get('scenario_id'), {})) if known.queries else ([], '')
    if error:
        results = []
    text = factual_answer(results)
    text += ('\n' if text else '') + '需要补充：' + '；'.join(questions) + ' 未生成操作指令。'
    data = {'simulation_factual': True, 'simulation_session_id': snapshot['session_id'],
            'context': {'scenario': snapshot.get('scenario_id')}, 'decomposition': understanding.to_dict(),
            'candidate_instruction': None, 'answer': {'text': text}, 'query_results': results,
            'clarification_required': True, 'clarification_questions': questions, 'resolution_status': 'needs_clarification',
            'devices': [device for item in results for device in item['devices']]}
    questions = [row for row in understanding.queries if row['query_kind'] == 'standard_query'
                 or row['query_kind'] == 'assessment' and not row.get('clarification')
                 and row.get('device_id') in runtime.catalog.devices]
    if not questions and (understanding.scenario.get('instruction_basis') == 'clauses' or understanding.analysis_facts):
        questions = [dict(device_id='', target_text='', owner_id='', source_text=request.query,
                          query_kind='standard_query', requested_action='', requested_fields=[], clarification='')]
    if questions:
        knowledge = pipeline._question_response(request, understanding, questions)
        data['query_results'].append({'query_kind': 'knowledge', 'status': knowledge.status,
                                     'data': knowledge.data, 'evidence': knowledge.evidence})
        data['answer']['text'] = knowledge.data.get('answer', {}).get('text', '来源或条件不足，请查看条款查询结果。') + '\n' + data['answer']['text']
    return data


def preflight_blocked_response(pipeline, request, understanding):
    """An entirely blocked request needs facts, not a second model verdict."""
    if not understanding.operations or any(row.get('conditions') or row.get('order') is not None for row in understanding.operations):
        return None
    from .simulation_access import simulation_runtime, default_session, view_snapshot
    from .semantic_operations import validate_operation_rows, operation_previews
    runtime = simulation_runtime(pipeline)
    sid = request.parameters.get('simulation_session_id')
    snapshot = view_snapshot(pipeline, request, runtime.snapshot(sid) if sid else default_session(pipeline))
    devices = [{**runtime.catalog.devices[d['device_id']], **d} for d in snapshot['devices']]
    profile = runtime.catalog.scenarios.get(snapshot.get('scenario_id'), {})
    rows, _, error = validate_operation_rows(pipeline, request, snapshot, devices, profile, understanding)
    if error or not rows or any(row.get('unsupported') for row in rows):
        return None
    with runtime._lock:
        session = runtime._session(snapshot['session_id'])
        if session.version != snapshot['version']:
            return None
        checks = [runtime._prepare(session, row['device_id'], row['action'], row['parameters']) for row in rows]
        if any(check['status'] == 'generated' for check in checks):
            return None
        result = operation_previews(pipeline, request, snapshot, devices, profile, understanding)
    result[1]['operation_review'] = {'status': 'not_requested', 'reason_code': 'runtime_blocked',
                                    'reason': '程序校验未通过，未请求模型批准或生成可执行预览'}
    return result
