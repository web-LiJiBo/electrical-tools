"""Knowledge is validated globally; independent operation failures stay local."""
from copy import deepcopy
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
        if op.get('conditions') and not evidence:
            return False
        local={e.get('source_text') for e in evidence if e.get('source_text')}
        if shared & local:
            return False
        shared.update(local)
    return True


def validate_candidates(raw, sources, profiles, resolved, operations, validate):
    if 'instructions' not in raw:
        return validate(raw,sources,profiles)  # Legacy single-instruction contract.
    items=raw['instructions']
    if not isinstance(items,list) or len(items)>8:
        raise ValueError('invalid instruction batch')
    common={k:deepcopy(v) for k,v in raw.items() if k!='instructions'}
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
        except (ValueError,TypeError,KeyError):
            gap=generation_gaps([op],profiles,resolved,raw.get('operation_assessments',[]))[0]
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
    if accepted:
        # Retain cross-item duplicate detection after checking items separately.
        validate({**common,'instructions':accepted},sources,profiles)
    base.update(instructions=accepted,instruction=accepted[0] if len(accepted)==1 else None)
    return base
