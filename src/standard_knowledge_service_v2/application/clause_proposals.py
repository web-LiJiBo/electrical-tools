"""Batch advice contracts and literal, per-operation citation provenance."""
from copy import deepcopy
import json
import re


def validate_batch(raw, sources, action_templates, validate_single):
    items = raw.get('instructions')
    if not isinstance(items, list) or len(items) > 8 or 'instruction' in raw:
        raise ValueError('instructions须为最多8项的列表，不能混用单项字段')
    common = {k: deepcopy(v) for k, v in raw.items() if k != 'instructions'}
    base = validate_single({**common, 'instruction': None}, sources)
    if not base['answer_supported'] and items:
        raise ValueError('不支持的回答不能包含操作建议')
    result, seen = [], set()
    compact = lambda text: re.sub(r'\s+', '', text)
    for item in items:
        if not isinstance(item, dict): raise ValueError('instruction')
        support = item.get('support')
        if (not isinstance(support, dict) or set(support) != {'reason', 'quotes'}
                or not isinstance(support['reason'], str) or not support['reason'].strip()
                or len(support['reason']) > 1000 or not isinstance(support['quotes'], list)
                or not 1 <= len(support['quotes']) <= 8):
            raise ValueError('操作建议必须携带支持理由和原文片段')
        clean = {k: deepcopy(v) for k, v in item.items() if k != 'support'}
        allowed = action_templates
        if action_templates is not None and any(str(k).startswith('SIM-') for k in action_templates):
            allowed = action_templates.get(clean.get('device_id'), {})
        checked = validate_single({**common, 'instruction': clean}, sources, allowed)['instruction']
        cited = set()
        for quote in support['quotes']:
            if (not isinstance(quote, dict) or set(quote) != {'rule_id', 'quote'}
                    or quote['rule_id'] not in clean['rule_ids'] or not isinstance(quote['quote'], str)
                    or not compact(quote['quote'])
                    or not any(compact(quote['quote']) in compact(text) for text in (
                        sources[quote['rule_id']][1].content,
                        (getattr(sources[quote['rule_id']][0], 'metadata', {}) or {}).get('source', {}).get('source_text', '')))):
                raise ValueError('操作支持片段须逐字来自所引用条款')
            cited.add(quote['rule_id'])
        if cited != set(clean['rule_ids']): raise ValueError('每项操作引用均须有支持片段')
        identity = (checked['device_id'], checked['action'], json.dumps(checked['parameters'], sort_keys=True),
                    (checked.get('operation') or {}).get('order'))
        if identity in seen: raise ValueError('重复操作建议')
        seen.add(identity)
        result.append({**checked, 'support': deepcopy(support)})
    return {**base, 'instructions': result, 'instruction': result[0] if len(result) == 1 else None}


def instruction_summary(items):
    return '\n'.join(f"{i['device_id']} / {i['action']}：{i['support']['reason']}" for i in items)


def operation_evidence(context, operation):
    if not context:
        return []
    if 'operations' not in context:
        return deepcopy(context.get('evidence', []))
    matches = [row for row in context['operations'] if row['device_id'] == operation['device_id']
               and row['action'] == operation['action'] and row.get('order') == operation.get('order')
               and ('parameters' not in row or 'parameters' not in operation or row['parameters'] == operation['parameters'])]
    if len(matches) != 1:
        raise ValueError('条款依据未唯一绑定本项设备、动作和步骤，请重新分析。')
    row = matches[0]
    return deepcopy(row.get('evidence', [item for item in context.get('evidence', []) if item['rule_id'] in row['rule_ids']]))
