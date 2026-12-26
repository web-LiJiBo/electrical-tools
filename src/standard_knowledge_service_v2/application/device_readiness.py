"""Read-only action precondition diagnostics; never create or encode commands."""
from copy import deepcopy
import json

from ..instruction_engine.preconditions import ActionPreconditionEvaluator

_STATUSES = {'pass': 'ready', 'fail': 'blocked', 'uncertain': 'unknown'}


def assumption_summary(readiness, device):
    from .simulation_query import ACTION_NAMES, FIELD_NAMES, _query_value
    action = readiness['requested_action']
    label = device.get('action_labels', {}).get(action) or ACTION_NAMES.get(action, '该动作')
    outcome = {'ready': '已满足', 'blocked': '不满足', 'unknown': '待核验'}[readiness['status']]
    lines = [f"假设分析：{device['display_name']}的{label}前置条件{outcome}。"]
    if readiness.get('target_check'):
        lines.append(readiness['target_check']['message'])
    fields = device.get('field_labels', {})

    def describe(field, value):
        if field == 'device_fault' and value in (0, 1):
            return '有故障' if value else '无故障'
        return _query_value(field, value)


    for row in readiness['assumptions']:
        field = row['field'].split('.')[-1]
        name = fields.get(field) or FIELD_NAMES.get(field)
        if not name:
            lines.append('假设条件：' + row['source_text'])
            continue
        value = describe(field, row['value'])
        lines.append(f"{name}（假设）：{value}{row['unit']}。")
    for check in readiness['checks']:
        if check['status'] == 'ready':
            continue
        field = check.get('field')
        name = fields.get(field) or FIELD_NAMES.get(field)
        if name and check['status'] == 'blocked' and check.get('operator') in ('=', '=='):
            expected = check['expected']
            if isinstance(expected, float) and expected.is_integer():
                expected = int(expected)
            required = describe(field, expected)
            lines.append(f"{label}要求设备无故障。" if field == 'device_fault' and expected == 0
                         else f"{label}要求：{name}应为{required}。")
        else:
            lines.append((name or '相关条件') + '：' + check['reason'])
    if readiness.get('reason'):
        lines.append(readiness['reason'])
    return lines


def evaluate_device_readiness(device, requested_action, *, devices=(), profile=None, source_text='', assumptions=()):
    """Evaluate a snapshot or a query-local copy, never a session or command."""
    if assumptions:
        from ..instruction_engine.simulation_runtime import SimulationRuntime
        from ..instruction_engine.simulation_inputs import fact_schema, normalize_value
        device = deepcopy(device)
        schema = fact_schema(device)
        for row in assumptions:
            section, name = row['field'].split('.')
            device[section][name] = row['value']
            if section == 'runtime_facts' and 'state.' + name in schema:
                device['state'][name] = normalize_value(row['value'], '', schema['state.' + name])
        SimulationRuntime._synchronize_facts(device)
    template = device.get('actions', {}).get(requested_action)
    base = {'device_id': device['device_id'], 'requested_action': requested_action,
            'scope': 'action_preconditions', 'dispatch_allowed': False}
    if assumptions:
        base.update(scope='hypothetical', assumptions=assumptions)
    if not isinstance(template, dict):
        return {**base, 'status': 'unknown', 'checks': [], 'reason': '该设备未配置待判断动作，无法确认前置条件。'}
    if source_text and template.get('parameter'):
        from .action_parameters import resolve_action_parameters
        from ..instruction_engine.parameter_messages import parameter_error
        params, error = resolve_action_parameters(source_text, template, {})
        parameter = template['parameter']
        if error or parameter in params:
            value = params.get(parameter)
            error = error or parameter_error(template, value)
            base['target_check'] = {
                'valid': not error, 'value': value, 'unit': template.get('unit') or '',
                'message': error or f"目标值 {value}{template.get('unit') or ''} 符合模板范围。",
            }
    facts = {**(device.get('state') or {}), **(device.get('runtime_facts') or {})}
    evaluator = ActionPreconditionEvaluator()
    decision = evaluator.evaluate(template.get('condition', ''), facts, template.get('constraints'))
    expressions = [template.get('condition', '')]
    for constraint in template.get('constraints') or []:
        if constraint.get('role') == 'compliance':
            continue
        expressions.append(f"{constraint['parameter']} {constraint['operator']} {constraint.get('value', '')}{constraint.get('unit', '')}"
            if constraint.get('parameter') and constraint.get('operator') else str(constraint.get('value', '')))
    checks = []
    for step, expression in zip(decision.to_dict()['trace'], expressions):
        evidence = step['evidence']
        field = evidence.get('field')
        expected = evidence.get('expected')
        match = evaluator.engine._pattern.match(expression)
        if match:
            field = field or match.group('field')
            raw = match.group('value')
            expected = evaluator.engine._coerce(facts[raw] if raw in facts else raw)
        checks.append({**deepcopy(evidence), 'actual': deepcopy(facts.get(field)),
                       'field': field, 'expected': expected, 'expression': expression,
                       'status': _STATUSES[step['status']], 'reason': step['message']})
    # Related-device interlocks are also facts, never a preview or inferred permission.
    groups = (profile or {}).get('groups', {})
    groups = groups.values() if isinstance(groups, dict) else groups
    groups = [group for group in groups if isinstance(group, dict) and device['device_id'] in group.values()]
    group = groups[0] if len(groups) == 1 else {}
    by_id = {item['device_id']: item for item in devices}
    for requirement in template.get('relation_requirements', []):
        related_id = group.get(requirement.get('role'))
        field = str(requirement.get('field', ''))
        current = by_id.get(related_id, {})
        for part in field.split('.'):
            current = current.get(part) if isinstance(current, dict) else None
        wanted = requirement.get('value')
        literal = json.dumps(wanted, ensure_ascii=False) if isinstance(wanted, bool) else str(wanted)
        expression = f"related_fact {requirement.get('operator', '==')} {literal}"
        related = evaluator.evaluate(expression, {'related_fact': current})
        trace = related.to_dict()['trace'][0]
        checks.append({'device_id': related_id, 'field': field, 'actual': deepcopy(current),
                       'expected': deepcopy(wanted), 'expression': expression,
                       'status': _STATUSES[trace['status']], 'reason': trace['message']})
    statuses = {check['status'] for check in checks}
    status = 'blocked' if 'blocked' in statuses else 'unknown' if 'unknown' in statuses or not checks else 'ready'
    return {**base, 'status': status, 'checks': checks}
