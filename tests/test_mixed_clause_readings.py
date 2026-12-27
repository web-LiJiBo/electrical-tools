from types import SimpleNamespace

from standard_knowledge_service_v2.application.semantic_operations import append_independent_readings
from standard_knowledge_service_v2.application.simulation_query import _query_value
from standard_knowledge_service_v2.contracts import AnalysisRequest
from standard_knowledge_service_v2.decomposition.models import DecompositionResult
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime


def test_independent_reading_survives_without_authorizing_operation():
    runtime = SimulationRuntime(event_path=None)
    before = runtime.create_session("all_devices")
    pipeline = SimpleNamespace(simulation_runtime=runtime)
    source = "另外查询海缆（Modbus）的测温周期"
    action = "按局放试验条款启动模拟冷却油泵1"
    request = AnalysisRequest(action + "，" + source, parameters=dict(simulation_mode=True,
        simulation_session_id=before["session_id"], simulation_scenario_id="all_devices"))
    row = dict(device_id="SIM-OW-MB-SUBMARINE-CABLE-01", target_text="海缆（Modbus）",
               source_text=source, query_kind="device_status", requested_fields=["scan_interval_s"],
               owner_id="", clarification="")
    plan = DecompositionResult(queries=[row], operations=[dict(source_text=action, action="start")])
    data = dict(answer={"text":"条款核验未通过", "adopted":False}, candidate_instruction=None)
    assert append_independent_readings(pipeline, request, plan, data)
    assert "120" in data["answer"]["text"] and "条款核验未通过" in data["answer"]["text"]
    assert not data["answer"]["adopted"] and not data["candidate_instruction"]
    assert not append_independent_readings(pipeline, request, plan, data)
    assert len(data["query_results"]) == 1
    request.query = action + "成功后，" + source
    assert not append_independent_readings(pipeline, request, plan, {})
    request.query = action + "，" + source
    row["device_id"] = "SIM-OW-IEC-SUBMARINE-CABLE-01"
    assert not append_independent_readings(pipeline, request, plan, {})
    assert runtime.snapshot(before["session_id"]) == before


def test_binary_display_never_relabels_measurements():
    assert _query_value("device_fault", 1) == "有故障"
    assert _query_value("device_fault", False) == "无故障"
    assert _query_value("start_permission", 0) == "不允许"
    assert _query_value("power_available", 1) == "可用"
    assert _query_value("device_fault", 2) == 2
    assert _query_value("active_power_kw", 1) == 1
    assert _query_value("scan_interval_s", 0) == 0
