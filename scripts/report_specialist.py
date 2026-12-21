"""Create a reproducible local report from the sealed questions and first responses."""
from collections import Counter
from pathlib import Path
import argparse
import csv
import json
from verify_specialist_live import grade, read

LABELS = dict(relation='实测比较关系',quantity='物理量名称', value='测量数值',unit='测量单位',operator='比较符',
              threshold='限值',limit_unit='限值单位',decision='判定',source='引用')


def report(folder):
    manifest=read(folder/'manifest.json')
    cases=manifest['cases']
    grade(folder,cases)
    rows=read(folder/'scores.json')
    v=[x for x in rows if x['id'].startswith('V')]
    h=[x for x in rows if x['id'].startswith('H')]
    calls=sum(x['calls'] for r in rows for x in r['sides'])
    agree=sum(r['consistency']=='一致' for r in h)
    av=sum(r['passed'] for r in v)
    ah=sum(r['passed'] for r in h)
    missing=sum(r['consistency']=='无完整结果' for r in h)
    bothwrong=sum(r['consistency']=='一致' and not r['passed'] for r in h)
    def metric(n,total,goal):
        result='达到样本目标' if n*100>=total*goal else '未达到样本目标'
        return f'{n}/{total}（{100*n/total:.1f}%）' + (f'，{result}' if manifest['mode']=='full' else '')
    stats = []
    for title, group in [('单项验证',v),('异构验证（按侧）',h)]:
        sides=[x for r in group for x in r['sides']]
        business=sum(x['value'] is not None and 'decision' not in x['errors'] for x in sides)
        total=sum(7+int(x.get('requires_relation',False) or 'relation' in (x['value'] or {})) for x in sides)
        correct=sum(len(x['value'])-1-len(set(x['errors'])-{'decision'}) for x in sides if x['value'])
        stats.append(f'- {title}业务结论正确 {business}/{len(sides)}（{business/len(sides):.1%}），结构化字段正确 {correct}/{total}（{correct/total:.1%}）。')
    intro = ('本报告离线回放既有真实 API 记录，不新增调用，不代表全量验收。' if manifest['mode']=='replay' else '')
    lines=['# 两项专项验证记录','',intro,
           f"原始问答使用 {manifest['model']}，{len(v)+2*len(h)} 次独立问答，记录 {calls} 次 API 请求（含复审）。",
           '按指定来源逐题加载单份条款，使用工具问答流程。AI 预标未经独立业务复核。本轮仅评估单项数值规则，不评价全库召回、条款自动拆分和设备现场执行。','',
           '## 结果','',*stats,f'- 机器可读标准验证准确率（目标 90%）为 {metric(av,len(v),90)}。',
           f'- 异构解释一致率（目标 95%）为 {metric(agree,len(h),95)}。',
           f'- 双侧均正确 {ah} 组，一致但同错 {bothwrong} 组，异判或字段不一致 {len(h)-agree-missing} 组，无完整结果 {missing} 组。',
           '','## 分类结果','','类别 | 通过 | 总数','---|---:|---:']
    groups={}
    errors=Counter()
    path=folder/'逐题核对.csv'
    with path.open('w',encoding='utf-8-sig',newline='') as fh:
        writer=csv.writer(fh)
        writer.writerow(['编号','来源','输入侧','问题','预期','直接回答','条款比较符','实测关系','最终判定','实际引用','未通过字段','整题通过','两侧一致性','API调用','用时秒'])
        for c,r in zip(cases,rows,strict=True):
            assert c['id']==r['id']
            if not r['consistency']:
                groups.setdefault(c['expected']['category'],[]).append(r['passed'])
            for s in r['sides']:
                f=folder/(r['id']+s['side']+'.json')
                rec=read(f) if f.exists() else {}
                reasons=[LABELS.get(k,k) for k in s['errors']]
                errors.update(reasons)
                refs=rec.get('response',{}).get('data',{}).get('advice',{}).get('rule_ids',[])
                answer=s['answer']
                if answer.lstrip().startswith(('=','-','@','+')):
                    answer="'"+answer
                writer.writerow([r['id'],c['source']['file'],s['side'] or '单项',rec.get('question',''),
                    json.dumps(c['expected'],ensure_ascii=False),answer,*[(s['value'] or {}).get(key) for key in ('operator','relation','decision')],'、'.join(refs),'、'.join(reasons),
                    '通过' if r['passed'] else '未通过',r['consistency'],s['calls'],rec.get('seconds')])
    lines.extend(f'{k} | {sum(g)} | {len(g)}' for k,g in groups.items())
    lines+=['','## 失分原因','','以下按单侧回答计数。一条回答可能有多个失分字段。','']
    lines.extend(f'- {k} {n} 次' for k,n in errors.most_common())
    lines+=['','## 评分口径','','已采用来源、完整物理量名称、工程值与单位、比较符、限值与单位、结论逐项核对。仅在原问题和已采用原文共同支持时接受限定的名称简写和单位附注。缺测、缺单位应明确指出。无完整结果留在分母，双侧同错仅计入一致性。','',
            '两侧分别调用，输入为模拟工程值及带除数的原始整数，未向模型提供答案。评分依据为直接回答和实际采用的来源，未核验整段自由文本的每一处推论。','',
            '[逐题核对表](逐题核对.csv) · [固定输入和标签](manifest.json) · [结构化得分](scores.json)']
    (folder/'专项验证报告.md').write_text('\n'.join(lines)+'\n','utf8')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('folder',type=Path)
    report(p.parse_args().folder)
