"""Additive local clause imports: preview, persist, then publish a prepared index."""
from copy import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
from threading import RLock
import unicodedata

from .clause_drafts import normalize_rules
from ..retrieval_engine.clause_retriever import JsonClauseRepository

STORE_PATH = Path(__file__).resolve().parents[3] / 'data/knowledge/local_clauses.json'
MAX_REQUEST = 2 * 1024 * 1024
MAX_STORE = 8 * 1024 * 1024
_lock = RLock()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf-8')


def normalize(row):
    if not isinstance(row, dict):
        raise ValueError('每条条款必须为JSON对象。')
    limits = dict(standard_id=120, standard_name=200, version=80, clause_number=160,
                  content=20000, subject=120, action=120, condition=2000, constraint=2000)
    if set(row) - set(limits) - {'keywords', 'rules'}:
        raise ValueError('条款含不支持的字段，请按格式示例导入。')
    result = {}
    for name, limit in limits.items():
        value = row.get(name, '')
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError(f'{name}须为不超过{limit}字符的文本。')
        result[name] = value.strip()
    if any(not result[k] for k in ('standard_id', 'version', 'clause_number', 'content')):
        raise ValueError('请补齐标准编号、版本、条款号和条款正文。')
    keywords = row.get('keywords', [])
    if not isinstance(keywords, list) or len(keywords) > 30 or any(not isinstance(k, str) or not k.strip() or len(k) > 120 for k in keywords):
        raise ValueError('keywords须为最多30项的非空文本数组。')
    result['keywords'] = list(dict.fromkeys(k.strip() for k in keywords))
    result['rules'] = normalize_rules(result['content'], row.get('rules', []))
    return result


def identity(row):
    return tuple(unicodedata.normalize('NFKC', row[k]).strip().casefold()
                 for k in ('standard_id', 'version', 'clause_number'))


def read_records():
    path = Path(STORE_PATH)
    if not path.exists():
        return []
    if path.stat().st_size > MAX_STORE:
        raise ValueError('本地条款文件过大。')
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('schema_version') != 1 or not isinstance(data.get('clauses'), list):
        raise ValueError('本地条款文件结构无效，原文件未修改。')
    return [normalize(r) for r in data['clauses']]


def to_unit(row):
    key = 'LOCAL-CLAUSE-' + hashlib.sha256(encode(identity(row))).hexdigest()[:24]
    rules = row.get('rules') or [{k: row[k] for k in ('content','subject','action','condition','constraint')}]
    names = list(dict.fromkeys([*(rule['subject'] for rule in rules), *row['keywords']]))
    payload = dict(standard_id=row['standard_id'], standard_name=row['standard_name'], version=row['version'],
                   chapter_path=row['clause_number'], metadata={'dataset': 'local_user_import',
                   'source': {'type': 'local_user_import', 'source_text': row['content']}},
                   entities=[{'name': n, 'type': '用户条款主题'} for n in names if n],
                   rules=rules)
    unit = JsonClauseRepository._from_payload(Path(STORE_PATH), payload)
    unit.clause_id = key
    for index, entity in enumerate(unit.entities):
        entity.entity_id = f'{key}:entity:{index}'
    for index, rule in enumerate(unit.rules):
        rule.rule_id = f'{key}:rule:{index}'
    return unit


def load_units():
    return [to_unit(row) for row in read_records()]


def prepare_runtime(pipeline, additions, *, rebuild=False):
    from ..knowledge_graph.local_overlay import add_local_units
    from ..hybrid_reasoning.semantic_reasoner import SemanticReasoner
    if not hasattr(pipeline, 'local_clause_base'):
        pipeline.local_clause_base = (pipeline.retriever, pipeline.knowledge_graph)
    source, base_graph = pipeline.local_clause_base if rebuild else (pipeline.retriever, pipeline.knowledge_graph)
    retriever = source.with_units(additions)
    graph = add_local_units(base_graph, additions, source.repository.units)
    reasoner = copy(pipeline.reasoner)
    reasoner.semantic_reasoner = SemanticReasoner(graph)
    return retriever, graph, reasoner


def replace_file(content):
    path = Path(STORE_PATH);path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(content)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


RULE_FIELDS = ('subject', 'action', 'condition', 'constraint')


def _fill_rule_fields(split, plain):
    """Only fill an unambiguous fragment; never spread a condition across actions."""
    rules = [dict(rule) for rule in split['rules']]
    labels = dict(subject='主体', action='动作', condition='条件', constraint='约束')
    for field in RULE_FIELDS:
        value = plain[field]
        if not value or any(rule[field] == value for rule in rules):
            continue
        targets = [rule for rule in rules if value in rule['content']]
        if len(targets) != 1 or targets[0][field]:
            raise ValueError(f"{plain['clause_number']} 的{labels[field]}“{value}”无法唯一补入分解规则，请核对对应片段。")
        targets[0][field] = value
    return rules


def _merge_details(old, row, *, same_batch=False):
    """Merge non-empty additions. Existing replacements require a reviewed diff."""
    def combine(left, right, fields):
        result = dict(left)
        for k in fields:
            value = right[k]
            if not value or value == left[k]:
                continue
            if same_batch and left[k]:
                raise ValueError(f"{row['clause_number']} 的 {k} 有不同取值，请核对后再导入。")
            result[k] = value
        return result

    if same_batch and row['rules'] and not old['rules']:
        old, row = row, old
    merged = combine(old, row, ['standard_name'])
    merged['keywords'] = list(dict.fromkeys(old['keywords'] + row['keywords']))
    if not old['rules'] and not row['rules']:
        merged.update(combine(merged, row, RULE_FIELDS))
    elif old['rules'] and row['rules']:
        if [r['content'] for r in old['rules']] == [r['content'] for r in row['rules']]:
            merged['rules'] = [combine(a, b, RULE_FIELDS) for a, b in zip(old['rules'], row['rules'])]
        elif same_batch:
            raise ValueError(f"{row['clause_number']} 同批次分解方式不同，请核对规则原文。")
        else:
            # A different segmentation cannot inherit fields by position.
            merged['rules'] = row['rules']
    elif row['rules']:
        merged['rules'] = _fill_rule_fields(row, old)
    else:
        merged['rules'] = _fill_rule_fields(old, row)
    if same_batch:
        merged['keywords'].sort()
    return normalize(merged)


def process(pipeline, payload, *, publish=False, backup=False):
    with _lock:
        try:
            if not isinstance(payload, dict) or set(payload) - {'clauses', 'revision', 'confirm_updates'}:
                raise ValueError('请求须包含clauses条款数组。')
            incoming = payload.get('clauses')
            if backup and len(encode(incoming)) > MAX_STORE:
                raise ValueError('备份条款超过本地容量。')
            if not isinstance(incoming, list) or not incoming or (not backup and len(incoming) > 100):
                raise ValueError('每批须包含1至100条条款。')
            rows = []
            for index, row in enumerate(incoming, 1):
                try: rows.append(normalize(row))
                except ValueError as exc: raise ValueError(f'第{index}条：{exc}') from exc
            previous = read_records()
            known = {identity(row): row for row in previous}
            # Existing datasets remain read-only. Compare the public clause identity.
            sources = {identity({'standard_id': u.standard_id, 'version': u.version, 'clause_number': u.chapter_path}): u
                       for u in pipeline.retriever.repository.units if u.metadata.get('dataset') != 'local_user_import'}
            added, conflicts, unchanged = [], [], 0
            updates, batch = {}, {}
            # Process all split records before mapping whole-clause supplements.
            # Retain the first appearance order of distinct clauses in the preview.
            order = dict.fromkeys(identity(row) for row in rows)
            for row in sorted(rows, key=lambda item: (not item['rules'], encode(item))):
                identity_key = identity(row)
                first = batch.get(identity_key)
                if first is None:
                    batch[identity_key] = row
                elif first['content'] != row['content']:
                    conflicts.append(dict(row, current=first['content'], incoming=row['content']))
                else:
                    combined_row = _merge_details(first, row, same_batch=True)
                    if combined_row == first:
                        unchanged += 1
                    batch[identity_key] = combined_row
            batch = {key: batch[key] for key in order}
            for row in batch.values():
                key = identity(row);old = known.get(key);source = sources.get(key)
                if old is not None or source is not None:
                    same = row['content'] == old['content'] if old is not None else row['content'] == source.text.strip()
                    if same:
                        updated = _merge_details(old, row) if old is not None else None
                        if updated != old:
                            updates[key] = dict(current=old, updated=updated,
                                                changed=[k for k in old if old[k] != updated[k]])
                        else:
                            unchanged += 1
                    else: conflicts.append({'standard_id': row['standard_id'], 'version': row['version'],
                           'clause_number': row['clause_number'], 'current': old['content'] if old else source.text,
                           'incoming': row['content']})
                else:
                    known[key] = row;added.append(row)
            if conflicts:
                return dict(status='conflicts', conflicts=conflicts, added=0, unchanged=unchanged,
                            errors=[{'message': '同一标准、版本及条款号内容不同；本批未保存，请核对版本或条款号。'}])
            combined = [updates[identity(r)]['updated'] if identity(r) in updates else r for r in previous] + added
            content = encode({'schema_version': 1, 'clauses': combined})
            if len(content) > MAX_STORE: raise ValueError('合并后的本地条款超过8MB，请分库整理。')
            token = hashlib.sha256(encode([previous, rows])).hexdigest()
            result = dict(status='validated', revision=token, added=len(added), unchanged=unchanged,
                          clauses=[updates[k]["updated"] if k in updates else known.get(k, row) for k, row in batch.items()],
                          merged_count=len(rows)-len(batch), updates=list(updates.values()), conflicts=[], errors=[])
            if not publish: return result
            if payload.get('revision') != token: raise ValueError('导入预览已变化，请重新预览后确认。')
            if updates and payload.get('confirm_updates') is not True:
                raise ValueError('补充信息有变化，请先核对差异并确认更新已有条款。')
            if added or updates:
                runtime = (prepare_runtime(pipeline, [to_unit(r) for r in combined], rebuild=True)
                           if updates else prepare_runtime(pipeline, [to_unit(r) for r in added]))
                replace_file(content)
                pipeline.retriever, pipeline.knowledge_graph, pipeline.reasoner = runtime
            return dict(result, status='published', changed=bool(added or updates), total=len(previous)+len(added))
        except (ValueError, TypeError, OSError, KeyError, RuntimeError) as exc:
            return dict(status='invalid', errors=[{'message': str(exc)}], conflicts=[], added=0)

def edit(pipeline, payload, *, publish=False):
    """Preview and replace one local row against the snapshot the editor opened."""
    with _lock:
        try:
            if not isinstance(payload, dict):
                raise ValueError('请提供条款原记录及修改内容。')
            original = normalize(payload.get('original'))
            updated = normalize(payload.get('updated'))
            for field in ('standard_id', 'version', 'clause_number'):
                if updated[field] != original[field]:
                    raise ValueError('标准编号、版本及条款号只读。')
            rows = read_records()
            position = next((i for i, row in enumerate(rows) if identity(row) == identity(original)), None)
            if position is None:
                raise ValueError('未找到可编辑的本地条款。')
            current = rows[position]
            if current != original:
                return dict(status='conflict', current=current)
            changed = [k for k in updated if updated[k] != current[k]]
            if updated['rules'] and any(k in changed for k in RULE_FIELDS):
                raise ValueError('已分解条款请直接修改各条规则中的主体、动作、条件和约束。')
            if not changed:
                raise ValueError('没有需要保存的修改。')
            revision = hashlib.sha256(encode([current, updated])).hexdigest()
            if not publish:
                return dict(status='validated', revision=revision, changed=changed, updated=updated)
            if payload.get('revision') != revision:
                raise ValueError('修改已变化，请重新预览。')
            rows[position] = updated
            content = encode({'schema_version': 1, 'clauses': rows})
            if len(content) > MAX_STORE:
                raise ValueError('修改后的本地条款超过8MB。')
            runtime = prepare_runtime(pipeline, [to_unit(row) for row in rows], rebuild=True)
            replace_file(content)
            pipeline.retriever, pipeline.knowledge_graph, pipeline.reasoner = runtime
            return dict(status='published', updated=updated)
        except (ValueError, TypeError, OSError, RuntimeError) as exc:
            return dict(status='invalid', errors=[{'message': str(exc)}])
