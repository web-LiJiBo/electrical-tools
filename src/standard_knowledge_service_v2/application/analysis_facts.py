"""Question-local analytical observations, never implicit simulator assignments."""
from copy import deepcopy
import re


def partition_analysis_facts(parsed):
    """Legacy unbound knowledge observations have no simulator identity to write."""
    analytical = list(parsed.get('analysis_facts', []))
    contextual = parsed.get('context_facts', [])
    if not isinstance(contextual, list):
        return
    knowledge = any(isinstance(q, dict) and q.get('query_kind') in ('standard_query','assessment')
                    for q in parsed.get('queries', []))
    kept=[]
    for fact in contextual:
        if knowledge and isinstance(fact, dict) and fact.get('device_id') == '':
            if fact not in analytical:
                analytical.append(deepcopy(fact))
        else:
            kept.append(fact)
    parsed['context_facts'], parsed['analysis_facts'] = kept, analytical


# Analytical descriptions only. Never convert a phrase into a device state.
_STATE_FORMS = ({'开启', '开了', '已开启', '打开了'}, {'关闭', '关了', '已关闭', '关闭了'},
                {'启动', '已启动', '启动了'}, {'停止', '已停止', '停止了'})


def _same_observed_state(value, literal, source, query):
    if not any(value in forms and literal in forms for forms in _STATE_FORMS):
        return False
    if source.count(literal) != 1:
        return False
    # A model excerpt can omit a preceding negation or cut a word in half.
    clauses = [part for part in re.split(r'[,，。；;！!]', query) if source in part]
    if len(clauses) != 1:
        return False
    clause = clauses[0]
    if literal == '开了' and re.search(r'断开了|离开了|分开了|切开了|拉开了|跳开了|解开了', clause):
        return False
    return not re.search(r'未|没|不|无|否|待确认|可能|疑似|如果|假如|若|应当|需要|计划|将要|[?？]', clause)


def verify_analysis_facts(facts, query):
    from ..instruction_engine.fact_evidence import verify_fact_value
    from ..instruction_engine.simulation_inputs import normalize_value
    def normalize_analysis_value(value,unit,spec):
        # Read-only analytical durations do not register new device/action units.
        from decimal import Decimal
        time_units={'s':'1','秒':'1','ms':'0.001','毫秒':'0.001','min':'60','分钟':'60','h':'3600','小时':'3600'}
        target=spec.get('unit','')
        if unit in time_units and target in time_units:
            value=float(Decimal(str(value))*Decimal(time_units[unit])/Decimal(time_units[target]))
            unit=target
        return normalize_value(value,unit,spec)
    compact=lambda x: re.sub(r'\s+','',str(x))
    for fact in facts:
        if not compact(fact['source_text']) or compact(fact['source_text']) not in compact(query):
            raise ValueError('分析数据缺少本次原文依据')
        value=fact['value']
        kind='boolean' if type(value) is bool else 'integer' if type(value) is int else 'number' if type(value) is float else 'enum'
        if (kind == 'enum' and compact(value) != compact(fact.get('value_text', value))
                and not _same_observed_state(compact(value), compact(fact['value_text']), compact(fact['source_text']), compact(query))):
            raise ValueError('分析取值与原文值不一致')
        # Verify the complete number + unit against the question before filling a blank.
        candidate = fact
        literal_unit = fact.get('unit_text')
        if kind in ('number', 'integer') and not fact.get('unit') and literal_unit:
            token = re.escape(compact(fact.get('value_text', value)))
            observations = re.findall(r'(?<![\d.])' + token + r'(?![\d.])', compact(fact['source_text']))
            if len(observations) == 1:
                candidate = {**fact, 'unit': literal_unit}
        verify_fact_value(candidate,dict(device_id='',aliases=[]),dict(type=kind,unit=candidate.get('unit','')),normalize_analysis_value)
        if candidate is not fact:
            fact['unit'] = candidate['unit']


def readiness_assumptions(understanding, item, device, devices, profile):
    """Resolve only explicit, question-local hypotheses for this readiness query."""
    from .semantic_operations import _explicit_targets
    from ..instruction_engine.simulation_inputs import collect_inputs

    text = item['source_text']
    if not re.search(r'假设|假如|假定|如果|若|要是|倘若|设想', text):
        return []
    key = device['device_id']
    values = {}
    for fact in getattr(understanding, 'analysis_facts', []):
        source = fact.get('source_text', '')
        if fact.get('usage') != 'reference' or not source or source not in text:
            continue
        owners = _explicit_targets(source, devices, profile)
        if not owners:
            owners = _explicit_targets(text, devices, profile)
        if owners != {key} or fact.get('device_id') not in ('', None, key):
            if key not in owners and len(owners) == 1 and fact.get('device_id') in owners:
                continue
            raise ValueError('请明确假设条件所属的设备。')
        if fact.get('operator') not in ('=', '=='):
            raise ValueError('请提供假设状态的具体取值。')
        # Reuse the registered field, unit, enum and derived-state conversions.
        entries, _ = collect_inputs({key: device}, [], {key: {fact['parameter']: {
            'value': fact['value'], 'unit': fact.get('unit', '')}}}, text)
        for entry in entries:
            path = entry['field']
            if path in values and values[path]['value'] != entry['value']:
                raise ValueError('同一假设下的状态取值冲突，请分开说明。')
            values[path] = dict(field=path, value=entry['value'], unit=entry['unit'], source_text=source)
    if not values:
        raise ValueError('未能确认假设状态，请明确设备、状态和取值。')
    return list(values.values())


def uses_analytical_knowledge(understanding):
    queries=understanding.queries or []
    return not understanding.operations and bool(queries) and all(
        q['query_kind'] in ('standard_query','assessment') for q in queries) and (
        bool(getattr(understanding,'analysis_facts',[])) or any(q['query_kind']=='assessment' and not q.get('device_id') for q in queries))


def analytical_control_uncertainties(understanding, profiles, scenario):
    """A current analytical claim cannot be bypassed by default healthy values."""
    from .semantic_operations import _explicit_targets
    from ..instruction_engine.simulation_inputs import resolve_field
    targets={row['device_id'] for row in understanding.operations or []}
    pending=[]
    for fact in getattr(understanding,'analysis_facts',[]):
        if fact.get('usage') != 'current':
            continue
        ids=_explicit_targets(fact['source_text'],list(profiles.values()),scenario)
        key=fact.get('device_id') or (next(iter(ids)) if len(ids)==1 else '')
        if key in targets:
            path,_=resolve_field(profiles[key],fact['parameter'])
            if path:
                pending.append(dict(device_id=key,field=path,status='unresolved_current',
                    source_text=fact['source_text'],reason='本次数据仅用于分析，尚未作为已核实设备当前状态采用'))
    return pending


def describes_analytical_value(constraint, understanding):
    """A duplicate knowledge measurement is not an extra operation prerequisite."""
    if constraint.get('condition'):
        return False
    from .action_parameters import _convert
    compact=lambda value: re.sub(r'\s+','',str(value))
    op=lambda value: '==' if value=='=' else value
    questions=[q for q in understanding.queries or [] if q['query_kind'] in ('assessment','standard_query')]
    for fact in getattr(understanding,'analysis_facts',[]):
        if (compact(constraint.get('parameter'))!=compact(fact['parameter'])
                or op(constraint.get('operator'))!=op(fact.get('operator'))
                or constraint.get('device_id') and constraint['device_id']!=fact.get('device_id')
                or not any(compact(fact['source_text']) in compact(q['source_text']) for q in questions)):
            continue
        left,right=constraint.get('value'),fact['value']
        source,target=constraint.get('unit',''),fact.get('unit','')
        if type(left) is bool or type(right) is bool:
            if type(left) is type(right) and left==right and source==target:return True
            continue
        try:
            if _convert(left,source,target)==_convert(right,target,target):return True
        except ValueError:
            if type(left) is type(right) is str and left==right and source==target:return True
    return False
