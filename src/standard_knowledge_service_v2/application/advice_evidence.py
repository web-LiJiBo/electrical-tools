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
