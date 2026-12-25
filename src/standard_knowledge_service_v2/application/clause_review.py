"""Advisory only: never create an operation or change the simulated state."""
import re
from decimal import Decimal, InvalidOperation


def suggested_target(advice, packet, profiles):
    operations = packet['understanding'].get('operations') or []
    assessments = advice.get('operation_assessments') or []
    rows = packet['resolved_parameters']
    if not (len(operations) == len(assessments) == len(rows) == 1):
        return
    op, assessment, row = operations[0], assessments[0], rows[0]
    if (not assessment['supported'] or row['status'] != 'unresolved'
            or not row['reason'].startswith('尚无可用的操作目标值')
            or op.get('parameters') or op.get('order') is not None
            or any(op.get(k) != assessment.get(k) for k in ('device_id', 'action', 'source_text', 'order'))
            or any(op.get(k) != row.get(k) for k in ('device_id', 'action'))):
        return
    ids = assessment['rule_ids']
    if len(ids) != 1 or ids[0] not in advice['rule_ids']:
        return
    if not any(r.get('support_kind') == 'direct_action' and r['supports_answer']
               and r['rule_id'] == ids[0] for r in advice['support_assessments']):
        return
    source = next((c for c in packet['clauses'] if c['rule_id'] == ids[0]), None)
    if not source or source.get('manual_review_required'):
        return
    template = profiles[op['device_id']]['actions'][op['action']]
    param, unit = template.get('parameter'), template.get('unit')
    if not param or not unit:
        return
    # Only a single affirmative setpoint sentence, never thresholds or ranges.
    text = (source.get('source_text') or '').strip()
    if not text or text != source['quote'].strip() or len(text) > 180:
        return
    match = re.fullmatch(r'([^，。；、！？\n\d]{1,60}?)(?:应当|应|须|必须)(?:将)?'
                         r'([^，。；、！？\n\d]{0,30}?)(?:设置为|设定为|设为|调至|调整至|回降至|回降到)'
                         r'\s*([+-]?\d+(?:\.\d+)?)\s*' + re.escape(unit) + r'。?', text)
    if not match:
        return
    label = ''.join(match.group(1, 2))
    if re.search(r'不|无须|禁止|严禁|不得|避免|除外|仅当|若|如果|时|建议|例如|阈值|告警|报警|范围|或者|[<>≤≥]', label):
        return
    if not (source.get('action') == op['action'] or
            (template.get('display_name') and template['display_name'] in text)):
        return
    try:
        number = Decimal(match[3])
        if not Decimal(str(template['minimum'])) <= number <= Decimal(str(template['maximum'])):
            return
        value = float(number)
        if not Decimal(str(value)).is_finite() or Decimal(str(value)) != number:
            return
    except (KeyError, InvalidOperation, ValueError, OverflowError):
        return
    return dict(device_id=op['device_id'], action=op['action'], parameter=param, value=value,
                unit=unit, rule_id=ids[0], quote=text, standard_id=source['standard_id'],
                chapter_path=source['chapter_path'], version=source['version'])


def adopted_facts(report, devices):
    """Exact current values only; zero and False are information, not gaps."""
    ids = {d['device_id'] for d in devices}
    return [{k: row[k] for k in ('device_id', 'field', 'value', 'unit') if k in row}
            for row in (report or {}).get('applied', [])
            if row.get('device_id') in ids and row.get('field') and row.get('value') is not None]
