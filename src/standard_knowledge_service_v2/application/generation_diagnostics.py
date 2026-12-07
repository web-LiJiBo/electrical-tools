"""Server-owned readiness diagnostics for semantic review, without commands."""
from copy import deepcopy
from .advice_outcomes import independent,issue


def attach_generation_diagnostics(pipeline,request,understanding,context):
    if not independent(understanding.operations or []):
        return
    from .simulation_access import simulation_runtime,default_session,view_snapshot
    from .semantic_operations import validate_operation_rows
    from .answer_summary import blocked_preview_summary
    r=simulation_runtime(pipeline);sid=request.parameters.get('simulation_session_id')
    snapshot=view_snapshot(pipeline,request,r.snapshot(sid) if sid else default_session(pipeline))
    devices=[{**r.catalog.devices[d['device_id']],**d} for d in snapshot['devices']]
    rows,_,reason=validate_operation_rows(pipeline,request,snapshot,devices,r.catalog.scenarios.get(snapshot.get('scenario_id'),{}),
        understanding,isolate_parameter_errors=True)
    if reason or len(rows)!=len(context['operations']):
        return
    diagnostics=[]
    with r._lock:
        session=r._session(snapshot['session_id'])
        if session.version!=snapshot['version']:
            return
        for index,row in enumerate(rows):
            if row.get('parameter_error'):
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
