import pytest
from standard_knowledge_service_v2.instruction_engine import simulation_runtime as module


def test_idle_world_expires_while_recently_used_world_keeps_identity_and_state(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(module, 'monotonic', lambda: now[0], raising=False)
    runtime = module.SimulationRuntime()
    runtime.SESSION_IDLE_SECONDS = 100
    old = runtime.create_session()['session_id']
    live = runtime.create_session()['session_id']
    now[0] = 90
    runtime.snapshot(live)
    now[0] = 110
    runtime.create_session()
    assert old not in runtime._sessions
    assert runtime.snapshot(live)['session_id'] == live
    with pytest.raises(module.SimulationSessionExpired):
        runtime.snapshot(old)


def test_repeated_previews_keep_latest_and_bound_old_command_storage():
    runtime = module.SimulationRuntime()
    runtime.HISTORY_LIMIT = 3
    sid = runtime.create_session()['session_id']
    previews = [runtime.preview(sid, 'SIM-IEC-FAN-01', 'start') for _ in range(5)]
    assert len(runtime._sessions[sid].commands) == 3
    assert previews[-1]['command_id'] in runtime._sessions[sid].commands
    assert runtime.execute(sid, previews[0]['command_id'], 0)['status'] == 'blocked'
    assert runtime.execute(sid, previews[-1]['command_id'], 0)['status'] == 'succeeded'


def test_recent_events_are_bounded_and_latest_result_is_idempotent():
    runtime = module.SimulationRuntime()
    runtime.HISTORY_LIMIT = 3
    sid = runtime.create_session()['session_id']
    for action in ['start', 'stop', 'start', 'stop', 'start']:
        preview = runtime.preview(sid, 'SIM-IEC-FAN-01', action)
        result = runtime.execute(sid, preview['command_id'], preview['expected_version'])
        assert result['status'] == 'succeeded'
    assert len(runtime.events(sid)) == 3
    assert runtime.execute(sid, preview['command_id'], preview['expected_version']) == result


def test_retention_preserves_current_plan_command_while_new_previews_accumulate():
    runtime = module.SimulationRuntime()
    runtime.HISTORY_LIMIT = 3
    sid = runtime.create_session()['session_id']
    plan = runtime.create_plan(sid, [dict(device_id='SIM-IEC-FAN-01', action='start', parameters={},
                                      conditions=['device_fault == 0'], order=None)], expected_version=0)
    command = plan['steps'][0]['preview']['command_id']
    for _ in range(5):
        runtime.preview(sid, 'SIM-MB-FAN-01', 'start')
    assert command in runtime._sessions[sid].commands
    assert runtime.execute(sid, command, 0)['status'] == 'succeeded'


def test_plan_history_is_bounded_and_latest_plan_remains_available():
    runtime = module.SimulationRuntime()
    runtime.HISTORY_LIMIT = 3
    sid = runtime.create_session()['session_id']
    plans = [runtime.create_plan(sid, [dict(device_id='SIM-IEC-FAN-01', action='start', parameters={},
                                         conditions=['device_fault == 0'], order=None)], expected_version=0)
             for _ in range(5)]
    assert len(runtime._sessions[sid].plans) == 3
    assert len(runtime._sessions[sid].commands) <= 3
    assert runtime.plan_snapshot(sid, plans[-1]['plan_id'])['status'] == 'active'
    with pytest.raises(KeyError):
        runtime.plan_snapshot(sid, plans[0]['plan_id'])
