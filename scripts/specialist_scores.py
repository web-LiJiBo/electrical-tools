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


def equivalent_fields(case, row, result, expected):
    """Only restore omitted context when the question and adopted source agree."""
    if result['source'] != expected['source']:
        return
    question = norm(row.get('question',''))
    source = norm(case['source']['source_text'])
    advice = row['response']['data']['advice']
    if not any(norm(s.get('source_text','')) == source and s['rule_id'] in advice['rule_ids']
               for s in advice['sources']):
        return
    name, short = expected['quantity'], result['quantity']
    if name != short and name.endswith(short) and len(short) >= 3 and question.count(short)==1 and name in question:
        prefix = name[:-len(short)]
        # Equipment may be omitted, never phases, numerical conditions or extrema.
        equipment = re.fullmatch(r'(?:液浸式|干式|气体绝缘)?(?:电抗器|互感器|变压器|开关柜|隔离开关|电缆沟|电缆)',prefix)
        scoped = prefix in ('现场','最高直流运行电压下')
        qualifier = prefix.removesuffix('下')
        if (equipment or scoped) and qualifier in source and not re.search(r'分别|另一|同时比较|还是|两台|对比',question):
            if prefix != '电缆' or '电缆管' in source and short.startswith('管内径'):
                result['quantity'] = name
    unit = result['limit_unit']
    suffix = re.fullmatch(r'([^()]+)\((峰一峰值|峰峰值|有效值|峰值|双峰值)\)',unit)
    if suffix and suffix[1]==expected['limit_unit'] and unit in source:
        result['limit_unit'] = suffix[1]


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
    equivalent_fields(case,row,result,expected)
    check = row['response']['data'].get('measurement_check')
    if row.get('requires_relation') and not isinstance(check,dict):
        return None, ['缺少程序核验结果']
    if check is not None:
        result['relation'] = check.get('relation')
        x,y = expected['value'],expected['threshold']
        expected['relation'] = (None if x is None or expected['unit']=='缺单位' else
                                '<' if x<y else '>' if x>y else '=')
    return result, [k for k in expected if expected[k]!=result[k]]


def pair(left, right):
    if any(not x or x['value'] is None or x['unit'] in ('缺测','缺单位')
           or x['decision']=='信息不足' for x in (left,right)):
        return '无完整结果'
    return '一致' if left == right else '不一致'
