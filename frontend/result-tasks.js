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
  render=function(){
    baseRender();
    if(!result)return;
    const output=document.getElementById('output');
    // Plain device snapshots are already shown in the direct answer. Only
    // independent replies, outcomes or evidence need an additional task card.
    const rows=(result.data?.query_results||[]).filter(row=>row.data||row.status||row.evidence?.length);
    const d=result.data||{};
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
      const html=tab==='instruction'?instructionFeedback.detailsMarkup(feedback.filter(r=>r.status!=='generated'&&r.status!=='executed')):instructionFeedback.summaryMarkup(feedback);
      if(html)output.insertAdjacentHTML('beforeend',html);
    }
    if(tab==='summary'){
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
        return `<section class="section" data-task-result><h3>${index+1}. ${label}</h3><p>${esc(d.answer?.text||d.explanation||'请查看本项结果与依据。')}</p><p>本项状态：${esc(row.status?statusNames[row.status]||'状态待核验':'未提供')}</p>${evidence.map(e=>`<div class="rule"><strong>${used&&e.rule_id===used?'本项采用依据':'返回证据（未确认采用）'}</strong><br>${esc(e.rule_id||e.clause_id||'')} · ${esc(e.standard_id||'')} · ${esc(e.version||'版本未标注')}<p>${esc(e.content||e.quote||e.text||'')}</p></div>`).join('')}${d.selected_rule?`<div class="rule">本项采用条款：${esc(d.selected_rule.rule_id)}<p>${esc(d.selected_rule.content)}</p></div>`:''}</section>`;
      }).join(''));
    }
    if(stale)output.insertAdjacentHTML('afterbegin',`<p class="notice" data-stale-answer>对应上一问题，未重新分析：${esc(answeredQuestion)}</p>`);
  };
  const run=document.getElementById('run'),analyze=run.onclick;
  run.onclick=async()=>{submitted=signature();stale=false;answeredQuestion=document.getElementById('query').value;await analyze();};
  for(const id of ['query','params','scenario','simulation-mode','api'])node(id)?.addEventListener(['scenario','simulation-mode'].includes(id)?'change':'input',()=>{
    if(id!=='params')undoPrefill();
    if(submitted){stale=true;if(result)render();}
  });
  const params=new URLSearchParams(location.search),device=params.get('device_id'),scene=params.get('scenario_id');
  if(device&&/^SIM-[A-Z0-9-]{1,44}$/.test(device)){
    const select=document.getElementById('scenario');
    if(scene&&[...select.options].some(o=>o.value===scene)){select.value=scene;select.dispatchEvent(new Event('change'));}
    document.getElementById('query').value=`查询设备${device}的当前模拟状态及可用动作`;
    document.getElementById('output').innerHTML='<div class="notice">已带入已保存设备，请核对后手动点击分析问题。不会自动生成或执行动作。</div>';
  }
})();
