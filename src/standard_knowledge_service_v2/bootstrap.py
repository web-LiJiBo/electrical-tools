"""组合根：装配本地数据集、检索、主流程与审计。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class Application:
    facade: Any
    registry: Any
    audit_store: Any


def build_application(config_path: str | Path) -> Application:
    """装配可离线运行的默认实现；可选模型和Neo4j均由各适配器延迟启用。"""
    from .application.analysis_pipeline import AnalysisPipeline
    from .audit.store import JsonlAuditStore
    from .config import load_config
    from .consistency_evaluation import ConsistencyEvaluationService
    from .decomposition.remote_model_decomposer import RemoteModelConfig, RemoteModelDecomposer
    from .decomposition.qwen_decomposer import LocalQwenDecomposer
    from .hybrid_reasoning import HybridReasoningEngine
    from .llm_decomposition import QwenDecompositionConfig
    from .retrieval_engine.lunwen_adapter import LocalLunwenRetrievalAdapter
    from .retrieval_engine.clause_retriever import JsonClauseRepository
    from .scenarios.registry import ScenarioRegistry

    def progress(message: str) -> None:
        print(f"[启动进度] {message}", flush=True)

    def report_repository(label: str, repository: JsonClauseRepository) -> None:
        report = repository.load_report
        progress(
            f"{label}加载完成：成功 {report['loaded']} 个，"
            f"跳过 {report['skipped']} 个，共检查 {report['files_seen']} 个JSON文件"
        )
        for item in report["error_samples"]:
            progress(
                f"{label}跳过文件：{item['path']} "
                f"[{item['error']}] {item['message']}"
            )

    project_root = Path(__file__).resolve().parents[2]
    progress("正在读取项目配置")
    config = load_config(config_path, project_root)
    dataset = config.data.verified_json if config.data.verified_json.is_dir() else config.data.redistributed_train
    if not dataset.is_dir():
        raise FileNotFoundError(f"配置的数据集目录不存在: {dataset}")
    progress("正在加载已核验标准条款")
    retriever = LocalLunwenRetrievalAdapter.from_dataset(
        dataset, threshold=config.retrieval.entity_similarity_threshold
    )
    report_repository("已核验条款", retriever.repository)
    if config.data.supplemental_json is not None:
        if not config.data.supplemental_json.is_dir():
            raise FileNotFoundError(f"配置的补充条款目录不存在: {config.data.supplemental_json}")
        progress("正在加载补充条款；文件较多，请耐心等待")
        supplemental = JsonClauseRepository.from_directory(config.data.supplemental_json)
        report_repository("补充条款", supplemental)
        existing_ids = {unit.clause_id for unit in retriever.repository.units}
        if any(unit.clause_id in existing_ids for unit in supplemental.units):
            raise ValueError("原库和补充库的条款内部标识发生冲突")
        retriever.repository.extend(supplemental.units)
        retriever.refresh_index()
    if config.retrieval.auxiliary_ranking:
        from .retrieval_engine.auxiliary import AuxiliaryRanker
        retriever.entity_semantic_weight = config.retrieval.entity_semantic_weight
        retriever.auxiliary = AuxiliaryRanker(config.models.embedding,
            project_root / '.tmp' / 'retrieval' / 'vectors.sqlite3', config.retrieval.semantic_rerank,
            scope_weight=config.retrieval.scope_weight)
        progress("已启用本地 SBERT 实体匹配与规则重排（按需加载），数值检索可用 BM25"
                 if config.retrieval.semantic_rerank else "已启用 BM25 候选重排")
    audit_store = JsonlAuditStore(config.data.audit_store, config.audit.retention_days)
    if config.llm.backend == "model_api":
        decomposer = RemoteModelDecomposer(RemoteModelConfig(
            api_base=config.llm.api_base,
            model=config.llm.remote_model,
            api_key_env=config.llm.api_key_env,
            timeout_seconds=config.llm.timeout_seconds,
            temperature=config.llm.temperature,
            max_tokens=config.llm.max_new_tokens,
            thinking_mode=config.llm.thinking_mode,
        ))
    elif config.llm.backend == "local_transformers":
        decomposer = LocalQwenDecomposer(QwenDecompositionConfig(
            model_path=config.models.llm,
            adapter_path=config.models.llm_adapter,
            temperature=config.llm.temperature,
            do_sample=config.llm.do_sample,
            max_new_tokens=config.llm.max_new_tokens,
            repetition_penalty=config.llm.repetition_penalty,
        ))
    else:
        raise ValueError(f"不支持的llm_decomposition.backend: {config.llm.backend}")
    progress("正在初始化一致性评价、场景识别和指令校验组件")
    consistency = ConsistencyEvaluationService(
        config.models.consistency_classifier,
        list(config.consistency.weights),
        config.consistency.threshold,
    )
    progress(f"一致性评价模型已加载：{consistency.backend}")
    from .knowledge_graph.runtime import build_runtime_graph
    from .hybrid_reasoning.semantic_reasoner import SemanticReasoner
    graph = build_runtime_graph(retriever.repository.units, config.knowledge, progress)
    pipeline = AnalysisPipeline(retriever, audit_store, config, decomposer, consistency,
                                HybridReasoningEngine(semantic_reasoner=SemanticReasoner(graph)))
    pipeline.knowledge_graph = graph
    from .data_ingestion.local_clauses import load_units, prepare_runtime
    pipeline.local_clause_base = (retriever, graph)
    try:
        local_units = load_units()
        if local_units:
            pipeline.retriever, pipeline.knowledge_graph, pipeline.reasoner = prepare_runtime(pipeline, local_units)
            progress(f"本地导入条款加载完成：{len(local_units)}条")
    except (OSError, ValueError, TypeError) as exc:
        progress(f"本地导入条款未加载，原文件保留：{exc}")
    from .application.grounded_advice import GroundedAdviceService
    pipeline.advisor = GroundedAdviceService(decomposer if config.advice_enabled else None)
    progress("后台组件初始化完成，正在启动HTTP服务")
    return Application(facade=pipeline, registry=ScenarioRegistry(), audit_store=audit_store)
