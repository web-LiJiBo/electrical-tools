"""OpenAI-compatible remote model decomposer; keys come from the environment only."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from urllib.request import Request, urlopen

from ..llm_decomposition import SYSTEM_PROMPT, extract_json_object, validate_decomposition
from .fallback import RawTextFallback
from .model_errors import ModelCallError, model_error_code
from .models import DecompositionResult, MissingField
from .normalizer import DomainTermNormalizer


def _source_only(identifier, query):
    """A data channel alone does not restrict the requested normative standard."""
    code = re.sub(r'[\s-]', '', identifier).lower()
    patterns = {'iec61850': r'iec[\s-]*61850', 'modbus': 'modbus'}
    if code not in patterns:
        return False
    mentions = list(re.finditer(patterns[code] + r'(?![a-z0-9-])', query, re.I))
    return bool(mentions) and all(
        re.search(r'(?:数据来源|数据源|通信协议|通讯协议|采集协议)\s*(?:为|是|[:：])?\s*$', query[:m.start()])
        and re.match(r'\s*(?:协议)?\s*(?:[。；;，,、？?]|$)', query[m.end():])
        for m in mentions)


@dataclass(frozen=True, slots=True)
class RemoteModelConfig:
    api_base: str
    model: str
    api_key_env: str = "MODEL_API_KEY"
    timeout_seconds: float = 30.0
    temperature: float = 0.1
    max_tokens: int = 1024
    thinking_mode: str = ""


def _empty_observation(fact, query):
    if not isinstance(fact, dict) or 'value' not in fact or fact['value'] not in (None, ''):
        return False
    source = fact.get('source_text')
    if not isinstance(source, str) or not source or source not in query:
        return False
    if any(word in source for word in ('未测量','未测得','未提供','缺测','尚无读数','未读取')):
        return True
    # A named operating condition, not an observed value.
    label = fact.get('value_text')
    parameter = fact.get('parameter')
    return (isinstance(label, str) and isinstance(parameter, str) and bool(parameter)
            and label in source and label.endswith(parameter) and not fact.get('unit')
            and not any(c.isdigit() for c in label))


class RemoteModelDecomposer:
    def __init__(
        self,
        config: RemoteModelConfig,
        fallback: RawTextFallback | None = None,
    ) -> None:
        self.config = config
        self._fallback = fallback or RawTextFallback()
        self._normalizer = DomainTermNormalizer()

    def decompose(
        self,
        query: str,
        scenario_hint: str = "",
        conversation_context: list[dict[str, str]] | None = None,
        *, catalog_context: dict | None = None,
    ) -> DecompositionResult:
        try:
            raw_output = self._request(query, scenario_hint, conversation_context or [], catalog_context)
            parsed = extract_json_object(raw_output)
            for operation in parsed.get('operations',[]) if isinstance(parsed.get('operations'),list) else []:
                if isinstance(operation,dict):
                    for field in ('review_role','diagnostic_reason','diagnostic_code'):
                        operation.pop(field,None)
            # Read-only output needs no generation authorization excerpt. Drop
            # an unusable optional excerpt; preserve the full provider output.
            # Candidate requests still require literal authorization evidence.
            output_request=parsed.get('requested_output')
            if (isinstance(output_request,dict) and output_request.get('kind')=='answer'
                    and isinstance(output_request.get('source_text'),str)):
                compact=lambda value: ''.join(value.split()).casefold()
                if compact(output_request['source_text']) not in compact(query):
                    output_request['source_text']=''
            from ..application.analysis_facts import partition_analysis_facts, verify_analysis_facts
            # Missing measurements are not observed scalars. Retain the original
            # question and raw response, never turn an unknown into zero.
            if (not parsed.get('operations') and isinstance(output_request, dict)
                    and output_request.get('kind') == 'answer'
                    and isinstance(parsed.get('analysis_facts'), list)):
                parsed['analysis_facts'] = [
                    fact for fact in parsed['analysis_facts']
                    if not _empty_observation(fact, query)]
            partition_analysis_facts(parsed)
            output = validate_decomposition(parsed, raw_output=raw_output)
            if not output.valid:
                raise ModelCallError("invalid_model_output")
            verify_analysis_facts(parsed.get('analysis_facts', []), query)
            if output.scenario.get('instruction_basis') not in ('direct', 'clauses', 'none'):
                raise ModelCallError('invalid_model_output')
            from ..application.request_controls import request_controls_error
            if parsed.get('requested_output') is None or request_controls_error(parsed, query):
                raise ModelCallError('invalid_model_output')
            missing = []
            if not output.scenario.get("device_type"):
                missing.append(
                    MissingField(
                        "device_type",
                        "模型和原文均未明确设备类型",
                        "场景匹配",
                    )
                )
            result = DecompositionResult(
                intent=output.intent,
                entities=output.entities,
                actions=output.actions,
                constraints=output.constraints,
                standard_refs=[ref for ref in output.standard_refs
                               if ref.get('version') or not _source_only(str(ref.get('standard_id', '')), query)],
                scenario=output.scenario,
                keywords=output.keywords,
                confidence=output.confidence,
                valid=True,
                source="model_api",
                errors=output.errors,
                missing_fields=missing,
                raw_output=output.raw_output,
                operations=parsed.get('operations'), queries=parsed.get('queries'),
                request_controls=parsed.get('request_controls'),
                requested_output=parsed['requested_output'],
                context_facts=parsed.get('context_facts', []),
                analysis_facts=parsed.get('analysis_facts', []),
                prohibitions=parsed.get('prohibitions', []),
                retrieval_terms=parsed.get('retrieval_terms', []),
                clarifications=parsed.get('clarifications', []),
            )
            return self._normalizer.normalize(result)
        except Exception as exc:
            return self._normalizer.normalize(
                self._fallback.decompose(
                    query,
                    scenario_hint,
                    [f"模型调用分解失败: {self._safe_error(exc)}"],
                )
            )

    def _request(
        self,
        query: str,
        scenario_hint: str,
        conversation_context: list[dict[str, str]],
        catalog_context: dict | None = None,
    ) -> str:
        context = json.dumps(conversation_context[-4:], ensure_ascii=False)
        catalog = '' if catalog_context is None else '可用设备目录：' + json.dumps(catalog_context, ensure_ascii=False, separators=(',', ':')) + '\n'
        user_prompt = (
            f"场景提示：{scenario_hint or '无'}\n最近上下文：{context}\n"
            f"{catalog}用户问题：{query.strip()}\n请严格输出一个JSON对象。"
        )
        if 'qwen' in self.config.model.lower() and catalog_context is not None:
            user_prompt += (
                '\n提取前区分：当前值、假设、变化量、限值和最终目标。'
                '例如“出水温度保护动作，回降至68MW”：保护动作是状态，'
                'value_text引用原词“动作”，unit和unit_text为空；'
                '68仅写入该动作目标，不能填入当前状态。'
                '“降低68MW”是变化量，不能当成最终功率。'
                '从原文截取各自证据，缺少最终值且含变化量时请求澄清。')
        return self.complete(SYSTEM_PROMPT, user_prompt)

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Use a compatible chat-completions endpoint without logging secrets."""
        api_key = os.getenv(self.config.api_key_env, "").strip()
        if not api_key:
            raise ModelCallError("missing_api_key")
        payload = {
                "model": self.config.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": self.config.temperature,
                "max_tokens": max(self.config.max_tokens, 4096),
                "response_format": {"type": "json_object"},
                "stream": False,
            }
        if self.config.thinking_mode:
            payload['thinking'] = {'type': self.config.thinking_mode}
        body = json.dumps(
            payload,
            ensure_ascii=False,
        ).encode("utf-8")
        request = Request(
            f"{self.config.api_base.rstrip('/')}/chat/completions",
            data=body,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        for attempt in range(2):
            try:
                with urlopen(request, timeout=self.config.timeout_seconds) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                break
            except (ValueError, UnicodeError) as exc:
                raise ModelCallError("invalid_response") from exc
            except Exception as exc:
                code = model_error_code(exc)
                if attempt or code != "network_timeout":
                    raise ModelCallError(code) from exc
        try:
            finish = payload['choices'][0].get('finish_reason')
            if finish == 'length':
                raise ModelCallError('output_truncated')
            if finish is not None and finish != 'stop':
                raise ValueError('incomplete model response')
            content = payload["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("empty content")
            return content
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ModelCallError("invalid_response") from exc

    def _safe_error(self, exc: Exception) -> str:
        error = ModelCallError(model_error_code(exc))
        detail = (
            f"（环境变量名：{self.config.api_key_env}）"
            if error.code == "missing_api_key"
            else ""
        )
        return f"[{error.code}] {error}{detail}"
