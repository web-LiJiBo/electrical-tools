"""Turn cited model advice into the same reviewed plan used by direct requests."""
from copy import deepcopy
from dataclasses import fields

from ..decomposition.models import DecompositionResult, MissingField
from ..llm_decomposition import validate_semantic_plan
from .advice_conversion import dynamic_evidence
from .semantic_resolution import normalize_plan


def independent_direct(operations):
    """Only split explicit per-item bases; keep dependencies in the joint route."""
    from .advice_outcomes import independent
    if {op.get('instruction_basis') for op in operations or []} != {'direct', 'clauses'}:
        return []
    if not independent(operations):
        return []
    direct = [op for op in operations if op['instruction_basis'] == 'direct']
    cited = {(op['device_id'], op['action']) for op in operations if op['instruction_basis'] == 'clauses'}
    if any((op['device_id'], op['action']) in cited for op in direct):
        return []
    return direct


def execute_cited_plan(pipeline, request, data, instruction, sources, snapshot, profile):
    from .request_controls import candidate_requested
    if not candidate_requested(data.get('decomposition', {})):
        return None, '本次仅要求回答或判断，未请求生成候选指令。'
    if request.parameters.get('simulation_mode') is not True:
        return None, '指令预览需要开启模拟模式；未执行设备操作。'
    instructions = instruction if isinstance(instruction, list) else [instruction]
    if not snapshot or (not instructions and not independent_direct(data.get('decomposition', {}).get('operations'))):
        return None, '建议设备与当前目录不一致。'
    from .simulation_access import simulation_runtime
    runtime = simulation_runtime(pipeline)
    profiles = profile if 'device_id' not in profile else {profile['device_id']: profile}
    original = data.get('decomposition', {})
    names = {field.name for field in fields(DecompositionResult)} - {'missing_fields', 'clause_context'}
    plan = DecompositionResult(**{key: deepcopy(value) for key, value in original.items() if key in names})
    plan.missing_fields = [MissingField(**row) for row in original.get('missing_fields', [])]
    evidence, notes, operations, operation_evidence = [], [], [], []
    rejected = deepcopy(data.get('advice',{}).get('rejected_instructions',[]))
    direct = independent_direct(plan.operations)
    direct_keys = {(op['device_id'], op['action']) for op in direct}
    for item in instructions:
        if (item['device_id'], item['action']) in direct_keys:
            return None, '条款建议与独立直接操作重复，请核对。'
        target = profiles.get(item['device_id'])
        if target is None:
            return None, '建议设备与当前目录不一致。'
        cited, warnings, conflicts = dynamic_evidence(sources, item['rule_ids'], snapshot, target)
        if conflicts:
            rejected.append(dict(device_id=item['device_id'], action=item['action'], reason='；'.join(conflicts)))
            continue
        metadata = deepcopy(item.get('operation') or {})
        if not metadata:
            metadata = next((deepcopy(row) for row in plan.operations or []
                             if row['device_id'] == item['device_id'] and row['action'] == item['action']), {})
        if not metadata:
            return None, '条款建议缺少原文设备和操作限制清单，不能省略条件生成。'
        originals = [row for row in plan.operations or []
                     if row['device_id'] == item['device_id'] and row['action'] == item['action']]
        if len(originals) > 1:
            originals = [row for row in originals if row.get('order') == metadata.get('order')
                         and row.get('parameters') == item['parameters']]
            if len(originals) != 1:
                return None, '条款建议未明确对应原请求的哪一步，请核对操作顺序。'
        unresolved = [row for row in (originals or [op for op in plan.operations or [] if op['device_id']==item['device_id']])
                      if row.get('clarification')]
        if unresolved:
            frozen = False
            for row in unresolved:
                resolved = [p for p in data.get('advice_parameter_resolution',[]) if p.get('device_id')==row['device_id']
                    and p.get('action')==row['action'] and p.get('order')==row.get('order') and p.get('status')=='resolved']
                if row.get('clarification_kind')=='parameter_unresolved' and len(resolved)==1:
                    continue
                rejected.append(dict(device_id=row['device_id'],action=row['action'],reason=row['clarification'],
                                     reason_code='operation_needs_clarification'))
                frozen = True
            if frozen:
                continue
        if originals:
            # A second suggestion cannot remove or invent already identified restrictions.
            for key in ('conditions', 'condition_evidence', 'order', 'order_evidence', 'target_text', 'owner_id', 'source_text', 'parameter_evidence'):
                metadata[key] = deepcopy(originals[0].get(key, '' if key == 'order_evidence' else None))
        operation = {key: deepcopy(metadata.get(key, '' if key == 'order_evidence' else None)) for key in
                     ('target_text', 'owner_id', 'source_text', 'parameter_evidence', 'condition_evidence', 'conditions', 'order', 'order_evidence')}
        if direct:
            operation['instruction_basis'] = 'clauses'
        operation.update(device_id=item['device_id'], action=item['action'],
                         parameters=deepcopy(item['parameters']), negated=False, clarification='')
        operations.append(operation)
        evidence.extend(cited); notes.extend(warnings)
        operation_evidence.append(dict(device_id=item['device_id'], action=item['action'],
                                       parameters=deepcopy(item['parameters']), rule_ids=item['rule_ids'],
                                       order=operation['order'], evidence=deepcopy(cited),
                                       support=deepcopy(item.get('support', {}))))
    # Preserve the original direct operation, including its restrictions and parameters.
    # An empty evidence list is local to that operation and never inherited by a cited one.
    for op in direct:
        operations.append(deepcopy(op))
        operation_evidence.append(dict(device_id=op['device_id'], action=op['action'],
            order=op.get('order'), instruction_basis='direct', rule_ids=[], evidence=[]))
    if not operations:
        return None, '；'.join(row['reason'] for row in rejected) or '未形成受来源支持的操作。'
    # An omitted step cannot remove a dependency from a sequential request.
    from .advice_outcomes import independent
    if not independent(plan.operations or []) and len(operations) != len(plan.operations or []):
        return None, '顺序或共同条件操作缺少受条款支持的完整步骤，请核对各项依据。'
    errors = validate_semantic_plan({'operations': operations, 'queries': plan.queries or []})
    if errors:
        return None, '条款操作清单格式不完整：' + '；'.join(errors)
    requested = {(row['device_id'], row['action']) for row in plan.operations or [] if not row.get('negated')}
    proposed = {(row['device_id'], row['action']) for row in operations}
    rejected += [dict(device_id=key, action=action, reason='条款未形成该项操作的支持建议。')
                 for key, action in sorted(requested - proposed)
                 if not any(r['device_id'] == key and r['action'] == action for r in rejected)]
    for row in rejected:
        assessments=[a for a in data.get('advice',{}).get('operation_assessments',[])
                     if a['device_id']==row['device_id'] and a['action']==row['action']]
        if assessments and all(a.get('supported') is False for a in assessments):
            row['reason_code']='source_not_supporting'
            row['reason']=assessments[0]['reason']
        elif not instructions:
            row['reason'] = next((i['reason'] for i in data['advice'].get('generation_issues', [])
                                  if (i.get('device_id'), i.get('action')) == (row['device_id'], row['action'])),
                                 data['advice'].get('unable_reason') or row['reason'])
    diagnostics = []
    for row in rejected:
        original_row = next((op for op in plan.operations or [] if op['device_id'] == row['device_id']
                             and op['action'] == row['action']), None)
        if original_row:
            diagnostics.append({**deepcopy(original_row), 'review_role':'diagnostic_only', 'diagnostic_reason':row['reason'],
                                'diagnostic_code':row.get('reason_code','no_supported_proposal')})
            plan.queries = [*(plan.queries or []), dict(device_id=row['device_id'], target_text=original_row['target_text'],
                owner_id=original_row['owner_id'], source_text=original_row['source_text'], query_kind='standard_query',
                requested_action=row['action'], requested_fields=[], clarification='')]
    plan.operations = operations
    if not any(row['query_kind'] in ('standard_query', 'assessment') for row in plan.queries or []):
        first = operations[0]
        plan.queries = [*(plan.queries or []), {'device_id': first['device_id'],
            'target_text': first['target_text'], 'owner_id': first['owner_id'],
            'source_text': request.query, 'query_kind': 'standard_query', 'requested_action': '',
            'requested_fields': [], 'clarification': ''}]
    plan.scenario['instruction_basis'] = 'direct'
    plan = normalize_plan(plan, request.query, runtime.catalog, request.parameters, request.conversation_context)
    for row, operation in zip(operation_evidence, plan.operations):
        row['parameters'] = deepcopy(operation['parameters'])
    plan.clause_context = {
        'session_id': snapshot['session_id'], 'snapshot_version': snapshot['version'],
        'catalog_version': runtime._catalog_version(), 'evidence': deepcopy(evidence),
        'operations': operation_evidence,
        'review_operations': [{**deepcopy(op), 'review_role':'candidate'} for op in plan.operations] + diagnostics,
        'unsupported_operations': deepcopy(rejected),
        'analysis_summary': data['advice'].get('summary', ''),
        'drafts': [{key:deepcopy(item.get(key)) for key in ('device_id','action','parameters','text')}
                   | {'order':(item.get('operation') or {}).get('order')} for item in instructions],
        'limitations': deepcopy([s for s in data['advice'].get('suggestions', []) if s.get('purpose') == 'limitation']),
        'sources': [{'rule_id': rid, 'quote': sources[rid][1].content,
                     'source_text': sources[rid][0].metadata.get('source', {}).get('source_text', sources[rid][1].content)}
                    for rid in dict.fromkeys(rid for item in instructions for rid in item['rule_ids'])],
        'device_snapshot': deepcopy(data['advice'].get('device_snapshots') or data['advice'].get('device_snapshot')),
        'scope': 'simulation_candidate_only_not_formal_standard_approval'}
    execution_request = deepcopy(request)
    execution_request.parameters['simulation_session_id'] = snapshot['session_id']
    response = pipeline._analyze_decomposed(execution_request, plan, process_questions=False, emit_audit=False)
    result = response.data
    for key in ('simulation_preview', 'simulation_batch', 'simulation_plan', 'candidate_instruction',
                'operation_review', 'query_results', 'clarification_required', 'clarification_questions',
                'control_block_reason', 'simulation_session_id', 'simulation_factual', 'devices'):
        if key in result:
            data[key] = deepcopy(result[key])
    data['clause_operation_plan'] = plan.to_dict()
    data['advice']['evidence'], data['advice']['analysis_notes'] = evidence, notes
    reason = result.get('control_block_reason') or result.get('answer', {}).get('text', '')
    generated = response.status == 'generated' or result.get('simulation_preview',{}).get('status')=='generated' or any(
        row.get('preview',{}).get('status')=='generated' for row in result.get('simulation_batch',{}).get('items',[]))
    data['advice']['conversion'] = {'status': 'generated' if generated else 'blocked',
        'reason': reason, 'rule_ids': list(dict.fromkeys(rid for item in instructions for rid in item['rule_ids'])), 'basis': 'cited_unified_operation_plan' if instructions else 'direct'}
    data['advice']['unsupported_operations'] = rejected
    data.setdefault('answer', {}).setdefault('text', '')
    summary = result.get('answer', {}).get('text', '')
    if rejected and generated and not result.get('simulation_plan'):
        items = (result.get('simulation_batch') or {}).get('items') or []
        ready = sum((i.get('preview') or {}).get('status') == 'generated' for i in items) if items else 1
        total = len(operations) + len(rejected)
        if ready and total >= ready:
            data['partial_summary'] = dict(total=total, ready=ready, blocked=total-ready)
            line = f'共请求{total}项操作，{ready}项可预览，{total-ready}项未生成。尚未执行。'
            first, sep, rest = summary.partition('\n')
            summary = line + (sep + rest if first.startswith('已识别') else '\n' + summary)
    data['answer']['text'] += '\n' + summary
    if rejected and not all(row['reason'] in data['answer']['text'] for row in rejected):
        data['answer']['text'] += '\n' + '\n'.join(
            f"{runtime.catalog.devices.get(row['device_id'],{}).get('display_name', row['device_id'] or '未识别操作')}：{row['reason']}"
            for row in rejected)
    return 'partial' if rejected and generated else response.status, ''
