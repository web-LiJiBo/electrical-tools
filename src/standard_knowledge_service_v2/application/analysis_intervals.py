"""Read-only interval arithmetic; models select meaning and literal source bounds."""
from decimal import Decimal
from copy import deepcopy
import re

from .action_parameters import _number, _convert
from ..decomposition.evidence import NUMBER_PATTERN


def readonly_hypothesis(understanding):
    data = understanding if isinstance(understanding, dict) else vars(understanding) if hasattr(understanding, '__dict__') else understanding.to_dict()
    facts = data.get('analysis_facts') or []
    queries = data.get('queries') or []
    return (not data.get('operations') and bool(facts) and bool(queries)
            and all(f.get('usage') == 'reference' for f in facts)
            and all(q.get('query_kind') in ('assessment', 'standard_query') for q in queries))


def _interval(terms):
    lower, upper, closed_low, closed_high = Decimal('-Infinity'), Decimal('Infinity'), False, False
    excluded = set()
    for term in terms:
        op, value = term['operator'], _number(term['value'])
        if op in ('=', '==', '>', '>='):
            closed = op != '>'
            if value > lower:
                lower, closed_low = value, closed
            elif value == lower:
                closed_low &= closed
        if op in ('=', '==', '<', '<='):
            closed = op != '<'
            if value < upper:
                upper, closed_high = value, closed
            elif value == upper:
                closed_high &= closed
        if op == '!=':
            excluded.add(value)
    conflict = lower > upper or lower == upper and (not closed_low or not closed_high or lower in excluded)
    return dict(lower=str(lower), upper=str(upper), lower_closed=closed_low, upper_closed=closed_high,
                excluded=[str(x) for x in sorted(excluded)], conflicting=conflict)


def _analysis_convert(value, source, target, labels=(), unit_definitions=None):
    """Celsius and kelvin intervals share magnitude, never absolute readings."""
    difference = any(re.search(r'温升|温差|temperature[_ ](?:rise|difference|interval)|delta[_ ]temperature',
                              label,re.I) for label in labels)
    if difference and {source,target} <= {'K','℃','°C'}:
        return _number(value)
    return _convert(value,source,target,unit_definitions)


def _measurement_span(fact):
    """Bind a complete literal quantity after a stated operating condition."""
    source = fact.get('source_text', '')
    value = str(fact.get('value_text') or fact['value'])
    unit = fact.get('unit_text') or fact.get('unit')
    if not unit or not value:
        return None
    # Match the observation, not another number in its operating condition.
    pattern = (r'在(?P<condition>[^，,；;。？?\n]{1,34}?)下\s*'
               r'(?P<name>[\u4e00-\u9fffA-Za-z]{2,24}?)\s*'
               r'(?:实测为|测得为|测得|实测|为|是|等于|达到|[:：=])\s*'
               + re.escape(value) + r'\s*' + re.escape(unit) + r'(?![a-zA-Z0-9])')
    matches = list(re.finditer(pattern, source))
    if len(matches) != 1:
        return None
    condition, name = matches[0].groups()
    if not fact['parameter'].endswith(name) or not re.search(r'\d', condition):
        return None
    return condition.strip(), name


def analysis_groups(understanding, parameter_labels=None, unit_definitions=None):
    """Each model-authored subquestion has its own assumptions, not one global set."""
    groups = {}
    from .real_clause_assessment import PARAMETER_ALIASES
    labels = {key:set(value) for key,value in PARAMETER_ALIASES.items()}
    for key, values in (parameter_labels or {}).items():
        labels.setdefault(key,set()).update(values)
    queries = understanding.get('queries') or []
    for fact in understanding.get('analysis_facts') or []:
        if type(fact.get('value')) not in (int, float) or fact.get('operator') not in ('=', '==', '<', '<=', '>', '>=', '!='):
            continue
        source = fact.get('source_text', '')
        matches = [(len(q['source_text']), index) for index, q in enumerate(queries)
                   if source and source in q.get('source_text', '')]
        query_index = min(matches)[1] if matches else None
        scope = queries[query_index]['source_text'] if query_index is not None else source
        key = (scope, fact.get('device_id', ''), fact.get('subject', ''), fact['parameter'])
        span = _measurement_span(fact)
        if span:
            key += (span[0],)
        value = fact['value']
        if key in groups:
            try:
                value = _analysis_convert(value, fact.get('unit',''), groups[key]['unit'], groups[key]['labels'], unit_definitions)
                value = int(value) if value == value.to_integral_value() else float(value)
            except ValueError:
                key += (fact.get('unit',''),)
        names = labels.get(fact['parameter'],set()) | {fact['parameter']}
        stated = sorted(name for name in names if name and name in source)
        stated = [name for name in stated if not any(name != other and name in other for other in stated)]
        if span and not stated:
            stated = [span[1]]
        group = groups.setdefault(key, dict(analysis_index=len(groups), query_index=query_index,
            source_text=scope, parameter=fact['parameter'], unit=fact.get('unit', ''), labels=stated, assumptions=[]))
        if span:
            group['measurement_scope'] = span
        term = dict(operator=fact['operator'], value=value)
        if term not in group['assumptions']:
            group['assumptions'].append(term)
    return [{**group, **_interval(group['assumptions'])} for group in groups.values()]


def compare_interval(group, operator, value):
    if group['conflicting']:
        return 'conflicting'
    opposite = {'<=':'>', '<':'>=', '>=':'<', '>':'<=', '=':'!=', '==':'!=', '!=':'=='}
    if operator not in opposite:
        raise ValueError('unsupported comparison')
    allowed = _interval([*group['assumptions'], dict(operator=operator, value=value)])
    rejected = _interval([*group['assumptions'], dict(operator=opposite[operator], value=value)])
    return 'outside' if allowed['conflicting'] else 'within' if rejected['conflicting'] else 'mixed'


BOUND_WORDS = {
    '<=': r'不应超过|不得超过|不能超过|不超过|不得高于|不应高于|不高于|不得大于|不应大于|不大于|小于等于|<=|≤',
    '>=': r'不应低于|不得低于|不能低于|不低于|不得小于|不应小于|不小于|大于等于|至少|>=|≥',
    '<': r'小于|低于|<', '>': r'大于|高于|超过|>', '==': r'等于|==|(?<![<>!])=',
}


def _literal_bound(claim, source, labels, measurement_scope=None):
    # Parse the whole comparator token so "不应超过" cannot also prove ">".
    words = sorted(((word, op) for op, pattern in BOUND_WORDS.items() for word in pattern.split('|')), key=lambda x: len(x[0]), reverse=True)
    token = '|'.join(word if word.startswith('(?') else re.escape(word) for word, _ in words)
    pattern = r'(?P<op>' + token + r')\s*(?P<value>' + NUMBER_PATTERN + r')\s*' + re.escape(claim['unit']) + r'(?![A-Za-z])'
    operators = {word:op for word,op in words}
    selected = '==' if claim['operator'] == '=' else claim['operator']
    spans = [(m.start(),m.end()) for m in re.finditer(re.escape(claim['quote']),source)]
    previous = 0
    for match in re.finditer(pattern, source):
        separators = list(re.finditer(r'[，,；;。\n]',source[:match.start()]))
        start = max(previous, separators[-1].end() if separators else 0)
        prefix = source[start:match.start()]
        previous = match.end()
        if re.search(r'不允许|不要求|禁止|严禁|不得|不能|不应|无需|不需|不必',prefix):
            continue  # A negation outside the supported comparator is not a positive bound.
        if (operators.get(match['op'],'==') != selected or _number(match['value']) != _number(claim['value'])):
            continue
        if measurement_scope:
            condition, name = measurement_scope
            # Keep condition and quantity on the same bound, including when
            # one quote contains several ratings or similarly named quantities.
            required = re.sub(r'\s+', '', condition) + '下' + name
            scoped = re.compile(r'(?<![\d.])' + re.escape(required) + r'(?:应|须|为)?$')
            if not scoped.search(re.sub(r'\s+', '', prefix)):
                continue
            if not any(left <= match.start() and match.end() <= right
                       and scoped.search(re.sub(r'\s+', '', source[max(start,left):match.start()]))
                       for left,right in spans):
                continue
        # Proof must include the original complete comparator, and a matching
        # quantity in this comparison's own segment, not a preceding quantity.
        if any(left <= match.start() and match.end() <= right
               and any(re.search(re.escape(label),prefix) and label in source[max(start,left):match.start()]
                       for label in labels) for left,right in spans):
            return True
    return False


def verify_numeric_assessments(claims, groups, clauses, adopted_ids):
    if not isinstance(claims, list) or len(claims) > 24:
        raise ValueError('invalid numerical explanations')
    by_id = {c['rule_id']:c for c in clauses}
    results = [dict(analysis_index=g['analysis_index'], result='conflicting', source_text=g['source_text'])
               for g in groups if g['conflicting']]
    seen = set()
    for claim in claims:
        if (not isinstance(claim, dict) or type(claim.get('analysis_index')) is not int
                or not 0 <= claim['analysis_index'] < len(groups) or claim.get('rule_id') not in adopted_ids
                or not isinstance(claim.get('quote'), str) or not claim['quote'].strip()
                or claim['quote'] not in by_id[claim['rule_id']]['quote']
                or not isinstance(claim.get('unit'), str) or not claim['unit']
                or claim.get('operator') not in ('=', '==', '<', '<=', '>', '>=')):
            raise ValueError('numerical bound lacks literal source evidence')
        group = groups[claim['analysis_index']]
        if not _literal_bound(claim, by_id[claim['rule_id']]['quote'], group.get('labels',[]),
                              group.get('measurement_scope')):
            error = ValueError('source comparison differs from numerical explanation')
            error.detail = dict(analysis_index=group['analysis_index'], parameter=group['parameter'],
                                literal_labels=group['labels'], measurement_scope=group.get('measurement_scope'),
                                rule_id=claim['rule_id'])
            raise error
        if group['conflicting']:
            continue
        marker = (claim['analysis_index'], claim['rule_id'], claim['quote'])
        if marker in seen:
            raise ValueError('duplicate numerical explanation')
        seen.add(marker)
        if not group['unit']:
            results.append({**claim, 'result': 'missing_unit', 'source_text': group['source_text']})
            continue
        value = _analysis_convert(claim['value'], claim['unit'], group['unit'], group.get('labels',[]))
        results.append({**claim, 'result':compare_interval(group, claim['operator'], value),
                        'source_text':group['source_text']})
    return sorted(results, key=lambda r:r['analysis_index'])


def numeric_summary(checks, groups):
    if not groups or {c['analysis_index'] for c in checks} != set(range(len(groups))):
        missing = [groups[c['analysis_index']]['parameter'] for c in checks if c['result'] == 'missing_unit']
        if missing:
            return '请补充' + '、'.join(dict.fromkeys(missing)) + '的实测单位，暂无法判定。'
        return ''  # Preserve model explanation when a literal bound is absent.
    lines = []
    seen = set()
    for check in checks:
        if check['result'] == 'missing_unit':
            group = groups[check['analysis_index']]
            lines.append(f"所引条款为“{check['quote']}”。请补充{group['parameter']}的实测单位，暂无法判定。")
            continue
        if check['result'] == 'conflicting':
            lines.append('“' + check['source_text'] + '”中的条件矛盾，不能同时成立。')
            continue
        group = groups[check['analysis_index']]
        unit = group.get('unit') or check['unit']
        limit = _analysis_convert(check['value'], check['unit'], unit, group.get('labels', []))
        if limit is None:
            limit, unit = check['value'], check['unit']
        identity = (check['analysis_index'], check['operator'], _number(limit), unit, check['result'])
        if identity in seen:
            continue
        seen.add(identity)
        assumptions = group.get('assumptions', [])
        if (len(assumptions) == 1 and assumptions[0].get('operator') in ('=', '==')
                and check['operator'] == '<=' and check['result'] == 'within'
                and _number(assumptions[0]['value']) == _number(limit)):
            lines.append(f"按所引条款的上限，{group['parameter']}{assumptions[0]['value']}{unit}正好等于限值，未超限。"
                         "仅判断该数值，具体设备和运行工况是否适用仍需核对。")
            continue
        if (len(assumptions) == 1 and assumptions[0].get('operator') in ('=', '==')
                and check['result'] in ('within', 'outside')):
            actual = _number(assumptions[0]['value'])
            bound = _number(limit)
            parameter = next(iter(group.get('labels') or []), group['parameter'])
            relation = '高于' if actual > bound else '低于' if actual < bound else '等于'
            labels = {'<=':'上限', '<':'上限', '>=':'下限', '>':'下限', '=':'规定值', '==':'规定值'}
            diff = format(abs(actual - bound).normalize(), 'f')
            delta = f"（相差 {diff} {unit}）" if actual != bound else ''
            verdict = '满足' if check['result'] == 'within' else '不满足'
            lines.append(f"若所引条款适用，{parameter} {actual} {unit} {relation}条款{labels[check['operator']]} "
                         f"{limit} {unit}{delta}，{verdict}该数值要求。")
            continue
        result = {'within':'所述范围满足该数值要求', 'outside':'所述范围不满足该数值要求',
                  'mixed':'所述范围包含满足和不满足的值，不能整体判为超限或合格'}[check['result']]
        unit, value = check['unit'], str(check['value'])
        boundary = ('等于' + value + unit + '满足边界，高于则超过；'
                    if check['operator'] == '<=' else '')
        lines.append('若所引“' + check['quote'] + '”适用：' + boundary + result + '。')
    return '\n'.join(dict.fromkeys(lines))


def prepare_numeric_advice(raw, groups, clauses):
    """Replace unreferenced mathematical prose only when all intervals are proved."""
    cleaned = deepcopy(raw)
    claims = cleaned.pop('numeric_assessments', [])
    checks = verify_numeric_assessments(claims, groups, clauses, cleaned.get('rule_ids',[]))
    text = numeric_summary(checks, groups)
    if text and isinstance(cleaned.get('suggestions'),list):
        cleaned['suggestions'] = [s for s in cleaned['suggestions'] if not (isinstance(s,dict)
            and s.get('purpose','support')=='support' and s.get('rule_ids')==[])]
    return cleaned, checks, text
