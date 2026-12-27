"""Post-retrieval model advice. Model text is never executable authority."""
import json
import re
from copy import deepcopy

from ..llm_decomposition import extract_json_object
from ..decomposition.model_errors import MESSAGES, model_error_code
from .advice_conversion import advice_context
from .answer_integrity import invalidate_answer
from ..knowledge.source_quality import audit_source_quality


def _complete_advice(client, prompt, packet, *, combined):
    """Retry a confirmed output cutoff once, without accepting any partial JSON."""
    from .request_review_budget import review_completion, review_scope
    from ..decomposition.model_errors import ModelCallError
    payload = json.dumps(packet, ensure_ascii=False)
    with review_scope() as budget:
        try:
            if combined:
                return review_completion(client, prompt, payload, kind='combined')
            return client.complete(prompt, payload)
        except ModelCallError as exc:
            if exc.code != 'output_truncated' or budget.counts.get('truncation'):
                raise
        concise = prompt + '\n上次输出超长。只评估实际采用的来源，省略可选建议和重复说明。保留全部任务、原文证据、否定、限制及必填字段，理由各用一句。'
        return review_completion(client, concise, payload, kind='truncation')


def concise_advice_text(summary, suggestions):
    """The answer is a summary; detailed suggestions remain separately visible."""
    text = summary.strip() or '\n'.join(dict.fromkeys(s['text'] for s in suggestions if s.get('text')))
    # Only remove an isolated internal field assignment, not prose qualifiers
    # or ordinary numbers/units. The original summary remains in advice.
    return re.sub(r'[（(]\s*[A-Za-z]\w*_\w+\s*=\s*(?:[-+]?\d+(?:\.\d+)?|true|false)\s*[)）]', '', text)


def show_conversion_status(data):
    conversion=data.get('advice',{}).get('conversion',{})
    if conversion.get('status')=='blocked':
        answer=data.setdefault('answer',{})
        answer['text']='本次未生成指令：'+conversion.get('reason','设备校验未通过')+'\n条款分析（不代表生成结果）：'+answer.get('text','')


from .advice_prompt import PROMPT


def _advice_failure(data):
    code=data['advice'].get('error_code','invalid_model_output')
    reason=('条款分析未完成：建议结构、引用或数值依据核验未通过，请核对后重试。' if code=='invalid_model_output'
            else '条款分析未完成：'+MESSAGES.get(code,'模型请求未完成，请稍后重试。'))
    if (data.get('advice_output_review') or {}).get('validation_error') == 'unsupported condition':
        reason = '部分条件无法从引用原文核实，已撤回相关推断，未生成指令。'
        excerpt = (data['advice_output_review'].get('verified_excerpt') or '').strip()
        if excerpt:
            reason += '\n可核对的原文片段（仅供参考）：“' + excerpt + '”'
    from .request_controls import candidate_requested
    understanding=data.get('decomposition') or {}
    if candidate_requested(understanding) and code == 'invalid_model_output':
        operations=understanding.get('operations') or []
        keys={(r.get('device_id'),r.get('action'),r.get('order')) for r in operations}
        rows=data.get('advice_parameter_resolution') or []
        gaps=[row['reason'] for row in rows if row.get('status')=='unresolved' and row.get('reason')
              and ((row.get('device_id'),row.get('action'),row.get('order')) in keys or not keys and len(rows)==1)]
        if gaps:reason+='\n已知参数问题：'+'；'.join(dict.fromkeys(gaps))
    data['advice'].update(answer_supported=False, unable_reason=reason)
    invalidate_answer(data,reason)


def _withdraw_unverified_formal_answer(data, needs_formal_citation):
    """A failed model call cannot restore authority absent from source metadata."""
    if needs_formal_citation and not data.get('source_quality', {}).get('formal_citation_ready'):
        reason = '现有候选来源的标准编号、版本或完整适用范围尚未核验，无法按要求提供已确认适用的正式标准结论；需补充原标准及检修试验依据，不能据此直接允许合闸。'
        data['advice'].update(answer_supported=False, unable_reason=reason,
                              support_decision_source='backend_source_quality')
        invalidate_answer(data, reason)


class GroundedAdviceService:
    def __init__(self, client=None):
        self.client = client

    def enrich(self, pipeline, request, data, *, review_context=None):
        from .request_review_budget import review_scope
        with review_scope() as budget:
            try:
                return self._enrich(pipeline, request, data, review_context=review_context)
            finally:
                data['ai_review'] = budget.summary()

    def _enrich(self, pipeline, request, data, *, review_context=None):
        needs_formal_citation = bool(re.search(r'(?:编号|标准号).*(?:版本|版次)|(?:版本|版次).*(?:编号|标准号)', request.query, re.S))
        data['advice'] = {'status': 'unavailable', 'source': 'not_generated',
                          'summary': '', 'suggestions': [], 'instruction': None,
                          'reason_code': 'model_disabled',
                          'notice': '未启用建议模型或模型不可用，保留来源回答，不生成模型建议'}
        for key in ('simulation_preview', 'instruction_generation'):
            data.pop(key, None)
        if data.get('candidate_instruction'):
            data['candidate_instruction']['payload'] = {}
        if self.client is None and not needs_formal_citation:
            return None
        # In model-advice mode, old pre-model candidates are explanatory only.
        if data.get('candidate_instruction'):
            data['candidate_instruction']['payload'] = {}
            data['candidate_instruction']['explanation'] = '须经检索后模型建议与通用设备模板校验，当前尚未形成可执行建议'
            data.setdefault('answer', {})
            data['answer']['text'] = '来源条款：' + str(data.get('selected_rule', {}).get('content', '')) + '\n尚未形成经模型建议与通用设备模板校验的可执行指令。'
        repository = pipeline.retriever.repository
        matching = data.get('matching', {})
        shared = {r['rule_id']: r.get('content') for r in matching.get('rules', [])}
        ids = [data.get('selected_rule', {}).get('rule_id'), *shared]
        groups = matching.get('task_sources', [])
        limit = getattr(getattr(pipeline, 'retrieval_settings', None), 'top_k_rules', 22)
        if groups:
            from .task_sources import balanced_ids
            ids = balanced_ids(groups, ids)
        sources = {}
        for rid in dict.fromkeys(ids):
            if len(sources) >= limit:
                if not groups:
                    break
                if rid not in shared:
                    continue
            unit = repository.unit_for_rule(rid) if rid else None
            rule = next((r for r in unit.rules if r.rule_id == rid), None) if unit else None
            if rule and rule.content and not ('仅' in rule.operation and '标题' in rule.operation
                    or rule.operation == '清单缺失' or rule.operation.startswith('保留原始')):
                sources[rid] = (unit, rule)
        if groups and len(sources) > limit:
            from .task_sources import prioritize_shared
            operations = data.get('decomposition', {}).get('operations', [])
            order = prioritize_shared(list(sources), groups, operations, shared, limit)
            sources = {rid: sources[rid] for rid in order[:limit]}
        if not sources:
            data['advice']['reason_code'] = 'no_sources'
            data['advice']['notice'] = '没有可供梳理的正文来源，不调用建议模型'
            data['advice']['conversion'] = {'status':'not_proposed','reason_code':'no_sources',
                'reason':'本次未检索到可供分析的条款正文，不能据此生成条款指令。'}
            _withdraw_unverified_formal_answer(data, needs_formal_citation)
            return None
        understanding = data.get('decomposition', {})
        from .clause_operation_bridge import independent_direct
        direct = independent_direct(understanding.get('operations'))
        if direct:
            scoped = [op for op in understanding['operations'] if op['instruction_basis'] == 'clauses']
            understanding = {**understanding, 'operations': scoped,
                             'actions': list(dict.fromkeys(op['action'] for op in scoped))}
        analysis_only = (understanding.get('request_controls') or {}).get('analysis_only') is True
        quality = {rid: audit_source_quality(u, r) for rid, (u, r) in sources.items()}
        data['source_quality'] = {'formal_citation_ready': all(q['formal_citation_ready'] for q in quality.values()),
                                  'sources': [{'rule_id': rid, **q} for rid, q in quality.items()],
                                  'notice': '来源质量审计仅核对现有元数据；不补造标准编号、版本或适用限值'}
        if self.client is None:
            _withdraw_unverified_formal_answer(data, needs_formal_citation)
            return None
        runtime, snapshot, devices, profiles, context_error = advice_context(pipeline, request,
            entities=understanding.get('entities', []), multiple=True,
            tasks=[row for section in ('operations', 'queries', 'prohibitions')
                   for row in understanding.get(section) or []])
        devices = devices or []
        device = devices[0] if len(devices) == 1 else None
        profile = profiles.get(device['device_id'], {}) if device else {}
        def templates(p):
            return {a: {k: deepcopy(t.get(k)) for k in ('parameter', 'unit', 'minimum', 'maximum',
                     'configured_parameter_fact', 'display_name', 'expected_feedback', 'simulation_effects')}
                    for a, t in p.get('actions', {}).items()}
        from .request_controls import candidate_requested
        packet = {'query': request.query, 'device': device,
                  'instruction_requested': candidate_requested(understanding),
                  'understanding': {k: understanding[k] for k in ('intent', 'entities', 'actions', 'constraints', 'scenario', 'request_controls', 'requested_output', 'operations', 'queries', 'prohibitions', 'context_facts', 'analysis_facts') if k in understanding},
                  'assessment': data.get('device_assessment'),
                  'allowed_actions': list(profile.get('actions', {})),
                  'action_templates': {action: {'parameter': t.get('parameter'), 'unit': t.get('unit'),
                        'minimum': t.get('minimum'), 'maximum': t.get('maximum'),
                        'source_scope': t.get('source_scope', 'synthetic_test_fixture'),
                        'expected_feedback': t.get('expected_feedback', {}),
                        'configured_parameter_fact': t.get('configured_parameter_fact'),
                        'simulation_effects': deepcopy(t.get('simulation_effects', {})),
                        'scope': 'simulation_only', 'display_name': t.get('display_name', action)}
                        for action, t in profile.get('actions', {}).items()},
                  'devices': [{**d, 'allowed_actions': list(profiles[d['device_id']]['actions']),
                               'action_templates': templates(profiles[d['device_id']])} for d in devices],
                  'clauses': [{'rule_id': rid, 'standard_id': u.standard_id, 'version': u.version,
                               'chapter_path': u.chapter_path, 'quote': r.content, 'source_text': u.metadata.get('source', {}).get('source_text', r.content), 'action': r.action,
                               'condition': r.condition, 'manual_review_required': u.metadata.get('audit', {}).get('manual_review_required', False),
                               'source_quality': {key: value for key, value in quality[rid].items()
                                                  if key not in ('source_text', 'source_location')}}
                              for rid, (u, r) in sources.items()]}
        if groups:
            packet['task_sources'] = [
                dict(operation_indices=g['operation_indices'],
                     rule_ids=[rid for rid in g['rule_ids'] if rid in sources])
                for g in groups]
        if packet['instruction_requested']:
            groups = getattr(getattr(runtime, 'catalog', None), 'scenarios', {}).get('all_devices', {}).get('groups', {})
            groups = list(groups.values()) if isinstance(groups, dict) else groups
            from .state_requirements import state_targets
            packet['state_targets'] = state_targets(understanding.get('operations') or [], profiles, groups)
        prompt = PROMPT
        if direct:
            packet['independent_direct_operations'] = direct
            prompt += '\n本次仅对understanding.operations评估条款支持。independent_direct_operations是另行校验的直接请求，不为其填写建议、评估、引用或指令。'
        structured = (request.parameters.get('structured_assessment') is True
                      and not packet['instruction_requested'] and not understanding.get('operations'))
        if structured:
            from .measurement_input import SUMMARY_FORMAT
            prompt += SUMMARY_FORMAT
            name = request.parameters.get('measurement_name')
            if isinstance(name, str) and name and name in request.query:
                packet['measurement_name'] = name
        from .advice_parameters import parameter_context
        from .clause_review import adopted_facts, suggested_target
        facts = adopted_facts(data.get('simulation_inputs'), devices)
        if facts:
            packet['adopted_current_facts'] = facts
        packet['resolved_parameters'] = parameter_context(request.query, request.parameters, understanding, devices, profiles)
        data['advice_parameter_resolution'] = deepcopy(packet['resolved_parameters'])
        from .analysis_intervals import analysis_groups, readonly_hypothesis
        labels = {}
        for p in getattr(getattr(runtime,'catalog',None),'devices',{}).values():
            for fields in ('runtime_fact_fields','state_fields'):
                for key,spec in p.get(fields,{}).items():
                    if spec.get('display_name'):
                        labels.setdefault(key,set()).add(spec['display_name'])
        packet['analysis_intervals'] = analysis_groups(understanding, labels) if readonly_hypothesis(understanding) else []
        if review_context is not None:
            from .operation_review import REVIEW_PROMPT
            prompt += '\n' + REVIEW_PROMPT + '\n本次合并两项任务。操作复核只以operation_review_request为输入：其query才是完整用户原文，operations/queries/catalog/conversation_context也全部读取该嵌套对象；顶层query仅用于advice的条款分析，不能用条款子问题替代原请求核对操作。只输出JSON对象 {"operation_review":复核协议对象,"advice":上述建议协议对象}。原操作清单不可改写。advice.instructions必须为空数组，操作预览只能来自独立校验后的原始清单。'
            packet['operation_review_request'] = review_context
            data['operation_review'] = {'status': 'failed', 'reason': '操作语义复核尚未完成。', 'reason_code': 'not_completed'}
        try:
            raw = _complete_advice(self.client, prompt, packet, combined=review_context is not None)
        except Exception as exc:
            # Do not echo provider responses, exception text or secrets to users/audits.
            code = model_error_code(exc)
            data['advice'].update(reason_code=code, error_code=code, notice=MESSAGES[code])
            if review_context is not None:
                data['operation_review'] = {'status': 'failed', 'reason': '操作语义复核未完成，请稍后重试。', 'reason_code': code}
            _advice_failure(data)
            _withdraw_unverified_formal_answer(data, needs_formal_citation)
            return 'uncertain'
        try:
            if review_context is not None:
                from .operation_review import parse_review_json
                parsed = parse_review_json(raw)
            else:
                parsed = raw
            if review_context is not None:
                from .operation_review import validate_review
                data['operation_review'] = validate_review(parsed.get('operation_review'), review_context['operations'],
                    review_context.get('execution_support'), review_context.get('query'))
                parsed = parsed['advice']
                if parsed.get('instruction') is not None or parsed.get('instructions'):
                    raise ValueError('Combined review must not propose executable replacements')
            def validate_output(parsed):
                from .advice_evidence import restore_diagnostic_quotes
                from .state_requirements import bind_state_requirements
                state_checks = bind_state_requirements(parsed, packet, profiles)
                restore_diagnostic_quotes(parsed, packet['clauses'])
                checks, text = [], ''
                if packet['analysis_intervals']:
                    from .analysis_intervals import prepare_numeric_advice
                    parsed, checks, text = prepare_numeric_advice(parsed, packet['analysis_intervals'], packet['clauses'])
                else:
                    parsed.pop('numeric_assessments', None)
                from .advice_outcomes import validate_candidates
                advice = validate_candidates(parsed, sources, {key: p['actions'] for key, p in profiles.items()},
                    packet['resolved_parameters'],understanding.get('operations',[]),self._validate)
                if state_checks:
                    advice['state_matches'] = state_checks
                if packet['analysis_intervals']:
                    advice['numeric_checks'] = checks
                    if text and advice['answer_supported'] and not structured:
                        advice['model_summary'] = advice['summary']
                        advice['summary'] = text
                from .advice_evidence import UnsupportedCondition, check_claims
                if not packet['instruction_requested'] and not understanding.get('operations'):
                    from .advice_evidence import separate_conditions
                    separate_conditions(advice, packet['clauses'])
                try:
                    check_claims(advice, packet['clauses'], request.query)
                except UnsupportedCondition:
                    # Only literal, complete source text is safe to show on failure.
                    if not needs_formal_citation:
                        for source in packet['clauses']:
                            excerpt = (source.get('source_text') or '').strip()
                            if source['rule_id'] in advice['rule_ids'] and 0 < len(excerpt) <= 180:
                                excerpts.append(excerpt)
                    raise
                return advice
            excerpts = []
            from .advice_output_review import review_advice_output
            reserve = int(packet['instruction_requested'] and review_context is None)
            advice, report = review_advice_output(self.client, prompt if structured or direct else PROMPT, packet, parsed, validate_output, reserve=reserve)
            if advice is None and excerpts and report.get('validation_error') == 'unsupported condition':
                report['verified_excerpt'] = excerpts[0]
            data['advice_output_review'] = report
            if advice is None:
                from ..decomposition.model_errors import ModelCallError
                raise ModelCallError(report['reason_code'])
            drafts = advice.get('instructions', [advice['instruction']] if advice['instruction'] else [])
            if drafts and packet['instruction_requested'] and not analysis_only:
                from .draft_consistency import review_drafts
                before_drafts = deepcopy(drafts)
                drafts, report = review_drafts(self.client, request.query,
                    request.parameters.get('action_parameters', {}), drafts, profiles,
                    reserve=1, catalog=list(runtime.catalog.devices.values()),
                    scenario=getattr(runtime.catalog, 'scenarios', {}).get('all_devices'))
                data['draft_consistency'] = report
                if report['failed_indexes']:
                    from .advice_outcomes import independent, issue
                    reason = report.get('reason') or '该项指令草案未通过后台一致性复核，暂未生成指令，请重新分析。'
                    failed = [issue({**(before_drafts[i].get('operation') or {}),
                        'device_id':before_drafts[i]['device_id'],'action':before_drafts[i]['action']},
                        'draft_review_failed', reason) for i in report['failed_indexes']]
                    advice['rejected_instructions'] = [*advice.get('rejected_instructions', []), *failed]
                    advice['generation_issues'] = [*advice.get('generation_issues', []), *failed]
                    if not independent(understanding.get('operations') or []) or not independent(
                            [item.get('operation') or {} for item in before_drafts]):
                        drafts = []
                        advice['generation_issues'].insert(0, issue({},'dependent_tasks_blocked',
                            '顺序或共同条件操作中存在未通过复核的草案，本组暂未生成指令。'))
                advice.update(instructions=drafts, instruction=drafts[0] if len(drafts)==1 else None)
        except Exception as exc:
            from ..decomposition.model_errors import ModelCallError
            code = model_error_code(exc) if isinstance(exc, ModelCallError) else 'invalid_model_output'
            data['advice'].update(reason_code=code, error_code=code, notice=MESSAGES[code])
            if review_context is not None:
                data['operation_review'] = {'status': 'failed', 'reason': '操作语义复核未完成，请稍后重试。', 'reason_code': code}
            _advice_failure(data)
            _withdraw_unverified_formal_answer(data, needs_formal_citation)
            # Defer independent previews until the response layer has withdrawn invalid citations.
            if (direct and snapshot and not context_error and not analysis_only and review_context is None
                    and packet['instruction_requested'] and data.get('advice_output_review', {}).get('validation_error') == 'citations'):
                data['_direct_snapshot'] = {key: snapshot[key] for key in ('session_id', 'version')}
            return 'uncertain'
        cited_quality = [quality[rid] for rid in advice['rule_ids']]
        if advice['answer_supported'] and needs_formal_citation and (
                not cited_quality or any(not item['formal_citation_ready'] for item in cited_quality)):
            reason = '现有候选来源的标准编号、版本或完整适用范围尚未核验，无法按要求提供已确认适用的正式标准结论；需补充原标准及检修试验依据，不能据此直接允许合闸。'
            advice.update(answer_supported=False, unable_reason=reason, rule_ids=[], instruction=None, instructions=[])
            advice['summary'] = reason
            advice['support_assessments'] = [{'rule_id': rid, 'supports_answer': False,
                'reason': '正式标准身份或适用范围待核验，仅保留诊断说明'} for rid in sources]
            for suggestion in advice['suggestions']:
                suggestion['purpose'] = 'limitation'
        data['advice'] = {'status': 'generated' if advice['answer_supported'] else 'unsupported', 'source': 'llm', **advice,
                          'notice': '模型建议待人工复核；引用存在不代表语义或适用性已审定'}
        instructions = advice.get('instructions', [advice['instruction']] if advice['instruction'] else [])
        data['advice']['instructions'] = instructions
        if instructions and all('support' in i for i in instructions):
            from .clause_proposals import instruction_summary
            data['advice']['operation_summary'] = instruction_summary(instructions)
            data['advice']['suggestions'] = [s for s in advice['suggestions'] if s.get('purpose') == 'limitation']
        cited = list(dict.fromkeys(advice['rule_ids'] + [rid for s in advice['suggestions'] if s.get('purpose', 'support') == 'support' for rid in s['rule_ids']]
                     + [rid for i in instructions for rid in i['rule_ids']]))
        data['advice']['sources'] = [c for c in packet['clauses'] if c['rule_id'] in cited]
        diagnostic_ids = {rid for s in advice['suggestions'] if s.get('purpose') == 'limitation' for rid in s['rule_ids']}
        data['advice']['diagnostic_sources'] = [{**c, 'adopted': False, 'usage': 'limitations_only'}
            for c in packet['clauses'] if c['rule_id'] in diagnostic_ids]
        data['advice']['device_snapshot'] = device
        data['advice']['device_snapshots'] = devices
        if data.get('candidate_instruction'):
            data['candidate_instruction']['payload'] = {}
        if structured and advice['answer_supported']:
            from .measurement_check import finalize
            finalize(data, request.query)
            advice = data['advice']
        advice_text = concise_advice_text(data['advice']['summary'], data['advice']['suggestions'])
        if not advice['answer_supported']:
            data['advice']['conversion'] = {'status': 'not_proposed', 'reason': advice['unable_reason']}
            data['candidate_instruction'] = None
            data.setdefault('answer', {})['text'] = advice_text + ('\n' + advice['unable_reason'] if advice['unable_reason'] else '')
            invalidate_answer(data, advice['unable_reason'] or '检索条款不支持当前问题')
            return 'uncertain'
        data['answer'] = {'text': advice_text}
        if analysis_only:
            data['advice']['instruction'] = None
            data['advice']['instructions'] = []
            data['advice']['conversion'] = {'status': 'not_proposed', 'reason': '用户要求仅分析，不生成设备指令。'}
            data['candidate_instruction'] = None
            return None
        if not packet['instruction_requested']:
            data['advice']['instruction'] = None
            data['advice']['instructions'] = []
            data['advice']['conversion'] = {'status': 'not_requested', 'reason': '本次仅要求条款分析，未请求生成候选指令。'}
            return None
        if not instructions:
            from .advice_outcomes import generation_gaps
            issues=advice.get('generation_issues') or generation_gaps(understanding.get('operations',[]),
                {key:p['actions'] for key,p in profiles.items()},packet['resolved_parameters'],
                advice.get('operation_assessments',[]),context_error)
            if not context_error and not request.parameters.get('action_parameters') and not advice.get('rejected_instructions'):
                suggestion = suggested_target(advice, packet, profiles)
                if suggestion:
                    data['advice']['target_suggestion'] = suggestion
                    issues = [dict(item, reason='条款中有明确目标值，请核对原文并确认后重新分析。')
                              if item.get('reason_code') == 'parameter_unresolved' else item for item in issues]
            data['advice']['generation_issues']=issues
            reason='；'.join(dict.fromkeys(row['reason'] for row in issues))
            data['advice']['conversion'] = {'status': 'not_proposed',
                'reason':reason,'reason_code':issues[0]['reason_code']}
            if direct and not context_error:
                from .clause_operation_bridge import execute_cited_plan
                status, error = execute_cited_plan(pipeline, request, data, [], sources, snapshot, profiles)
                if not error:
                    return status
            # Keep detailed grounds in conversion and generation_issues for the advice tab.
            if (len(issues) == 1 and issues[0]['reason_code'] == 'source_not_supporting'
                    and (reason.rstrip('。') in advice_text or re.search(
                        r'不能|不支持|不适用|不得|不满足|无法|未触发|不应|不能据此', advice_text))):
                if '未生成指令' not in advice_text:
                    data['answer']['text'] += '\n未生成指令。'
            else:
                data['answer']['text'] += '\n未生成指令：' + reason
            return 'uncertain'
        if context_error:
            data['advice']['conversion'] = {'status': 'blocked', 'reason': context_error,'reason_code':'device_unresolved'}
            data['candidate_instruction'] = None
            show_conversion_status(data)
            return None
        from .clause_operation_bridge import execute_cited_plan
        status, reason = execute_cited_plan(pipeline, request, data, instructions, sources, snapshot, profiles)
        if reason:
            data['advice']['conversion'] = {'status': 'blocked', 'reason': reason}
            data['candidate_instruction'] = None
        show_conversion_status(data)
        return status

    @staticmethod
    def _validate(raw, sources, action_templates=None, *, quoted_batch=False):
        if 'scope_assessments' in raw:
            rows=raw['scope_assessments']
            if not isinstance(rows,list) or len(rows)>len(sources): raise ValueError('scope assessments')
            seen=set()
            rows = deepcopy(rows)
            for row in rows:
                if (not isinstance(row,dict) or set(row)!={'rule_id','quote','applicability','reason'}
                        or row['rule_id'] not in sources or row['rule_id'] in seen
                        or row['applicability'] not in ('applicable','not_applicable','uncertain')
                        or any(not isinstance(row[k],str) or not row[k].strip() for k in ('quote','reason'))):
                    raise ValueError('scope assessment schema')
                unit,rule=sources[row['rule_id']]
                compact=lambda s:re.sub(r'\s+','',s)
                if not any(compact(row['quote']) in compact(text) for text in
                    (rule.content,(getattr(unit,'metadata',{}) or {}).get('source',{}).get('source_text',''))):
                    # A structured condition is a diagnostic hint only. It cannot
                    # establish applicability or become a literal source quotation.
                    condition = getattr(rule, 'condition', '')
                    if (row['applicability'] != 'uncertain' or not isinstance(condition, str)
                            or compact(row['quote']) != compact(condition)):
                        raise ValueError('scope excerpt must be literal')
                    row['condition_hint'] = row.pop('quote')
                    row['quote'] = ''
                    row['evidence_source'] = 'structured_condition'
                    row['reason'] = '该条件仅见于结构化字段，原文未核实，适用性待确认。'
                seen.add(row['rule_id'])
            checked=GroundedAdviceService._validate({k:v for k,v in raw.items() if k!='scope_assessments'},sources,action_templates)
            return {**checked,'scope_assessments':deepcopy(rows)}
        if 'operation_assessments' in raw:
            assessments = raw['operation_assessments']
            if not isinstance(assessments, list) or len(assessments)>8:
                raise ValueError('operation assessments')
            seen=set()
            for row in assessments:
                if (not isinstance(row, dict) or set(row)!={'device_id','action','source_text','order','supported','reason','rule_ids'}
                        or not isinstance(row['supported'],bool)
                        or any(not isinstance(row[k],str) or not row[k].strip() for k in ('device_id','action','source_text','reason'))
                        or not isinstance(row['rule_ids'],list) or (row['supported'] and not row['rule_ids'])
                        or any(r not in sources for r in row['rule_ids'])
                        or row['order'] is not None and (type(row['order']) is not int or row['order']<0)):
                    raise ValueError('operation assessment schema')
                key=(row['device_id'],row['action'],row['source_text'],row['order'])
                if key in seen: raise ValueError('duplicate operation assessment')
                seen.add(key)
            checked=GroundedAdviceService._validate({k:v for k,v in raw.items() if k!='operation_assessments'},sources,action_templates)
            for item in checked.get('instructions',[]):
                op=item.get('operation') or {}
                matches=[r for r in assessments if (r['device_id'],r['action'],r['source_text'],r['order'])==
                    (item['device_id'],item['action'],op.get('source_text'),op.get('order'))]
                if len(matches)!=1 or not matches[0]['supported'] or not set(item['rule_ids'])<=set(matches[0]['rule_ids']):
                    raise ValueError('operation support contradicts proposal')
            return {**checked,'operation_assessments':assessments}
        # Supported answers have no failure reason. Provider null is the same
        # absence as an empty string; unsupported answers still need a reason.
        if raw.get('answer_supported') is True and raw.get('unable_reason') is None:
            raw = {**raw, 'unable_reason': ''}
        if 'instructions' in raw:
            from .clause_proposals import validate_batch
            return validate_batch(raw, sources, action_templates, GroundedAdviceService._validate)
        legacy = set(raw) == {'summary', 'rule_ids', 'suggestions', 'instruction'}
        expected = {'summary', 'answer_supported', 'support_assessments', 'unable_reason',
                    'rule_ids', 'suggestions', 'instruction'}
        if not legacy and set(raw) != expected:
            raise ValueError('schema')
        if legacy:
            cited = list(dict.fromkeys(raw['rule_ids'] + [rid for item in raw.get('suggestions', [])
                if isinstance(item, dict) for rid in item.get('rule_ids', [])]
                + (raw.get('instruction') or {}).get('rule_ids', [])))
            raw = {**raw, 'answer_supported': True, 'unable_reason': '',
                   'support_assessments': [{'rule_id': rid, 'supports_answer': True,
                                            'reason': 'legacy_contract_citation'} for rid in cited]}
        def text(value):
            if not isinstance(value, str) or not value.strip() or len(value) > 3000:
                raise ValueError('text')
        def references(values, *, allow_empty=False, allowed=None):
            if (not isinstance(values, list) or (not values and not allow_empty)
                    or not all(isinstance(v, str) and v in sources and (allowed is None or v in allowed) for v in values)):
                raise ValueError('citations')
        text(raw['summary'])
        if not isinstance(raw['answer_supported'], bool) or not isinstance(raw['unable_reason'], str):
            raise ValueError('support decision')
        assessments = raw['support_assessments']
        if (not isinstance(assessments, list) or not assessments
                or any(not isinstance(item, dict) or set(item)-{'condition_quotes'} not in ({'rule_id', 'supports_answer', 'reason'}, {'rule_id', 'supports_answer', 'reason', 'support_kind'})
                       or not isinstance(item.get('condition_quotes', []), list)
                       or not all(isinstance(q,str) for q in item.get('condition_quotes', []))
                       or item['rule_id'] not in sources or not isinstance(item['supports_answer'], bool)
                       or not isinstance(item['reason'], str) or not item['reason'].strip()
                       for item in assessments)):
            raise ValueError('support assessments')
        for item in assessments:
            kind = item.get('support_kind')
            if kind is not None and kind not in ('direct_action', 'required_state', 'answer_only', 'none'):
                raise ValueError('support kind decision mismatch')
        from .clause_proposals import unique_assessments
        assessments = unique_assessments(assessments)
        raw = {**raw, 'support_assessments': assessments}
        unassessed = sorted(set(sources) - {item['rule_id'] for item in assessments})
        supported = {item['rule_id'] for item in assessments if item['supports_answer']}
        if raw['answer_supported'] != bool(supported):
            raise ValueError('support decision mismatch')
        references(raw['rule_ids'], allow_empty=not raw['answer_supported'], allowed=supported)
        raw['rule_ids'] = list(dict.fromkeys(raw['rule_ids']))
        if not raw['answer_supported'] and (raw['rule_ids'] or raw['instruction'] is not None or not raw['unable_reason'].strip()):
            raise ValueError('unsupported answer contract')
        if not isinstance(raw['suggestions'], list) or len(raw['suggestions']) > 5:
            raise ValueError('suggestions')
        for suggestion in raw['suggestions']:
            if not isinstance(suggestion, dict) or set(suggestion) not in ({'text', 'rule_ids'}, {'text', 'purpose', 'rule_ids'}):
                raise ValueError('suggestion')
            text(suggestion['text'])
            purpose = suggestion.get('purpose', 'support')
            if purpose not in ('support', 'limitation'):
                raise ValueError('suggestion purpose')
            if purpose == 'support' and 'purpose' in suggestion and not raw['answer_supported']:
                raise ValueError('unsupported suggestion')
            references(suggestion['rule_ids'], allow_empty=purpose == 'limitation' or not raw['answer_supported'],
                       allowed=set(sources) if purpose == 'limitation' else supported)
        instruction = raw['instruction']
        if instruction is not None:
            if not isinstance(instruction, dict) or set(instruction) not in ({'text', 'device_id', 'action', 'parameters', 'rule_ids'}, {'text', 'device_id', 'action', 'parameters', 'rule_ids', 'operation'}):
                raise ValueError('instruction')
            for key in ('text', 'device_id', 'action'):
                text(instruction[key])
            if not isinstance(instruction['parameters'], dict):
                raise ValueError('parameters')
            allowed = action_templates
            if allowed is not None and any(str(k).startswith('SIM-') for k in allowed):
                allowed = allowed.get(instruction['device_id'], {})
            if allowed is not None and instruction['action'] not in allowed:
                raise ValueError('unsupported device action')
            if 'operation' in instruction and not isinstance(instruction['operation'], dict):
                raise ValueError('operation evidence')
            references(instruction['rule_ids'], allowed=supported)
            instruction = {**instruction, 'rule_ids': list(dict.fromkeys(instruction['rule_ids']))}
            raw['instruction'] = instruction
            from .clause_proposals import citation_roles
            roles = citation_roles(instruction['rule_ids'], assessments, quoted_batch)
            if roles:
                raw = {**raw, 'instruction': {**instruction, **roles}}
        return {**raw, **({'unassessed_rule_ids': unassessed} if unassessed else {})}
