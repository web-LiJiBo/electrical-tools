"""端到端编排：分解→检索→语义/指令→验证→报告→审计。"""

from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
import re
from typing import Any

from ..audit.models import AuditRecord
from ..knowledge.edition import clean_version, edition_year
from ..audit.store import JsonlAuditStore
from ..contracts import AnalysisRequest, AnalysisResponse
from ..config import AppConfig, RetrievalSettings
from ..consistency_evaluation import ConsistencyEvaluationService
from ..decomposition.qwen_decomposer import LocalQwenDecomposer
from ..decomposition.intent_classifier import IntentClassifier
from ..hybrid_reasoning import HybridReasoningEngine, ReasoningStatus
from ..instruction_engine.instruction_generator import InstructionGenerationService
from ..instruction_engine.semantic_extractor import SemanticExtractor
from ..retrieval import LunwenMatchingInput
from ..retrieval_engine.evidence_builder import EvidenceBuilder
from ..retrieval_engine.lunwen_adapter import LocalLunwenRetrievalAdapter
from ..reporting.grounded_generator import GroundedReportGenerator
from ..scenarios.context_builder import ScenarioContextBuilder
from ..validation.applicability_validator import ApplicabilityValidator
from ..validation.clause_instruction_validator import ClauseInstructionValidator
from ..validation.logic_validator import LogicValidator
from ..validation.protocol_validator import ProtocolValidator
from ..validation.safety_gate import SafetyGate
from ..validation.semantic_validator import SemanticValidator
from ..validation.validation_models import ValidationStatus, ValidationSummary


class AnalysisPipeline:
    def __init__(
        self,
        retriever: LocalLunwenRetrievalAdapter,
        audit_store: JsonlAuditStore | None = None,
        config: AppConfig | None = None,
        decomposer: LocalQwenDecomposer | None = None,
        consistency: ConsistencyEvaluationService | None = None,
        reasoner: HybridReasoningEngine | None = None,
    ) -> None:
        self.config = config
        self.retrieval_settings = config.retrieval if config else RetrievalSettings()
        self.decomposer = decomposer or LocalQwenDecomposer()
        self.context_builder = ScenarioContextBuilder()
        self.intent_classifier = IntentClassifier()
        self.retriever = retriever
        self.extractor = SemanticExtractor()
        self.generator = InstructionGenerationService()
        self.applicability = ApplicabilityValidator()
        self.semantic_validator = SemanticValidator()
        self.clause_instruction_validator = ClauseInstructionValidator()
        self.protocol_validator = ProtocolValidator()
        self.logic_validator = LogicValidator()
        self.safety_gate = SafetyGate()
        self.report_generator = GroundedReportGenerator()
        self.consistency = consistency or ConsistencyEvaluationService()
        self.reasoner = reasoner or HybridReasoningEngine()
        self.audit_store = audit_store
        self.model_fingerprint = ""
        self.config_fingerprint = ""
        if config and config.audit.record_model_and_config_fingerprint:
            self.config_fingerprint = sha256(config.source_path.read_bytes()).hexdigest()
            model_descriptor = {
                "backend": config.llm.backend,
                "remote_model": config.llm.remote_model,
                "api_base": config.llm.api_base,
                "local_model_path": str(config.models.llm),
                "adapter_path": str(config.models.llm_adapter or ""),
            }
            self.model_fingerprint = sha256(
                json.dumps(model_descriptor, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
        from ..instruction_engine.simulation_control import SimulationControlSession
        self.simulation_session = SimulationControlSession()
        self.advisor = None

    def analyze(self, request: AnalysisRequest) -> AnalysisResponse:
        from .request_review_budget import review_scope
        with review_scope() as budget:
            response = self._analyze_request(request)
            if isinstance(getattr(response, 'data', None), dict):
                response.data['ai_review'] = budget.summary()
            return response

    def _analyze_request(self, request: AnalysisRequest) -> AnalysisResponse:
        # Every natural-language request is understood before any local shortcut.
        # Keep this result request-local so concurrent calls cannot share parses.
        from ..decomposition.remote_model_decomposer import RemoteModelDecomposer
        if isinstance(self.decomposer, RemoteModelDecomposer):
            from .semantic_operations import catalog_context
            from .model_catalog import project
            readonly = (request.parameters.get('structured_assessment') is True
                        and not request.parameters.get('simulation_mode')
                        and not request.parameters.get('action_parameters')
                        and not request.parameters.get('simulation_session_id'))
            catalog = None if readonly else project(request.query, catalog_context(self, request))
            decomposed = self.decomposer.decompose(request.query, request.scenario_hint,
                request.conversation_context, catalog_context=catalog)
        else:
            decomposed = self.decomposer.decompose(request.query, request.scenario_hint, request.conversation_context)
        online = isinstance(self.decomposer, RemoteModelDecomposer) and not (
            self.config is not None and self.config.llm.allow_offline_fallback)
        kind = decomposed.scenario.get('query_kind')
        kinds = ('device_status', 'device_capability', 'device_readiness', 'standard_query', 'assessment', 'operation', 'other')
        if online and (decomposed.source != 'model_api' or not decomposed.valid or kind not in kinds
                       or decomposed.operations is None or decomposed.queries is None
                       ):
            diagnostics = list(decomposed.errors)
            if kind not in kinds:
                diagnostics.append('模型未返回受支持的scenario.query_kind，未改用关键词分流')
            if decomposed.operations is None or decomposed.queries is None:
                diagnostics.append('模型未返回完整operations/queries清单，未改用关键词或分句猜测')
            return self._respond(request, 'partial', {
                'decomposition': decomposed.to_dict(),
                'model_understanding': {'status': 'failed', 'source': decomposed.source},
                'diagnostics': diagnostics, 'candidate_instruction': None,
                'answer': {'text': '未获得可核验的问题理解结果，本次未完成分析或生成指令。请核对问题后重试。'},
                'control_block_reason': '在线问题理解未完成，不能由本地规则替代生成操作',
            }, [], ['问题理解模型未完成；未使用本地规则生成操作'])
        if request.parameters.get('simulation_mode') is True:
            from .semantic_resolution import normalize_plan, clarification_questions, unresolved_response
            from .simulation_access import simulation_runtime
            catalog = simulation_runtime(self).catalog
            decomposed = normalize_plan(decomposed, request.query, catalog, request.parameters, request.conversation_context)
            questions = clarification_questions(decomposed, catalog, query=request.query,
                parameters=request.parameters, conversation_context=request.conversation_context)
            identity_pending = [row['clarification'] for row in [*(decomposed.operations or []), *(decomposed.queries or [])]
                                if row.get('clarification') and row.get('device_id') not in catalog.devices]
            # Establish clause support before asking for execution details.
            # Keep original questions for the advice and conversion checks.
            if questions and (decomposed.scenario.get('instruction_basis') != 'clauses' or identity_pending):
                pending = list(dict.fromkeys(identity_pending)) if identity_pending else questions
                if identity_pending and decomposed.scenario.get('instruction_basis') == 'direct':
                    from .semantic_resolution import shared_target_questions
                    pending.extend(shared_target_questions(decomposed, catalog, request.parameters, pending))
                return self._respond(request, 'uncertain', unresolved_response(self, request, decomposed, pending), [], [])
            if decomposed.prohibitions and not decomposed.operations and not decomposed.queries:
                return self._respond(request, 'answered', {'simulation_factual': True,
                    'decomposition': decomposed.to_dict(), 'candidate_instruction': None,
                    'answer': {'text': '已保留禁止操作要求，未生成操作指令。'}}, [], [])
        input_report = None
        if request.parameters.get('simulation_mode') is True:
            from .context_facts import apply_user_inputs
            from ..instruction_engine.simulation_inputs import DeviceIdentityError
            try:
                input_report = apply_user_inputs(self, request, decomposed)
            except DeviceIdentityError as exc:
                from .semantic_resolution import unresolved_response
                # Do not claim uncertain observations as current facts. A
                # knowledge-only request can still explain the source rules.
                from copy import deepcopy
                scoped = deepcopy(decomposed)
                scoped.context_facts = []
                data = unresolved_response(self, request, scoped, [str(exc)])
                data['decomposition'] = decomposed.to_dict()
                data['simulation_inputs'] = {'applied': [], 'error': str(exc)}
                return self._respond(request, 'uncertain', data, [], [])
            except (KeyError, ValueError, TypeError) as exc:
                reason = f'补充参数未采用：{exc}'
                return self._respond(request, 'uncertain', {'simulation_factual': True,
                    'decomposition': decomposed.to_dict(), 'candidate_instruction': None,
                    'simulation_inputs': {'applied': [], 'error': reason},
                    'answer': {'text': reason}, 'control_block_reason': reason}, [], [])
        return self._analyze_decomposed(request, decomposed, input_report=input_report)

    def _question_response(self, request, decomposed, questions, review_context=None):
        from copy import deepcopy
        scoped = deepcopy(decomposed)
        scoped.operations, scoped.queries, scoped.actions = [], questions, []
        scoped.scenario['instruction_basis'] = 'none'
        scoped.requested_output = {'kind': 'answer', 'source_text': ''}
        scoped.intent = 'search'
        scoped.scenario['query_kind'] = 'standard_query' if any(item['query_kind'] == 'standard_query' for item in questions) else 'assessment'
        scoped.entities = deepcopy(decomposed.entities)
        for item in questions:
            if item['device_id'] and not any(e.get('name') == item['device_id'] for e in scoped.entities):
                scoped.entities.append({'name': item['device_id'], 'type': '设备'})
        parameters = {key: deepcopy(value) for key, value in request.parameters.items()
                      if key not in ('device_id', 'device_ids', 'action', 'action_parameters')}
        # Scope the tasks, not the original evidence used for retrieval.
        subrequest = AnalysisRequest(request.query,
            scenario_hint=request.scenario_hint, parameters=parameters,
            target_protocol=request.target_protocol, conversation_context=deepcopy(request.conversation_context))
        return self._analyze_decomposed(subrequest, scoped, review_context=review_context, process_questions=False)

    def _analyze_decomposed(self, request, decomposed, *, review_context=None, process_questions=True, input_report=None, emit_audit=True):
        """Keep review state request-local; no preview exists before approval."""
        from .request_controls import project_requested_output
        from copy import deepcopy
        decomposed = deepcopy(decomposed)
        project_requested_output(decomposed)
        from .analysis_facts import uses_analytical_knowledge
        clause_route = (decomposed.source == 'model_api' and not decomposed.clause_context
                        and (decomposed.scenario.get('instruction_basis') == 'clauses'
                             or request.parameters.get('simulation_mode') is not True
                             or uses_analytical_knowledge(decomposed)))
        from .operation_review import review_packet, review_operations
        from .semantic_operations import catalog_context
        def respond(*args):
            if input_report:
                args[2]['simulation_inputs'] = input_report
            extra = {}
            if (clause_route and process_questions and request.parameters.get('simulation_mode') is True
                    and decomposed.queries and not args[2].get('simulation_factual')):
                extra['mixed_plan'] = decomposed
            return self._respond(*args, review_context=review_context, record_audit=emit_audit, **extra)
        from .request_controls import analysis_only_requested, request_controls_error
        control_error = request_controls_error(decomposed, request.query)
        if control_error:
            return respond(request, 'uncertain', {'simulation_factual': True,
                'decomposition': decomposed.to_dict(), 'candidate_instruction': None,
                'answer': {'text': control_error}, 'control_block_reason': control_error,
                'clarification_required': True, 'devices': []}, [], [])
        analysis_only = analysis_only_requested(decomposed)
        if analysis_only and decomposed.operations:
            from copy import deepcopy
            decomposed = deepcopy(decomposed)
            decomposed.operations, decomposed.actions = [], []
            if decomposed.queries:
                decomposed.scenario['query_kind'] = decomposed.queries[0]['query_kind']
            else:
                return respond(request, 'uncertain', {'simulation_factual': True,
                    'decomposition': decomposed.to_dict(), 'candidate_instruction': None,
                    'answer': {'text': '已保留只分析要求；请明确想核对的状态、条件或来源。'},
                    'devices': []}, [], [])
        kind = decomposed.scenario.get('query_kind')
        if (request.parameters.get('simulation_mode') is True and decomposed.source == 'model_api'
                and (decomposed.operations or decomposed.queries)):
            from ..decomposition.intent_classifier import IntentClassification
            intent = IntentClassification(decomposed.intent, decomposed.confidence,
                ('采用逐项任务统一推导的意图；操作仍须独立复核和程序校验',), decomposed.intent)
        else:
            intent = self.intent_classifier.classify(request.query, decomposed.intent, decomposed.actions, query_kind=kind)
        if (not process_questions and not decomposed.clause_context) or analysis_only:
            from ..decomposition.intent_classifier import IntentClassification
            intent = IntentClassification('compliance' if kind == 'assessment' else 'search',
                intent.confidence, (*intent.reasons, '知识子请求只做分析，不生成原操作候选'), intent.model_intent)
        decomposed.intent = intent.intent
        questions = [item for item in (decomposed.queries or []) if item['query_kind'] in ('standard_query', 'assessment')]
        factual = [item for item in (decomposed.queries or []) if item['query_kind'] in ('device_status', 'device_capability', 'device_readiness')]
        needs_review = bool(decomposed.operations) and request.parameters.get('simulation_mode') is True and not clause_route
        if needs_review:
            from .semantic_resolution import preflight_blocked_response
            blocked = preflight_blocked_response(self, request, decomposed)
            if blocked is not None:
                state, data, evidence, warnings = blocked
                data['decomposition'] = decomposed.to_dict()
                if process_questions and questions:
                    knowledge = self._question_response(request, decomposed, questions)
                    data.setdefault('query_results', []).append({'query_kind': 'knowledge',
                        'status': knowledge.status, 'data': knowledge.data, 'evidence': knowledge.evidence})
                    data['answer']['text'] += '\n' + knowledge.data.get('answer', {}).get('text', '来源或条件不足，请查看条款查询结果。')
                    evidence.extend(knowledge.evidence)
                    warnings.extend(knowledge.warnings)
                    if knowledge.status not in ('answered', 'generated'):
                        state = 'partial'
                return respond(request, state, data, evidence, warnings)
        review_catalog = catalog_context(self, request) if needs_review else None
        if review_catalog:
            from .model_catalog import project
            review_catalog = project(request.query, review_catalog, decomposed)
        context = review_packet(request.query, decomposed, review_catalog, request.conversation_context) if needs_review else None
        if context is not None:
            if decomposed.clause_context:
                context['clause_basis'] = decomposed.clause_context
            from .semantic_operations import identity_resolution
            context['identity_resolution'] = identity_resolution(self, request, decomposed)
            from .operation_review import semantic_review_inputs
            context['business_parameters'], context['simulation_inputs'] = semantic_review_inputs(
                request.parameters, input_report)
        prepared = None
        if needs_review:
            from .maintenance_plans import prepare_operation_plan, preview_operation_plan
            prepared = prepare_operation_plan(self, request, decomposed)
            if prepared is not None:
                context['execution_support'] = prepared.get('execution_support', {})
                if prepared.get('status') != 'prepared':
                    status, data, evidence, warnings = preview_operation_plan(self, request, decomposed, prepared)
                    data.setdefault('decomposition', decomposed.to_dict())
                    return respond(request, status, data, evidence, warnings)
        knowledge = None
        if context is not None and (prepared is None or prepared.get('independent_partition')) and not decomposed.clause_context:
            from .generation_diagnostics import attach_generation_diagnostics
            attach_generation_diagnostics(self,request,decomposed,context,allow_restrictions=prepared is not None)
        if not clause_route and process_questions and questions and (decomposed.operations or factual):
            knowledge = self._question_response(request, decomposed, questions, context)
        review = knowledge.data.get('operation_review') if knowledge is not None else None
        if needs_review:
            if review is None:
                review = review_operations(self.decomposer, context)
            from .generation_diagnostics import apply_review_action_gaps
            review = apply_review_action_gaps(review, context)
            if review.get('status') != 'approved':
                reason = review.get('reason') or '操作语义复核未通过，请明确目标和动作后重试。'
                identity = context.get('identity_resolution', {})
                if (review.get('reason_code') == 'inconsistent_review' and identity.get('status') == 'unresolved'
                        and len(decomposed.operations) == 1 and not decomposed.queries and not clause_route):
                    target = decomposed.operations[0].get('target_text')
                    label = f'“{target}”' if target and target in request.query else '目标设备'
                    reason = f'无法确认{label}对应哪台设备，请补充设备全名或编号。未生成指令预览。'
                data = {'simulation_factual': True, 'decomposition': decomposed.to_dict(),
                    'operation_review': review, 'candidate_instruction': None,
                    'clarification_required': True, 'clarification_questions': [reason],
                    'answer': {'text': reason}, 'control_block_reason': reason, 'devices': []}
                if knowledge is not None:
                    data['query_results'] = [{'query_kind': 'knowledge', 'status': knowledge.status, 'data': knowledge.data, 'evidence': knowledge.evidence}]
                return respond(request, 'partial' if review.get('status') == 'failed' else 'uncertain', data, [], [])
            if decomposed.operations:
                decomposed.generation_diagnostics = deepcopy(context.get('generation_diagnostics',[]))
                from ..decomposition.intent_classifier import IntentClassification
                intent = IntentClassification('instruction', intent.confidence,
                    (*intent.reasons, '受限操作清单已完成后台编译和独立语义复核，仍须逐步核验与确认'), intent.model_intent)
                decomposed.intent = intent.intent
        from .simulation_query import answer_simulation_query
        simulation_answer = None if clause_route else (preview_operation_plan(self, request, decomposed, prepared) if prepared is not None
                             else answer_simulation_query(self, request, decomposed=decomposed, intent=intent))
        if simulation_answer is not None:
            status, data, evidence, warnings = simulation_answer
            data.setdefault('decomposition', decomposed.to_dict())
            data.setdefault('intent_classification', intent.to_dict())
            if review is not None:
                data['operation_review'] = review
            if knowledge is not None:
                data.setdefault('query_results', []).append({'query_kind': 'knowledge',
                    'status': knowledge.status, 'data': knowledge.data, 'evidence': knowledge.evidence})
                data['answer']['text'] += '\n' + knowledge.data.get('answer', {}).get('text', '来源或条件不足，请查看条款查询结果。')
                evidence.extend(knowledge.evidence)
                warnings.extend(knowledge.warnings)
                if knowledge.status not in ('answered', 'generated'):
                    status = 'partial'
            return respond(request, status, data, evidence, warnings)
        if request.parameters.get("simulation_mode") is True and not clause_route:
            if kind == 'assessment' or self.simulation_session.is_status_question(request.query):
                from .real_clause_assessment import assess_real_clause
                status,data,evidence = assess_real_clause(self,request,decomposed=decomposed)
                return respond(request,status,data,evidence,["阈值取自库内来源条款，不用预设测试阈值；缺少动作依据时禁止控制"])
            # 明确控制请求也必须继续经过真实条款链路，不再走预设规则捷径。
        built = self.context_builder.build(decomposed, request.parameters, request.scenario_hint, request.meta.caller)
        settings = self.retrieval_settings
        parsed_query = decomposed.to_lunwen_parsed_json()
        parsed_query["intent"] = intent.intent
        if clause_route:
            parsed_query['intent'], parsed_query['actions'] = 'search', []
        if built.definition:
            parsed_query["scenario_topics"] = built.definition.standard_topics
            parsed_query["scenario_devices"] = built.definition.device_types
        parsed_query["context_device_type"] = built.context.device_type
        requested_standard = self._requested_standard(request, decomposed.standard_refs)
        if requested_standard:
            parsed_query["requested_standard_id"] = requested_standard
        if request.parameters.get("chapter_path"):
            parsed_query["requested_chapter_path"] = str(request.parameters["chapter_path"])
        if settings.require_version_filter_when_provided:
            requested_version = self._requested_version(request, decomposed.standard_refs)
            if requested_version:
                parsed_query["requested_version"] = requested_version
        match_input = LunwenMatchingInput(
            request.query,
            parsed_query,
            top_k_entities=settings.top_k_entities,
            top_k_rules=settings.top_k_rules,
            vector_weight=settings.vector_weight,
            structural_weight=settings.structural_weight,
        )
        matched = self.retriever.match(match_input)
        # 模型失败但兜底成功属于技术诊断，不应污染面向业务用户的风险提示。
        diagnostics = list(decomposed.errors)
        warnings = list(built.warnings)
        trace = getattr(self.retriever, "last_trace", None)
        retrieval_trace = ({"candidate_rules": trace.candidate_rules,
                            "returned_rules": trace.filtered_rules,
                            **trace.parameters} if trace else {})
        if not matched.rules:
            return respond(request, "uncertain", {"decomposition": decomposed.to_dict(), "intent_classification": intent.to_dict(), "context": asdict(built.context), "missing_fields": [asdict(item) for item in built.missing_fields], "diagnostics": diagnostics, "retrieval_trace": retrieval_trace}, [], warnings + matched.warnings)
        selected, assessments = self._select_rule(request, matched.rules,
            decomposed.actions if intent.intent == "instruction" and not clause_route else [],
            for_control=intent.intent == "instruction" and not clause_route)
        if selected is None:
            data = {
                "decomposition": decomposed.to_dict(),
                "intent_classification": intent.to_dict(),
                "context": asdict(built.context),
                "candidate_assessments": assessments,
                "diagnostics": diagnostics,
            }
            reason = "未检索到与请求动作一致的标准条款" if intent.intent == "instruction" else "未检索到足够相关的标准条款"
            return respond(request, "uncertain", data, [], warnings + [reason])
        unit = self.retriever.repository.unit_for_rule(selected.rule.rule_id)
        if unit is None:
            return respond(request, "uncertain", {"decomposition": decomposed.to_dict()}, [], warnings + ["规则未能回溯至条款"])
        semantic = self.extractor.extract_rule(selected.rule, unit)
        device_config = dict(request.parameters.get("device_config", {}))
        # 页面表单将设备基础信息与协议配置分开填写；协议适配器需要统一视图。
        for key in ("device_id", "device_type", "operating_state"):
            if request.parameters.get(key) not in (None, "") and key not in device_config:
                device_config[key] = request.parameters[key]
        is_instruction_request = intent.intent == "instruction" and not clause_route
        candidate = self.generator.generate(semantic, built.context, device_config, request.target_protocol, facts=request.parameters) if is_instruction_request else None
        program = self.generator.compiler.compile(semantic)
        static_parameters, dynamic_behaviors, constraint_rules = self.generator.compiler.framework.to_three_layers(semantic)
        app_status, app_errors = self.applicability.validate(unit, built.context)
        sem_status, sem_errors = self.semantic_validator.validate(semantic)
        logic_status, logic_errors = self.logic_validator.validate(program)
        if is_instruction_request:
            pair_status, pair_errors = self.clause_instruction_validator.validate(semantic, candidate)
            protocol_status, protocol_errors = self.protocol_validator.validate(candidate)
            precondition_status = ValidationStatus(candidate.precondition_status)
            precondition_errors = [] if precondition_status is ValidationStatus.PASS else [candidate.explanation]
            summary = self.safety_gate.decide({"applicability": app_status, "semantic": sem_status, "clause_instruction": pair_status, "protocol": protocol_status, "logic": logic_status, "action_preconditions": precondition_status}, app_errors + sem_errors + pair_errors + protocol_errors + logic_errors + precondition_errors, warnings)
        elif app_status is not ValidationStatus.FAIL:
            # Quoting a knowledge clause requires neither a control action nor
            # executable action preconditions. Control validation stays unchanged.
            if app_status is ValidationStatus.UNCERTAIN:
                warnings.extend(app_errors)
            if unit.metadata.get("audit", {}).get("manual_review_required") is True:
                warnings.append("该条款为待复核语义初稿，仅供来源查阅，不代表已确认适用或可下发控制")
                warnings.extend(str(reason) for reason in unit.metadata["audit"].get("reasons", []))
            summary = ValidationSummary(ValidationStatus.ANSWERED,
                {"applicability": app_status, "source_quote": ValidationStatus.PASS},
                [], warnings, dispatch_allowed=False)
        else:
            summary = self.safety_gate.decide({"applicability": app_status}, app_errors, warnings)
        evidence = [EvidenceBuilder().build(type("Hit", (), {"rule": selected.rule, "clause": unit})())]
        facts = {"context": asdict(built.context), "clauses": [asdict(item) for item in evidence], "instruction": asdict(candidate) if candidate else None, "validation": summary.to_dict(), "warnings": summary.warnings}
        report = self.report_generator.generate(facts)
        data = {
            "answer": {
                "text": f"根据检索到的标准条款：{selected.rule.content}" if not is_instruction_request else candidate.explanation,
                "conclusion": selected.rule.content,
                "source_rule_id": selected.rule.rule_id,
            },
            "decomposition": decomposed.to_dict(),
            "intent_classification": intent.to_dict(),
            "context": asdict(built.context),
            "scenario_model": asdict(built.definition) if built.definition else None,
            "missing_fields": [asdict(item) for item in built.missing_fields],
            "diagnostics": diagnostics,
            "matching": {
                "entities": [asdict(item) for item in matched.matched_entities],
                "rules": [
                    {"rule_id": item.rule.rule_id, "rank": item.rank, "score": item.combined_score, "content": item.rule.content}
                    for item in matched.rules
                ],
                "trace": retrieval_trace,
            },
            "selected_rule": {
                "rule_id": selected.rule.rule_id,
                "content": selected.rule.content,
                "retrieval_rank": selected.rank,
            },
            "candidate_assessments": assessments,
            "semantic": asdict(semantic),
            "three_layer_semantics": {
                "static_parameters": [asdict(item) for item in static_parameters],
                "dynamic_behaviors": [asdict(item) for item in dynamic_behaviors],
                "constraint_rules": constraint_rules,
            },
            "if_then": self.generator.compiler.swrl.compile_if_then(semantic),
            "swrl": program.swrl_rules,
            "ilr": program.to_dict(),
            "candidate_instruction": asdict(candidate) if candidate else None,
            "validation": summary.to_dict(),
            "report": report.to_dict(),
        }
        if clause_route and len(decomposed.operations or []) > 1:
            from .task_sources import task_sources
            from .clause_operation_bridge import independent_direct
            direct = independent_direct(decomposed.operations)
            groups = task_sources(self.retriever, match_input, [op for op in decomposed.operations if op not in direct])
            if groups:
                data['matching']['task_sources'] = groups
        return respond(request, summary.status.value, data, [asdict(item) for item in evidence], summary.warnings)

    @staticmethod
    def _requested_version(request: AnalysisRequest, standard_refs: list[dict[str, str]]) -> str:
        """Return an explicitly requested standard version; never infer a latest version."""
        for key in ("standard_version", "version", "version_year"):
            value = str(request.parameters.get(key, "")).strip()
            if value:
                return value
        match = re.search(r"(?<!\d)((?:19|20)\d{2})\s*(?:年\s*)?(?:版|版本)", request.query)
        if match:
            return match.group(1)
        for item in standard_refs:
            if not isinstance(item, dict):
                continue
            value = clean_version(item.get("version"), item.get("chapter_path") or item.get("clause_number"))
            if value and re.search(r"第\s*" + re.escape(value) + r"\s*[章节条款]", request.query):
                value = ""
            if value:
                return value
            standard_id = str(item.get("standard_id", ""))
            years = edition_year(standard_id)
            if years:
                return years
        return ""

    @staticmethod
    def _requested_standard(request: AnalysisRequest, standard_refs: list[dict[str, str]]) -> str:
        value = str(request.parameters.get("standard_id", "")).strip()
        if value:
            return value
        identifiers = [str(item.get("standard_id", "")).strip() for item in standard_refs if isinstance(item, dict)]
        identifiers = [item for item in identifiers if item]
        return identifiers[0] if len(set(identifiers)) == 1 else ""

    def _select_rule(
        self,
        request: AnalysisRequest,
        matches: list[Any],
        requested_actions: list[str] | None = None,
        *,
        for_control: bool = False,
    ) -> tuple[Any | None, list[dict[str, Any]]]:
        """对Top-K候选执行一致性评价与混合推理，再按配置权重选择最终条款。"""
        settings = self.retrieval_settings
        facts = dict(request.parameters)
        assessments: list[tuple[float, Any, dict[str, Any]]] = []
        action_set = {item for item in (requested_actions or []) if item}
        for match in matches[: settings.selection_top_k]:
            retrieval_score = float(match.combined_score or 0.0)
            content = match.rule.content or " ".join(filter(None, (match.rule.subject, match.rule.action, match.rule.condition)))
            consistency = self.consistency.compare(request.query, content)
            consistency_score = sum(
                value * weight
                for value, weight in zip(consistency.features.vector(), consistency.attention_weights)
            )
            conditions = [match.rule.condition] if match.rule.condition else []
            conditions.extend(str(item.value) for item in match.rule.constraints if str(item.value).strip())
            reasoning = self.reasoner.decide(conditions, facts, match.rule.subject, consistency)
            precondition = self.generator.preconditions.evaluate(match.rule.condition, facts, self.extractor.extract_rule(match.rule).constraints)
            reasoning_score = {
                ReasoningStatus.PASS: 1.0,
                ReasoningStatus.UNCERTAIN: 0.5,
                ReasoningStatus.FAIL: 0.0,
            }[reasoning.status]
            total_weight = (
                settings.retrieval_selection_weight
                + settings.consistency_selection_weight
                + settings.reasoning_selection_weight
            )
            selection_score = (
                settings.retrieval_selection_weight * retrieval_score / (1.0 + 0.08 * (max(1, match.rank) - 1))
                + settings.consistency_selection_weight * consistency_score
                + settings.reasoning_selection_weight * reasoning_score
            ) / total_weight
            action_matches = not action_set or match.rule.action in action_set
            rejection_reasons: list[str] = []
            if ("标题" in match.rule.operation and "仅" in match.rule.operation
                    or match.rule.operation == "清单缺失"
                    or match.rule.operation.startswith("保留原始") and "数值" in match.rule.operation):
                rejection_reasons.append("heading_or_uninterpreted_table_not_decision_evidence")
            if retrieval_score < settings.minimum_rule_score:
                rejection_reasons.append("retrieval_score_below_minimum")
            if not action_matches:
                rejection_reasons.append("requested_action_mismatch")
            detail = {
                "rule_id": match.rule.rule_id,
                "content": content,
                "retrieval_rank": match.rank,
                "retrieval_score": retrieval_score,
                "consistency": consistency.to_dict(),
                "reasoning": reasoning.to_dict(),
                "action_preconditions": precondition.to_dict(),
                "control_eligible": precondition.status is ReasoningStatus.PASS,
                "selection_score": selection_score,
                "rule_action": match.rule.action,
                "requested_actions": sorted(action_set),
                "action_matches": action_matches,
                "eligible": not rejection_reasons,
                "rejection_reasons": rejection_reasons,
            }
            assessments.append((selection_score, match, detail))
        assessments.sort(key=lambda item: item[0], reverse=True)
        eligible = [item for item in assessments if item[2]["eligible"]]
        actionable = [item for item in eligible if item[2]["control_eligible"]] if for_control else eligible
        # 条件失败的条款仅保留作解释与溯源，生成器仍会阻止其控制载荷。
        selected = actionable[0][1] if actionable else (eligible[0][1] if eligible else None)
        return (selected, [item[2] for item in assessments])

    def _respond(self, request: AnalysisRequest, status: str, data: dict, evidence: list[dict], warnings: list[str], *, review_context=None, record_audit=True, mixed_plan=None) -> AnalysisResponse:
        source_result_status = status
        if data.get('simulation_factual'):
            from .context_facts import annotate_context
            annotate_context(data)
            data['clause_lookup_status'] = 'completed' if (evidence or data.get('real_clause_evidence') or data.get('selected_rule')
                or any(row.get('query_kind') == 'knowledge' for row in data.get('query_results', []))) else 'not_requested'
            scene_id = data.get('context', {}).get('scenario') or request.parameters.get('simulation_scenario_id')
            if scene_id and not data.get('scenario_model'):
                from .simulation_access import simulation_runtime
                scene = simulation_runtime(self).catalog.scenarios.get(scene_id)
                if scene is not None:
                    data['scenario_model'] = {'name': scene.get('display_name') or scene_id,
                        'device_types': [], 'standard_topics': [], 'risk_controls': []}
        understanding_failed = data.get('model_understanding', {}).get('status') == 'failed'
        if self.advisor is not None and not data.get('simulation_factual') and not understanding_failed:
            status = (self.advisor.enrich(self, request, data, review_context=review_context) if review_context is not None else self.advisor.enrich(self, request, data)) or status
            direct_snapshot = data.pop('_direct_snapshot', None)
            if data.get('advice', {}).get('answer_supported') is True:
                adopted = data['advice'].get('evidence') or data['advice'].get('sources', [])
                if adopted:
                    from copy import deepcopy
                    evidence[:] = deepcopy(adopted)
                    first = adopted[0]
                    data['selected_rule'] = {'rule_id': first['rule_id'], 'content': first.get('quote', ''),
                                             'selection_source': 'adopted_model_citations'}
            if data.get('advice', {}).get('instructions') or data.get('advice', {}).get('instruction'):
                warnings.append('模型建议须核对依据；指令预览按设备模板与联锁校验，模拟下发仍需明确操作')
            # A structured "sources do not support this answer" decision must
            # win over an earlier lexical retrieval success. Candidates remain
            # in matching diagnostics, but are not adopted evidence.
            if data.get('advice', {}).get('answer_supported') is False:
                status = 'uncertain'
                evidence.clear()
                from .answer_integrity import invalidate_answer
                invalidate_answer(data, data['advice'].get('unable_reason') or '检索条款不支持回答当前问题')
                if direct_snapshot:
                    from .clause_operation_bridge import execute_cited_plan
                    direct_status, error = execute_cited_plan(self, request, data, [], {}, direct_snapshot, {})
                    if not error:
                        status = direct_status
            if 'report' in data:
                data['report'] = self.report_generator.generate({'context': data.get('context', {}),
                    'clauses': evidence, 'instruction': data.get('candidate_instruction'),
                    'advice': data.get('advice'), 'validation': data.get('validation', {}), 'warnings': warnings}).to_dict()
        from .request_controls import analysis_only_requested, candidate_requested, withhold_candidates
        if not candidate_requested(data.get('decomposition', {})):
            withhold_candidates(data)
            if status == 'generated':
                status = 'answered'
        if analysis_only_requested(data.get('decomposition', {})):
            data['candidate_instruction'] = None
            for name in ('simulation_preview', 'simulation_batch', 'simulation_plan', 'instruction_generation'):
                data.pop(name, None)
            if data.get('advice', {}).get('instructions') or data.get('advice', {}).get('instruction'):
                data['advice']['instruction'] = None
                data['advice']['instructions'] = []
                data['advice']['conversion'] = {'status': 'blocked', 'reason': '本次只分析，不生成操作指令。'}
        if 'report' in data:
            data['report'] = self.report_generator.generate({'context': data.get('context', {}),
                'clauses': evidence, 'instruction': data.get('candidate_instruction'),
                'advice': data.get('advice'), 'validation': data.get('validation', {}), 'warnings': warnings}).to_dict()
        advice = data.get('advice', {})
        candidate = data.get('candidate_instruction') or {}
        batch = data.get('simulation_batch', {})
        conversion = advice.get('conversion', {})
        if understanding_failed:
            instruction_status, instruction_reason = 'unavailable', data['control_block_reason']
        elif data.get('operation_review', {}).get('status') in ('failed', 'blocked'):
            review = data['operation_review']
            instruction_status = 'unavailable' if review['status'] == 'failed' else 'blocked'
            instruction_reason = review.get('reason') or '操作语义复核未通过'
            if review['status'] == 'failed':
                status = 'partial'
        elif data.get('partial_summary', {}).get('ready') and data['partial_summary'].get('blocked'):
            counts = data['partial_summary']
            instruction_status = 'partial'
            instruction_reason = f"共{counts['total']}项操作，{counts['ready']}项可预览，{counts['blocked']}项未生成。"
        elif batch.get('items'):
            instruction_status = 'generated' if batch.get('generated_count') else 'blocked'
            if batch.get('generated_count') and batch.get('blocked_count'):
                instruction_status = 'partial'
                if status == 'generated':
                    status = 'partial'
            instruction_reason = f"多设备预览：{batch['generated_count']}条可用，{batch['blocked_count']}条阻断；须逐台确认模拟下发"
        elif candidate.get('payload'):
            instruction_status, instruction_reason = 'generated', '已生成候选协议字段；不下发、不改变设备状态'
        elif advice.get('error_code'):
            instruction_status, instruction_reason = 'unavailable', advice['notice']
            status = 'partial'
            warnings.append(advice['notice'])
        elif conversion:
            instruction_status, instruction_reason = conversion['status'], conversion['reason']
        elif candidate:
            instruction_status, instruction_reason = 'blocked', candidate.get('explanation', '生成条件不足')
        else:
            instruction_status, instruction_reason = 'not_generated', advice.get('notice') or data.get('control_block_reason') or '本次未形成设备指令，请查看来源、建议及生成条件'
        # An old pre-model success must never survive when advice removed its payload.
        if status == 'generated' and not candidate.get('payload') and not batch.get('generated_count'):
            status = 'uncertain'
        if mixed_plan is not None:
            from .semantic_operations import append_independent_readings
            if append_independent_readings(self, request, mixed_plan, data) and status in ('uncertain', 'fail'):
                status = 'partial'
        data['processing'] = {
            'query_intent': data.get('intent_classification', {}).get('intent', 'assessment'),
            'source_result_status': status,
            'candidate_source_result_status': source_result_status,
            'decomposition_source': data.get('decomposition', {}).get('source'),
            'advice_status': advice.get('status', 'not_requested'),
            'advice_reason_code': advice.get('reason_code', ''),
            'instruction_status': instruction_status, 'instruction_reason': instruction_reason,
        }
        data['generation_only'] = True
        graph = getattr(self, "knowledge_graph", None)
        rule_id = data.get("selected_rule", {}).get("rule_id")
        if graph is not None and rule_id:
            data["knowledge_graph_evidence"] = graph.evidence_path(rule_id)
        response = AnalysisResponse(request.meta.request_id, status, data, evidence, warnings)
        if self.audit_store and record_audit:
            scenario = str(data.get("context", {}).get("scenario", ""))
            self.audit_store.append(AuditRecord(
                request.meta.request_id,
                "analyze",
                asdict(request),
                response.to_dict(),
                scenario,
                model_fingerprint=self.model_fingerprint,
                config_fingerprint=self.config_fingerprint,
            ))
        return response

