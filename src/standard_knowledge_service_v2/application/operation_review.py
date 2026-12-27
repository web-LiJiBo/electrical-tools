"""Independent whole-request semantic veto; a review can never rewrite a plan."""
from copy import deepcopy
import json
import math

from ..decomposition.model_errors import MESSAGES, model_error_code


from .review_prompt import REVIEW_PROMPT


def semantic_review_inputs(parameters, input_report):
    """Keep action targets in semantic review; state feasibility belongs to runtime.

    Question-derived observations remain available for checking their meaning and
    unit normalization. Business-only state values were already validated and
    adopted atomically; exposing them as review permissions causes whole-batch
    semantic vetoes before independent per-operation readiness checks.
    """
    rows = [{key: deepcopy(row[key]) for key in ('device_id', 'field', 'value', 'unit', 'sources')}
            for row in (input_report or {}).get('applied', [])
            if any(source.get('origin') == 'question' for source in row.get('sources', []))]
    return ({'action_parameters': deepcopy(parameters.get('action_parameters', {}))},
            {'applied': rows, 'state_validation': 'backend_per_operation'})


def review_packet(query, understanding, catalog, conversation_context=None):
    """Copy the complete first-stage plan and original evidence for one review."""
    def field(name):
        return understanding.get(name, []) if isinstance(understanding, dict) else getattr(understanding, name, [])
    cited = field('clause_context') or {}
    operations = cited.get('review_operations') if cited.get('unsupported_operations') else field('operations')
    return deepcopy({'query': query, 'operations': operations or field('operations'),
                     'queries': field('queries'), 'catalog': catalog,
                     'context_facts': field('context_facts'), 'scenario': field('scenario'),
                     'analysis_facts': field('analysis_facts'),
                     'historical_facts': field('historical_facts'),
                     'prohibitions': field('prohibitions'), 'normalization_notes': field('normalization_notes'),
                     'requested_output': field('requested_output'),
                     'conversation_context': [] if conversation_context is None else conversation_context})


def _result(status, code, reason, items=None):
    return {'status': status, 'reason_code': code, 'reason': reason,
            'items': deepcopy(items) if items is not None else []}


def _json_value(value):
    """Accept finite JSON data only, including in directly supplied dictionaries."""
    if type(value) in (str, bool, int) or value is None:
        return True
    if type(value) is float:
        return math.isfinite(value)
    if type(value) is list:
        return all(_json_value(item) for item in value)
    if type(value) is dict:
        return all(type(key) is str and _json_value(item) for key, item in value.items())
    return False


def _same_json(left, right):
    # Python considers True == 1 and False == 0; JSON parameter identity must not.
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_json(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_same_json(a, b) for a, b in zip(left, right))
    return left == right


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def parse_review_json(raw):
    """Strictly parse a complete JSON object, including a combined advice envelope.

    Duplicate keys at any depth and non-finite numbers invalidate the whole call.
    Callers must handle ValueError rather than salvage a partial model response.
    """
    if type(raw) is not str:
        raise ValueError('invalid_model_output')
    try:
        parsed = json.loads(raw, object_pairs_hook=_unique_object)
        if type(parsed) is not dict or not _json_value(parsed):
            raise ValueError('invalid_model_output')
        return parsed
    except (TypeError, RecursionError, OverflowError) as exc:
        raise ValueError('invalid_model_output') from exc


def order_evidence_error(operations, query=None):
    """Check provenance only; the independent model must judge the relationship."""
    for row in operations:
        if row.get('order') is None:
            continue
        evidence = row.get('order_evidence')
        if not isinstance(evidence, str) or not evidence.strip():
            return '顺序步骤缺少用户原文中的执行依赖依据，请明确先后要求。'
        if not isinstance(query, str) or not query.strip():
            return '缺少本次请求原文，无法核验顺序依据。'
        if evidence not in query:
            return '顺序依据不是本次请求的原文，不能生成顺序计划。'
    return ''


def validate_review(raw, operations, execution_support=None, query=None):
    """Return approved only for a complete, typed, unchanged affirmative review."""
    invalid = _result('blocked', 'invalid_model_output', '操作语义复核结果不完整或格式不符合协议，未生成预览。')
    try:
        if (type(operations) is not list or not operations
                or any(type(row) is not dict
                       or type(row.get('device_id')) is not str or not row['device_id']
                       or type(row.get('action')) is not str
                       or not row['action'] and not (row.get('review_role') == 'diagnostic_only' and row.get('diagnostic_reason'))
                       or type(row.get('parameters')) is not dict or not _json_value(row['parameters'])
                       for row in operations)):
            return _result('blocked', 'invalid_operation_plan', '原操作清单不完整，无法通过语义复核。')
        if type(raw) is str:
            raw = parse_review_json(raw)
        required = {'approved', 'items', 'missing_requests', 'has_negation', 'has_conditions', 'has_order', 'reason'}
        if (type(raw) is not dict or not required.issubset(raw) or not _json_value(raw)
                or any(type(raw[key]) is not bool for key in ('approved', 'has_negation', 'has_conditions', 'has_order'))
                or type(raw['reason']) is not str or type(raw['items']) is not list
                or type(raw['missing_requests']) is not list
                or any(type(item) is not str for item in raw['missing_requests'])):
            return invalid
        if len(raw['items']) != len(operations):
            return _result('blocked', 'review_incomplete', '操作语义复核没有完整覆盖全部操作，未生成预览。')
        required_item = {'index', 'matches_request', 'reason', 'device_id', 'action', 'parameters'}
        indexes = set()
        for item in raw['items']:
            if (type(item) is not dict or not required_item.issubset(item)
                    or type(item['index']) is not int or not 0 <= item['index'] < len(operations)
                    or item['index'] in indexes or type(item['matches_request']) is not bool
                    or any(type(item[key]) is not str for key in ('reason', 'device_id', 'action'))
                    or type(item['parameters']) is not dict):
                return invalid
            indexes.add(item['index'])
            original = operations[item['index']]
            if (item['device_id'] != original['device_id'] or item['action'] != original['action']
                    or not _same_json(item['parameters'], original['parameters'])):
                return _result('blocked', 'review_item_mismatch', '复核结果改变了原清单中的设备、动作或参数，未生成预览。', raw['items'])
        if inconsistent_review(raw) and not any(row.get('order') is not None or row.get('conditions') for row in operations):
            return _result('failed', 'inconsistent_review', '操作复核的总判定与逐项结论矛盾，未生成预览。', raw['items'])
        executable = [{k: v for k, v in row.items() if k not in ('review_role', 'diagnostic_reason')}
                      for row in operations if row.get('review_role') != 'diagnostic_only']
        provenance_error = order_evidence_error(executable, query)
        if provenance_error:
            return _result('blocked', 'review_order_evidence', provenance_error, raw['items'])
        support_bound = (type(execution_support) is dict
                         and _same_json(execution_support.get('operations'), executable))
        supports_conditions = support_bound and execution_support.get('conditions') is True
        orders = [row.get('order') for row in executable]
        supports_order = (support_bound and execution_support.get('order') is True
                          and all(type(value) is int for value in orders)
                          and sorted(orders) == list(range(1, len(orders) + 1)))
        for row in executable:
            if (row.get('negated') or row.get('clarification')
                    or row.get('conditions') and not (supports_conditions and raw['has_conditions'])
                    or row.get('order') is not None and not (supports_order and raw['has_order'])):
                reason = '原操作清单仍包含否定、条件、顺序或待澄清项，未生成预览。'
                if row.get('clarification') and not row.get('negated'):
                    details = dict.fromkeys(op['clarification'].strip() for op in executable if op.get('clarification'))
                    reason = '请确认操作要求：' + '；'.join(details) + ' 未生成预览。'
                return _result('blocked', 'review_plan_restriction', reason, raw['items'])
        for field, code, reason in (
            ('has_negation', 'review_negation', '请求包含操作否定，未生成预览。'),
            ('has_conditions', 'review_conditions', '请求包含执行条件，当前不能编排，未生成预览。'),
            ('has_order', 'review_order', '请求包含操作先后依赖，当前不能编排，未生成预览。'),
            ('missing_requests', 'review_missing_requests', '语义清单遗漏了原文诉求，未生成部分预览。'),
        ):
            if raw[field] and not (field == 'has_conditions' and supports_conditions
                                   or field == 'has_order' and supports_order):
                return _result('blocked', code, raw['reason'] or reason, raw['items'])
        if raw['approved'] is not True or any(item['matches_request'] is not True for item in raw['items']):
            return _result('blocked', 'review_rejected', raw['reason'] or '操作清单未通过独立语义复核，未生成预览。', raw['items'])
        return _result('approved', 'approved', raw['reason'] or '操作清单通过独立语义复核。', raw['items'])
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return invalid


def inconsistent_review(raw):
    """A contradictory verdict is neither approval nor a meaningful veto."""
    return (isinstance(raw, dict) and raw.get('approved') is False
            and isinstance(raw.get('items'), list) and bool(raw['items'])
            and all(isinstance(row, dict) and row.get('matches_request') is True for row in raw['items'])
            and raw.get('missing_requests') == []
            and all(raw.get(key) is False for key in ('has_negation', 'has_conditions', 'has_order')))


def review_operations(client, packet):
    from .request_review_budget import review_scope
    with review_scope():
        return _review_operations(client, packet)


def _review_operations(client, packet):
    """Use one review, with one bounded recheck for contradictory verdict fields."""
    if client is None:
        return _result('failed', 'model_disabled', '未启用操作语义复核模型，未生成预览。')
    try:
        # Snapshot before crossing the client boundary; no shared per-user state.
        snapshot = deepcopy(packet)
        payload = json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
        operations = snapshot['operations']
    except (TypeError, ValueError, KeyError, RecursionError, OverflowError):
        return _result('failed', 'invalid_operation_plan', '操作复核输入不完整，未生成预览。')
    try:
        from .request_review_budget import review_completion
        raw = review_completion(client, REVIEW_PROMPT, payload, kind='operation')
    except Exception as exc:
        code = model_error_code(exc)
        return _result('failed', code, MESSAGES[code])
    result = validate_review(raw, operations, snapshot.get('execution_support'), snapshot.get('query'))
    if result['reason_code'] == 'inconsistent_review':
        try:
            raw = review_completion(client, REVIEW_PROMPT + '\n上次总判定与逐项结果矛盾。请重新独立核对同一原文，保持设备和参数不变，输出一致的完整复核结果；不能为了通过而忽略真实否定、遗漏或限制。', payload, kind='operation')
            result = validate_review(raw, operations, snapshot.get('execution_support'), snapshot.get('query'))
            result['recheck_count'] = 1
            result['recheck_reason'] = 'inconsistent_review'
        except Exception as exc:
            code = model_error_code(exc)
            return _result('failed', code, MESSAGES[code])
    if result['reason_code'] in ('invalid_model_output', 'invalid_operation_plan'):
        result['status'] = 'failed'
    return result
