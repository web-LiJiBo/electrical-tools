"""Invariants at the advice, normalization and review boundaries."""
import pytest
from standard_knowledge_service_v2.application.semantic_operations import reconcile_targets
from standard_knowledge_service_v2.application.semantic_resolution import _merge_step_feedback
from standard_knowledge_service_v2.application.grounded_advice import _complete_advice
from standard_knowledge_service_v2.application.request_review_budget import review_scope
from standard_knowledge_service_v2.decomposition.model_errors import ModelCallError
from standard_knowledge_service_v2.instruction_engine.simulation_catalog import SimulationCatalog


def test_owner_context_requires_a_verified_binding():
    catalog = SimulationCatalog()
    devices = list(catalog.devices.values())
    scene = catalog.scenarios['all_devices']
    owner, child = 'SIM-TRANSFORMER-02', 'SIM-MB-PUMP-01'
    text = '二号主变准备验收，按条款启动冷却油泵'
    op = dict(device_id=child, action='start', owner_id=owner, source_text=text, target_text=text)
    def result(query=text, rows=None, pinned=()):
        return reconcile_targets(query, devices, scene, rows or [op], {owner}, pinned)
    assert result() == {child}
    assert result(pinned=[owner]) == {owner}
    assert result(rows=[dict(op, device_id='SIM-IEC-PUMP-01')]) == {owner}
    assert result(rows=[op, dict(device_id=owner)]) == {owner}
    assert result('查二号主变状态，' + text) == {owner}
    assert result('查另一台设备') == {owner}


@pytest.mark.parametrize('expr,kept', [('风机启动成功', False), ('风机停止成功', True), ('油泵启动成功', True)])
def test_success_dependency_preserves_other_interlocks(expr, kept):
    query = expr + '后且供电正常才能启动油泵'
    conditions = [expr, 'supply == 1']
    rows = [dict(order=1, target_text='风机', action='start', order_evidence=query),
            dict(order=2, target_text='油泵', action='start', order_evidence=query,
                 conditions=list(conditions), condition_evidence=[
                     dict(expression=c, source_text=query, kind='user_condition') for c in conditions])]
    _merge_step_feedback(rows, query, [])
    expected = conditions if kept else conditions[1:]
    assert rows[1]['conditions'] == expected
    assert [e['expression'] for e in rows[1]['condition_evidence']] == expected
    assert rows[1]['order'] == 2 and rows[1]['order_evidence'] == query


@pytest.mark.parametrize('code,count', [('output_truncated', 2), ('invalid_response', 1)])
def test_incomplete_advice_never_retries_twice(code, count):
    class Client:
        calls = 0
        def complete(self, prompt, payload):
            self.calls += 1
            raise ModelCallError(code)
    client = Client()
    with review_scope() as budget:
        with pytest.raises(ModelCallError) as exc:
            _complete_advice(client, 'prompt', {}, combined=False)
        assert exc.value.code == code
        assert client.calls == count
        assert budget.used == count - 1


def test_short_label_is_not_a_predicate():
    from standard_knowledge_service_v2.application.mixed_operation_preview import _assignment_scope
    devices = list(SimulationCatalog().devices.values())
    def check(label):
        return _assignment_scope(dict(parameter='target_power_mw', operator='=', condition=label),
                                 label + '回降到73MW', devices)
    assert check('调度换流阀')
    assert not check('调度换流阀许可时')
    assert not check('温度保护动作后')


@pytest.mark.parametrize('footer,trim', [('两项独立预览。', True), ('只有供电正常才预览。', False)])
def test_only_duplicated_preview_text_can_be_relocated(footer, trim):
    from standard_knowledge_service_v2.application.semantic_resolution import _local_operation_span
    first = '启动风机'
    second = '查询油泵。' + footer
    query = first + '；' + second
    source = first + '；' + footer
    row = dict(target_text='风机', source_text=source)
    result = _local_operation_span(row, [row, dict(source_text=second)], query)
    assert result == (first if trim else source)
    assert _local_operation_span(row, [row, dict(source_text='查询油泵')], query) == source


def test_truncation_retry_preserves_the_complete_request():
    class Client:
        calls = []
        def complete(self, prompt, payload):
            self.calls.append(payload)
            if len(self.calls) == 1:
                raise ModelCallError('output_truncated')
            return 'complete'
    client = Client()
    with review_scope() as budget:
        assert _complete_advice(client, 'prompt', {'query': 'question'}, combined=False) == 'complete'
        assert budget.counts == {'truncation': 1}
        assert client.calls[0] == client.calls[1]
