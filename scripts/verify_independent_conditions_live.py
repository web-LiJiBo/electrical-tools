"""One real-model question checks conditional batch, query and both packet paths."""
import base64
import io
import json
from pathlib import Path
import sys
import zipfile
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from standard_knowledge_service_v2.bootstrap import build_application
from standard_knowledge_service_v2.application.simulation_access import simulation_runtime
from standard_knowledge_service_v2.contracts import AnalysisRequest


def main():
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    config = yaml.safe_load((ROOT / 'configs/settings.example.yaml').read_text(encoding='utf-8'))
    config['llm_decomposition']['timeout_seconds'] = 60
    config['audit']['store'] = str(out / 'audit.jsonl')
    config['knowledge']['build_summary'] = str(out / 'graph.json')
    config['knowledge']['sync_state_path'] = str(out / 'graph-state.json')
    settings = out / 'settings.yaml'
    settings.write_text(yaml.safe_dump(config, allow_unicode=True), encoding='utf-8')
    pipeline = build_application(settings).facade
    runtime = simulation_runtime(pipeline)
    snapshot = runtime.create_session('substation_maintenance')
    calls = []
    original = pipeline.decomposer.complete

    def traced(system, user):
        result = original(system, user)
        calls.append({'model': pipeline.decomposer.config.model})
        return result

    pipeline.decomposer.complete = traced
    query = ('请分别为SIM-IEC-FAN-01和SIM-MB-FAN-01生成启动指令，各自仅在无故障时才启动，'
             '两项独立，不设先后依赖；同时查询这两台的当前状态。仅生成预览，不执行。')
    response = pipeline.analyze(AnalysisRequest(query=query, parameters={
        'simulation_mode': True, 'simulation_session_id': snapshot['session_id']})).to_dict()
    (out / 'response.json').write_text(json.dumps(response, ensure_ascii=False, indent=2), encoding='utf-8')
    data = response['data']
    assert data['decomposition']['source'] == 'model_api', 'Real model understanding required'
    assert data['operation_review']['status'] == 'approved', data.get('operation_review')
    assert 'simulation_plan' not in data, 'Independent operations must not become a sequence'
    batch = data['simulation_batch']
    assert batch['generated_count'] == 2, data.get('answer')
    assert len(data['query_results']) >= 2
    packets = []
    for row in batch['items']:
        preview = row['preview']
        assert preview['conditions']
        refreshed = runtime.repreview(snapshot['session_id'], preview['command_id'])
        assert refreshed['conditions'] == preview['conditions']
        assert refreshed['analysis_evidence'] == preview['analysis_evidence']
        assert refreshed['parameter_sources'] == preview['parameter_sources']
        assert runtime.repreview(snapshot['session_id'], preview['command_id']) == refreshed
        preview = refreshed
        packet = runtime.generate_message(snapshot['session_id'], preview['command_id'],
                                          preview['expected_version'], {'host': '192.0.2.249', 'port': 1502})
        assert packet['endpoint_comparison']['changed'] is True
        assert packet['endpoint'] == {'host': '192.0.2.249', 'port': 1502}
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(packet['bundle_base64']))) as bundle:
            manifest = json.loads(bundle.read('manifest.json'))
            assert manifest['endpoint_comparison'] == packet['endpoint_comparison']
        packets.append({'device_id': row['device_id'], 'protocol': packet['protocol'],
                        'requests': len(packet['requests']), 'endpoint_comparison': packet['endpoint_comparison']})
    assert runtime.snapshot(snapshot['session_id']) == snapshot
    assert runtime.events(snapshot['session_id']) == []
    summary = {'query': query, 'status': response['status'], 'model_calls': len(calls),
               'models': calls, 'packets': packets, 'queries': len(data['query_results']),
               'device_state_changed': False, 'executed': False}
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
