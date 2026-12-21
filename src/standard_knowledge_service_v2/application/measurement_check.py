"""Verify scalar comparisons after source selection. Never infer an operating permit."""
from decimal import Decimal
import re
import unicodedata

OPS = {
    '<=': '不应超过 不得超过 不应大于 不得大于 不能超过 不超过 不高于 不大于 小于等于 至多 <= ≤',
    '>=': '不应低于 不得低于 不应小于 不得小于 不能低于 不低于 不小于 大于等于 至少 >= ≥',
    '<': '小于 低于 <', '>': '大于 高于 超过 >', '=': '等于 == =',
}
WORDS = {word: op for op, words in OPS.items() for word in words.split()}
NUMBER = r'[+-]?(?:\d+(?:\.\d+)?|\.\d+)'
TOKEN = '|'.join(map(re.escape, sorted(WORDS, key=len, reverse=True)))


def compact(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', value)).replace('°C', '℃')


def compare(value, bound, operator):
    actual = '<' if value < bound else '>' if value > bound else '='
    return actual, '符合' if actual in operator else '不符合'


def assess(summary, sources, query):
    fields = [compact(x) for x in summary.strip('。').split('|')]
    if len(fields) != 7:
        raise ValueError('缺少单项数值字段')
    name, raw, unit, _, bound, limit_unit, _ = fields
    text = compact(query)
    if not name or name not in text or not re.fullmatch(NUMBER, bound):
        raise ValueError('物理量或限值不明确')
    if not sources or not limit_unit:
        raise ValueError('缺少条款或单位')
    if not re.fullmatch(r'[a-zA-Z0-9μ℃%°²³/·一-龥]+', limit_unit.split('(')[0]):
        raise ValueError('限值单位无效')
    originals = [compact(s.get('source_text') or s['quote']) for s in sources]
    if '(' in limit_unit and any(limit_unit in s for s in originals):
        limit_unit = limit_unit.partition('(')[0]
    if not limit_unit or '(' in limit_unit:
        raise ValueError('缺少单位')
    pattern = re.compile(r'(?<![不非未])('+TOKEN+')('+NUMBER+')'+re.escape(limit_unit)+r'(?![a-zA-Z0-9²])')
    matches = set()
    limits = set()
    # Do not adopt a threshold from an unrelated quantity.
    if len(name) < 2 or not any(name[i:i+2] in source for source in originals for i in range(len(name)-1)):
        raise ValueError('物理量与来源不一致')
    for source in originals:
        for m in pattern.finditer(source):
            prefix = source[:m.start()]
            # An explicit conditional use case is not a second normative limit.
            sentence = re.split(r'[。;]',prefix)[-1]
            if (sentence.startswith(('当','如果','若')) and
                    re.match(r'[^。;，,]*时[,，]',source[m.end():])):
                continue
            if prefix.endswith(('不应','不得','不能','禁止','严禁','无需','不允许','不要求','不宜')):
                continue
            limits.add(Decimal(m[2]))
            if Decimal(m[2]) == Decimal(bound):
                matches.add(WORDS[m[1]])
    if len(matches) != 1 or len(limits) != 1:
        raise ValueError('原文无法唯一核实限值与比较符')
    op = matches.pop()
    relation, decision = None, '信息不足'
    if raw == '缺测':
        if not re.search(r'(?:缺测|未测量|未测得|尚无读数|未提供测量值)',text):
            raise ValueError('缺测状态不明确')
        unit = '缺测'
    else:
        if not re.fullmatch(NUMBER,raw) or not unit:
            raise ValueError('无法核实实测值')
        # Require an actual observation in the question, not a voltage class or device ID.
        token = re.compile(r'(?:为|是|测得|实测|读数|=|:|测到)('+NUMBER+r')'+
                           (r'(?=[，,。?？;；]|$)' if unit=='缺单位' else re.escape(unit)+r'(?![a-zA-Z0-9])'))
        observed = {Decimal(m[1]) for m in token.finditer(text[text.index(name)+len(name):])}
        if observed != {Decimal(raw)}:
            raise ValueError('实测值或单位与问题不一致')
        if unit != '缺单位':
            if unit != limit_unit:
                raise ValueError('实测与限值单位未统一')
            relation, decision = compare(Decimal(raw),Decimal(bound),op)
    return dict(quantity=name, value=raw, unit=unit, operator=op, threshold=bound,
                limit_unit=limit_unit, relation=relation, decision=decision)


def finalize(data, query):
    advice = data['advice']
    sources = [s for s in advice['sources'] if s['rule_id'] in advice['rule_ids']]
    try:
        result = assess(advice['summary'], sources, query)
    except ValueError as exc:
        advice.update(summary='无法完成单项核验：'+str(exc), suggestions=[],
                      answer_supported=False, status='unsupported', unable_reason='请核对原文和测量信息。')
        return
    data['measurement_check'] = result
    # Keep the seven-column interchange format. The measured relation is separate.
    summary = '|'.join(result[k] for k in ('quantity','value','unit','operator','threshold','limit_unit','decision'))
    if summary != advice['summary']:
        advice['suggestions'] = [s for s in advice['suggestions'] if s.get('purpose')=='limitation']
    advice['summary'] = summary
