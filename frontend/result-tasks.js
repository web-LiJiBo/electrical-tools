/* Presentation only: never generates candidates or dispatches commands. */
(() => {
  const baseRender=render;
  const statusNames={answered:'已回答',generated:'已生成预览',partial:'部分完成',uncertain:'需补充或核验',fail:'校验失败',failed:'处理失败',blocked:'未通过校验',unavailable:'暂未完成',unknown:'结果待确认'};
  let answeredQuestion='',stale=false;
  const node=id=>document.getElementById(id);
  const signature=()=>JSON.stringify(['query','params','scenario','simulation-mode','api'].map(id=>
    id==='simulation-mode'?node(id)?.checked:node(id)?.value));
  let submitted='', filled=null;
  function undoPrefill(){
    if(filled&&node('params').value===filled.after)node('params').value=filled.before;
    filled=null;
  }
  function offerTarget(d,output){
    const t=d.advice?.target_suggestion;
    if(!t||stale||!submitted||signature()!==submitted||!Number.isFinite(t.value)||
       !/^[a-zA-Z][a-zA-Z0-9_]{0,79}$/.test(t.parameter)||d.simulation_preview||d.simulation_batch||d.simulation_plan)return;
    const label=displayActionName(t.action,t.device_id);
    const location=[t.standard_id,t.version,t.chapter_path].filter(Boolean).join(' / ');
    output.insertAdjacentHTML('afterbegin',`<section class="section target-review"><h3>条款目标待核对</h3>
      <p>${esc(location)}：${esc(t.quote)}</p><p>${esc(t.device_id)} · ${esc(label)} · <strong>${esc(t.value)} ${esc(t.unit)}</strong></p>
      <button type="button" id="use-clause-target">确认并填入目标值</button>
      <p class="hint">仅填入本次业务参数。请核对后手动点击“分析问题”，不会自动执行。</p></section>`);
    const owner=result;
    node('use-clause-target').onclick=()=>{
      if(result!==owner||stale||signature()!==submitted||run.disabled)return;
      const el=node('params'),before=el.value;
      const params=JSON.parse(before||'{}');
      if(params.action_parameters&&Object.keys(params.action_parameters).length)return;
      params.action_parameters={[t.parameter]:t.value};
      el.value=JSON.stringify(params,null,2);
      filled={before,after:el.value};
      node('extra-input').open=true;
      el.dispatchEvent(new Event('input',{bubbles:true}));
      el.focus();
    };
  }
  // Group by the original evidence span, never by punctuation or the number of devices.
  function taskCards(d,question){
    const plan=d.decomposition||{}, ops=plan.operations||[], batch=d.simulation_batch?.items||[];
    const steps=d.simulation_plan?.steps||[], queries=d.query_results||[];
    if(d.simulation_batch?.execution_unknown||d.simulation_execution||[...batch,...steps].some(r=>r.execution)||d.device_assessment)return '';
    const groups=new Map();
    function group(kind,source){
      const key=kind+'|'+source;
      if(!groups.has(key))groups.set(key,{kind,source,lines:[],links:new Set(),states:[],details:[]});
      return groups.get(key);
    }
    const label=(dev,key)=>dev.field_labels?.[key]||displayFieldName(key,dev.device_id);
    for(const row of queries){
      const source=row.source_query||row.data?.decomposition?.queries?.[0]?.source_text;
      if(row.data?.answer?.text){
        const title=source||(plan.queries||[]).filter(q=>['standard_query','assessment'].includes(q.query_kind)).map(q=>q.source_text).join('、');
        const g=group('知识查询',title||'标准与条款查询');
        g.lines.push(row.data.answer.text);
        g.states.push(['answered','generated'].includes(row.status)?'已回答':'待核验');
        if(row.evidence?.length)g.links.add('matching');
        continue;
      }
      if(!source||!row.devices?.length)return '';
      const g=group('设备查询',source);
      for(const dev of row.devices){
        const name=dev.display_name||dev.device_id;
        const check=row.readiness;
        if(check){
          if(check.assumptions?.length)return '';
          const state={ready:'条件已满足',blocked:'条件不满足',unknown:'待核验'}[check.status]||'待核验';
          g.states.push(state);
          g.lines.push(name+' · '+displayActionName(check.requested_action,dev.device_id)+'前置条件'+state.replace(/^条件/,'')+'，未执行操作。');
          if(check.target_check?.message)g.lines.push(check.target_check.message);
          for(const c of check.checks||[]){
            const line=label(dev,c.field)+'：'+displayFieldValue(c.actual,c.field);
            if(c.status!=='ready')g.lines.push(line+'（'+(c.reason||'待核验')+'）');
            else g.details.push(line);
          }
        }else if(row.query_kind==='device_capability'){
          g.states.push('查询成功');
          g.lines.push(name+' · '+((dev.actions||[]).map(a=>dev.action_labels?.[a]||displayActionName(a,dev.device_id)).join('、')||'仅支持状态和测量查询'));
        }else{
          const values={...dev.state,...dev.runtime_facts};
          const fields=row.requested_fields?.length?row.requested_fields:Object.keys(dev.state||{});
          if(!fields.length)return '';
          if(!source.includes(name)||row.devices.length>1)g.lines.push(name);
          for(const key of new Set(fields.map(x=>x.split('.').at(-1)))){
            g.states.push(values[key]==null?'待核实':'查询成功');
            const field=label(dev,key),value=displayFieldValue(values[key],key);
            g.lines.push(typeof values[key]==='number'&&field.endsWith('(s)')?
              field.slice(0,-3)+'：'+value+' 秒':field+'：'+value);
          }
        }
      }
    }
    // A partial batch can have exactly one preview. Its position is not its identity.
    const single=d.simulation_preview, candidate=single?.candidate;
    const sameTask=(op,id,action)=>op.device_id===id&&op.action===action;
    const matches=ops.filter(op=>sameTask(op,candidate?.target,candidate?.payload?.requested_action));
    const rejected=d.advice?.unsupported_operations||[];
    const rows=batch.length?batch.slice():ops.map(op=>{
      const issue=rejected.find(r=>sameTask(op,r.device_id,r.action));
      const ownsPreview=ops.length===1||(matches.length===1&&matches[0]===op);
      return {...op,preview:ownsPreview?single:null,reason:issue?.reason};
    });
    if(batch.length)for(const issue of rejected){
      const original=ops.find(op=>sameTask(op,issue.device_id,issue.action));
      rows.push({...original,...issue});
    }
    if(steps.length){
      const g=group('顺序操作',ops[0]?.source_text===ops.at(-1)?.source_text&&ops[0]?.source_text||question||'分步操作');
      for(const [i,row] of steps.entries()){
        const state=row.preview?.status==='generated'?'可预览':row.preview?.status==='blocked'?'未生成':'等待前一步确认';
        g.lines.push('第'+(i+1)+'步　'+row.display_name+' · '+row.action_name+'（'+state+'）');
      }
      g.lines.push('尚未执行。须逐步确认并收到成功反馈后，才能预览下一步。');
      g.states.push(steps[0].preview?.status==='generated'?'待逐步确认':'待核验');
      g.links.add('instruction');
    }else{
      for(const row of rows){
        const op=row.semantic_operation||row;
        const source=row.source_query||op.source_text||'指令生成';
        const g=group('指令生成',source);
        const p=row.preview, payload=p?.candidate?.payload;
        const ready=p?.status==='generated'&&p.command_id&&Number.isInteger(p.expected_version)&&payload&&p.simulation_execution_allowed;
        const name=row.display_name||d.devices?.find(x=>x.device_id===op.device_id)?.display_name||op.target_text||'目标设备';
        const action=row.action_name||displayActionName(op.action,op.device_id);
        const target=typeof payload?.engineering_value==='number'&&payload.unit?' '+payload.engineering_value+' '+payload.unit:'';
        g.states.push(ready?'可预览':'未生成指令');
        if(ready||!source.includes(name)||rows.length>1)
          g.lines.push(name+(action&&!/^[a-z_0-9]+$/i.test(action)?' · '+action:'')+target+(ready?'，尚未执行。':'，未生成指令。'));
        if(ready&&p.state_notice)g.lines.push(p.state_notice);
        if(!ready){
          const reason=row.reason||row.parameter_error||op.clarification||p?.explanation||d.control_block_reason||d.advice?.unable_reason||
            (d.processing?.instruction_status!=='generated'&&d.processing?.instruction_status!=='partial'?d.processing?.instruction_reason:'');
          g.lines.push(d.advice_output_review?.validation_error==='citations'&&!p&&op.instruction_basis!=='direct'?
            '条款引用未通过核验，请核对依据后重试。':reason||'请核对设备及操作条件。');
        }
        if(ready&&op.instruction_basis==='clauses'&&d.advice?.summary)g.details.push(d.advice.summary);
        if(op.instruction_basis==='clauses'||(!op.instruction_basis&&d.selected_rule))g.links.add('matching');
        g.links.add('instruction');
      }
    }
    if(groups.size<2&&!steps.length)return '';
    const position=g=>{const i=question.indexOf(g.source.replace(/[。；，！？]+$/,''));return i<0?Infinity:i;};
    const list=[...groups.values()].sort((a,b)=>position(a)-position(b));
    let complete=0;
    const html=list.map((g,i)=>{
      const states=new Set(g.states);
      const ok=g.states.filter(x=>['已回答','查询成功','条件已满足','条件不满足','可预览'].includes(x)).length;
      const good=ok===g.states.length;
      if(good)complete++;
      const state=states.size===1?g.states[0]:good?'已回答':ok?'部分完成':'待核验';
      const title=g.source.replace(/^(另外|此外|同时)[，,]?/,'').replace(/[。；，]+$/,'');
      const links=[...g.links].map(k=>'<button type="button" data-task-tab="'+k+'">'+(k==='matching'?'查看依据条款':'查看操作建议')+'</button>').join('');
      const detail=g.details.length?'<details><summary>查看核对明细</summary>'+g.details.map(x=>'<p>'+esc(x)+'</p>').join('')+'</details>':'';
      return '<section class="reply-task '+(good?'':'attention')+'"><header><span>问题 '+(i+1)+'　'+g.kind+'</span><b>'+state+'</b></header><h3>'+esc(title)+'</h3>'+
        g.lines.map(x=>'<p>'+esc(x)+'</p>').join('')+detail+(links?'<footer>'+links+'</footer>':'')+'</section>';
    }).join('');
    const notes=(d.answer?.text||'').split('\n').filter(line=>/^(补充输入|未采用的背景|以上为当前模拟)/.test(line));
    return '<div class="reply-list">'+(list.length>1?'<strong>共 '+list.length+' 个问题，已完成 '+complete+' 个</strong>':'')+html+
      notes.map(x=>'<p class="hint">'+esc(x)+'</p>').join('')+'</div>';
  }
  render=function(){
    baseRender();
    if(!result)return;
    const output=document.getElementById('output');
    // Plain device snapshots are already shown in the direct answer. Only
    // independent replies, outcomes or evidence need an additional task card.
    const rows=(result.data?.query_results||[]).filter(row=>row.data||row.status||row.evidence?.length);
    const d=result.data||{};
    const cards=tab==='summary'&&taskCards(d,answeredQuestion||node('query').value||'');
    if(cards){
      output.innerHTML=cards;
      output.querySelectorAll('[data-task-tab]').forEach(link=>{
        link.onclick=()=>document.querySelector('[data-tab="'+link.dataset.taskTab+'"]').click();
      });
    }
    if(tab==='summary'||tab==='instruction')offerTarget(d,output);
    if(typeof instructionFeedback!=='undefined'&&(tab==='instruction'||tab==='summary')){
      if (tab === 'instruction' && instructionFeedback.basisMarkup) {
        const items = d.simulation_plan?.steps || d.simulation_batch?.items || [{preview:d.simulation_preview}];
        items.forEach((item,index) => {
          const html = instructionFeedback.basisMarkup(d,item);
          if (!html) return;
          const id = d.simulation_plan ? 'simulate-plan-preview-'+index : d.simulation_batch ? 'simulate-batch-'+index : 'simulate-execute';
          document.getElementById(id)?.insertAdjacentHTML('beforebegin',html);
        });
      }
      const feedback=instructionFeedback.rows(d);
      const html=tab==='instruction'?instructionFeedback.detailsMarkup(feedback.filter(r=>r.status!=='generated'&&r.status!=='executed'),feedback.length===1?output.textContent:''):instructionFeedback.summaryMarkup(feedback);
      if(html&&!cards)output.insertAdjacentHTML('beforeend',html);
    }
    if(tab==='summary'&&!cards){
      const included=new Set([d.answer?.text||'']);
      for(const row of rows){
        const detail=row.data?.answer?.text||row.data?.explanation;
        if(!detail||[...included].some(text=>text.includes(detail)))continue;
        included.add(detail);
        output.insertAdjacentHTML('beforeend','<section class="section" data-task-result><p class="answer">'+esc(detail)+'</p></section>');
      }
    }
    if(['matching','decomposition'].includes(tab)){
      output.insertAdjacentHTML('beforeend',rows.map((row,index)=>{
        const d=row.data||{},label=row.query_kind==='knowledge'?'独立标准答复':row.query_kind==='device_state'?'设备状态子任务':'独立子任务';
        const used=d.selected_rule?.rule_id||d.answer?.source_rule_id;
        const evidence=Array.isArray(row.evidence)?row.evidence:[];
        return `<section class="section" data-task-result><h3>${index+1}. ${label}</h3><p>${esc(d.answer?.text||d.explanation||'请查看本项结果与依据。')}</p><p>本项状态：${esc(row.status?statusNames[row.status]||'状态待核验':'未提供')}</p>${evidence.map(e=>`<div class="rule"><strong>${used&&e.rule_id===used?'本项采用依据':'返回证据（未确认采用）'}</strong><details><summary>条款技术详情</summary>${esc(e.rule_id||e.clause_id||'')}</details>${esc(e.standard_id||'')} · ${esc(e.version||'版本未标注')}<p>${esc(e.content||e.quote||e.text||'')}</p></div>`).join('')}${d.selected_rule?`<div class="rule">本项采用条款<details><summary>条款技术详情</summary>${esc(d.selected_rule.rule_id)}</details><p>${esc(d.selected_rule.content)}</p></div>`:''}</section>`;
      }).join(''));
    }
    if(stale)output.insertAdjacentHTML('afterbegin',`<p class="notice" data-stale-answer>对应上一问题，未重新分析：${esc(answeredQuestion)}</p>`);
  };
  const run=document.getElementById('run'),analyze=run.onclick;
  run.onclick=async()=>{submitted=signature();stale=false;answeredQuestion=document.getElementById('query').value;await analyze();};
  for(const id of ['query','params','scenario','simulation-mode','api'])node(id)?.addEventListener(['scenario','simulation-mode'].includes(id)?'change':'input',()=>{
    if(id!=='params')undoPrefill();
    if(submitted&&!stale){stale=true;if(result)render();}
  });
  const params=new URLSearchParams(location.search),device=params.get('device_id'),scene=params.get('scenario_id');
  if(device&&/^SIM-[A-Z0-9-]{1,44}$/.test(device)){
    const select=document.getElementById('scenario');
    if(scene&&[...select.options].some(o=>o.value===scene)){select.value=scene;select.dispatchEvent(new Event('change'));}
    document.getElementById('query').value=`查询设备${device}的当前模拟状态及可用动作`;
    document.getElementById('output').innerHTML='<div class="notice">已带入已保存设备，请核对后手动点击分析问题。不会自动生成或执行动作。</div>';
  }
})();
