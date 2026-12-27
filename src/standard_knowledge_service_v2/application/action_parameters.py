"""Reconcile explicit target assignments in the selected template's units."""
from decimal import Decimal, InvalidOperation
import re
from ..decomposition.evidence import CHINESE, NUMBER_PATTERN, number_text, target_evidence


PARAMETER_ALIASES = {
    'tap_position': {'档位', '目标档位', '调压档位', '调压装置档位', '有载调压装置档位'},
    'power_kw': {'有功功率', '目标有功功率', '目标功率', '有功功率设定值'},
    'reactive_power_kvar': {'无功功率', '目标无功功率', '无功功率设定值'},
    'voltage_v': {'电压', '输出电压', '目标电压', '电压设定值'},
    'power_limit_kw': {'功率上限', '功率限制', '功率限值', '目标功率上限'},
    'target_power_mw': {'目标功率', '回降功率', '回降目标功率', '有功功率'},
    'active_power_mw': {'有功出力', '有功功率', '目标有功出力'},
    'power_limit_mw': {'功率上限', '功率限额', '目标功率上限'},
    'reactive_power_mvar': {'无功出力', '无功功率', '目标无功出力'},
    'voltage_kv': {'电压', '电压设定值', '目标电压'},
    'power_factor_target': {'功率因数', '目标功率因数', '功率因数目标'},
    'scan_interval_s': {'扫描周期', '测温扫描周期', '测温周期'},
    'sampling_interval_s': {'采样周期', '采样间隔', '采集器采样周期'},
}
# dimension, scale to base unit; independent active/reactive power dimensions.
UNITS = {
    'w': ('power', '1'), 'kw': ('power', '1000'),
    'MW': ('power', '1000000'), 'mW': ('power', '0.001'), 'mw': ('power', '0.001'),
    '瓦': ('power', '1'), '千瓦': ('power', '1000'), '兆瓦': ('power', '1000000'),
    'var': ('reactive', '1'), 'kvar': ('reactive', '1000'),
    'Mvar': ('reactive', '1000000'), 'mvar': ('reactive', '0.001'),
    '乏': ('reactive', '1'), '千乏': ('reactive', '1000'), '兆乏': ('reactive', '1000000'),
    'v': ('voltage', '1'), 'kv': ('voltage', '1000'),
    '伏': ('voltage', '1'), '伏特': ('voltage', '1'), '千伏': ('voltage', '1000'),
    '档': ('tap', '1'),
    's': ('time', '1'), '秒': ('time', '1'),
    'ms': ('time', '0.001'), '毫秒': ('time', '0.001'),
}
NUMBER = NUMBER_PATTERN
SIGNS = str.maketrans({'−': '-', '－': '-', '＋': '+'})
VALUE_WITH_UNIT = re.compile(r'(?<![A-Za-z0-9_.,+-])(' + NUMBER
    + r')\s*([A-Za-z]+(?:\s*[/*^·]\s*[A-Za-z0-9+-]+)*|兆瓦|千瓦|瓦|兆乏|千乏|乏|千伏|伏特|伏|档|毫秒|秒)')


def matches_action_parameter(name, parameter):
    return bool(parameter) and name in {parameter, *PARAMETER_ALIASES.get(parameter, ())}


def bind_business_parameters(operations, profiles, supplied):
    """Bind each explicit field to exactly one registered operation, never broadcast."""
    if not isinstance(supplied, dict):
        raise ValueError('action_parameters须为字段对象')
    rows = [{} for _ in operations]
    for field, value in supplied.items():
        matches = [index for index, op in enumerate(operations)
                   if profiles.get(op.get('device_id'), {}).get('actions', {}).get(
                       op.get('action'), {}).get('parameter') == field]
        if not matches:
            raise ValueError(f'补充参数{field}未找到对应的设备动作，请核对参数名称和所需动作。')
        if len(matches) != 1:
            raise ValueError(f'补充参数{field}适用于多个操作，请在问题中分别明确设备及目标值。')
        rows[matches[0]][field] = value
    return rows


def scoped_business_parameters(operations, profiles, supplied, *, full_operations=None):
    """Bind against the complete request before projecting cited survivors."""
    full = operations if full_operations is None else full_operations
    bound = bind_business_parameters(full, profiles, supplied)
    if full is operations or not supplied:
        return bound if full is operations else [{} for _ in operations]
    def identity(op):
        return tuple(op.get(k) for k in ('device_id','action','order','source_text'))
    rows = []
    for op in operations:
        matches = [index for index,item in enumerate(full) if identity(op) == identity(item)]
        if len(matches) != 1:
            raise ValueError('候选参数未能唯一对应完整原始操作，请核对设备及步骤。')
        rows.append(dict(bound[matches[0]]))
    return rows


def _number(value):
    if isinstance(value, bool):
        raise ValueError('目标值必须是有限数值，不能是布尔值')
    text = number_text(str(value).strip().translate(SIGNS))
    if ',' in text:
        if not re.fullmatch(r'[+-]?\d{1,3}(?:,\d{3})+(?:\.\d*)?(?:[eE][+-]?\d+)?', text):
            raise ValueError('目标数值的千分位格式无效，请明确完整数值')
        text = text.replace(',', '')
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError('目标值必须是有限数值') from exc
    if not number.is_finite():
        raise ValueError('目标值必须是有限数值')
    return number


def _convert(value, unit, target_unit, unit_definitions=None):
    number = _number(value)
    unit, target_unit = str(unit or '').strip(), target_unit.strip()
    if unit == target_unit:
        return number
    from ..instruction_engine.custom_definitions import unit_map
    registered = unit_map(unit_definitions or [])
    source, target = registered.get(unit), registered.get(target_unit)
    if source and target:
        if source[0] != target[0]: raise ValueError('单位量纲不兼容，不能换算目标值')
        return (number * source[1] + source[2] - target[2]) / target[1]
    # Preserve SI prefix case: mW is a milliwatt, MW a megawatt.
    source = UNITS.get(unit) or UNITS.get(unit.lower())
    target = UNITS.get(target_unit) or UNITS.get(target_unit.lower())
    if not source or not target or source[0] != target[0]:
        raise ValueError('目标值单位缺失或与动作模板不兼容，请明确目标单位')
    return number * Decimal(source[1]) / Decimal(target[1])


def _target_tokens(query, parameter):
    """Bind measurements to their parameter/assignment, not to equipment ratings."""
    for match in VALUE_WITH_UNIT.finditer(query.translate(SIGNS)):
        prefix = re.split(r'[，；;。]|(?<!\d),(?!\d)', query[:match.start()])[-1]
        labels = [(found.end(), len(alias), name) for name, aliases in PARAMETER_ALIASES.items()
                  for alias in (name, *aliases) for found in re.finditer(re.escape(alias), prefix)]
        if labels:
            end, width, _ = max(labels, key=lambda item: item[:2])
            names = {name for last, size, name in labels if (last, size) == (end, width)}
            tail = prefix[end:]
            if re.fullmatch(r'\s*(?:目标值|目标|设定值)?\s*(?:[:：=]|(?:设定|设置|设|调整|调节|调压|回降|限制)?(?:为|至|到))?\s*', tail):
                if parameter in names:
                    yield match
                continue
        if re.search(r'(?:设(?:定|置)?(?:为|至|到)?|调(?:整|节|压)?(?:为|至|到)|调成|改为|回降(?:至|到)|限制(?:为|至|到))\s*$', prefix):
            yield match


def _template_assignments(query, template):
    """Verify explicit assignments in a bound action's registered unit."""
    unit = template.get('unit')
    if not unit:
        return []
    values = []
    pattern = r'(?<![A-Za-z0-9_.,+-])(' + NUMBER + r')\s*' + re.escape(unit) + r'(?![A-Za-z/·^])'
    for match in re.finditer(pattern,query.translate(SIGNS)):
        prefix = re.split(r'[，；;。?？]|(?<!\d),(?!\d)', query[:match.start()])[-1]
        if re.search(r'(?:设(?:定|置)?|调(?:整|节)?|改|回降|限制|目标|给定)[^，；;。?？]*?(?:为|至|到|=|：|:)\s*$',prefix):
            values.append(_number(match[1]))
    return values


def _operation_scan_text(query, operation, operations, template):
    """Exclude only other devices' locally evidenced values from fallback scans."""
    target = operation.get('target_text')
    parameter = template.get('parameter')
    if not parameter or not target or target not in query or not operation.get('device_id'):
        return query
    unit = template.get('unit', '')
    def convert(value, source, dest):
        return _convert(value, source, dest, template.get('unit_definitions'))

    text = query
    for other in operations:
        owner = other.get('target_text')
        if (not owner or other.get('negated') or not other.get('device_id')
                or other['device_id'] == operation['device_id']):
            continue
        for evidence in other.get('parameter_evidence', []):
            source = evidence.get('source_text', '')
            value = str(evidence.get('value_text', ''))
            if (not value or owner not in source or target in source
                    or query.count(source) != 1 or source.count(value) != 1):
                continue
            try:
                if not _instruction_target_evidence(query, [evidence], parameter, convert, unit):
                    continue
            except ValueError:
                continue
            start = query.index(source) + source.index(value)
            text = text[:start] + ' ' * len(value) + text[start + len(value):]
    return text


def resolve_operation_parameters(query, template, model_parameters, business_parameters, operation, device, *, operations=()):
    """Resolve one target once, retaining its explicit or configured origin."""
    if not isinstance(model_parameters, dict) or not isinstance(business_parameters, dict):
        return {}, [], '动作参数必须是字段字典'
    conflicting = [k for k,v in business_parameters.items() if k in model_parameters and model_parameters[k] != v]
    if conflicting:
        from ..instruction_engine.parameter_messages import parameter_problem_text
        key = conflicting[0]
        return {}, [], '正文目标值与业务参数冲突，请核对。' + parameter_problem_text(template, 'conflict',
            values={'question':model_parameters[key], 'business':business_parameters[key]})
    parameter=template.get('parameter')
    scoped={'constraints': [], 'parameter_evidence': operation.get('parameter_evidence', []),
            'model_parameters': {}, 'business_parameters': {}}
    scan_text = _operation_scan_text(query, operation, operations, template)
    stated,error=resolve_action_parameters(query,template,{},scoped, scan_text=scan_text)
    if error: return {}, [], error
    fact=template.get('configured_parameter_fact')
    configured=device.get('runtime_facts', {}).get(fact) if fact else None
    if parameter in model_parameters and parameter not in stated and parameter not in business_parameters:
        try:
            if configured is None or _number(model_parameters[parameter]) != _number(configured):
                return {}, [], '模型给出的目标缺少对应依据，请明确操作目标；当前值和额定值不能作为目标。'
        except ValueError as exc:
            return {}, [], str(exc)
    scoped.update(model_parameters=model_parameters,business_parameters=business_parameters)
    if parameter not in stated and configured is not None:
        scoped['configured_parameters']={parameter:configured}
    if parameter in stated and parameter in model_parameters:
        try:
            if _number(stated[parameter]) != _number(model_parameters[parameter]):
                return {}, [], '问题中的目标值与模型理解不一致，请核对目标。'
        except ValueError as exc: return {}, [], str(exc)
    values,error=resolve_action_parameters(query,template,{**model_parameters,**business_parameters},scoped, scan_text=scan_text)
    if error: return {}, [], error
    origin=None
    if parameter and parameter not in values and configured is not None:
        try:
            number=_number(configured)
            values[parameter]=int(number) if number==number.to_integral_value() else float(number)
        except ValueError:
            return {}, [], '设备配置的操作目标值无效，请核对配置。'
        origin='device_configuration'
    elif parameter in stated: origin='question'
    elif parameter in business_parameters: origin='business_parameters'
    elif parameter in values and configured is not None: origin='device_configuration'
    if parameter and parameter not in values:
        return {}, [], f'尚无可用的操作目标值，请补充目标值（单位：{template.get("unit") or "按设备配置"}）。'
    sources=[]
    if origin:
        source=dict(origin=origin,parameter=parameter,value=values[parameter],unit=template.get('unit',''))
        if origin=='device_configuration':source['field']='runtime_facts.'+fact
        if origin=='question':source['source_text']=query
        sources.append(source)
    if parameter in business_parameters and origin!='business_parameters':
        sources.append(dict(origin='business_parameters',parameter=parameter,value=business_parameters[parameter],unit=template.get('unit','')))
    return values,sources,''


def _instruction_target_evidence(query, evidence, parameter, convert, unit):
    """Check full user tokens at the instruction boundary, keeping shared evidence logic intact."""
    def canonical(text):
        text = re.sub(r'\s+', '', str(text)).translate(SIGNS)
        return re.sub(r'[负正](?=[0-9.])', lambda m: '-' if m[0] == '负' else '+', text)

    text = canonical(query)
    offsets = [index for index, char in enumerate(str(query)) if not char.isspace()]
    rows = [{**row, **{key: canonical(row.get(key, ''))
                       for key in ('source_text', 'value_text', 'unit_text')}} for row in evidence or []]
    values = target_evidence(text, rows, parameter, convert, unit)
    continuation = r'[A-Za-z0-9_/／∕⁄·⋅×*＊^＾⁰¹²³⁴⁵⁶⁷⁸⁹⁻]'

    def attached_letter(position):
        return (position > 0 and position < len(text) and re.match(r'[A-Za-z_]', text[position-1])
                and offsets[position] == offsets[position-1] + 1)

    def full_unit(position):
        suffix = text[position:]
        dotted_factor = (re.match(r'\.[A-Za-zΩμ%°℃]', suffix)
                         and offsets[position+1] == offsets[position] + 1)
        word_after_space = (re.match(r'[A-Za-z0-9_]', suffix) and position > 0
                            and offsets[position] > offsets[position-1] + 1)
        return (not re.match(continuation, suffix) or word_after_space) and not suffix.startswith('每') and not dotted_factor

    for row in rows:
        if row.get('parameter') != parameter or row.get('role', 'target') != 'target':
            continue
        source, numeric = row['source_text'], row['value_text'].removeprefix('第')
        expected_unit = row['unit_text'] or unit
        if expected_unit and numeric.endswith(expected_unit):
            numeric = numeric[:-len(expected_unit)]
        valid = False
        for occurrence in re.finditer(re.escape(source), text):
            for match in re.finditer(re.escape(numeric), source):
                start, end = occurrence.start() + match.start(), occurrence.start() + match.end()
                # An omitted positive sign changes no value; a negative sign may not disappear.
                left = text[:start].removesuffix('+') if not numeric.startswith(('+', '-')) else text[:start]
                if left and (re.match(r'[0-9_.+\-]', left[-1]) or attached_letter(len(left))
                             or left[-1] in CHINESE + '点负正'):
                    continue
                suffix = text[end:]
                if (re.match(r'[0-9]|[.,][0-9]|[eE][+\-]?[0-9]', suffix)
                        or (suffix and suffix[0] in CHINESE and not (expected_unit and suffix.startswith(expected_unit)))):
                    continue
                adjacent = suffix.lstrip('（([')
                if expected_unit and adjacent.startswith(expected_unit):
                    if not full_unit(end + len(suffix) - len(adjacent) + len(expected_unit)):
                        continue
                elif re.match(r'[A-Za-zΩμ%°℃]', adjacent) or any(adjacent.startswith(u) for u in UNITS):
                    continue  # A different explicit unit cannot be replaced by an inferred one.
                elif row['unit_text'] and not any(
                        not attached_letter(occurrence.start()+u.start())
                        and (not text[:occurrence.start()+u.start()] or not re.match(r'[/／∕⁄·⋅×*＊^＾]', text[occurrence.start()+u.start()-1]))
                        and full_unit(occurrence.start()+u.end())
                        for u in re.finditer(re.escape(expected_unit), source)):
                    continue
                valid = True
                break
            if valid:
                break
        if not valid:
            raise ValueError('动作目标的数值、符号或单位与完整原文不一致，请核对。')
    return values


def _power_targets(query, unit, convert):
    """Protect absolute setpoints even when the model labels an observation as a target."""
    dimension = UNITS.get(unit, UNITS.get(unit.lower(), (None,)))[0]
    if dimension not in ('power', 'reactive'):
        return []
    text = query.translate(SIGNS)
    observed = False
    targets = []
    for match in VALUE_WITH_UNIT.finditer(text):
        name = match[2]
        if UNITS.get(name, UNITS.get(name.lower(), (None,)))[0] != dimension:
            continue
        prefix = re.split(r'[，,；;。！？]', text[:match.start()])[-1].strip()
        if re.search(r'假设|假如|假定|如果|若', prefix):
            raise ValueError('假设值不能作为操作目标，请单独明确实际目标功率。')
        if re.search(r'不(?:得|能)?超过|不高于|不低于|至少|至多|大于|小于|[<>≤≥]', prefix) or re.match(
                r'\s*(?:以内|以上|以下|及以上|及以下)', text[match.end():]):
            raise ValueError('功率上下限不是明确的目标值，请核对约束并指定目标功率。')
        if re.search(r'(?:降低|下降|回降|下调|减少|增加|提高|上调|增减|调低|降幅|降|增)(?:(?:有功|无功)?功率)?(?:了|幅度为|幅为)?\s*$', prefix):
            raise ValueError('请区分功率变化量和最终值，明确要调整至多少功率。')
        if re.search(r'(?:调(?:整|节)?|设(?:置|定)?|改|降|升|限制)(?:成|至|到|为)\s*$|目标(?:有功)?(?:功率|值)?\s*[:：为=]?\s*$', prefix):
            literal = match[1]
            # 千 is also a Chinese numeral; prefer the complete 千瓦/千乏 unit.
            if literal.endswith('千') and len(literal)>1 and name in ('瓦', '乏'):
                literal, name = literal[:-1], '千'+name
            targets.append(convert(literal, name, unit))
        elif re.search(r'当前|现有|目前|实时|实测|额定|原来|现为|从$', prefix):
            observed = True
    if observed and not targets:
        raise ValueError('当前值或额定值不是操作目标，请明确目标功率。')
    return targets


def resolve_action_parameters(query, template, parameters, understanding=None, *, scan_text=None):
    """Never pick one value when text, model and business parameters disagree."""
    if not isinstance(parameters, dict):
        return {}, '动作参数必须是字段字典'
    result = dict(parameters)
    parameter = template.get('parameter')
    if not parameter:
        return result, ''
    unit = str(template.get('unit', ''))
    data = understanding.to_dict() if hasattr(understanding, 'to_dict') else (understanding or {})
    try:
        convert = lambda value, source, target: _convert(value, source, target, template.get('unit_definitions'))
        stated = _instruction_target_evidence(query, data.get('parameter_evidence'), parameter, convert, unit)
        # Literal evidence above always uses the complete, unmodified source.
        query = query if scan_text is None else scan_text
        stated.extend(_power_targets(query, unit, convert))
        if not stated:
            stated = _template_assignments(query, template)
        selected = data.get('model_parameters', {}).get(parameter)
        configured = data.get('configured_parameters', {})
        if not stated and parameter in configured and selected == configured[parameter]:
            stated.append(_number(configured[parameter]))
        if not stated and selected is not None and parameter not in data.get('business_parameters', {}):
            # Review checks the semantic role; this layer checks literal value and dimension.
            for match in VALUE_WITH_UNIT.finditer(query.translate(SIGNS)):
                try:
                    converted = convert(match[1], match[2], unit)
                except ValueError:
                    continue
                if converted == _number(selected):
                    stated.append(converted)
            if not stated:
                raise ValueError('动作目标数值未出现在对应原文中，请核对目标和单位')
        if not stated:
            stated = [convert(match[1], match[2], unit) for match in _target_tokens(query, parameter)]
        for constraint in data.get('constraints', []):
            if (matches_action_parameter(constraint.get('parameter'), parameter)
                    and constraint.get('operator') in ('=', '==') and not constraint.get('condition')):
                # Tap models historically omit the unit on an unambiguous integer target.
                constraint_unit = constraint.get('unit') or ('档' if parameter == 'tap_position' else '')
                stated.append(convert(constraint.get('value'), constraint_unit, unit))
        if len(set(stated)) > 1:
            return {}, '正文与模型理解包含不同目标值，未生成操作预览；请明确一个目标值'
        if parameter in result:
            supplied = _number(result[parameter])
            if stated and supplied != stated[0]:
                return {}, '问题中的目标值与业务参数不一致，未生成操作预览；请保留一个明确值。'
            # Retain the template's strict input type checks for supplied parameters.
            return result, ''
        if stated:
            value = stated[0]
            if template.get('parameter_type') == 'integer' and value != value.to_integral_value():
                label = template.get('parameter_label') or ('档位' if parameter == 'tap_position' else parameter)
                return {}, f'{label}必须为整数，未截取或修改输入值；请重新指定{label}。'
            result[parameter] = int(value) if value == value.to_integral_value() else float(value)
        return result, ''
    except (ValueError, InvalidOperation) as exc:
        return {}, str(exc)
