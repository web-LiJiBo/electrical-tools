"""Contract checks for the data actually sent to the language model."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from standard_knowledge_service_v2.application.model_catalog import project
from standard_knowledge_service_v2.application.semantic_operations import catalog_context
from standard_knowledge_service_v2.contracts import AnalysisRequest


@pytest.fixture(scope="module")
def app():
    return SimpleNamespace()


def packet(app, text, **params):
    return catalog_context(app, AnalysisRequest(text, parameters=params))


def test_clause_only_and_mixed(app):
    text = "220千伏变压器局放测到90pC，就能说验收合格了吗？"
    assert project(text, packet(app, text)) is None
    mixed = text + "同时给模拟冷却油泵1生成启动指令。"
    result = project(mixed, packet(app, mixed))
    assert 'SIM-IEC-PUMP-01' in {d['device_id'] for d in result['devices']}


def test_sharing_and_late_action_expansion(app):
    text = '新能源逆变器有功再降一点'
    full = packet(app,text)
    before = deepcopy(full)
    compact = project(text,full)
    assert len(compact['devices']) == 2
    assert len(compact['action_sets']) == len(compact['field_sets']) == 1
    code = 'adjust_active_power'
    first = next(iter(compact['action_sets'].values()))[code]
    assert first['parameter']=='power_kw' and first['unit']=='kW' and 'minimum' not in first
    device = compact['devices'][0]['device_id']
    plan = SimpleNamespace(operations=[dict(device_id=device,action=code)])
    review = project(text,full,plan)
    for row in review['devices']:
        template = review['action_sets'][row['actions_ref']][code]
        assert ('minimum' in template) == (row['device_id']==device)
    assert full==before
    assert len(json.dumps(compact)) < len(json.dumps(full)) / 10


def test_custom_override_and_alias_are_not_merged(app):
    text = '新能源逆变器和试验机甲'
    full = packet(app,text)
    row = next(d for d in full['devices'] if d['device_id']=='SIM-MB-INVERTER-01')
    row['aliases'] = ['试验机甲']
    row['actions']['custom_ramp'] = {'display_name':'自定义爬坡','parameter':'ramp','unit':'kW'}
    out = project(text, full)
    assert len(out['action_sets'])==2
    for d in out['devices']:
        assert ('custom_ramp' in out['action_sets'][d['actions_ref']]) == (row['device_id']==d['device_id'])


def test_fixed_set_retains_all_expected_identities(app):
    cases = json.loads((Path(__file__).parent/'data/scenarios_40.json').read_bytes())['cases']
    for case in cases:
        q, e = case['question'], case['expected']
        result = project(q,packet(app,q))
        ids = {d['device_id'] for d in (result or {}).get('devices',[])}
        for field in ('generated','queries','blocked','sequence'):
            assert {r[0] for r in e.get(field,[])} <= ids, case['id']
        assert set(e.get('diagnostic_devices',[])) <= ids
        if result:
            assert all(set(g['device_ids']) <= ids for g in result['collective_references'])
            assert all({r['device_id'],r['owner_id']} <= ids for r in result['ownership'])
            assert all(d['fields_ref'] in result['field_sets'] and d['actions_ref'] in result['action_sets']
                       for d in result['devices'])
