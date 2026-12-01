import base64
import io
import json
import zipfile
import pytest
from standard_knowledge_service_v2.instruction_engine.simulation_runtime import SimulationRuntime


@pytest.mark.parametrize('device', ['SIM-IEC-FAN-01', 'SIM-MB-FAN-01'])
def test_temporary_endpoint_difference_is_preserved_in_packet_and_archive(device):
    runtime = SimulationRuntime()
    sid = runtime.create_session()['session_id']
    preview = runtime.preview(sid, device, 'start')
    args = (sid, preview['command_id'], preview['expected_version'])
    configured = runtime.message_parameters(*args)['defaults']
    packet = runtime.generate_message(*args, {'host': '192.0.2.249', 'port': 1502})
    assert packet['endpoint_comparison']['changed'] is True
    assert packet['endpoint_comparison']['configured'] == {k: configured[k] for k in ('host', 'port')}
    assert packet['endpoint_comparison']['effective'] == packet['endpoint']
    assert any('临时目标地址' in warning for warning in packet['warnings'])
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(packet['bundle_base64']))) as bundle:
        saved = json.loads(bundle.read('manifest.json'))
    assert saved['endpoint_comparison'] == packet['endpoint_comparison']
    normal = runtime.generate_message(*args, {})
    assert normal['endpoint_comparison']['changed'] is False
