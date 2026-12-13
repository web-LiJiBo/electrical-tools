"""Separate dynamically cited analysis from trusted device-template conversion."""
from copy import deepcopy
import re

from ..domain import ScenarioContext
from ..validation.applicability_validator import ApplicabilityValidator
from .simulation_access import default_session, simulation_runtime, view_snapshot
from .simulation_query import _targets


def advice_context(pipeline, request, *, entities=(), multiple=False):
    runtime = simulation_runtime(pipeline)
    explicit_session = request.parameters.get('simulation_session_id')
    try:
        snapshot = runtime.snapshot(explicit_session) if explicit_session else default_session(pipeline)
    except (KeyError, ValueError):
        return runtime, None, None, {}, '模拟会话不存在，请重新选择会话'
    snapshot = view_snapshot(pipeline, request, snapshot)
    parameters = dict(request.parameters)
    # Preserve historical names exactly; a feeder breaker must not become a
    # second match for the base device's name.
    if not re.search(r'SIM-[A-Z0-9-]+', request.query, re.I) and not parameters.get('device_id') and not parameters.get('device_ids'):
        legacy = []
        for kind, prefix in [('变压器', 'TRANSFORMER'), ('断路器', 'BREAKER'), ('逆变器', 'INVERTER')]:
            for number in re.findall(r'模拟' + kind + r'(\d+)(?!\d)', request.query):
                if prefix == 'TRANSFORMER':
                    legacy.append(f'SIM-TRANSFORMER-{int(number):02}')
                elif number in ('1', '2'):
                    legacy.append(f'SIM-{"IEC" if number == "1" else "MB"}-{prefix}-01')
                else:
                    legacy.append('SIM-UNREGISTERED-' + number)
        if re.search(r'模拟换流阀1(?!\d)', request.query):
            legacy.append('SIM-IEC-VALVE-01')
        if legacy:
            parameters['device_ids'] = legacy
    devices = [{**runtime.catalog.devices[d['device_id']], **d} for d in snapshot['devices']]
    scenario = runtime.catalog.scenarios.get(snapshot.get('scenario_id'), {})
    try:
        names = [e['name'] for e in entities if isinstance(e, dict) and isinstance(e.get('name'), str)]
        ids = _targets(request.query, parameters, devices, scenario, entity_names=names)
        # A registered device outside this scene must not disappear when a
        # second, in-scene target is valid. A name shared with a visible device
        # is scoped by that visible occurrence, rather than made ambiguous by
        # unrelated scenes.
        from ..decomposition.evidence import catalog_spans
        visible_spans = catalog_spans(request.query, devices)
        current_ids = {d['device_id'] for d in devices}
        outside = {key for key, start, end in catalog_spans(request.query, list(runtime.catalog.devices.values()))
                   if key not in current_ids
                   and not any(left <= start and end <= right for _, left, right in visible_spans)}
        ids = sorted(set(ids) | outside)
    except ValueError:
        return runtime, snapshot, None, {}, '设备编号格式无效'
    current_ids = {d['device_id'] for d in snapshot['devices']}
    # Legacy callers without a session can still analyze a registered device
    # outside the first scenario. Return the new session so the caller can reuse it.
    if (not explicit_session and not request.parameters.get('simulation_scenario_id')
            and ids and all(key in runtime.catalog.devices for key in ids) and not set(ids) <= current_ids):
        snapshot = runtime.create_session(scenario_id=None, device_ids=ids)
        current_ids = set(ids)
    if (not ids or len(ids) > (8 if multiple else 1) or not set(ids) <= current_ids
            or re.search(r'真实|实际设备', request.query)):
        return runtime, snapshot, None, {}, '设备不唯一、未登记或不属于当前模拟会话'
    if multiple:
        entries = [{key: deepcopy(entry.get(key)) for key in
                    ('device_id', 'display_name', 'protocol', 'device_type', 'state', 'runtime_facts')}
                   for entry in snapshot['devices'] if entry['device_id'] in ids]
        return runtime, snapshot, entries, {key: runtime.catalog.devices[key] for key in ids}, ''
    profile = runtime.catalog.devices[ids[0]]
    entry = next(d for d in snapshot['devices'] if d['device_id'] == ids[0])
    device = {key: deepcopy(entry.get(key)) for key in
              ('device_id', 'display_name', 'protocol', 'device_type', 'state', 'runtime_facts')}
    return runtime, snapshot, device, profile, ''


def dynamic_evidence(sources, rule_ids, snapshot, profile):
    names = {'breaker': '断路器', 'transformer': '变压器', 'cooling_fan': '冷却风机',
             'oil_pump': '油泵', 'tap_changer': '有载调压装置', 'pole_controller': '极控系统'}
    scenario = snapshot.get('scenario_id') or profile.get('scenario') or 'general'
    if scenario == 'all_devices':
        scenario = profile.get('business_scenario') or profile.get('scenario') or 'general'
    context = ScenarioContext(scenario, names.get(profile['device_type'], profile['device_type']))
    evidence, warnings, conflicts = [], [], []
    validator = ApplicabilityValidator()
    for rid in dict.fromkeys(rule_ids):
        unit, rule = sources[rid]
        status, notes = validator.validate(unit, context)
        scope = unit.metadata.get('scenario', '')
        conflict = status.value == 'fail' or bool(scope and scope not in (scenario, 'general'))
        if conflict:
            conflicts.append(f'{rid}的原文或场景适用性未通过校验：' + '；'.join(notes))
        review = unit.metadata.get('audit', {}).get('manual_review_required') is True
        if review:
            warnings.append(f'{rid}为待复核来源，本次仅作为模拟建议的分析引用')
        warnings.extend(notes)
        evidence.append({'rule_id': rid, 'standard_id': unit.standard_id, 'version': unit.version,
                         'clause_id': unit.clause_id, 'chapter_path': unit.chapter_path,
                         'quote': rule.content, 'source_uri': unit.source_uri,
                         'source_text': unit.metadata.get('source', {}).get('source_text', rule.content),
                         'support_status': 'pending_review' if review else 'analysis_reference',
                         'manual_review_required': review,
                         'applicability_status': 'fail' if conflict else status.value,
                         'applicability_notes': notes})
    return evidence, list(dict.fromkeys(warnings)), conflicts
