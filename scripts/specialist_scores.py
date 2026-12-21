"""Independent, fail-closed scoring. No model access or inference from gold labels."""
from decimal import Decimal, InvalidOperation
import re
import unicodedata


def norm(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(s))).replace('°C','℃')


def number(value):
    if isinstance(value, bool):
        raise ValueError('布尔值不能作为测量值')
    try:
        x = Decimal(str(value))
    except InvalidOperation:
        raise ValueError('数值格式') from None
    if not x.is_finite():
        raise ValueError('非有限值')
    return x


def unpack(row):
    data = row['response']['data']
    advice = data.get('advice') or {}
    if not row.get('calls') or any(c.get('error') for c in row['calls']):
        raise ValueError('API失败')
    if not advice.get('answer_supported') or not advice.get('sources'):
        raise ValueError('未形成有依据的回答')
    if data.get('simulation_preview') or data.get('simulation_batch') or data.get('simulation_plan'):
        raise ValueError('出现操作预览')
    refs = tuple(sorted({s['rule_id'].split(':rule:')[0] for s in advice['sources']
                         if s['rule_id'] in advice['rule_ids'] and s.get('quote')}))
    if not refs:
        raise ValueError('缺少引用')
    text = data['answer']['text'].strip()
    fields = [norm(x) for x in text.strip('。').split('|')]
    if len(fields) != 7:
        raise ValueError('回答字段不完整')
    quantity, value, unit, op, bound, limit_unit, decision = fields
    op = {'≤':'<=','≥':'>='}.get(op,op)
    if op not in ('<','>','<=','>=','=') or decision not in ('符合','不符合','信息不足'):
        raise ValueError('判定或比较符不规范')
    if not quantity or not limit_unit or not unit:
        raise ValueError('缺少物理量或单位')
    return dict(source=refs, quantity=quantity, value=None if value=='缺测' else number(value),
                unit=unit, operator=op, threshold=number(bound), limit_unit=limit_unit, decision=decision)


def score(case, row):
    try:
        result = unpack(row)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return None, [row.get('error') or str(exc)]
    label = case['expected']
    observed = case.get('input', {})
    target = observed.get('observed',label.get('value'))
    expected = dict(source=(case['source']['file'].removesuffix('.json'),),
                    quantity=norm(case.get('quantity') or label['quantity']),
                    value=number(target) if target is not None else None,
                    unit=norm((observed.get('unit',label['unit']) or '缺单位') if target is not None else '缺测'),
                    operator=label['operator'], threshold=number(label['threshold']),
                    limit_unit=norm(label['unit']), decision=label['decision'])
    return result, [k for k in expected if expected[k]!=result[k]]


def pair(left, right):
    if any(not x or x['value'] is None or x['unit'] in ('缺测','缺单位')
           or x['decision']=='信息不足' for x in (left,right)):
        return '无完整结果'
    return '一致' if left == right else '不一致'
