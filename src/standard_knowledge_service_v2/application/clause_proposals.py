"""Batch advice contracts and literal, per-operation citation provenance."""
from copy import deepcopy
import json
import re


class UnsupportedExcerpt(ValueError):
    """The cited words do not establish the proposed action or state."""


# Screen clear direction errors only. Device scope, custom actions and complex
# conditions are judged against each item's excerpts in the operation review.
_DIRECTIONS = {
    'start': r'启动|起动|开启|开机|开动|投运|投入|运转|(?<!额定)运行(?!时间|记录|油泵|参数|数据)',
    'stop': r'停止|停机|停运|停用|退出运行|关闭|切除|停转|停泵',
    'open': r'分闸|拉开|断开|跳闸|开断|分位',
    'close': r'合闸|合上|闭合|合位|接通',
    'runback_power': r'回降|降功率|降低功率|功率下调|下调功率|削减功率',
    'alarm': r'报警|告警|发出警报|发出.*?信号',
}
_NEGATED = re.compile(r'(?:不得|禁止|严禁|不应|不宜|不能|不可|不允许|无需|不必|不准|未|勿|不)(?:再|直接|立即|进行|执行|发出|发|强制|自动|手动|将|投入|该|冷却|油泵|风机|断路器|设备)*$')


def verify_excerpt(action, required, quotes, sources):
    direction = action
    if required and required['field'] == 'state.running' and type(required['value']) is bool:
        direction = 'start' if required['value'] else 'stop'
    pattern = _DIRECTIONS.get(direction)
    if not pattern:
        return
    for row in quotes:
        unit, rule = sources[row['rule_id']]
        excerpt = re.sub(r'\s+', '', row['quote'])
        # Inspect the original prefix too: quoting only “启动” from “不得启动”
        # must not turn a prohibition into a positive requirement.
        original = (getattr(unit, 'metadata', {}) or {}).get('source', {}).get('source_text', '')
        for text in (original, rule.content):
            text = re.sub(r'\s+', '', text or '')
            if excerpt not in text:
                continue
            for occurrence in re.finditer(re.escape(excerpt), text):
                for match in re.compile(pattern).finditer(text, occurrence.start(), occurrence.end()):
                    if not _NEGATED.search(text[:match.start()]):
                        return
            break
    raise UnsupportedExcerpt('引用片段未明确支持该操作方向或所需状态，请核对条款中的操作要求。')


def state_claim(support, template):
    """Accept a unique explicit boolean assignment in earlier model responses."""
    if 'required_state' in support:
        return support['required_state']
    claims = re.findall(r'(?<![A-Za-z0-9_.!<>])((?:state\.|runtime_facts\.)?[a-zA-Z_]\w*?)\s*={1,2}\s*(true|false)(?![a-zA-Z0-9_])',
                        support['reason'], re.ASCII | re.I)
    if len(claims) != 1:
        return None
    name, value = claims[0]
    paths = [section + '.' + key for section, fields in template.get('simulation_effects', {}).items()
             if isinstance(fields, dict) for key in fields if name in (key, section + '.' + key)]
    if len(paths) == 1:
        return {'field': paths[0], 'value': value.lower() == 'true'}


def verify_state_effect(required, template):
    from .state_requirements import effect_matches
    if not effect_matches(template, required):
        raise ValueError('动作效果与条款所需状态不一致')


def proposal_identity(item):
    return (item['device_id'], item['action'], json.dumps(item['parameters'], sort_keys=True),
            (item.get('operation') or {}).get('order'))


def unique_assessments(rows):
    """Keep contradictory decisions separate; preserve all evidence for equal ones."""
    unique = {}
    for row in rows:
        key = (row['rule_id'], row.get('supports_answer'), row.get('support_kind'))
        if key not in unique:
            unique[key] = dict(row)
            continue
        target = unique[key]
        if row.get('condition_quotes'):
            target['condition_quotes'] = list(dict.fromkeys([
                *target.get('condition_quotes', []), *row['condition_quotes']]))
        if row.get('reason') and row['reason'] not in target.get('reason', '').splitlines():
            target['reason'] = '\n'.join(filter(None, [target.get('reason'), row['reason']]))
    return list(unique.values())


def citation_roles(ids, assessments, quoted_batch):
    # Keep all references for scope, literal evidence and per-operation checks.
    rows = unique_assessments(row for row in assessments if row['rule_id'] in ids)
    kinds = {row['rule_id']: row.get('support_kind') for row in rows}
    if len(rows) != len(kinds) or 'none' in kinds.values():
        raise UnsupportedExcerpt('操作引用的条款依据不足或判断冲突，请核对该动作的依据。')
    auxiliary = [rid for rid in ids if kinds.get(rid) == 'answer_only']
    if not auxiliary:
        return {}
    actions = [rid for rid in ids if kinds.get(rid) in ('direct_action', 'required_state')]
    if not quoted_batch or not actions or len(actions) + len(auxiliary) != len(ids):
        raise UnsupportedExcerpt('引用未明确支持该操作，只有参数范围、条件或说明不能作为动作依据。')
    return {'action_rule_ids': actions, 'auxiliary_rule_ids': auxiliary}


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
        if (not isinstance(support, dict) or set(support) - {'required_state'} != {'reason', 'quotes'}
                or not isinstance(support['reason'], str) or not support['reason'].strip()
                or len(support['reason']) > 1000 or not isinstance(support['quotes'], list)
                or not 1 <= len(support['quotes']) <= 8):
            raise ValueError('操作建议必须携带支持理由和原文片段')
        clean = {k: deepcopy(v) for k, v in item.items() if k != 'support'}
        allowed = action_templates
        if action_templates is not None and any(str(k).startswith('SIM-') for k in action_templates):
            allowed = action_templates.get(clean.get('device_id'), {})
        checked = validate_single({**common, 'instruction': clean}, sources, allowed, quoted_batch=True)['instruction']
        state_ids = {s['rule_id'] for s in common.get('support_assessments', [])
                     if s.get('support_kind') == 'required_state'}
        if state_ids.intersection(clean['rule_ids']) and allowed is not None:
            template = allowed[clean['action']]
            required = state_claim(support, template)
            verify_state_effect(required, template)
            support = {**support, 'required_state': required}
        cited = set()
        for quote in support['quotes']:
            if (not isinstance(quote, dict) or set(quote) != {'rule_id', 'quote'}
                    or quote['rule_id'] not in clean['rule_ids'] or not isinstance(quote['quote'], str)
                    or not compact(quote['quote'])
                    or not any(compact(quote['quote']) in compact(text) for text in (
                        sources[quote['rule_id']][1].content,
                        (getattr(sources[quote['rule_id']][0], 'metadata', {}) or {}).get('source', {}).get('source_text', '')))):
                raise UnsupportedExcerpt('操作依据与条款原文不一致，请核对引用内容。')
            cited.add(quote['rule_id'])
        if cited != set(clean['rule_ids']): raise UnsupportedExcerpt('部分操作依据缺少对应的条款原文，请核对引用。')
        if allowed is not None:
            state_refs = state_ids.intersection(cited)
            if state_refs:
                for rid in state_refs:
                    verify_excerpt(clean['action'], support['required_state'],
                                   [q for q in support['quotes'] if q['rule_id'] == rid], sources)
            else:
                action_ids = checked.get('action_rule_ids', cited)
                verify_excerpt(clean['action'], None,
                               [q for q in support['quotes'] if q['rule_id'] in action_ids], sources)
        identity = proposal_identity(checked)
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
