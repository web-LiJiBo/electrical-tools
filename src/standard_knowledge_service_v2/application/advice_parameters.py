"""Program-owned target resolution shared by advice and the execution planner."""
from .action_parameters import bind_business_parameters, resolve_operation_parameters


def parameter_context(query, parameters, understanding, devices, profiles):
    rows=[]
    operations=understanding.get('operations', [])
    try:
        bindings=bind_business_parameters(operations, profiles, parameters.get('action_parameters', {}))
        binding_error=''
    except ValueError as exc:
        bindings=[{} for _ in operations]
        binding_error=str(exc)
    scoped = bool(operations) and all(op.get('action') in profiles.get(
        op.get('device_id'), {}).get('actions', {}) for op in operations)
    for device in devices:
        for action, template in profiles[device['device_id']].get('actions', {}).items():
            if not template.get('parameter'):
                continue
            matching=[(op, bindings[index]) for index,op in enumerate(operations)
                      if op.get('device_id')==device['device_id'] and op.get('action')==action]
            if scoped and not matching:
                continue
            for op, supplied in matching or [({}, {})]:
                text=op.get('source_text') or query
                values, sources, reason=resolve_operation_parameters(text, template, op.get('parameters', {}),
                    supplied, op, device, operations=operations)
                if binding_error:
                    values,sources,reason={},[],binding_error
                configured=device.get('runtime_facts', {}).get(template.get('configured_parameter_fact'))
                rows.append(dict(device_id=device['device_id'],action=action,order=op.get('order'),
                    source_text=op.get('source_text',''),status='unresolved' if reason else 'resolved',
                    parameters=values,parameter_sources=sources,reason=reason,unit=template.get('unit',''),
                    configured_target=configured,differs_from_configuration=bool(values and configured is not None
                        and values.get(template['parameter'])!=configured)))
    return rows


def check_proposal_parameters(instructions, rows):
    """No rewriting of contradictory model targets or fallback on unresolved input."""
    for item in instructions:
        matches=[r for r in rows if r['device_id']==item['device_id'] and r['action']==item['action']
            and r['order']==(item.get('operation') or {}).get('order')]
        if len(matches)!=1:
            if matches: raise ValueError('ambiguous target resolution')
            continue  # Parameterless actions are validated by their device template.
        row=matches[0]
        if row['status']!='resolved':
            raise ValueError('unresolved target')
        if any(k in item['parameters'] and item['parameters'][k]!=v for k,v in row['parameters'].items()):
            raise ValueError('proposal target differs from resolved target')
        item['parameters']={**row['parameters'],**item['parameters']}
