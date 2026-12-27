"""Server-owned readiness diagnostics for semantic review, without commands."""
from copy import deepcopy
from .advice_outcomes import independent,issue


def apply_review_action_gaps(review, context):
    """Quarantine a review-classified capability gap, never repair its action."""
    operations = context.get('operations') or []
    if (review.get('status') != 'blocked' or review.get('reason_code') != 'review_rejected'
            or context.get('identity_resolution', {}).get('status') != 'verified'
            or context.get('execution_support',{}).get('order')
            or not independent(operations)):
        return review
    rejected = [item for item in review.get('items', []) if item.get('matches_request') is False]
    def local_gap(item):
        op=operations[item['index']]
        if context.get('clause_basis'):
            return (item.get('issue_kind')=='source_not_supporting' and op.get('review_role')=='diagnostic_only'
                    and op.get('diagnostic_code')=='source_not_supporting')
        return item.get('issue_kind')=='action_not_configured'
    if (not rejected or not any(item.get('matches_request') is True for item in review.get('items', []))
            or any(not local_gap(item) for item in rejected)):
        return review
    diagnostics = deepcopy(context.get('generation_diagnostics', []))
    for item in rejected:
        index = item['index']
        diagnostics.append(dict(index=index, **issue(operations[index], item['issue_kind'], item['reason'])))
    context['generation_diagnostics'] = diagnostics
    return {**deepcopy(review), 'status':'approved', 'reason_code':'independent_action_gaps',
            'reason':'已完整核对原请求；可用独立项继续预览，缺少动作或条款支持的项已单独阻止，不使用其他动作替代。'}


def attach_generation_diagnostics(pipeline,request,understanding,context, *, allow_restrictions=False):
    if not independent(understanding.operations or []):
        return
    from .simulation_access import simulation_runtime,default_session,view_snapshot
    from .semantic_operations import validate_operation_rows
    from .answer_summary import blocked_preview_summary
    r=simulation_runtime(pipeline);sid=request.parameters.get('simulation_session_id')
    snapshot=view_snapshot(pipeline,request,r.snapshot(sid) if sid else default_session(pipeline))
    devices=[{**r.catalog.devices[d['device_id']],**d} for d in snapshot['devices']]
    rows,_,reason=validate_operation_rows(pipeline,request,snapshot,devices,r.catalog.scenarios.get(snapshot.get('scenario_id'),{}),
        understanding,isolate_parameter_errors=True,allow_restrictions=allow_restrictions)
    if reason or len(rows)!=len(context['operations']):
        return
    diagnostics=[]
    with r._lock:
        session=r._session(snapshot['session_id'])
        if session.version!=snapshot['version']:
            return
        for index,row in enumerate(rows):
            if row.get('conflict_error'):
                code, reason = 'operation_conflict', row['conflict_error']
            elif row.get('clarification_error'):
                code,reason='operation_needs_clarification',row['clarification_error']
            elif row.get('parameter_error'):
                code,reason='parameter_unresolved',row['parameter_error']
            elif row.get('unsupported'):
                code,reason='action_not_configured','该设备尚未配置所请求动作，需在自定义模块补充动作及报文映射。'
            else:
                preview=r._prepare(session,row['device_id'],row['action'],row['parameters'])
                if preview['status']=='generated':continue
                code='device_conditions_not_met'
                reason=blocked_preview_summary(preview,r.catalog.devices[row['device_id']])
            diagnostics.append(dict(index=index,**issue(row['semantic_operation'],code,reason)))
            context['operations'][index].update(review_role='diagnostic_only',diagnostic_reason=reason)
    context['generation_diagnostics']=deepcopy(diagnostics)
    if context.get('execution_support') and diagnostics:
        context['execution_support']=deepcopy(context['execution_support'])
        context['execution_support']['operations']=[{k:deepcopy(v) for k,v in op.items()
            if k not in ('review_role','diagnostic_reason')} for op in context['operations']
            if op.get('review_role') != 'diagnostic_only']
