from types import SimpleNamespace as NS
import pytest
from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService
from test_advice_layers import result


def test_source_scope_is_preserved_per_rule():
    raw=result();raw['scope_assessments']=[dict(rule_id='r',quote='110kV及以上绕组',applicability='uncertain',reason='还需核对试验工况')]
    checked=GroundedAdviceService._validate(raw,{'r':(NS(metadata={}),NS(content='110kV及以上绕组，100pC'))})
    assert checked['scope_assessments'][0]['quote']=='110kV及以上绕组'


def test_scope_cannot_be_rewritten_as_a_different_voltage():
    raw=result();raw['scope_assessments']=[dict(rule_id='r',quote='220kV及以上绕组',applicability='not_applicable',reason='电压不符')]
    with pytest.raises(ValueError):
        GroundedAdviceService._validate(raw,{'r':(NS(metadata={}),NS(content='110kV及以上绕组，100pC'))})


def test_condition_field_can_only_explain_uncertainty():
    raw = result()
    scope = dict(rule_id="r", quote="修复时", applicability="uncertain", reason="需核实")
    raw["scope_assessments"] = [scope]
    sources = {"r": (NS(metadata={}), NS(content="长度不得小于50mm", condition="修复时"))}
    checked = GroundedAdviceService._validate(raw, sources)["scope_assessments"][0]
    assert checked["condition_hint"] == "修复时" and not checked["quote"]
    scope["applicability"] = "applicable"
    with pytest.raises(ValueError):
        GroundedAdviceService._validate(raw, sources)
