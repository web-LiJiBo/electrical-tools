from __future__ import annotations

from .models import ProtocolCapability, ScenarioDefinition, ScenarioParameter, StateTransition


# The offshore breaker has its own template. Other scenes keep their own breaker actions.
OFFSHORE_ACTIONS = {
    'wind_turbine': ('start', 'stop', 'connect_grid', 'limit_power', 'release_power_limit', 'adjust_reactive_power'),
    'collector_line': ('alarm', 'acknowledge_alarm', 'trigger_recording', 'locate_fault',
                       'start_pq_monitor', 'stop_pq_monitor'),
    'submarine_cable': ('alarm', 'acknowledge_alarm', 'scan_temperature', 'set_scan_interval',
                         'switch_to_backup_fiber', 'assess_ampacity'),
    'offshore_breaker': ('trip', 'close', 'charge_spring', 'start_heater', 'stop_heater', 'diagnose_mechanism'),
    'step_up_transformer': ('alarm', 'acknowledge_alarm', 'start_cooling', 'stop_cooling',
                            'start_backup_cooling', 'raise', 'lower', 'set_tap',
                            'enable_auto_voltage', 'disable_auto_voltage'),
    'static_var_generator': ('adjust_reactive_power', 'alarm', 'acknowledge_alarm', 'start', 'stop',
                             'set_constant_q_mode', 'set_constant_voltage_mode', 'set_constant_pf_mode',
                             'regulate_voltage', 'set_power_factor', 'start_backup_pump', 'reset'),
    'met_mast': ('alarm', 'acknowledge_alarm', 'start_acquisition', 'stop_acquisition',
                 'set_sampling_interval', 'start_heating', 'stop_heating', 'switch_anemometer',
                 'backfill_data', 'sync_clock', 'self_test'),
}
_ACTIONS = tuple(dict.fromkeys(action for actions in OFFSHORE_ACTIONS.values() for action in actions))


class OffshoreWindScenario:
    definition = ScenarioDefinition(
        name="offshore_wind",
        aliases=["海上风电", "风电场", "集电线路", "风电机组", "SVG"],
        required_parameters=["device_id", "operating_state"],
        allowed_actions=[*_ACTIONS, "isolate"],
        safety_level="high",
        standard_topics=["集电线路保护", "故障隔离", "并网", "功率限制"],
        device_types=["风电机组", "集电线路", "海缆", "海上升压站", "断路器", "场站控制器",
                      "升压变压器", "静止无功发生器", "测风塔"],
        parameters=[
            ScenarioParameter("device_id", "设备编号", required=True),
            ScenarioParameter("operating_state", "运行状态", required=True),
            ScenarioParameter("wind_speed", "风速", "number", "m/s"),
            ScenarioParameter("active_power", "有功功率", "number", "MW"),
            ScenarioParameter("collector_voltage", "集电线路电压", "number", "kV"),
        ],
        operating_states=["停运", "待机", "启动", "并网运行", "限功率运行", "故障", "检修"],
        trigger_events=["集电线路过流", "风机故障", "电压越限", "频率越限", "调度限功率指令",
                        "升压变压器温度告警", "静止无功发生器冷却异常", "测风塔阵风告警"],
        state_transitions=[
            StateTransition("并网运行", "集电线路故障", "故障隔离", "trip"),
            StateTransition("并网运行", "调度限功率指令", "限功率运行", "limit_power"),
        ],
        protocol_capabilities=[
            ProtocolCapability("IEC61850", (*_ACTIONS, "isolate"), ("device_id", "logical_node", "data_object"), ("XCBR", "CSWI", "MMXU", "GGIO")),
            ProtocolCapability("Modbus", _ACTIONS, ("device_id", "slave_id", "coil_address")),
        ],
        risk_controls=["保护动作和功率控制必须人工确认", "故障状态禁止自动重合闸", "保留动作时标与事件记录"],
    )

    @property
    def scenario_name(self) -> str:
        return self.definition.name
