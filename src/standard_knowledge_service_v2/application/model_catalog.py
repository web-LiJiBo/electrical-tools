"""Request-local projection for model calls. Never restrict backend validation."""
import json
import re

from ..decomposition.evidence import catalog_spans, reference_text


def _base(name):
    text = reference_text(name)
    text = re.sub(r'(?:\((?:iec61850|modbus)\)|·(?:iec61850|modbus))$', '', text)
    return re.sub(r'\d+$', '', text.removeprefix('模拟'))


def candidates(query, packet, plan=None):
    devices = packet['devices']
    text = reference_text(query)
    ids = {d['device_id'] for d in devices}
    direct = {k for k, _, _ in catalog_spans(query, devices)}
    selected = set(direct)
    # Structured parameters can explicitly name additional targets.
    params = json.dumps(packet['business_parameters'], ensure_ascii=False).casefold()
    selected.update(key for key in ids if key.casefold() in params)
    for group in packet['collective_references']:
        selected.update(group['device_ids'])
    if plan:
        for key in ('operations', 'queries', 'prohibitions', 'context_facts', 'generation_diagnostics'):
            for item in getattr(plan, key, None) or []:
                selected.update([item.get('device_id'),item.get('owner_id')])
    history = packet['reference_context']
    selected.update(history['mentioned_device_ids'])
    selected.update(x['other_device_id'] for x in history['unique_alternatives'])
    # Keep all same-name alternatives across protocols, and short names from
    # custom types/aliases. Selection is context, never an identity decision.
    if (not selected and not plan and not history['source_text']
            and not packet['business_parameters']['action_parameters']
            and re.search(r'条款|标准|规范|验收|合格|符合|限值', query)
            and not re.search(r'指令|操作|下发|预览|模拟|启动|停机|分闸|合闸|调节|设置|回降|告警|状态|SIM-|当前|现在|查询|执行|发出|控制|调到|设为',query,re.I)
            and not any(t.get('display_name') and t['display_name'] in query
                        for d in devices for t in d['actions'].values())):
        return None
    for d in devices:
        names = [d['display_name'], d.get('device_type_name',''), *(d.get('aliases') or [])]
        if any(len(base)>=2 and base in text for base in map(_base,filter(None,names))):
            selected.add(d['device_id'])
    selected &= ids
    # Reference to a parent can mean any attached device, even with a
    # collective noun. Reference to a child must retain the owning parent.
    links = packet['ownership']
    parents = {x['owner_id'] for x in links if x['device_id'] in selected}
    children = {x['device_id'] for x in links if x['owner_id'] in selected}
    selected.update(children)
    selected.update(parents & ids)
    return selected


def _compact_fields(fields):
    # Keep the full field name, type and units. Different units or enum values
    # for the same field remain local to that device's field set.
    columns = ('type', 'display_name', 'unit', 'values')
    result = {}
    for key, spec in fields.items():
        row = [spec.get(column) for column in columns]
        while row and row[-1] is None:
            row.pop()
        result[key] = row
    return result


def project(query, packet, plan=None):
    selected = candidates(query, packet, plan)
    if selected is None:
        return None
    # Unknown or implicit identity: offer the full compact catalog rather
    # than choose a device. Do not constrain the downstream local catalog.
    devices = [d for d in packet['devices'] if not selected or d['device_id'] in selected]
    ids = {d['device_id'] for d in devices}
    action_defs, field_defs, rows = {}, {}, []
    indices = {}

    def register(table, prefix, spec):
        key = (prefix, json.dumps(spec,ensure_ascii=False,sort_keys=True,separators=(',',':')))
        if key not in indices:
            indices[key] = prefix + str(len(table)+1)
            table[indices[key]] = spec
        return indices[key]

    detailed = {}
    for op in getattr(plan,'operations',None) or []:
        detailed.setdefault(op.get('device_id'),set()).add(op.get('action'))
    for d in devices:
        row = {k:d[k] for k in ('device_id','display_name','device_type','device_type_name',
                                 'business_scenario','aliases') if d.get(k)}
        actions = {}
        for code, t in d['actions'].items():
            keys = ('display_name','parameter','parameter_label','parameter_type','unit')
            if code in detailed.get(d['device_id'],()):
                keys += ('minimum','maximum','value_source','value','result_field',
                         'unit_definitions','simulation_effects')
            actions[code] = {k:t[k] for k in keys if t.get(k) not in (None,'',{},[])}
        fields = {k:{name:s[name] for name in ('type','display_name','unit','values')
                     if s.get(name) not in ('',None,[],{})}
                  for k,s in d['fact_schema'].items()}
        known = {k.split('.')[-1] for k in fields}
        for field in d['fact_fields']:
            if field not in known:
                fields[field] = {}
        row['actions_ref'] = register(action_defs,'A',actions)
        row['fields_ref'] = register(field_defs,'F',fields)
        if d['fact_units']:
            row['fact_units'] = d['fact_units']
        rows.append(row)
    guide = '字段值依次为[类型,名称,单位,枚举值]，尾部可省略。'
    compact = {}
    by_keys = {}
    for ref, fields in field_defs.items():
        group = by_keys.setdefault(frozenset(fields), [])
        group.append(ref)
        compact[ref] = _compact_fields(fields)
    shared = {}
    for refs in by_keys.values():
        if len(refs) < 2:
            continue
        common = {key: val for key, val in compact[refs[0]].items()
                  if all(compact[ref][key] == val for ref in refs[1:])}
        if len(common) >= 4:
            shared[','.join(refs)] = common
            for ref in refs:
                compact[ref] = {k:v for k,v in compact[ref].items() if k not in common}
    if shared:
        packet = {**packet, 'shared_fields': shared}
        guide += 'shared_fields按逗号列出共享字段的fields_ref，与各自field_sets合并。'
    field_defs = compact
    return {**packet,'devices':rows,'action_sets':action_defs,'field_sets':field_defs,
            'ownership':[x for x in packet['ownership'] if x['device_id'] in ids and x['owner_id'] in ids],
            'guide':guide+'候选目录仅供识别。按每台设备actions_ref查action_sets，fields_ref查field_sets（事实字段名去掉区段前缀）。引用号不是设备或动作编号。名称不唯一时澄清，不凭候选数量猜测。'}
