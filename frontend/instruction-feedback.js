/* Presentation adapter: uses returned statuses, never creates or authorizes operations. */
(() => {
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const categories={parameter:['参数待明确','请在问题或业务参数中补充该项明确的目标值和单位；已有目标冲突时请先明确。'],condition:['条件未满足','请核对当前读数、许可或联锁条件，确认满足要求后再预览。'],device:['设备待明确','请核对本次设备名称或编号；确需新增设备时再到自定义配置登记。'],action:['动作未配置','请到自定义配置核对该设备的动作关联及报文映射。'],wire:['报文配置不完整','请在自定义配置中核对该动作的通信、写入和读回字段。'],source:['依据未通过','请核对本项原有依据与适用范围，保留本次未生成结论。'],model:['模型复核未完成','请先处理提示中的模型服务或复核问题，再重新分析。'],unknown:['尚未生成','请查看本项详细结果；当前没有足够信息进一步定位原因。']};
  function category(code,row,p){
    if(row.parameter_error||['parameter_unresolved','parameter_invalid'].includes(code))return 'parameter';
    if(code==='source_not_supporting')return 'source';
    if(['action_not_configured','unsupported_action'].includes(code))return 'action';
    if(['device_unresolved','unknown_device','ambiguous_device'].includes(code))return 'device';
    if(['wire_missing','wire_incomplete','wire_profile_incomplete'].includes(code))return 'wire';
    if(['draft_review_failed','proposal_validation_failed','review_limit_reached','missing_api_key','authentication_failed','network_permission_denied','rate_limited','http_error','network_timeout','network_error','provider_unavailable','invalid_model_output'].includes(code))return 'model';
    if(['precondition_failed','condition_failed','relation_check_failed'].includes(code)||code==='device_conditions_not_met'&&[...(p.condition_checks||[]),...(p.relation_checks||[]),...(p.candidate?.precondition_trace||[])].some(r=>r.status&&r.status!=='pass'))return 'condition';
    if((p.candidate?.precondition_trace||[]).some(c=>c.status==='fail'))return 'condition';
    return 'unknown';
  }
  function fieldName(path,id){
    const label=typeof displayFieldName==='function'?displayFieldName(path,id):String(path);
    return /^[a-z_][a-z0-9_.]*$/i.test(label)?'未命名字段（请核对设备配置）':label;
  }
  function rows(data){
    const result=[],seen=new Map();
    function add(row,p={},forced){
      const status=forced||(row.execution?.status==='unknown'?'unknown':row.execution?.status==='succeeded'?'executed':p.status==='generated'?'generated':'blocked');
      const code=row.reason_code||p.reason_code||'';
      const reason=row.parameter_error||row.clarification_error||row.reason||p.explanation||p.candidate?.explanation||'';
      const key=JSON.stringify([row.device_id||p.candidate?.target||'',row.action||p.candidate?.payload?.requested_action||'',row.order??null]);
      if(seen.has(key)){const prior=seen.get(key),kind=category(code,row,p);if(prior.status==='blocked'&&prior.category==='unknown'&&kind!=='unknown'){Object.assign(prior,{category:kind,reason,reason_code:code});}return;}
      const id=row.device_id||p.candidate?.target;
      const adopted=(data.simulation_inputs?.applied||[]).filter(x=>id&&x.device_id===id&&x.value!=null&&x.field);
      const alreadyKnown=field=>adopted.some(x=>x.field===field||(!field.includes('.')&&x.field.split('.').at(-1)===field));
      const reported=[...new Set([...(p.candidate?.missing_fields||[]),...(p.missing_fields||[]),...(row.missing_fields||[])])];
      const missing=reported.filter(f=>typeof f==='string'&&!alreadyKnown(f));
      const known=reported.filter(f=>typeof f==='string'&&alreadyKnown(f));
      const checks=[...(p.condition_checks||[]),...(p.relation_checks||[]),...(p.candidate?.precondition_trace||[])].filter(r=>r.status&&r.status!=='pass');
      const entry={device_id:row.device_id||p.candidate?.target||'',device_name:row.display_name||row.device_id||p.candidate?.target||'本项操作',action:row.action_name||row.action||p.candidate?.payload?.requested_action||'',order:row.order??null,status,reason,reason_code:code,category:category(code,row,p),missing,known,checks,suggested:data.advice?.target_suggestion?.device_id===id&&!!id};result.push(entry);seen.set(key,entry);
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
  function detailsMarkup(items,shownText=''){return items.map(r=>{
    const status={generated:'已生成预览，尚未执行',executed:'已模拟执行',waiting:'等待前一步完成并核验',awaiting_preview:'请先预览本步，核对当前状态后再决定是否模拟执行',unknown:'执行结果待确认，暂不继续',blocked:categories[r.category][0]}[r.status];
    const title=[r.device_name,typeof displayActionName==='function'?displayActionName(r.action,r.device_id):r.action].filter(Boolean).join(' → ');
    if(r.status!=='blocked')return `<section class="section instruction-feedback"><h3>${esc(title)}</h3><p>${esc(status)}</p></section>`;
    const shown=r.reason&&shownText.includes(r.reason);
    const reason=shown?'':'<p>'+esc(r.reason||'本项未生成，尚未返回具体原因。')+'</p>';
    const details=r.checks.map(c=>c.message||c.reason||c.explanation||'条件校验未通过，请查看设备状态。').filter(t=>t&&!(r.category==='condition'&&t==='条件不满足'));
    const fields=arr=>arr.map(f=>esc(fieldName(f,r.device_id))).join('、');
    const next=r.suggested?'核对条款原文后确认目标值，再重新分析。':r.known?.length&&!r.missing.length?'本次已采用所列状态，请核对其是否满足要求，无需重复填写。':categories[r.category][1];
    return `<section class="section instruction-feedback"><h3>${esc(title)} · ${esc(status)}</h3>${reason}${r.known?.length?`<p>已提供：${fields(r.known)}</p>`:''}${r.missing.length?`<p>需核对字段：${fields(r.missing)}</p>`:''}${details.length?`<ul>${[...new Set(details)].map(t=>`<li>${esc(t)}</li>`).join('')}</ul>`:''}<p>下一步：${esc(next)}</p></section>`;
  }).join('');}
  function summaryMarkup(items){
    const blocked=items.filter(r=>r.status==='blocked');
    const unknown=items.some(r=>r.status==='unknown');
    const prefix=unknown?'<p class="notice">模拟结果待确认，请核对回执，勿重复下发。</p>':'';
    if(!blocked.length)return prefix;
    return prefix+`<p class="notice instruction-feedback-summary">${blocked.map(r=>`${esc(r.device_name)}：${esc(categories[r.category][0])}`).join('；')}。具体原因和下一步见“操作建议”。</p>`;}
  function basisMarkup(data, row) {
    const preview = row.preview;
    if (preview?.status !== 'generated' || !preview.candidate?.payload) return '';
    const {target, protocol, payload, precondition_trace = []} = preview.candidate;
    const action = payload.requested_action;
    const device = (Array.isArray(data.devices) ? data.devices : []).find(d => d.device_id === target);
    const name = row.display_name || device?.display_name || displayDevices[target]?.display_name || target;
    const label = row.action_name || displayActionName(action, target);
    const evidence = preview.analysis_evidence || [];
    const matches = (data.advice?.instructions || []).filter(item =>
      item.device_id === target && item.action === action &&
      item.rule_ids?.some(id => evidence.some(e => e.rule_id === id)));
    const support = matches.length === 1 ? matches[0].support : null;
    const lines = [];
    function line(title, text) {
      if (text) lines.push(`<dt>${esc(title)}</dt><dd>${esc(text)}</dd>`);
    }
    line('生成方式', evidence.length ? '条款建议与设备校验' : data.clause_operation_plan ? '设备校验（本项未附条款原文）' : '直接请求与设备校验');
    for (const source of evidence) {
      const original = source.source_text || source.quote || '';
      const short = support?.quotes?.find(q => q.rule_id === source.rule_id && original.includes(q.quote));
      const location = [source.standard_id, source.version, source.chapter_path, source.manual_review_required ? '需人工核对' : ''].filter(Boolean).join(' · ');
      line('条款原文', location + ' — ' + (short?.quote || original || '见依据条款'));
    }
    line('动作依据', support?.reason || row.source_query || data.decomposition?.operations?.find(o =>
      o.device_id === target && o.action === action)?.source_text);
    line('目标设备', name === target ? target : name + ' · ' + target);
    line('操作', label);
    const origins = {question:'提问', business_parameters:'业务参数', device_configuration:'设备配置', device_config:'设备配置', configured_parameter_fact:'设备配置'};
    const sources = [...new Set((preview.parameter_sources || []).map(s => origins[s.origin] || '见系统理解'))];
    if (payload.engineering_value != null) {
      const value = typeof payload.engineering_value === 'boolean' ? Number(payload.engineering_value) : payload.engineering_value;
      line('写入目标', [value, payload.unit, sources.length ? '（来自' + sources.join('、') + '）' : ''].filter(v => v !== '').join(' '));
    }
    for (const check of [...precondition_trace, ...(preview.condition_checks || []), ...(preview.relation_checks || [])]) {
      const fact = check.evidence || check;
      const field = fact.field ? displayFieldName(fact.field, check.device_id || target) : '';
      const outcome = check.status === 'pass' ? '通过' : check.message || '待核对';
      const operator = {'==':'等于','!=':'不等于','>=':'至少','<=':'至多','>':'大于','<':'小于'}[fact.operator] || fact.operator || '';
      line('条件校验', [check.device_id, field, fact.actual != null ? '当前值 ' + displayFieldValue(fact.actual, fact.field) : '',
        fact.expected != null ? '要求' + operator + ' ' + displayFieldValue(fact.expected, fact.field) : '', outcome].filter(Boolean).join(' · '));
    }
    const point = protocol === 'Modbus' && payload.address != null
      ? `从站 ${payload.slave_id} · 功能码 ${payload.function_code} · 地址 ${payload.address}`
      : payload.object_reference;
    line('协议映射', [protocol, point].filter(Boolean).join(' · '));
    return `<details class="section" data-instruction-basis><summary>指令生成依据 · ${esc(name)} · ${esc(label)}</summary><dl class="kv">${lines.join('')}</dl></details>`;
  }
  globalThis.instructionFeedback={rows,detailsMarkup,summaryMarkup,basisMarkup};
})();
