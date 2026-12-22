"""Check advice wording against already selected sources, without changing retrieval."""
import re


# A new threshold subject is a reason to review, not a rule for authorizing work.
_THRESHOLD = re.compile(r'([\u4e00-\u9fff](?:差|度|率|压|流|阻|量|速|时|振|值|位|距|力|长))(?:超过|高于|低于|超出|大于|小于|超)(?=(?:厂家|制造厂|规定|设定|允许|额定|限值|阈值|上限|下限|标准|\d))')
_NUMBER = re.compile(r'(?:超过|高于|低于|大于|小于|至少|不超过|[<>≤≥])\s*(\d+(?:\.\d+)?)')


class UnsupportedCondition(ValueError):
    def __init__(self, fragment, ids):
        super().__init__('unsupported condition')
        self.detail = {'unverified_fragment': fragment[:120], 'rule_ids': list(ids)}


def _compact(text):
    return re.sub(r'\s+', '', text)


def restore_diagnostic_quotes(raw, clauses):
    """Recover one repeated subject omitted after a comma, never a command citation."""
    if not isinstance(raw, dict) or raw.get('instruction'):
        return
    rows = raw.get('support_assessments')
    scopes = raw.get('scope_assessments', [])
    instructions = raw.get('instructions', [])
    assessments = raw.get('operation_assessments', [])
    if not all(isinstance(seq, list) and all(isinstance(x, dict) for x in seq)
               for seq in (rows, scopes, instructions, assessments)):
        return
    protected = set()
    for item in instructions + [a for a in assessments if a.get('supported') is not False]:
        ids = item.get('rule_ids')
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            return
        protected.update(ids)
    eligible = [s.get('rule_id') for s in rows if s.get('support_kind') == 'answer_only']
    for c in clauses:
        key = c['rule_id']
        if key in protected or eligible.count(key) != 1:
            continue
        source = c.get('source_text') or c.get('quote') or ''

        def restore(text):
            if not isinstance(text, str) or text in source or len(text) > 500:
                return text
            left, comma, right = text.partition('，')
            if not comma or len(left) < 6 or len(right) < 6 or source.count(left + comma) != 1:
                return text
            suffix = source.split(left + comma, 1)[1]
            for width in range(2, 9):
                omitted = suffix[:width]
                if (suffix.startswith(right, width) and omitted in left
                        and re.fullmatch(r'[\u4e00-\u9fff]+', omitted)
                        and not re.search(r'不|非|无|未|否|禁|严|免|除|仅|应|须|可|需|若|当|且|或|但|必须', omitted)):
                    return left + comma + omitted + right
            return text

        for row in rows:
            if row.get('rule_id') == key and isinstance(row.get('condition_quotes'), list):
                row['condition_quotes'] = [restore(q) for q in row['condition_quotes']]
        for scope in scopes:
            if scope.get('rule_id') == key and 'quote' in scope:
                scope['quote'] = restore(scope['quote'])


def separate_conditions(advice, clauses):
    """Read-only metadata may explain uncertainty, never prove a literal condition."""
    sources = {c['rule_id']: c for c in clauses}
    hints = []
    for claim in advice.get('support_assessments', []):
        source = sources.get(claim['rule_id'], {})
        condition = _compact(source.get('condition') or '')
        originals = [_compact(source.get(k) or '') for k in ('source_text', 'quote')]
        if not condition or any(condition in text for text in originals):
            continue
        keep = []
        for quote in claim.get('condition_quotes', []):
            if _compact(quote) != condition:
                keep.append(quote)
                continue
            hints.append(dict(rule_id=claim['rule_id'], condition=quote, verified=False))
        if 'condition_quotes' in claim:
            claim['condition_quotes'] = keep
    if hints:
        advice['unverified_conditions'] = hints
        advice['suggestions'].append(dict(text='部分适用条件仅见于结构化字段，需对照标准原文核实。',
                                          purpose='limitation', rule_ids=list(dict.fromkeys(h['rule_id'] for h in hints))))


def check_claims(advice, clauses, query):
    evidence = {s['rule_id']: [_compact(s.get(k) or '') for k in ('source_text','quote')] for s in clauses}

    def check(text, ids):
        corpus = '\n'.join(t for key in ids for t in evidence.get(key, []))
        text = _compact(text)
        for subject in _THRESHOLD.findall(text):
            if subject not in corpus and subject not in _compact(query):
                raise UnsupportedCondition(subject, ids)
        for number in _NUMBER.findall(text):
            if not re.search(r'(?<![\d.])'+re.escape(number)+r'(?![\d.])', corpus+'\n'+query):
                raise UnsupportedCondition(number, ids)

    for row in advice.get('support_assessments', []):
        if not row['supports_answer']:
            continue
        key = row['rule_id']
        for quote in row.get('condition_quotes', []):
            if not _compact(quote) or not any(_compact(quote) in t for t in evidence.get(key, [])):
                raise UnsupportedCondition(quote, [key])
        check(row['reason'], [key])
    check(advice['summary'], advice['rule_ids'])
    for row in advice['suggestions']:
        if row.get('purpose') != 'limitation':
            check(row['text'], row['rule_ids'])
    for row in advice.get('operation_assessments', []):
        if row['supported']:
            check(row['reason'], row['rule_ids'])
    for row in advice.get('instructions', []):
        check(row.get('support', {}).get('reason', ''), row['rule_ids'])
