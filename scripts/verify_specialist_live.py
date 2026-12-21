"""Single-source production QA. Run pilot/full once, resume missing rows, rescore offline."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from specialist_scores import score, pair

PILOT = set('V001 V007 V013 V019 V025 V052 V076 V105 V128 V154 H002 H004 H011 H024 H031 H039 H056 H065 H078 H100'.split())
DB = ROOT/'datasets/lunwen/verified_json/json'
SOURCES = [ROOT/'tests/data'/f'{name}.json' for name in ('standard_validation_200','heterogeneous_consistency_100')]
def ask(case, side):
    if side:
        from standard_knowledge_service_v2.application.measurement_input import engineering_reading
        value,unit = engineering_reading(side,case[side])
        q = f"按给定条款，{case['quantity']}为{value}{unit}，这一项符合吗？数据来源为{side}。"
    else:
        q = case['input']['question']
    return q + '其余适用条件已满足，只核对该单项，不推定缺失单位。'


def read(f):
    return json.loads(f.read_bytes())


def save(f, d):
    temp = f.with_suffix('.tmp')
    temp.write_text(json.dumps(d, ensure_ascii=False, default=str,indent=2),'utf8')
    temp.replace(f)


def run_one(task):
    path, file, question, name = task
    if path.exists():
        return
    from standard_knowledge_service_v2.application.analysis_pipeline import AnalysisPipeline
    from standard_knowledge_service_v2.application.grounded_advice import GroundedAdviceService
    from standard_knowledge_service_v2.decomposition.remote_model_decomposer import RemoteModelConfig,RemoteModelDecomposer
    from standard_knowledge_service_v2.contracts import AnalysisRequest
    from standard_knowledge_service_v2.retrieval_engine import JsonClauseRepository,LocalLunwenRetrievalAdapter
    started = time.monotonic()
    row = dict(question=question, file=file, requires_relation=True, calls=[], started=datetime.now(timezone.utc).isoformat())
    try:
        unit = JsonClauseRepository._from_payload(DB/file,read(DB/file))
        llm = RemoteModelDecomposer(RemoteModelConfig('https://api.deepseek.com','deepseek-flash',
            'DEEPSEEK_API_KEY',timeout_seconds=60,max_tokens=4096,thinking_mode='disabled'))
        original = llm.complete
        def trace(system,user):
            record = dict(request_sha256=hashlib.sha256((system+user).encode()).hexdigest())
            row['calls'].append(record)
            try:
                record['answer'] = original(system,user)
                return record['answer']
            except Exception as exc:
                record['error']=type(exc).__name__
                raise
        llm.complete=trace
        app = AnalysisPipeline(LocalLunwenRetrievalAdapter(JsonClauseRepository([unit])),decomposer=llm)
        app.advisor = GroundedAdviceService(llm)
        row['response'] = app.analyze(AnalysisRequest(question,parameters={'structured_assessment': True, 'measurement_name': name})).to_dict()
    except Exception as exc:
        row['error'] = type(exc).__name__
    row['seconds'] = round(time.monotonic()-started,3)
    save(path,row)
    print(path.stem,len(row['calls']),row.get('error',''),flush=True)


def grade(folder,cases):
    scores=[]
    for c in cases:
        sides=[]
        for side in (['IEC61850','Modbus'] if 'IEC61850' in c else ['']):
            path=folder/(c['id']+side+'.json')
            r=read(path) if path.exists() else dict(error='缺少记录')
            value, errors=score(c,r)
            sides.append(dict(side=side, requires_relation=r.get("requires_relation",False), value=value, errors=errors, calls=len(r.get('calls',[])),
                              answer=r.get('response',{}).get('data',{}).get('answer',{}).get('text','')))
        scores.append(dict(id=c['id'],passed=all(not x['errors'] for x in sides), sides=sides,
                           consistency=pair(*(x['value'] for x in sides)) if len(sides)==2 else None))
    save(folder/'scores.json',scores)
    print(Counter((r['consistency'],r['passed']) for r in scores))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['pilot','full','score'])
    parser.add_argument('out',type=Path)
    parser.add_argument('--workers',type=int,default=6)
    args=parser.parse_args()
    out=args.out
    manifest=out/'manifest.json'
    if args.mode=='score':
        return grade(out,read(manifest)['cases'])
    if not os.getenv('DEEPSEEK_API_KEY'):
        raise SystemExit('API key missing')
    out.mkdir(exist_ok=True,parents=True)
    cases = [c for f in SOURCES for c in read(f)['cases'] if args.mode=='full' or c['id'] in PILOT]
    assert len(cases)==len({c['id'] for c in cases})==(300 if args.mode=='full' else 20)
    tasks=[]
    for c in cases:
        f=c['source']['file']
        assert Path(f).name==f and read(DB/f)['metadata']['source']['source_text']==c['source']['source_text']
        for side in (['IEC61850','Modbus'] if 'IEC61850' in c else ['']):
            q = ask(c,side)
            name = c['quantity'] if side else q.removeprefix('按给定条款，').split('尚未测量')[0].rsplit('为',1)[0]
            tasks.append((out/(c['id']+side+'.json'), f, q, name))
    files=[Path(__file__), Path(__file__).with_name('specialist_scores.py'), *sorted((ROOT/'src/standard_knowledge_service_v2').rglob('*.py')),
           *sorted({DB/t[1] for t in tasks})]
    sealed=dict(cases=cases,mode=args.mode, model='deepseek-flash',
                hashes={str(f.relative_to(ROOT)):hashlib.sha256(f.read_bytes()).hexdigest() for f in files})
    if manifest.exists():
        if read(manifest)!=sealed:
            raise SystemExit('Sealed run changed, use a new folder')
    else:
        save(manifest,sealed)
    import torch
    torch.set_num_threads(1)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(run_one,tasks))
    grade(out,cases)


if __name__=='__main__':
    main()
