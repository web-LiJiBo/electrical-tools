/* Presentation adapter: uses returned statuses, never creates or authorizes operations. */
(() => {
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const categories={parameter:['参数待明确','请在问题或业务参数中补充该项明确的目标值和单位；已有目标冲突时请先明确。'],condition:['条件未满足','请核对列出的许可、故障或联锁条件，确认实际满足后再预览。'],device:['设备待明确','请核对本次设备名称或编号；确需新增设备时再到自定义配置登记。'],action:['动作未配置','请到自定义配置核对该设备的动作关联及报文映射。'],wire:['报文配置不完整','请在自定义配置中核对该动作的通信、写入和读回字段。'],source:['依据未通过','请核对本项原有依据与适用范围，保留本次未生成结论。'],model:['模型复核未完成','请先处理提示中的模型服务或复核问题，再重新分析。'],unknown:['尚未生成','请查看本项详细结果；当前没有足够信息进一步定位原因。']};
  function category(code,row,p){
    if(row.parameter_error||['parameter_unresolved','parameter_invalid'].includes(code))return 'parameter';
    if(code==='source_not_supporting')return 'source';
    if(['action_not_configured','unsupported_action'].includes(code))return 'action';
    if(['device_unresolved','unknown_device','ambiguous_device'].includes(code))return 'device';
    if(['wire_missing','wire_incomplete','wire_profile_incomplete'].includes(code))return 'wire';
    if(['draft_review_failed','proposal_validation_failed','review_limit_reached','missing_api_key','authentication_failed','network_permission_denied','rate_limited','http_error','network_timeout','network_error','provider_unavailable','invalid_model_output'].includes(code))return 'model';
    if(['precondition_failed','condition_failed','relation_check_failed'].includes(code)||code==='device_conditions_not_met'&&[...(p.condition_checks||[]),...(p.relation_checks||[]),...(p.candidate?.precondition_trace||[])].some(r=>r.status&&r.status!=='pass'))return 'condition';
    return 'unknown';
  }
  function rows(data){
    const result=[],seen=new Map();
    function add(row,p={},forced){
      const status=forced||(row.execution?.status==='unknown'?'unknown':row.execution?.status==='succeeded'?'executed':p.status==='generated'?'generated':'blocked');
      const code=row.reason_code||p.reason_code||'';
      const reason=row.parameter_error||row.clarification_error||row.reason||p.explanation||p.candidate?.explanation||'';
      const key=JSON.stringify([row.device_id||p.candidate?.target||'',row.action||p.candidate?.payload?.requested_action||'',row.order??null]);
      if(seen.has(key)){const prior=seen.get(key),kind=category(code,row,p);if(prior.status==='blocked'&&prior.category==='unknown'&&kind!=='unknown'){Object.assign(prior,{category:kind,reason,reason_code:code});}return;}
      const missing=[...new Set([...(p.candidate?.missing_fields||[]),...(p.missing_fields||[]),...(row.missing_fields||[])])];
      const checks=[...(p.condition_checks||[]),...(p.relation_checks||[]),...(p.candidate?.precondition_trace||[])].filter(r=>r.status&&r.status!=='pass');
      const entry={device_id:row.device_id||p.candidate?.target||'',device_name:row.display_name||row.device_id||p.candidate?.target||'本项操作',action:row.action_name||row.action||p.candidate?.payload?.requested_action||'',order:row.order??null,status,reason,reason_code:code,category:category(code,row,p),missing,checks};result.push(entry);seen.set(key,entry);
    }
    const plan=data.simulation_plan;
    if(plan){(plan.steps||[]).forEach((r,i)=>{
      let state;
      if(!r.execution&&plan.status==='active'){
        if(i+1>plan.next_step)state='waiting';
        else if(i+1===plan.next_step)state=plan.execution_unknown?'unknown':!r.preview?'awaiting_preview':undefined;
      }
      add({...r,order:r.order??i+1},r.preview||{},state);
    });}
    else if(data.simulation_batch){for(const r of data.simulation_batch.items||[])add(r,r.preview||{});}
    else if(data.simulation_preview){const p=data.simulation_preview,op=data.decomposition?.operations?.[0]||{};add({...op,execution:data.simulation_execution},p);}
    for(const issue of data.advice?.generation_issues||[])add(issue);
    if(!result.length&&(data.intent_classification?.intent==='instruction'||data.control_block_reason)){
      const p=data.candidate_instruction||{};
      if(data.operation_review?.status==='failed')add({reason_code:data.operation_review.reason_code,reason:data.operation_review.reason});
      else add({reason:data.processing?.instruction_reason||data.control_block_reason||p.explanation||'',missing_fields:data.missing_fields||[]}, {candidate:p,status:p.payload&&Object.keys(p.payload).length?'generated':'blocked'});
    }
    return result;
  }
  function detailsMarkup(items){return items.map(r=>{
    const status={generated:'已生成预览，尚未执行',executed:'已模拟执行',waiting:'等待前一步完成并核验',awaiting_preview:'请先预览本步，核对当前状态后再决定是否模拟执行',unknown:'执行结果待确认，暂不继续',blocked:categories[r.category][0]}[r.status];
    const title=[r.device_name,typeof displayActionName==='function'?displayActionName(r.action,r.device_id):r.action].filter(Boolean).join(' → ');
    if(r.status!=='blocked')return `<section class="section instruction-feedback"><h3>${esc(title)}</h3><p>${esc(status)}</p></section>`;
    const details=r.checks.map(c=>c.message||c.reason||c.explanation||JSON.stringify(c.evidence||c)).filter(Boolean);
    return `<section class="section instruction-feedback"><h3>${esc(title)} · ${esc(status)}</h3><p>${esc(r.reason||'本项未生成，尚未返回具体原因。')}</p>${r.missing.length?`<p>需核对字段：${r.missing.map(esc).join('、')}</p>`:''}${details.length?`<ul>${[...new Set(details)].map(t=>`<li>${esc(t)}</li>`).join('')}</ul>`:''}<p>下一步：${esc(categories[r.category][1])}</p></section>`;
  }).join('');}
  function summaryMarkup(items){const blocked=items.filter(r=>r.status==='blocked');if(!blocked.length)return '';return `<p class="notice instruction-feedback-summary">${blocked.map(r=>`${esc(r.device_name)}：${esc(categories[r.category][0])}`).join('；')}。具体原因和下一步见“操作建议”。</p>`;}
  globalThis.instructionFeedback={rows,detailsMarkup,summaryMarkup};
})();
