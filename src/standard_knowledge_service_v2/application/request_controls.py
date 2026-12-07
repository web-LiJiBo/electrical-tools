"""Validate model-declared whole-request restrictions without rewriting user text."""
import re


def _get(understanding, field, default=None):
    return understanding.get(field, default) if isinstance(understanding, dict) else getattr(understanding, field, default)


def candidate_requested(understanding):
    if analysis_only_requested(understanding):
        return False
    output = _get(understanding, 'requested_output')
    if output is not None:
        return isinstance(output, dict) and output.get('kind') == 'candidate'
    # Internal legacy/local plans have no output declaration. Fresh remote
    # responses must declare it; clause lookup alone never grants generation.
    return bool(_get(understanding, 'operations')) or _get(understanding, 'intent') == 'instruction'


def project_requested_output(understanding):
    """A read-only declaration cannot be undone by an operation summary."""
    output = _get(understanding, 'requested_output')
    if not isinstance(output, dict) or output.get('kind') != 'answer' or not understanding.operations:
        return
    clauses = understanding.scenario.get('instruction_basis') == 'clauses'
    for row in understanding.operations:
        query = {key: row.get(key, '') for key in ('device_id','target_text','owner_id','source_text','clarification')}
        query.update(query_kind='standard_query' if clauses else 'device_readiness',
                     requested_action='' if clauses else row['action'], requested_fields=[])
        if query not in understanding.queries:
            understanding.queries.append(query)
    understanding.operations, understanding.actions = [], []
    understanding.normalization_notes.append('用户要求仅回答，操作描述已保留为查询，不生成候选')
    from .task_projection import project_tasks
    project_tasks(understanding)


def withhold_candidates(data):
    data['candidate_instruction'] = None
    for key in ('simulation_preview','simulation_batch','simulation_plan','instruction_generation'):
        data.pop(key, None)
    advice = data.get('advice')
    if advice:
        advice['instruction'], advice['instructions'] = None, []
        advice['conversion'] = dict(status='not_requested', reason='本次仅回答或判断，未请求生成候选指令。')


def _controls(understanding):
    if isinstance(understanding, dict):
        return understanding.get('request_controls')
    return getattr(understanding, 'request_controls', None)


def analysis_only_requested(understanding):
    controls = _controls(understanding)
    return isinstance(controls, dict) and controls.get('analysis_only') is True


def request_controls_error(understanding, query):
    output = _get(understanding, 'requested_output')
    if output is not None:
        if (not isinstance(output, dict) or output.get('kind') not in ('answer','candidate')
                or not isinstance(output.get('source_text'), str)):
            return '所需输出类型不完整，请明确是需要回答还是生成候选。'
        source = re.sub(r'\s+', '', output['source_text']).casefold()
        if (output['kind'] == 'candidate' and not source) or source and source not in re.sub(r'\s+', '', query).casefold():
            return '候选生成请求缺少本次原文依据，未生成设备指令。'
    controls = _controls(understanding)
    if controls is None:
        return ''  # Legacy output: restriction claims remain undeclared.
    if (not isinstance(controls, dict) or type(controls.get('analysis_only')) is not bool
            or not isinstance(controls.get('source_text'), str)):
        return '整句控制限制格式不完整，请重新明确请求。'
    source = controls['source_text']
    compact = lambda text: re.sub(r'\s+', '', text).casefold()
    if controls['analysis_only'] and not source.strip():
        return '仅分析限制缺少原文证据，未生成操作预览。'
    if source and compact(source) not in compact(query):
        return '整句控制限制的来源未对应本次原文，请重新明确请求。'
    return ''


def control_source_text(understanding, query):
    if request_controls_error(understanding, query):
        return ''
    controls = _controls(understanding)
    return controls['source_text'] if controls else ''
