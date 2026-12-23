"""Single local archive for saved customization and local standards."""
import hashlib
from pathlib import Path

from ..application.simulation_access import simulation_runtime, invalidate_simulation_sessions
from ..instruction_engine import customization as config, customization_merge
from ..data_ingestion import local_clauses as clauses


FORMAT = 'electrical-tools.local.v1'


def export_local(pipeline):
    with pipeline.simulation_session.lock, clauses._lock:
        return dict(format=FORMAT, state=config._read(), clauses=clauses.read_records())


def restore_local(pipeline, payload, publish=False):
    session = pipeline.simulation_session
    runtime = simulation_runtime(pipeline)
    with session.lock, clauses._lock:
        try:
            archive = payload.get('archive')
            if (not isinstance(archive, dict) or archive.get('format') != FORMAT
                    or not isinstance(archive.get('state'), dict)
                    or not config.EMPTY.keys() <= archive['state'].keys()
                    or not isinstance(archive.get('clauses'), list)):
                raise ValueError('请选择本工具导出的整体备份 JSON 文件。')
            view = config.snapshot(session, runtime)
            if view.get('load_error'):
                raise ValueError(view['load_error'])
            merge = customization_merge.preview(view['state'], archive['state'], {},
                                                 view['instructions'], view['devices'])
            if merge['status'] == 'invalid':
                return merge
            conflicts = [f"{c['kind']} · {c['id']}" for c in merge['conflicts']]
            rows = archive['clauses']
            plan = clauses.process(pipeline, dict(clauses=rows), backup=True) if rows else {}
            if plan.get('status') == 'invalid':
                return plan
            for row in plan.get('conflicts', []) + [u['current'] for u in plan.get('updates', [])]:
                conflicts.append(f"条款 · {row['standard_id']} / {row['version']} / {row['clause_number']}")
            if conflicts:
                return dict(status='conflicts', conflicts=conflicts)
            args = dict(state=merge['state'], base_revision=view['base_revision'])
            check = config.process(session, runtime, args)
            if check['status'] != 'validated':
                return check
            if check['communication_changes'] or check['device_changes']:
                raise ValueError('备份涉及已有设备结构或通信变更，请在设备配置中逐项核对后再恢复。')
            revision = hashlib.sha256(clauses.encode([archive, check['revision'], plan.get('revision')])).hexdigest()
            counts = {k: len(merge['state'][k])-len(view['state'][k]) for k in config.EMPTY}
            for k in ('device_types', 'units'):
                counts[k] = len(merge['state'].get('definitions', {}).get(k, []))-len(view['state'].get('definitions', {}).get(k, []))
            counts['clauses'] = plan.get('added', 0)
            if not publish:
                return dict(status='validated', revision=revision, counts=counts,
                            unchanged=merge['counts']['unchanged']+plan.get('unchanged', 0))
            if payload.get('revision') != revision:
                raise ValueError('配置或备份已变化，请重新预览。')
            path = Path(clauses.STORE_PATH)
            old_bytes = path.read_bytes() if path.exists() else None
            saved = False
            if counts['clauses']:
                previous = pipeline.retriever, pipeline.knowledge_graph, pipeline.reasoner
                result = clauses.process(pipeline, dict(clauses=rows, revision=plan['revision']),
                                         publish=True, backup=True)
                if result['status'] != 'published':
                    return result
                saved = True
            completed = False
            try:
                result = config.process(session, runtime, dict(args, revision=check['revision']), publish=True)
                completed = result['status'] == 'published'
                if not completed:
                    return result
            finally:
                if saved and not completed:
                    pipeline.retriever, pipeline.knowledge_graph, pipeline.reasoner = previous
                    if old_bytes is None:
                        path.unlink(missing_ok=True)
                    else:
                        clauses.replace_file(old_bytes)
            changed = saved or result['changed']
            return dict(status='published', counts=counts, changed=changed,
                        **(invalidate_simulation_sessions(pipeline) if changed else {}))
        except (ValueError, TypeError, KeyError, AttributeError, OSError, RuntimeError, RecursionError) as exc:
            return dict(status='invalid', errors=[dict(message=str(exc))])
