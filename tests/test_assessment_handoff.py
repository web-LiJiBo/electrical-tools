"""Regression checks for read-only facts, evidence, identity gaps and transport."""
from types import SimpleNamespace as NS
from unittest.mock import patch
from urllib.error import URLError

import pytest

from standard_knowledge_service_v2.application.analysis_facts import verify_analysis_facts
from standard_knowledge_service_v2.application.analysis_intervals import prepare_numeric_advice
from standard_knowledge_service_v2.application.semantic_resolution import shared_target_questions
from standard_knowledge_service_v2.decomposition.remote_model_decomposer import (
    RemoteModelConfig, RemoteModelDecomposer, ModelCallError, _source_only,
)
from standard_knowledge_service_v2.instruction_engine.simulation_catalog import SimulationCatalog


@pytest.mark.parametrize("query,expected", [
    ("数据来源为IEC61850。", True),
    ("通信协议：IEC 61850，按给定条款判断。", True),
    ("依据IEC61850判断。", False),
    ("数据来源为IEC61850，按IEC 61850判断。", False),
    ("数据来源为IEC61850-7-2。", False),
])
def test_channel_does_not_replace_a_standard(query, expected):
    assert _source_only("IEC61850", query) is expected


def test_missing_unit_requires_a_literal_value_and_unit_pair():
    fact = dict(value=53, value_text="53", unit="", unit_text="次", source_text="电寿命为53次")
    verify_analysis_facts([fact], fact["source_text"])
    assert fact["unit"] == "次"
    for source in ("电寿命为53", "电寿命为53秒", "电寿命为53次，时间为53秒"):
        bad = dict(fact, unit="", source_text=source)
        with pytest.raises(ValueError):
            verify_analysis_facts([bad], source)
        assert not bad["unit"]


def test_missing_observation_unit_does_not_skip_bound_check():
    clause = dict(rule_id="r", quote="运行时间不得小于2s")
    claim = dict(**clause, analysis_index=0, operator=">=", value=2, unit="s")
    group = dict(analysis_index=0, source_text="运行时间为2.4", parameter="运行时间",
                 labels=["运行时间"], unit="", conflicting=False)
    raw = dict(rule_ids=["r"], numeric_assessments=[claim])
    _, checks, text = prepare_numeric_advice(raw, [group], [clause])
    assert checks[0]["result"] == "missing_unit" and "补充" in text
    claim["operator"] = "<"
    with pytest.raises(ValueError):
        prepare_numeric_advice(raw, [group], [clause])
    claim["operator"] = ">="
    claim["value"] = 3
    with pytest.raises(ValueError):
        prepare_numeric_advice(raw, [group], [clause])


def test_ambiguous_device_only_asks_for_a_shared_missing_target():
    catalog = SimulationCatalog()
    row = dict(device_id="", action="adjust_active_power", target_text="新能源逆变器",
               clarification="请选择设备", parameters={}, parameter_evidence=[])
    plan = NS(operations=[row])
    assert "kW" in shared_target_questions(plan, catalog, {}, ["请选择设备"])[0]
    row["clarification"] = "请明确设备和目标功率"
    assert not shared_target_questions(plan, catalog, {}, [row["clarification"]])
    row["clarification"] = "请选择设备"
    row["source_text"] = "新能源逆变器有功设为120kW"
    assert not shared_target_questions(plan, catalog, {}, [])
    row["source_text"] = "新能源逆变器有功再降一点"
    assert not shared_target_questions(plan, catalog, {"action_parameters":{"power_kw":120}}, [])
    row["parameter_evidence"] = [{"value_text":"120"}]
    assert not shared_target_questions(plan, catalog, {}, [])
    assert not row["device_id"]


@pytest.mark.parametrize("error,code,count", [
    (URLError(TimeoutError()), "network_timeout", 2),
    (URLError(PermissionError()), "network_permission_denied", 1),
])
def test_transport_retries_only_one_timeout(monkeypatch, error, code, count):
    monkeypatch.setenv("TEST_MODEL_KEY", "test-only")
    llm = RemoteModelDecomposer(RemoteModelConfig("https://example.invalid", "test", "TEST_MODEL_KEY"))
    with patch("standard_knowledge_service_v2.decomposition.remote_model_decomposer.urlopen", side_effect=error) as send:
        with pytest.raises(ModelCallError) as caught:
            llm.complete("system", "question")
        assert caught.value.code == code and send.call_count == count
