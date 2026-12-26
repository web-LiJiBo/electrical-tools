from pathlib import Path
from types import SimpleNamespace
import pytest

from standard_knowledge_service_v2.application.action_parameters import resolve_operation_parameters
from standard_knowledge_service_v2.retrieval_engine.auxiliary import AuxiliaryRanker
from standard_knowledge_service_v2.config import load_config

ROOT = Path(__file__).resolve().parents[1]


def resolve(query, model=None):
    t = dict(parameter='target_power_mw', unit='MW', configured_parameter_fact='runback_target_mw')
    return resolve_operation_parameters(query, t, model or {}, {}, {},
                                        {'runtime_facts': {'runback_target_mw': 80}})


@pytest.mark.parametrize('text', ['假设功率为68MW', '功率降低68MW', '功率不得超过68MW',
                                  '当前有功功率为68MW', '功率上调了68MW', '限制到68MW以内'])
def test_not_a_setpoint(text):
    for model in ({}, {'target_power_mw': 68}):
        values, sources, error = resolve(text, model)
        assert error and not values and not sources


@pytest.mark.parametrize('text', ['调度换流阀出水温度保护动作，按条款生成回降至68MW的指令',
                                  '回降至68000kW', '当前功率100MW，回降至68MW',
                                  '当前有功功率为100MW，回降至68000kW',
                                  '将功率从100MW降至68MW', '当前有功功率为100MW，降至68MW'])
def test_explicit_setpoint(text):
    values, sources, error = resolve(text)
    assert not error and values['target_power_mw'] == 68 and sources[0]['origin']=='question'


def test_modes_and_offline_command():
    for mode in ('offline', 'example'):
        config = load_config(ROOT / f'configs/settings.{mode}.yaml', ROOT)
        assert config.retrieval.auxiliary_ranking and config.retrieval.semantic_rerank
        assert config.retrieval.entity_semantic_weight == .25
        assert config.retrieval.scope_weight == 1.
    assert '离线启动：.\\启动前端实验.ps1 -Offline' in (ROOT/'初始化项目环境.ps1').read_text('utf-8-sig')


def hits():
    return [SimpleNamespace(rule=SimpleNamespace(content=x), score=.35)
            for x in ('甲', '乙', '风机冷却')]


def test_fallback_and_action_bypass(tmp_path):
    ranker = AuxiliaryRanker(tmp_path, tmp_path/'cache.db')
    rows = hits()
    assert ranker.rank('设置功率', rows, 'instruction')[0] is rows
    assert ranker.rank('功率120kW', rows, 'search')[1]['mode']=='bm25'
    assert not ranker.disabled
    ranked, info = ranker.rank('风机冷却', rows, 'search')
    assert info['mode']=='bm25_fallback'
    assert {id(h) for h in ranked} == {id(h) for h in rows}


def test_content_cache_and_no_score_inflation(tmp_path):
    np = pytest.importorskip('numpy')
    class Encoder:
        def encode(self, texts, **kwargs):
            return np.eye(256)[[int('风机' in t) for t in texts]]
    rows = hits()
    ranker = AuxiliaryRanker(tmp_path, tmp_path/'emb.db')
    ranker.model, ranker.prefix = Encoder(), 'test'
    for count in (3, 0):
        ranked, info = ranker.rank('风机', rows, 'search')
        assert info['mode']=='sbert' and info['encoded']==count
        assert all(h.score==.35 for h in ranked)
    rows[1].rule.content='变更'
    assert ranker.rank('风机', rows, 'search')[1]['encoded']==1
    ranker.prefix='changed'
    assert ranker.rank('风机', rows, 'search')[1]['encoded']==3


def test_entity_semantics_and_exact_name_guard(tmp_path):
    from standard_knowledge_service_v2.domain import Entity
    from standard_knowledge_service_v2.retrieval_engine.entity_linker import EntityLinker

    rows = [Entity(str(i), name, '设备') for i, name in enumerate(['冷却风机', '风力发电机'])]
    encoder = SimpleNamespace(semantic_scores=lambda q, texts: ([1.] * len(texts), 0))
    linker = EntityLinker(.7)
    assert not linker.link(['散热风机'], rows)
    linked = linker.link(['散热风机'], rows, encoder=encoder)
    assert [(h.entity.name, h.matched_by) for h in linked] == [('冷却风机', 'lexical+sbert')]
    assert linker.link(['冷却风机'], rows, encoder=encoder)[0].score == 1
    missing = AuxiliaryRanker(tmp_path, tmp_path/'missing.db')
    assert not linker.link(['散热风机'], rows, encoder=missing)
    assert missing.disabled


def test_weights_control_auxiliary_order_without_inflating_scores(tmp_path):
    rows = hits()
    for h, structure in zip(rows, [1., .5, 0.]):
        h.structural_score = structure
    ranker = AuxiliaryRanker(tmp_path, tmp_path/'unused.db')
    ranker.semantic_scores = lambda q, texts: ([.2, .1, .9], 0)
    semantic, _ = ranker.rank('风机', rows, 'search', vector_weight=.9, structural_weight=.1)
    structure, _ = ranker.rank('风机', rows, 'search', vector_weight=.1, structural_weight=.9)
    assert semantic == [rows[0], rows[2], rows[1]]
    assert structure == rows
    assert all(h.score == .35 for h in semantic)


def test_condition_ranking_cannot_change_evidence_scores_or_control(tmp_path):
    rows = [SimpleNamespace(rule=SimpleNamespace(content=text), score=.35)
            for text in ('使用寿命为20年', '规定的工作条件下，按说明书维护，寿命不小于40年')]
    ranker = AuxiliaryRanker(tmp_path, tmp_path/'unused.db', scope_weight=1)
    ranker.semantic_scores = lambda q, texts: ([.9, .8], 0)
    query = '规定工况和维护下的使用寿命'
    assert ranker.rank(query, rows, 'search')[0][0] is rows[1]
    assert all(h.score == .35 for h in rows)
    assert ranker.rank(query, rows, 'instruction')[0] is rows
    ranker.scope_weight = 0
    assert ranker.rank(query, rows, 'search')[0][0] is rows[0]


@pytest.mark.parametrize('query,compatible,other', [
    ('风速35m/s', '风速120km/h', '距离35m'),
    ('截面25mm²', '面积25平方毫米', '长度25mm'),
    ('时间100ms', '延时0.1秒', '长度100m'),
    ('电压10kV', '电压10000V', '功率10kW'),
])
def test_dimensions_not_unit_substrings(query, compatible, other):
    from standard_knowledge_service_v2.retrieval_engine.scope_signal import scope_scores
    rows = [SimpleNamespace(rule=SimpleNamespace(content=t)) for t in (compatible, other)]
    good, wrong = scope_scores(query, rows)
    assert good > wrong == 0
    assert scope_scores('按2024年版', rows) == [0., 0.]


@pytest.mark.parametrize('key,value', [('entity_semantic_weight', '1.5'), ('scope_weight', '-1'),
                                      ('entity_semantic_weight', 'true'), ('scope_weight', '.nan')])
def test_config_rejects_invalid_weights(tmp_path, key, value):
    import re
    source = (ROOT / 'configs/settings.offline.yaml').read_text('utf8')
    path = tmp_path/'invalid.yaml'
    path.write_text(re.sub(f'{key}: .*', f'{key}: {value}', source), encoding='utf8')
    with pytest.raises(ValueError, match=key):
        load_config(path, ROOT)
