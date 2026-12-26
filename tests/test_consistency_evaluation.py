from pathlib import Path

import pytest

from standard_knowledge_service_v2.consistency_evaluation import ConsistencyEvaluationService
from standard_knowledge_service_v2.consistency_evaluation.numeric_constraints import numeric_constraint_similarity


def test_equivalent_units_and_constraints_match() -> None:
    assert numeric_constraint_similarity("电压不大于1kV", "电压不得大于1000V") == 1.0


@pytest.mark.parametrize("left,right,expected", [
    ("时间<=50ms", "时间不超过0.05s", 1),
    ("风速不得超过36 km/h", "风速≤10m/s", 1),
    ("电阻为1MΩ", "电阻为1000kΩ", 1),
    ("电阻为1MΩ", "电阻为1mΩ", 0),
    ("功率为1mW", "功率为1MW", 0),
    ("温升<65K", "温升>65K", 0),
    ("温升<65K", "温升为65K", 0),
    ("温度为-10至10℃", "温度为0至20℃", 1/3),
    ("电压≤1kV", "电压≤1kV，电流≥10A", .75),
])
def test_bidirectional_numeric_features(left, right, expected):
    assert numeric_constraint_similarity(left, right) == pytest.approx(expected)
    assert numeric_constraint_similarity(right, left) == pytest.approx(expected)


def test_standard_year_is_not_a_range():
    from standard_knowledge_service_v2.consistency_evaluation.numeric_constraints import extract_numeric_constraints
    assert not extract_numeric_constraints("GB/T 12345-2024")


def test_conflicting_numeric_constraints_are_reported() -> None:
    result = ConsistencyEvaluationService().compare("温升不大于65K", "温升不小于80K")
    assert not result.consistent
    assert any(item["type"] == "numeric_constraint" for item in result.conflicts)


def test_same_clause_is_consistent() -> None:
    result = ConsistencyEvaluationService().compare("设备接地电阻不大于4Ω", "设备接地电阻不大于4Ω")
    assert result.consistent


def test_matching_voltage_and_time_cannot_hide_current_conflict():
    result = ConsistencyEvaluationService().compare(
        "电压为10kV，时间为10ms，电流不应超过5A", "电压为10kV，时间为10ms，电流为6A")
    assert not result.consistent and result.features.numeric_constraint_conflict


def test_missing_unit_and_partial_discharge_units():
    assert numeric_constraint_similarity("局放为5pC", "局放为0.005nC") == pytest.approx(1)
    assert numeric_constraint_similarity("时间为5", "时间为5ms") == 0
    assert numeric_constraint_similarity("时间为5µs", "时间为5ms") == 0


def test_project_attention_checkpoint_loads_and_runs() -> None:
    checkpoint = Path("models/consistency/classifier_model/attention_model.pt")
    service = ConsistencyEvaluationService(checkpoint)

    result = service.compare("温升不大于65K", "温升不得大于65K")

    assert service.backend == "TorchAttentionClassifier"
    assert result.model == "lunwen-attention-model"
    assert len(result.attention_weights) == 3


def test_configured_attention_checkpoint_never_silently_falls_back(tmp_path) -> None:
    with pytest.raises(FileNotFoundError, match="注意力模型文件不存在"):
        ConsistencyEvaluationService(tmp_path / "missing.pt")
