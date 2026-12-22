"""Knowledge is validated globally; independent operation failures stay local."""
from copy import deepcopy
from .clause_proposals import UnsupportedExcerpt
from .advice_parameters import check_proposal_parameters


def issue(op, code, reason):
    return {k:deepcopy(op.get(k)) for k in ('device_id','action','source_text','order')} | dict(reason_code=code,reason=reason)


def generation_gaps(operations, profiles, resolved, assessments, context_error=''):
    rows=[]
    for op in operations:
        key,action=op.get('device_id'),op.get('action')
        params=[r for r in resolved if r['device_id']==key and r['action']==action and r.get('order')==op.get('order')]
        support=[r for r in assessments if r['device_id']==key and r['action']==action and r.get('order')==op.get('order')]
        if context_error or key not in profiles:
            code,reason='device_unresolved',context_error or '设备未能唯一对应当前目录，请明确设备名称或编号。'
        elif action not in profiles[key]:
            code,reason='action_not_configured','该设备尚未配置所需动作，请在自定义模块补充动作、参数和报文映射。'
        elif any(r['status']=='unresolved' for r in params):
            code,reason='parameter_unresolved',next(r['reason'] for r in params if r['status']=='unresolved')
        elif support and all(r['supported'] is False for r in support):
            code,reason='source_not_supporting',support[0]['reason']
        else:
            code,reason='no_supported_proposal','本次尚未形成通过校验的操作草案，请核对所需动作及其依据；不代表目录一定缺少动作或条款。'
        rows.append(issue(op,code,reason))
    return rows or [issue({},'device_unresolved' if context_error else 'no_supported_proposal',context_error or '未形成明确的操作草案，请明确设备和所需动作。')]


def independent(operations):
    shared=set()
    for op in operations:
        if not isinstance(op,dict):
            return False
        if op.get('order') is not None or op.get('order_evidence'):
            return False
        evidence=op.get('condition_evidence') or []
        if not isinstance(evidence, list) or any(not isinstance(e, dict) for e in evidence):
            return False
        if op.get('conditions') and not evidence:
            return False
        local={e.get('source_text') for e in evidence if e.get('source_text')}
        if shared & local:
            return False
        shared.update(local)
    return True


def _assessment_key(row):
    return tuple(row.get(k) for k in ('device_id', 'action', 'source_text', 'order'))


def _bind_assessments(common, items, operations, sources, profiles, validate):
    rows = common.get('operation_assessments')
    if not isinstance(rows, list) or len(rows) > 8 or not all(isinstance(r, dict) for r in rows):
        return
    keys = [_assessment_key(row) for row in rows]
    for key, row in zip(keys, rows):
        # Never infer permission or borrow citations from a different action.
        matches = [i for i in items if isinstance(i, dict) and isinstance(i.get('operation'), dict)
                   and _assessment_key({**i['operation'], 'device_id': i.get('device_id'),
                                        'action': i.get('action')}) == key]
        if 'rule_ids' not in row:
            if row.get('supported') is False:
                row['rule_ids'] = []
            elif len(matches) == 1 and keys.count(key) == 1:
                row['rule_ids'] = deepcopy(matches[0].get('rule_ids'))
    if len(operations) < 2 or not independent(operations):
        return
    # A malformed local assessment cannot authorize a draft. Missing matches
    # fail per-item validation below. Global evidence errors must still fail.
    valid = []
    for row in rows:
        try:
            validate({**common, 'operation_assessments': [row], 'instructions': []}, sources, profiles)
        except ValueError as exc:
            if str(exc) != 'operation assessment schema' or keys.count(_assessment_key(row)) != 1:
                raise
            if sum(_assessment_key(op) == _assessment_key(row) for op in operations) != 1:
                raise
            continue
        valid.append(row)
    common['operation_assessments'] = valid


def validate_candidates(raw, sources, profiles, resolved, operations, validate):
    if 'instructions' not in raw:
        return validate(raw,sources,profiles)  # Legacy single-instruction contract.
    items=raw['instructions']
    if not isinstance(items,list) or len(items)>8:
        raise ValueError('invalid instruction batch')
    common={k:deepcopy(v) for k,v in raw.items() if k!='instructions'}
    _bind_assessments(common, items, operations, sources, profiles, validate)
    base=validate({**common,'instructions':[]},sources,profiles)
    if items and not base['answer_supported']:
        raise ValueError('unsupported knowledge cannot propose operations')
    accepted,rejected=[],[]
    for item in items:
        op={**(item.get('operation') or {}),'device_id':item.get('device_id'),'action':item.get('action')} if isinstance(item,dict) and isinstance(item.get('operation') or {},dict) else {}
        try:
            checked=validate({**common,'instructions':[item]},sources,profiles)['instructions'][0]
            check_proposal_parameters([checked],resolved)
            accepted.append(checked)
        except UnsupportedExcerpt as exc:
            rejected.append(issue(op, 'source_not_supporting', str(exc)))
        except (ValueError,TypeError,KeyError):
            gap=generation_gaps([op],profiles,resolved,common.get('operation_assessments',[]))[0]
            if gap['reason_code']=='no_supported_proposal':
                gap.update(reason_code='proposal_validation_failed',reason='该项操作的结构、原文引用、动作支持或目标核验未通过，未生成该项指令。')
            rejected.append(gap)
    if rejected:
        # A model cannot erase a dependency by omitting it from one draft.
        drafts=[i.get('operation') or {} for i in items if isinstance(i,dict)]
        if len(drafts)!=len(items) or not independent(operations) or not independent(drafts):
            accepted=[]
            blocked=issue({},'dependent_tasks_blocked','请求涉及顺序或共同条件，部分操作未通过校验，本组未生成；请先核对未通过项。')
            base['generation_issues']=[blocked,*rejected]
        else:
            base['generation_issues']=deepcopy(rejected)
        base['rejected_instructions']=rejected
    if len(accepted) > 1:
        # Per-item citations and parameters are already checked. Only identity
        # uniqueness depends on the complete list after parameter resolution.
        from .clause_proposals import proposal_identity
        if len({proposal_identity(item) for item in accepted}) != len(accepted):
            raise ValueError('重复操作建议')
    base.update(instructions=accepted,instruction=accepted[0] if len(accepted)==1 else None)
    return base
