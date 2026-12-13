/* Presentation only: never generates candidates or dispatches commands. */
(() => {
  const baseRender=render;
  let answeredQuestion='',stale=false;
  render=function(){
    baseRender();
    if(!result)return;
    const output=document.getElementById('output');
    const rows=result.data?.query_results||[];
    const d=result.data||{};
    if(['summary','instruction'].includes(tab)&&(d.intent_classification?.intent==='instruction'||d.control_block_reason)&&!Object.keys(d.candidate_instruction?.payload||{}).length&&!Object.keys(d.simulation_preview?.candidate?.payload||{}).length&&!d.simulation_batch&&!d.simulation_plan){
      const missing=d.candidate_instruction?.missing_fields||d.missing_fields||[];
      output.insertAdjacentHTML('beforeend',`<section class="section"><h3>未生成时从哪里排查</h3><p>${esc(d.processing?.instruction_reason||d.candidate_instruction?.explanation||'请按下列步骤核对，不要为通过校验随意修改状态。')}</p><ol><li>设备未保存：配置页完成校验与确认保存，再刷新首页。</li><li>设备已保存但无适用动作：检查动作关联和完整模拟报文。</li><li>初始状态缺字段：返回设备编辑页，补齐字段用途核对中列出的必填项。${esc(missing.join('、'))}</li><li>前置条件未通过：核对许可、故障、闭锁及单位；条件满足后才重新预览。</li></ol></section>`);
    }
    if(['summary','matching','decomposition'].includes(tab)){
      output.insertAdjacentHTML('beforeend',rows.map((row,index)=>{
        const d=row.data||{},label=row.query_kind==='knowledge'?'独立标准答复':row.query_kind==='device_state'?'设备状态子任务':'独立子任务';
        const used=d.selected_rule?.rule_id||d.answer?.source_rule_id;
        const evidence=Array.isArray(row.evidence)?row.evidence:[];
        return `<section class="section" data-task-result><h3>${index+1}. ${label}</h3><p>${esc(d.answer?.text||d.explanation||'请查看本项结果与依据。')}</p><p>本项状态：${esc(row.status||'未提供')}</p>${evidence.map(e=>`<div class="rule"><strong>${e.rule_id===used?'本项采用依据':'返回证据（未确认采用）'}</strong><br>${esc(e.rule_id||'')} · ${esc(e.standard_id||'')} · ${esc(e.version||'版本未标注')}<p>${esc(e.content||e.quote||e.text||'')}</p></div>`).join('')}${d.selected_rule?`<div class="rule">本项采用条款：${esc(d.selected_rule.rule_id)}<p>${esc(d.selected_rule.content)}</p></div>`:''}</section>`;
      }).join(''));
    }
    if(stale)output.insertAdjacentHTML('afterbegin',`<p class="notice" data-stale-answer>对应上一问题，未重新分析：${esc(answeredQuestion)}</p>`);
  };
  const run=document.getElementById('run'),analyze=run.onclick;
  run.onclick=async()=>{stale=false;answeredQuestion=document.getElementById('query').value;await analyze();};
  for(const id of ['query','params'])document.getElementById(id).addEventListener('input',()=>{if(result){stale=true;render();}});
  const params=new URLSearchParams(location.search),device=params.get('device_id'),scene=params.get('scenario_id');
  if(device&&/^SIM-[A-Z0-9-]{1,44}$/.test(device)){
    const select=document.getElementById('scenario');
    if(scene&&[...select.options].some(o=>o.value===scene)){select.value=scene;select.dispatchEvent(new Event('change'));}
    document.getElementById('query').value=`查询设备${device}的当前模拟状态及可用动作`;
    document.getElementById('output').innerHTML='<div class="notice">已带入已保存设备，请核对后手动点击分析问题。不会自动生成或执行动作。</div>';
  }
})();
