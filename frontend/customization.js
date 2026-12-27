(() => {
  'use strict';
  const $ = id => document.getElementById(id), clone = value => structuredClone(value);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const port = new URLSearchParams(location.search).get('backend_port') === '8001' ? '8001' : '8000';
  const api = `http://127.0.0.1:${port}/simulation`, storageKey = `electrical-customization-${port}`;
  if (port === '8001') { for(const id of ['home','catalog-instructions']){const link=new URL($(id).href,location.href);link.searchParams.set('backend_port','8001');$(id).href=link.href;} }
  const transactions=[];
  let publishedDevices=new Set();
  let state = {devices:[],instructions:[],bindings:[]}, baseRevision, catalog = [], library = [], options, baseOptions, review, legacyReview, busy = false, dirty = false, loadWarning = '';
  const exportPanel = window.createCustomizationExport?.($('selective-export'), () => state);
  const types = {number:'数字',integer:'整数',boolean:'是 / 否',enum:'枚举文本'};
  const actionName = (kind, action) => options?.actions?.[kind]?.[action] || action;
  const merged = (published, draft, key) => [...new Map([...published,...draft].map(row => [row[key], row])).values()];
  const allDevices = () => merged(catalog.filter(d=>d.readonly!==false&&!publishedDevices.has(d.device_id)),state.devices,'device_id');
  const allInstructions = () => merged(library.filter(i=>i.readonly),state.instructions,'instruction_id');
  const device = id => allDevices().find(row => row.device_id === id);
  const instruction = id => allInstructions().find(row => row.instruction_id === id);
  function status(message,error = false) { $('status').textContent=message; $('status').dataset.error=String(error); if(!error&&message.startsWith('已保存到本地'))$('review').insertAdjacentHTML('beforeend','<h3>使用已保存设备验证（不自动分析或执行）</h3>'+state.devices.map(d=>{const url=new URL('index.html',location.href);url.searchParams.set('backend_port',port);url.searchParams.set('device_id',d.device_id);url.searchParams.set('scenario_id',d.scenario_id);return `<p><a href="${esc(url.href)}">核对并查询 ${esc(d.display_name)} · ${esc(d.device_id)}</a></p>`;}).join('')); }
  function configurationFailure(data,source='draft') {const error=Error((data.errors||[]).map(e=>e.message||e).join('；')||'配置校验未通过。');error.configurationErrors=data.errors;error.configurationSource=source;return error;}
  function showConfigurationFailure(error){
    if(!error.configurationErrors||!window.configurationFeedback)return;
    const rows=error.configurationErrors.map(e=>({...e,device_name:device(e.device_id)?.display_name,instruction_name:instruction(e.instruction_id)?.display_name,action_label:instruction(e.instruction_id)?.action?.display_name||actionName(device(e.device_id)?.device_type,e.action)}));
    $('review').innerHTML=window.configurationFeedback.errorsMarkup(rows,error.configurationSource);
    for(const button of $('review').querySelectorAll('[data-locate-error]'))button.onclick=()=>locateConfigurationError(rows[Number(button.dataset.locateError)],error.configurationSource);
  }
  function locateConfigurationError(error,source){
    if(!error||busy||window.configurationEvents?.isStale())return;
    const path=Array.isArray(error.path)?error.path:[];
    if(source==='incoming'){switchTab('bulk');$('json-input').focus();return;}
    let d;
    if(path.includes('wire')&&error.device_id&&error.instruction_id){
      const index=state.bindings.findIndex(b=>b.device_id===error.device_id&&b.instruction_id===error.instruction_id),target=device(error.device_id),item=instruction(error.instruction_id);
      if(index>=0&&target&&item)d=wireEditor(target,item,state.bindings[index].wire,wire=>{state.bindings[index]={...state.bindings[index],wire};changed();});
    }else if(error.device_id&&device(error.device_id)){switchTab('devices');d=editDevice(device(error.device_id));}
    else if(error.instruction_id&&instruction(error.instruction_id)){switchTab('instructions');d=editInstruction(instruction(error.instruction_id));}
    if(!d){switchTab('bulk');$('json-input').focus();status('已定位到批量配置入口。当前导入文字和草稿均保留，请按错误中的位置核对。');return;}
    let control;
    if(path.includes('wire')){const field=path.slice(path.indexOf('wire')+1).join('.');control=[...d.querySelectorAll('[data-path]')].find(e=>e.dataset.path===field);}
    else {
      const selectors={device_id:'[data-id]',instruction_id:'[data-id]',display_name:'[data-name]',device_type:'[data-kind]',scenario_id:'[data-scene]',aliases:'[data-aliases]'};
      if(Object.hasOwn(selectors,path.at(-1)))control=d.querySelector(selectors[path.at(-1)]);
    }
    if(control&&!control.disabled){control.focus();control.scrollIntoView?.({block:'center'});}
  }
  function invalidate() { review=undefined; $('publish').disabled=true; $('review').replaceChildren(); }
  function changed(showShortcut=false) { invalidate(); dirty=true; persist(); render(); const pending=state.devices.filter(d=>!state.bindings.some(b=>b.device_id===d.device_id)).length;
    const unused=state.instructions.filter(i=>!state.bindings.some(b=>b.instruction_id===i.instruction_id)).length;
    status(pending||unused?'草稿已保留。发布前请补齐关联或删除未使用的配置，待关联设备 '+pending+' 台，待关联指令 '+unused+' 条。':'草稿已更新。请校验全部配置并核对保存。');
    if(showShortcut)$('jump-validate').scrollIntoView({block:'nearest'});
  }
  $('jump-validate').onclick=()=>{
    if($('configuration-review').hidden)switchTab('devices');
    const target=$('validate');
    target.scrollIntoView({block:'center'});
    target.focus({preventScroll:true});
  };
  function persist() { try {sessionStorage.setItem(storageKey,JSON.stringify({state,base_revision:baseRevision,dirty}));} catch { $('draft-note').textContent='浏览器无法保存草稿，请导出文件留存。'; } }
  function switchTab(tab) { if(tab==='definitions')tab='devices'; if (!['devices','instructions','catalog','bulk','clauses'].includes(tab)) tab='devices'; document.querySelectorAll('[data-tab]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.tab===tab))); for(const id of ['devices','instructions','catalog','bulk','clauses']) $(id).hidden=id!==tab; $('configuration-review').hidden=tab==='clauses';const url=new URL(location.href);url.searchParams.set('tab',tab);history.replaceState(null,'',url); }
  async function request(path,body,raw=false) { if(body&&window.configurationEvents?.isStale())throw Error('配置已更新，请先导出未保存草稿，再手动刷新。'); const response=await fetch(api+path,{...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:raw?body:JSON.stringify(body)}:{cache:'no-store'}),signal:AbortSignal.timeout(path.includes("/restore")?120000:30000)}); if(raw&&!body&&response.ok)return response.text();const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:`请求失败（${response.status}）`);return data; }
  function freeze(value) {busy=value; $('jump-validate').disabled=$('validate').disabled=value||!options; $('publish').disabled=value||!review; $('refresh').disabled=$('reload').disabled=value; $('new-device').disabled=$('new-instruction').disabled=value||!options; for(const id of ['devices','instructions','catalog','bulk','clauses']) $(id).inert=value; }
  async function load(preserve=false) {
    const data=await request('/customization'); if(data.load_error||data.status==='invalid'||!data.state) throw Error(data.load_error||(data.errors||[]).map(e=>e.message).join('；')||'配置无法读取，请检查本地文件并重试。');
    publishedDevices=new Set(data.state.devices.map(row=>row.device_id));
    loadWarning=data.load_warning||'';catalog=data.devices||[];library=data.instructions||[];options=data.options;baseOptions=clone(options);for(const row of data.state.definitions?.device_types||[]){delete baseOptions.device_types[row.code];delete baseOptions.actions[row.code];}baseOptions.units=baseOptions.units.filter(unit=>!(data.state.definitions?.units||[]).some(row=>row.symbol===unit));
    if(!preserve) {state=clone(data.state);baseRevision=data.base_revision;dirty=false;}
    invalidate(); render(); freeze(false);persist();return data;
  }
  function fieldsOf(row) { if(Array.isArray(row?.fields))return row.fields; return ['state','runtime_facts'].flatMap(section=>Object.entries(row?.[section==='state'?'state_fields':'runtime_fact_fields']||{}).map(([key,spec])=>({key,label:spec.display_name||key,section,type:spec.type,unit:spec.unit||''}))); }
  function missingFields(d,i){const keys=new Set(fieldsOf(d).map(f=>f.key));return (i.fields||[]).filter(f=>!keys.has(f.key));}
  function sameFieldDefinition(a,b){return ['section','type','unit'].every(key=>(a[key]||'')===(b[key]||''));}
  function conflictingFields(fields,declared){return declared.filter(f=>fields.some(other=>other.key===f.key&&!sameFieldDefinition(other,f)));}
  const fieldLabels=new Map(Object.entries({
    power_available:'电源可用',maintenance_lockout:'检修闭锁',redundant_cooling_available:'备用冷却可用',
    device_fault:'设备故障',running:'运行状态',start_permission:'启动许可',stop_permission:'停止许可'
  }));
  function fieldLabel(f){
    return f.label&&f.label!==f.key?f.label:fieldLabels.get(f.key)||f.key;
  }
  function instructionTitle(i){
    const action=i.action?.display_name||actionName(i.device_type,i.action?.action);
    return !action||i.display_name===action||i.display_name.endsWith(' · '+action)?i.display_name:i.display_name+' · '+action;
  }
  function relationHint(d,i,editable,checked){
    if(d.device_type!==i.device_type)return '设备类型不一致';
    if(editable&&!checked){
      const missing=missingFields(d,i).length;
      return missing?'选择后将自动补充'+missing+'个状态字段，请核对默认值。':'选择后可核对条件和状态字段。';
    }
    return compatible(d,i)||compatibilityHint(d,i);
  }
  function compatible(d,i) {if(d.device_type!==i.device_type)return '设备类型不一致';const conflicts=conflictingFields(fieldsOf(d),i.fields||[]);if(conflicts.length)return '字段定义冲突：'+conflicts.map(fieldLabel).join('、');const missing=missingFields(d,i);return missing.length&&!d.readonly&&!d.allow_add_fields?'字段不匹配：'+missing.map(f=>f.label||f.key).join('、'):'';}
  function compatibilityHint(d,i){const added=missingFields(d,i);return added.length&&(d.readonly||d.allow_add_fields)?'关联后补充字段及默认值：'+added.map(f=>(f.label||f.key)+'='+f.value+(f.unit||'')).join('；'):'字段兼容，可关联';}
  function fieldUsageMarkup(fields,i,hasWire) {
    const action=i.action, conditions=action.conditions||[], declared=i.fields||[];
    const required=new Set([action.result_field,...conditions.map(rule=>rule.field)].filter(Boolean));
    const current=new Map(fields.filter(f=>f.key).map(f=>[f.key,f]));
    const fieldName=key=>fieldLabel(current.get(key)||declared.find(f=>f.key===key)||{key});
    const nameList=keys=>esc([...keys].map(fieldName).join('、')||'无');
    const valueText=f=>f.type==='boolean'?(f.value===true?'是':'否'):String(f.value);
    const conflicts=conflictingFields(fields,declared);
    const matching=declared.filter(f=>{const now=current.get(f.key);return now&&sameFieldDefinition(now,f)&&now.value!==''&&
      (now.value===f.value||(['number','integer'].includes(f.type)&&Number(now.value)===f.value));});
    const missing=[...required].filter(key=>!current.has(key));
    const unused=[...current.keys()].filter(key=>!required.has(key));
    return `<div class="editor-row"><h4>${esc(i.display_name)}</h4>
      <p><strong>必填状态字段：</strong>${nameList(required)}${missing.length?'（缺少：'+nameList(missing)+'）':''}</p>
      ${conflicts.length?`<p class="notice">${esc('字段定义冲突：'+conflicts.map(fieldLabel).join('、'))}。已填写，但归类、类型或单位不符合指令要求；请修正后再校验保存。以下用途为指令模板要求，冲突字段尚未满足要求。</p>`:''}
      <p><strong>参与前置条件：</strong>${esc(conditions.map(rule=>fieldName(rule.field)+' '+rule.operator+' '+valueText({type:typeof rule.value==='boolean'?'boolean':'number',value:rule.value})).join('；')||'此指令未配置前置条件')}</p>
      <p><strong>动作更新字段：</strong>${esc(action.result_field?fieldName(action.result_field):'无')}</p>
      <p><strong>已填写但未被该动作使用：</strong>${nameList(unused)}${unused.length?'（这些值不会自动成为本动作的限制）':''}</p>
      ${matching.length?`<p class="hint">与模板默认值相同，请核对：${esc(matching.map(f=>fieldName(f.key)+' '+valueText(f)+(f.unit?' '+f.unit:'')).join('；'))}</p>`:''}
      <p class="hint">${hasWire?'已填写模拟写入和读回报文，完整性以校验结果为准。':'尚未配置模拟写入和读回报文；即使只做模拟，也需在加入草稿前配置。'}</p></div>`;
  }
  function refreshDefinitionOptions(){if(baseOptions&&window.definitionOptions)options=window.definitionOptions(baseOptions,state.definitions||{});}
  function render() {
    refreshDefinitionOptions();
    $('jump-validate').hidden=!dirty;
    $('draft-note').textContent=`${loadWarning?'配置提示：'+loadWarning+' · ':''}${dirty?'有待保存草稿 · ':''}${state.devices.length} 台自定义设备 · ${state.instructions.length} 条自定义指令 · ${state.bindings.length} 项关联`;
    $('device-list').innerHTML=allDevices().map(d=>{const refs=state.bindings.filter(b=>b.device_id===d.device_id).map(b=>instruction(b.instruction_id)?.display_name||b.instruction_id);const editable=state.devices.some(row=>row.device_id===d.device_id);return `<article class="card"><h3>${esc(d.display_name)}</h3><div class="identity">${esc(d.device_id)}</div><p>${esc(options?.scenarios?.[d.scenario_id||d.scenario]||d.scenario_id||d.scenario)} · ${esc(options?.device_types?.[d.device_type]||d.device_type)}</p><p>${esc(refs.length?'关联：'+refs.join('、'):editable?'待关联指令，发布前请补齐报文':'尚无新增关联；原有动作继续可用')}</p><button data-edit-device="${esc(d.device_id)}">${editable?'编辑设备与关联':'查看设备与关联'}</button>${canRemoveDevice(d.device_id)?`<button data-delete-device="${esc(d.device_id)}">删除自定义设备</button>`:''}</article>`;}).join('')||'<p class="empty">还没有设备，点击“新增设备”开始。</p>';
    $('instruction-list').innerHTML=allInstructions().map(i=>`<article class="card"><h3>${esc(i.display_name)}</h3><div class="identity">${esc(i.instruction_id)}</div><p>${esc(options?.device_types?.[i.device_type]||i.device_type)} · ${esc(i.action?.display_name||actionName(i.device_type,i.action?.action))} ${i.readonly?'<span class="badge">预置只读</span>':''}</p><p>${state.bindings.filter(b=>b.instruction_id===i.instruction_id).length} 项新增关联</p><button data-edit-instruction="${esc(i.instruction_id)}">${i.readonly?'查看 / 关联设备':'编辑指令与关联'}</button>${i.readonly?'':`<button data-delete-instruction="${esc(i.instruction_id)}">从草稿删除</button>`}</article>`).join('')||'<p class="empty">还没有指令，点击“新增指令”定义动作与适用设备。</p>';
    renderCatalog();
    exportPanel?.render();
    const definitions=state.definitions||{};
    $('definition-summary').innerHTML=(definitions.device_types||[]).map(row=>`<p>类型：${esc(row.name)} <span class="identity">${esc(row.code)}</span></p>`).join('')+(definitions.units||[]).map(row=>`<p>单位：${esc(row.symbol)} · ${row.base_unit?'基准 '+esc(row.base_unit)+'，倍率 '+esc(row.scale)+'，偏移 '+esc(row.offset):'不自动换算'}</p>`).join('')||'<p class="hint">可在填写设备或指令时直接新增类型和单位。</p>';
  }
  let catalogRows=[];
  function renderCatalog() {const keyword=$('catalog-search').value.trim().toLowerCase();catalogRows=catalog.flatMap(d=>Object.entries(d.actions||{}).map(([a,t])=>({d,a,t})));$('catalog-list').innerHTML=catalogRows.map((row,index)=>({row,index})).filter(({row})=>JSON.stringify(row).toLowerCase().includes(keyword)).map(({row:{d,a,t},index})=>`<article class="card"><h3>${esc(d.display_name)} · ${esc(t.display_name||actionName(d.device_type,a))}</h3><div class="identity">${esc(d.device_id)} · ${esc(d.protocol)}</div><p>${esc(t.source_rule_ids?.length?'已配置条款来源':'尚无条款来源')} · ${esc(t.unit||'开关量')}</p><button data-detail="${index}">查看详情与适用说明</button></article>`).join('')||'<p class="empty">没有匹配的有效模板。</p>'; }
  function optionMarkup(items,selected) {return Object.entries(items).map(([key,label])=>`<option value="${esc(key)}" ${key===selected?'selected':''}>${esc(label)}</option>`).join('');}
  function finishDialog(d,commit=false) {
    const transaction=d._transaction;
    if(transaction&&!transaction.finished){
      transaction.finished=true;
      if(!commit)state=transaction.previous;
      refreshDefinitionOptions();
      const index=transactions.indexOf(transaction);
      if(index!==-1)transactions.splice(index,1);
      invalidate();
      // Nested edits remain inside their parent's private copy. Only the outer
      // successful form may replace and persist the main workspace draft.
      if(commit&&transactions.length===0)changed(true);
      else if(transactions.length===0)render();
    }
  }
  function commitDialog(d){finishDialog(d,true);d.close();}
  function dialog(title,transactional=false) {
    const d=document.createElement('dialog');
    if(transactional){const transaction={previous:state,finished:false};state=clone(state);transactions.push(transaction);d._transaction=transaction;}
    d.innerHTML=`<form><h2>${esc(title)}</h2><div class="dialog-body"></div><div class="dialog-footer"><p class="dialog-error error" role="alert"></p><button type="button" data-cancel>取消</button><button type="submit" class="primary">加入草稿</button></div></form>`;
    $('dialogs').append(d);d.querySelector('[data-cancel]').onclick=()=>{finishDialog(d);d.close();};
    d.addEventListener('cancel',()=>finishDialog(d));
    d.addEventListener('close',()=>{finishDialog(d);d.remove();});
    d.addEventListener('input',()=>{invalidate();d.querySelector('.dialog-error').textContent='';});d.showModal();return d;
  }
  function editDefinition(kind,done){
    const d=dialog(kind==='device_types'?'新增设备类型':'登记单位',true),form=d.querySelector('form');
    d.querySelector('.dialog-body').innerHTML=window.definitionFormMarkup(kind,options.units,esc);
    form.querySelector('[type=submit]').textContent='确认并回选';
    if(kind==='units'){window.syncDefinitionUnitMode(form);form.elements.base_unit.onchange=()=>window.syncDefinitionUnitMode(form);}
    form.onsubmit=event=>{event.preventDefault();try{const row=window.readDefinitionForm(form,kind);state=window.addCustomDefinition(state,kind,row,baseOptions);refreshDefinitionOptions();commitDialog(d);done(row);}catch(error){dialogError(d,error);}};
  }
  function bindTypeRegistration(body,select){body.querySelector('[data-register-kind]').onclick=()=>editDefinition('device_types',row=>{select.innerHTML=optionMarkup(options.device_types,row.code);select.value=row.code;select.dispatchEvent(new Event('change',{bubbles:true}));});}
  function scalarMarkup(type,value) {return type==='boolean'?`<select data-value>${optionMarkup({'false':'否','true':'是'},String(value??false))}</select>`:`<input data-value ${type==='enum'?'':'type="number"'} step="${type==='integer'?'1':'any'}" required value="${esc(value??(type==='enum'?'':0))}">`;}
  function scalarRead(element,type) { const text=element.value;if(type==='boolean')return text==='true';if(type==='enum')return text.trim();if(text.trim()===''||!Number.isFinite(Number(text)))throw Error('请填写有效数值。');return Number(text); }
  function fieldEditor(container,initial=[]) {
    const unitOptions = unit => ({'':'无', ...Object.fromEntries([...options.units, ...(unit ? [unit] : [])].map(symbol => [symbol, symbol]))});
    const notify=()=>container.dispatchEvent(new CustomEvent('fields-change',{bubbles:true}));
    container.addEventListener('change',event=>{if(event.target.matches('[data-key],[data-label],[data-section],[data-type],[data-unit]'))notify();});
    container.addEventListener('input',event=>{if(event.target.matches('[data-key],[data-label]'))notify();});
    const rows=document.createElement('div'),add=document.createElement('button');add.type='button';add.textContent='添加状态字段';container.append(rows,add);
    function append(value={key:'',label:'',section:'state',type:'number',unit:'',value:0}) {const row=document.createElement('div');row.className='editor-row';row.innerHTML=`<div class="field-grid"><label>英文名<input data-key required pattern="[a-z][a-z0-9_]{0,39}" value="${esc(value.key)}"></label><label>显示名称<input data-label required maxlength="40" value="${esc(value.label)}"></label><label>归类<select data-section>${optionMarkup({state:'设备状态',runtime_facts:'许可或运行事实'},value.section)}</select></label><label>类型<select data-type>${optionMarkup(types,value.type)}</select></label><div><label>单位<select data-unit>${optionMarkup(unitOptions(value.unit),value.unit)}</select></label><button type="button" data-register-unit>＋ 新增单位</button></div><label>初始值 / 默认值<span data-scalar>${scalarMarkup(value.type,value.value)}</span></label></div><button type="button" data-remove>移除字段</button>`;rows.append(row);const update=()=>{const type=row.querySelector('[data-type]').value;row.querySelector('[data-scalar]').innerHTML=scalarMarkup(type);row.querySelector('[data-unit]').disabled=row.querySelector('[data-register-unit]').disabled=['boolean','enum'].includes(type);if(row.querySelector('[data-unit]').disabled)row.querySelector('[data-unit]').value='';};row.querySelector('[data-type]').onchange=update;row.querySelector('[data-register-unit]').onclick=()=>editDefinition('units',unit=>{for(const item of rows.children){const select=item.querySelector('[data-unit]'),previous=select.value;select.innerHTML=optionMarkup(unitOptions(previous),item===row?unit.symbol:previous);}notify();});row.querySelector('[data-register-unit]').disabled=row.querySelector('[data-unit]').disabled=['boolean','enum'].includes(value.type);row.querySelector('[data-remove]').onclick=()=>{row.remove();invalidate();notify();};}
    add.onclick=()=>{append();invalidate();notify();};initial.forEach(append);
    const read=()=>[...rows.children].map(row=>Object.fromEntries(['key','label','section','type','unit'].map(key=>[key,row.querySelector(`[data-${key}]`).value.trim()]).concat([['value',scalarRead(row.querySelector('[data-value]'),row.querySelector('[data-type]').value)]])));
    return {read,prefill(fields){const keys=new Set([...rows.querySelectorAll('[data-key]')].map(el=>el.value));fields.forEach(field=>{if(!keys.has(field.key)){append({...field,label:fieldLabel(field)});keys.add(field.key);const note=document.createElement('p');note.className='hint';note.textContent='模板默认值 · 请核对初始值';rows.lastElementChild.append(note);}});notify();},metadata(){return [...rows.children].map(row=>({...Object.fromEntries(['key','label','section','type','unit'].map(key=>[key,row.querySelector(`[data-${key}]`).value.trim()])),value:row.querySelector('[data-type]').value==='boolean'?row.querySelector('[data-value]').value==='true':row.querySelector('[data-value]').value}));}};
  }
  function actionEditor(container,kind,initial,fields) {
    return window.createActionEditor(container,{kind,initial,fields,actions:options.actions,optionMarkup,scalarMarkup,scalarRead,invalidate,esc});
  }
  function wireEditor(target,item,initial,done){const published=catalog.find(row=>row.device_id===target.device_id);return window.openWireEditor({...target,...(published?.protocol?{protocol:published.protocol}:{})},item,initial,done,options.wire_presets||[],state.bindings);}
  function bindingWire(deviceId,instructionId){return state.bindings.find(b=>b.device_id===deviceId&&b.instruction_id===instructionId)?.wire;}
  function fieldError(message,selector){
    return Object.assign(Error(message),{selector});
  }
  function dialogError(d,error){
    const alert=d.querySelector('.dialog-error');
    alert.textContent=error.message;
    const target=error.selector && d.querySelector(error.selector);
    if(!target)return;
    const locate=document.createElement('button');
    locate.type='button';locate.textContent='去修改';
    locate.onclick=()=>{target.scrollIntoView({block:'center'});target.focus({preventScroll:true});};
    alert.append(locate);
  }
  function setBindings(mode,id,selected,wires=new Map()) {
    const previous=state.bindings,next=previous.filter(b=>b[mode]!==id);
    for(const other of selected){const pair=mode==='device_id'?{device_id:id,instruction_id:other}:{device_id:other,instruction_id:id};const wire=wires.get(other)||previous.find(b=>b.device_id===pair.device_id&&b.instruction_id===pair.instruction_id)?.wire||options.wire_presets?.find(p=>p.device_id===pair.device_id&&p.action===instruction(pair.instruction_id)?.action?.action&&instruction(pair.instruction_id)?.readonly)?.wire;if(!wire)throw fieldError('请为每台所选设备配置完整写入与读回报文。','[data-wires] button[data-pair="'+CSS.escape(other)+'"]');next.push({...pair,wire});}
    state.bindings=next;
  }
  function canRemoveDevice(id){
    return Boolean(options)&&state.devices.some(d=>d.device_id===id)&&!catalog.some(d=>d.device_id===id&&d.readonly!==false);
  }
  function removeDevice(id){
    if(!canRemoveDevice(id))throw Error('仅可删除自定义设备，预置设备受保护。');
    const next=state.bindings.filter(b=>b.device_id!==id);
    const lost=state.instructions.filter(i=>state.bindings.some(b=>b.device_id===id&&b.instruction_id===i.instruction_id)
      &&!next.some(b=>b.instruction_id===i.instruction_id));
    const note=lost.length?'同时移除将不再关联任何设备的指令：'+lost.map(i=>i.display_name).join('、')+'。':'';
    if(!window.confirm('从草稿中移除 '+id+' 及其报文关联？'+note+'保存前可放弃草稿恢复已发布版本。'))return;
    state.bindings=next;
    state.instructions=state.instructions.filter(i=>!lost.includes(i));
    state.devices=state.devices.filter(d=>d.device_id!==id);
    changed();
  }
  function removeInstruction(id) {
    const item=state.instructions.find(i=>i.instruction_id===id);if(!item)return;
    const next=state.bindings.filter(b=>b.instruction_id!==id);
    if(!window.confirm('从草稿中删除“'+item.display_name+'”及其设备关联？校验保存前不会改变已生效配置。'))return;
    state.bindings=next;state.instructions=state.instructions.filter(i=>i!==item);changed();
  }
  function assertBindings(d,selected) {const actions=new Set();for(const id of selected){const i=instruction(id);if(!i)throw Error('所选指令已不存在。');const reason=compatible(d,i);if(reason)throw Error(`${i.display_name}：${reason}`);const action=i.action?.action;if(actions.has(action))throw Error(`动作冲突：同一设备不能关联两条“${actionName(d.device_type,action)}”指令，请仅保留一条。`);actions.add(action);}}
  // Retain per-type selections inside this dialog only. Commit the active type.
  function rememberRelations(kind,selected,refresh){
    let active=kind.value;
    const selections=new Map();
    kind.onchange=()=>{
      if(active===kind.value)return;
      selections.set(active,[...selected]);
      active=kind.value;
      selected.clear();
      for(const id of selections.get(active)||[])selected.add(id);
      refresh();
      invalidate();
    };
  }
  function editDevice(existing,done,seedKind) {
    const editable=!existing||state.devices.some(d=>d.device_id===existing.device_id),d=dialog(existing?(editable?'编辑设备':'查看设备与关联'):'新增设备',true);
    const body=d.querySelector('.dialog-body');const value=existing||{device_id:'',display_name:'',scenario_id:Object.keys(options.scenarios)[0],device_type:seedKind||Object.keys(options.device_types)[0],fields:[]};
    const wires=new Map();const selected=new Set(existing?state.bindings.filter(b=>b.device_id===existing.device_id).map(b=>b.instruction_id):[]);
    body.innerHTML=`<fieldset ${editable?'':'disabled'}><div class="form-grid"><label>设备编号<input data-id required pattern="SIM-[A-Z0-9]+(?:-[A-Z0-9]+)*" maxlength="48" placeholder="SIM-CUSTOM-FAN-01" title="以 SIM- 开头，使用大写字母、数字和连字符，最多 48 个字符" value="${esc(value.device_id)}" ${existing?'readonly':''}></label><label>设备名称<input data-name required minlength="2" maxlength="40" value="${esc(value.display_name)}"></label><label>所属场景<select data-scene>${optionMarkup(options.scenarios,value.scenario_id||value.scenario)}</select></label><div><label>设备类型<select data-kind>${optionMarkup(options.device_types,value.device_type)}</select></label><button type="button" data-register-kind>＋ 新增类型</button></div></div><label>设备别名（可选，每行一个）<textarea data-aliases rows="2" placeholder="例如：监测甲，每行一个，最多20个">${esc((value.aliases||[]).join('\n'))}</textarea></label><h3>设备初始状态</h3><p class="hint">选择指令可补齐其字段默认值，以下初始值由你确认；不会复制其他设备的实时状态。</p><div data-fields></div></fieldset><div class="section-head"><h3>选择适用指令</h3><button type="button" data-inline>＋ 新增指令</button></div><div class="relations" data-relations></div><div data-wires></div>`;
    const kind=body.querySelector('[data-kind]');if(!editable&&!options.device_types[value.device_type])kind.add(new Option(value.device_type,value.device_type));kind.value=value.device_type;bindTypeRegistration(body,kind);
    const scene = body.querySelector('[data-scene]');
    const sceneId = value.scenario_id || value.scenario;
    if (!editable && sceneId && !options.scenarios[sceneId]) scene.add(new Option(sceneId, sceneId));
    scene.value = sceneId;
    if(editable&&publishedDevices.has(value.device_id))body.querySelector('[data-fields]').insertAdjacentHTML('beforebegin','<p class="hint">变更场景、类型或已有字段后，请重新核对关联指令和报文。发布时将列出需要重新初始化的设备。</p>');
    const editor=fieldEditor(body.querySelector('[data-fields]'),editable?value.fields:fieldsOf(value));
    d.addEventListener('prefill-fields',event=>{editor.prefill(event.detail);relations();});
    function current(){return {device_id:body.querySelector('[data-id]').value.trim(),display_name:body.querySelector('[data-name]').value.trim(),scenario_id:body.querySelector('[data-scene]').value,device_type:kind.value,fields:editor.read(),...(body.querySelector('[data-aliases]').value.trim()||value.aliases?{aliases:body.querySelector('[data-aliases]').value.split(/[\n，,、]/).map(v=>v.trim()).filter(Boolean)}:{})};}
    function relations(){const supported=Boolean(options.actions[kind.value]);const inline=body.querySelector('[data-inline]');inline.disabled=!supported;inline.title=supported?'':'此设备类型暂不支持普通指令编辑';let support=body.querySelector('[data-type-support]');if(!support){support=document.createElement('p');support.dataset.typeSupport='';support.className='hint';body.querySelector('[data-relations]').before(support);}support.textContent=supported?'':'请先登记设备类型，再新增指令。';support.hidden=supported;const probe={device_type:kind.value,fields:editor.metadata(),allow_add_fields:!editable};body.querySelector('[data-relations]').innerHTML=allInstructions().map(i=>{const typeMismatch=i.device_type!==kind.value;const reason=compatible(probe,i);return `<label class="relation"><input type="checkbox" data-ref="${esc(i.instruction_id)}" ${selected.has(i.instruction_id)?'checked':''} ${typeMismatch||(!editable&&reason)?'disabled':''}>${esc(instructionTitle(i))}${i.readonly?'（预置）':''}<small>${esc(relationHint(probe,i,editable,selected.has(i.instruction_id)))}</small></label>`;}).join('')||`<p class="empty">${supported?'还没有可选指令，可在此新增。':'此类型暂无可复用指令，可直接新增。'}</p>`;wireButtons();}
    const usage=document.createElement('section');body.querySelector('[data-wires]').before(usage);
    const wireFor=id=>wires.get(id)||bindingWire(existing?value.device_id:body.querySelector('[data-id]').value.trim(),id)||
      options.wire_presets?.find(p=>p.device_id===value.device_id&&instruction(id)?.readonly&&p.action===instruction(id)?.action?.action)?.wire;
    function refreshUsage(){const fields=editor.metadata();usage.innerHTML=selected.size?
      '<h3>字段用途核对</h3>'+[...selected].map(id=>{const i=instruction(id);return i?fieldUsageMarkup(fields,i,Boolean(wireFor(id))):'';}).join(''):
      '<p class="hint">先关联指令，就能看到必须填写的状态和前置条件；每项关联还需配置模拟写入和读回报文。</p>';}
    body.querySelector('[data-fields]').addEventListener('input',event=>{if(event.target.matches('[data-value]'))refreshUsage();});
    body.querySelector('[data-fields]').addEventListener('change',event=>{if(event.target.matches('[data-value]'))refreshUsage();});
    function wireButtons(){const root=body.querySelector('[data-wires]');root.replaceChildren();for(const id of selected){const i=instruction(id);if(!i)continue;const button=document.createElement('button');button.dataset.pair=id;button.type='button';button.textContent='配置完整报文 · '+i.display_name;button.onclick=()=>{try{wireEditor(editable?current():value,i,wireFor(id),wire=>{wires.set(id,wire);d.querySelector('.dialog-error').textContent='';refreshUsage();});}catch(e){dialogError(d,e);}};root.append(button);}refreshUsage();}
    body.querySelector('[data-relations]').onchange=event=>{const id=event.target.dataset.ref;if(!id)return;if(event.target.checked){selected.add(id);if(editable)editor.prefill(instruction(id).fields||[]);}else selected.delete(id);relations();};
    rememberRelations(kind,selected,relations);body.querySelector('[data-fields]').addEventListener('fields-change',relations);
    body.querySelector('[data-inline]').onclick=()=>{try{const parent=current();if(!parent.device_id||!parent.display_name)throw Error('请先填写父设备编号和名称。');if(!existing&&[...catalog,...d._transaction.previous.devices].some(row=>row.device_id===parent.device_id))throw fieldError('设备编号已存在，请使用独立编号。','[data-id]');if(editable){state.devices=state.devices.filter(row=>row.device_id!==parent.device_id);state.devices.push(parent);}editInstruction(null,id=>{selected.add(id);const i=instruction(id);if(editable)editor.prefill(i.fields||[]);relations();},kind.value,parent.device_id);}catch(e){dialogError(d,e);}};
    relations();d.querySelector('form').onsubmit=event=>{event.preventDefault();try{const row=editable?current():value;if(!row.device_id||!row.display_name)throw Error('请填写设备编号和名称。');if(!existing&&[...catalog,...d._transaction.previous.devices].some(item=>item.device_id===row.device_id))throw fieldError('设备编号已存在，请使用独立编号。','[data-id]');assertBindings(editable?row:{...value,fields:fieldsOf(value)},selected);setBindings('device_id',row.device_id,selected,wires);if(editable){state.devices=state.devices.filter(item=>item.device_id!==row.device_id);state.devices.push(row);}commitDialog(d);done?.(row.device_id);}catch(error){dialogError(d,error);}};
    return d;
  }
  function editInstruction(existing,done,seedKind,seedDevice) {
    if(!existing&&seedKind&&!options.actions[seedKind]){status('请先登记设备类型，再新增指令。',true);return;}
    const readonly=Boolean(existing?.readonly),d=dialog(existing?(readonly?'预置指令与设备关联':'编辑指令'):'新增指令',true),body=d.querySelector('.dialog-body');
    const value=existing||{instruction_id:'',display_name:'',device_type:seedKind||Object.keys(options.device_types)[0],fields:[],action:null};
    const wires=new Map();const selected=new Set(existing?state.bindings.filter(b=>b.instruction_id===existing.instruction_id).map(b=>b.device_id):[]);
    if(seedDevice)selected.add(seedDevice);
    body.innerHTML=`<fieldset ${readonly?'disabled':''}><div class="form-grid"><label>指令编号<input data-id required maxlength="80" value="${esc(value.instruction_id)}" ${existing?'readonly':''}></label><label>指令名称<input data-name required maxlength="80" value="${esc(value.display_name)}"></label><div><label>适用设备类型<select data-kind>${optionMarkup(options.device_types,value.device_type)}</select></label><button type="button" data-register-kind>＋ 新增类型</button></div></div><h3>必需状态字段与默认值</h3><p class="hint">关联设备须有相同字段名、归类、类型和单位；默认值仅用于新建设备时预填。</p><div data-fields></div><h3>动作定义</h3><div data-action-editor></div></fieldset><div class="section-head"><h3>选择适用设备（可多选）</h3><button type="button" data-inline>＋ 新建设备</button></div><div class="relations" data-relations></div><div data-wires></div>`;
    const kind=body.querySelector('[data-kind]');if(readonly&&!options.device_types[value.device_type])kind.add(new Option(value.device_type,value.device_type));kind.value=value.device_type;bindTypeRegistration(body,kind);
    const editor=fieldEditor(body.querySelector('[data-fields]'),value.fields||[]);
    // Unsupported legacy types are displayed as an effective template, without translating protocol definitions.
    let action;
    if((options.actions[kind.value]&&value.action?.result_field!==undefined) || !existing){action=actionEditor(body.querySelector('[data-action-editor]'),kind.value,value.action,()=>editor.metadata());}
    else {body.querySelector('[data-action-editor]').innerHTML=`<pre>${esc(JSON.stringify(value.action,null,2))}</pre>`;}
    function current(){return {instruction_id:body.querySelector('[data-id]').value.trim(),display_name:body.querySelector('[data-name]').value.trim(),device_type:kind.value,fields:editor.read(),action:action?action.read():value.action};}
    function relations(){const probe=readonly?value:{...value,device_type:kind.value,fields:editor.metadata()};body.querySelector('[data-relations]').innerHTML=allDevices().map(row=>{const reason=compatible(row,probe);return `<label class="relation"><input type="checkbox" data-ref="${esc(row.device_id)}" ${selected.has(row.device_id)?'checked':''} ${reason&&!selected.has(row.device_id)?'disabled':''}>${esc(row.display_name)} <span class="identity">${esc(row.device_id)}</span><small>${esc(reason||compatibilityHint(row,probe))}</small></label>`;}).join('')||'<p class="empty">还没有设备，可在此新建。</p>';wireButtons();}
    function wireButtons(){const root=body.querySelector('[data-wires]');root.replaceChildren();for(const id of selected){const target=device(id);if(!target)continue;const button=document.createElement('button');button.dataset.pair=id;button.type='button';button.textContent='配置完整报文 · '+target.display_name;button.onclick=()=>{try{wireEditor(target,readonly?value:current(),wires.get(id)||bindingWire(id,value.instruction_id),wire=>wires.set(id,wire));}catch(error){d.querySelector('.dialog-error').textContent='请先补齐动作字段：'+error.message;}};root.append(button);}}
    body.querySelector('[data-relations]').onchange=event=>{const id=event.target.dataset.ref;if(!id)return;if(event.target.checked)selected.add(id);else selected.delete(id);wireButtons();};
    body.querySelector('[data-fields]').addEventListener('fields-change',()=>{action?.refresh();relations();});
    rememberRelations(kind,selected,()=>{action?.setKind(kind.value);relations();});
    body.querySelector('[data-inline]').onclick=()=>{try{const currentFields=editor.read();editDevice(null,id=>{const row=device(id);const reason=compatible(row,{...value,device_type:kind.value,fields:currentFields});if(reason)d.querySelector('.dialog-error').textContent=`设备已加入草稿，但不能关联：${reason}`;else selected.add(id);relations();},kind.value);const latest=$('dialogs').lastElementChild;latest.dispatchEvent(new CustomEvent('prefill-fields',{detail:currentFields}));}catch(error){dialogError(d,error);}};
    relations();d.querySelector('form').onsubmit=event=>{event.preventDefault();try{const row=readonly?value:current();if(!readonly&&(!row.instruction_id||!row.display_name))throw Error('请填写指令编号和名称。');if(!existing&&allInstructions().some(item=>item.instruction_id===row.instruction_id))throw fieldError('指令编号已存在，请更换。','[data-id]');if(seedDevice){const parent=state.devices.find(p=>p.device_id===seedDevice);if(parent){const keys=new Set(parent.fields.map(f=>f.key));parent.fields.push(...clone(row.fields.filter(f=>!keys.has(f.key))));}}for(const id of selected){const target=device(id);const reason=compatible(target,row);if(reason)throw Error(`${target.display_name}：${reason}`);const other=state.bindings.filter(b=>b.device_id===id&&b.instruction_id!==row.instruction_id).map(b=>instruction(b.instruction_id));if(other.some(i=>i?.action?.action===row.action?.action))throw Error(`${target.display_name} 已关联相同动作的其他指令，请先解除该关联。`);}setBindings('instruction_id',row.instruction_id,selected,wires);if(!readonly){state.instructions=state.instructions.filter(item=>item.instruction_id!==row.instruction_id);state.instructions.push(row);}commitDialog(d);done?.(row.instruction_id);}catch(error){dialogError(d,error);}};
    return d;
  }
  function detail(index) {const row=catalogRows[index];if(!row)return;const d=dialog('有效模板详情');d.querySelector('.dialog-body').innerHTML=`<p>${esc(row.d.display_name)} · ${esc(row.d.device_id)}</p><p class="hint">协议点位、条件、来源及说明均来自已生效模板。请选择字段兼容的设备建立关联。</p><pre>${esc(JSON.stringify({设备:row.d.display_name,设备编号:row.d.device_id,协议:row.d.protocol,动作:row.a,有效协议点位:{...row.d.mapping,...row.t.mapping},完整模板:row.t},null,2))}</pre>`;d.querySelector('[type=submit]').textContent=instruction(`PRESET:${row.d.device_id}:${row.a}`)?'查看指令与关联':'新增指令并关联此设备';d.querySelector('form').onsubmit=event=>{event.preventDefault();const i=instruction(`PRESET:${row.d.device_id}:${row.a}`);d.close();if(i)editInstruction(i);else editInstruction(null,undefined,row.d.device_type,row.d.device_id);};}
  function renderReview(data,snapshot) {const affected=data.affected_devices||[];$('review').innerHTML=`<p><strong>校验通过</strong> · ${snapshot.devices.length} 台自定义设备 / ${snapshot.instructions.length} 条指令 / ${snapshot.bindings.length} 项关联</p><p>受影响设备：${esc(affected.map(row=>typeof row==='string'?row:row.display_name||row.device_id).join('、')||'详见配置')}</p><details open><summary>核对设备、指令与关联</summary><div>${snapshot.devices.map(row=>`<p><strong>${esc(row.display_name)} · ${esc(row.device_id)}</strong> · ${esc(options.scenarios[row.scenario_id])}<br>${row.fields.map(f=>`${esc(fieldLabel(f))}：${esc(typeof f.value==='boolean'?(f.value?'是':'否'):f.value)} ${esc(f.unit)}`).join('；')}</p>`).join('')}${snapshot.instructions.map(row=>`<p><strong>${esc(row.display_name)} · ${esc(row.instruction_id)}</strong><br>${esc(row.action.display_name||actionName(row.device_type,row.action.action))} → ${esc(row.action.result_field)} ${row.action.value_source==='fixed'?'固定值 '+esc(row.action.value):row.action.minimum==null?'':'参数 '+esc(row.action.parameter||row.action.result_field)+'，范围 '+esc(row.action.minimum)+' 至 '+esc(row.action.maximum)}<br>条件：${row.action.conditions.map(rule=>esc(`${rule.field} ${rule.operator} ${rule.value}`)).join('；')}</p>`).join('')}${snapshot.bindings.map(b=>`<p>${esc(device(b.device_id)?.display_name||b.device_id)} → ${esc(instruction(b.instruction_id)?.display_name||b.instruction_id)}</p>`).join('')}</div></details>`; const usages=snapshot.bindings.map(b=>{const i=instruction(b.instruction_id),d=device(b.device_id);if(!i||!d)return '';const fields=[...fieldsOf(d),...(data.field_additions||[]).find(row=>row.device_id===b.device_id)?.fields||[]];return `<section><h4>${esc(d.display_name)} · ${esc(d.device_id)}</h4>${b.wire?.protocol==='Modbus'?`<p>Modbus 单元标识：${esc(b.wire.command.slave_id??b.wire.command.unit_id)} · 写入地址：${esc(b.wire.command.address)} · 读回地址：${esc(b.wire.feedback.address)}</p>`:''}${fieldUsageMarkup(fields,i,Boolean(b.wire)||Boolean(i.readonly&&i.source_device_id===b.device_id&&i.wire))}</section>`;}).join('');if(usages)$('review').insertAdjacentHTML('beforeend',`<details open><summary>核对字段用途与模拟报文</summary>${usages}</details>`);}
  function renderDeviceChanges(changes){
    if(!changes.length)return;
    const rows=changes.map(row=>`<li>${esc(row.display_name)}（${esc(row.device_id)}） · ${esc(row.reasons.join('，'))}</li>`).join('');
    $('review').insertAdjacentHTML('afterbegin',`<section class="card"><strong>设备变更确认</strong><ul>${rows}</ul>
      <label><input type="checkbox" id="confirm-device-changes">已核对以上变更。保存后移除所列删除项，按新配置初始化模拟状态，原会话失效。</label></section>`);
  }
  async function submit(publish) {if(busy||!options||publish&&!review)return;const previous=review;let confirmations=[];if(publish&&previous.changes.length&&!$('confirm-device-changes')?.checked){status('请先核对并勾选设备变更确认。',true);return;}if(publish){try{confirmations=window.readCommunicationConfirmations($('review'),previous.communication_changes||[]);}catch(error){status(error.message,true);return;}}freeze(true);invalidate();try{const snapshot=publish?previous.state:clone(state),base=publish?previous.base_revision:baseRevision;const data=await request('/customization/'+(publish?'publish':'validate'),{state:snapshot,base_revision:base,...(publish?{revision:previous.revision,communication_confirmations:confirmations,device_change_confirmations:previous.changes.map(r=>r.device_id).sort()}:{})});if(data.status==='invalid'){throw configurationFailure(data);}if(data.status!==(publish?'published':'validated'))throw Error('没有收到明确结果，请重新校验。');if(publish){catalog=catalog.filter(d=>d.readonly!==false||snapshot.devices.some(row=>row.device_id===d.device_id));publishedDevices=new Set(snapshot.devices.map(row=>row.device_id));dirty=false;baseRevision=data.base_revision;persist();render();if(data.changed===false){status('配置内容没有变化，无需保存；当前会话和候选继续有效。');}else{window.configurationEvents.published(data);status('已保存到本地。请手动刷新页面后使用新配置；其他窗口会提示更新。');}}else{review={state:snapshot,base_revision:base,revision:data.revision,communication_changes:data.communication_changes||[],changes:data.device_changes||[]};renderReview(data,snapshot);renderDeviceChanges(review.changes);$('review').insertAdjacentHTML('beforeend',window.communicationChangesMarkup(review.communication_changes,esc));$('review').insertAdjacentHTML('beforeend',(data.field_additions||[]).map(row=>`<p><strong>补充设备字段 · ${esc(row.device_id)}</strong><br>${row.fields.map(f=>esc((f.label||f.key)+'：'+f.value+' '+(f.unit||''))).join('；')}</p>`).join(''));status('校验通过，请核对设备初始值、动作条件和关联后确认保存。');}}catch(error){status(error.message,true);showConfigurationFailure(error);persist();}finally{freeze(false);}}
  document.querySelectorAll('[data-tab]').forEach(button=>button.onclick=()=>switchTab(button.dataset.tab));
  $('new-device').onclick=()=>editDevice();$('new-instruction').onclick=()=>editInstruction();$('validate').onclick=()=>submit(false);$('publish').onclick=()=>submit(true);
  $('device-list').onclick=event=>{
    const remove=event.target.closest('[data-delete-device]');
    if(remove){try{removeDevice(remove.dataset.deleteDevice);}catch(error){status(error.message,true);}return;}
    const target=event.target.closest('[data-edit-device]');if(target)editDevice(device(target.dataset.editDevice));};
  $('instruction-list').onclick=event=>{const remove=event.target.closest('[data-delete-instruction]');if(remove){try{removeInstruction(remove.dataset.deleteInstruction);}catch(error){status(error.message,true);}return;}const target=event.target.closest('[data-edit-instruction]');if(target)editInstruction(instruction(target.dataset.editInstruction));};
  $('catalog-list').onclick=event=>{const target=event.target.closest('[data-detail]');if(target)detail(Number(target.dataset.detail));};$('catalog-search').oninput=renderCatalog;
  $('refresh').onclick=async()=>{if(busy)return;freeze(true);try{await load(dirty);status(dirty?'目录已刷新，当前草稿已保留。':'目录已刷新。');}catch(error){status(error.message,true);}finally{freeze(false);}};
  $('reload').onclick=async()=>{
    if(busy||!window.confirm('将放弃当前未保存草稿，并重新读取最新配置。需要保留的修改请先到“批量导入 / 导出”导出当前草稿备份。确认放弃并重载？'))return;
    freeze(true);
    try{await load(false);clearLegacy();status('已读取最新保存版本，可以重新编辑；如需合并旧草稿，请先核对备份再导入。');}
    catch(error){status('重新载入失败，原草稿已保留：'+error.message,true);}
    finally{freeze(false);}
  };
  $('export-definitions').onclick=()=>{const url=URL.createObjectURL(new Blob([JSON.stringify({definitions:state.definitions||{device_types:[],units:[]}},null,2)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download='custom-definitions.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
  $('export').onclick=()=>{const url=URL.createObjectURL(new Blob([JSON.stringify(state)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download='customization-state.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
  let restorePlan;
  const backupStatus=(text)=>{$('backup-result').textContent=text;};
  function resetBackup(){restorePlan=null;$('backup-restore').disabled=true;backupStatus('');}
  $('backup-file').onchange=resetBackup;
  $('backup-all').onclick=async()=>{
    if(busy)return;
    freeze(true);
    try{
      const source=await request('/customization/backup',null,true);
      const data=JSON.parse(source);
      if(!data.format||!data.state||!Array.isArray(data.clauses))throw Error('备份数据不完整');
      const link=document.createElement('a');
      link.href=URL.createObjectURL(new Blob([source],{type:'application/json'}));
      link.download='自定义整体备份-'+new Date().toISOString().slice(0,10)+'.json';
      link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
      backupStatus('已生成整体备份，包含 '+data.state.devices.length+' 台设备、'+data.state.instructions.length+' 条指令、'+data.state.bindings.length+' 份关联和 '+data.clauses.length+' 条本地条款。');
    }catch(e){backupStatus('备份失败，'+e.message);}finally{freeze(false);}
  };
  async function restoreBackup(apply){
    if(busy)return;
    const previous=restorePlan;
    if(apply&&!previous)return;
    if(dirty){backupStatus('请先保存当前配置草稿，或导出草稿后放弃并重载。');return;}
    const file=$('backup-file').files[0];
    resetBackup();
    if(!file||file.size>16*1024*1024){backupStatus('请选择不超过 16 MiB 的整体备份。');return;}
    freeze(true);
    try{
      backupStatus(apply?'正在恢复并更新条款索引…':'正在核对本地配置和备份…');
      const archive=apply?previous.archive:(await window.importFiles.read(file)).text;
      // Validate a single JSON value, retaining exact numbers in the submitted archive.
      if(!apply)window.importFiles.parse(archive,'backup');
      const body=`{"archive":${archive},"revision":${JSON.stringify(previous?.revision??null)}}`;
      const data=await request('/customization/'+(apply?'restore':'restore-preview'),body,true);
      if(data.status==='conflicts'){
        backupStatus('以下内容与本地配置冲突，本次未写入。请先核对差异。\n'+data.conflicts.join('\n'));return;
      }
      if(data.status!==(apply?'published':'validated'))throw configurationFailure(data);
      const n=data.counts;
      const details=`设备 ${n.devices} 台 · 指令 ${n.instructions} 条 · 报文关联 ${n.bindings} 份 · 类型 ${n.device_types} 个 · 单位 ${n.units} 个 · 条款 ${n.clauses} 条`;
      if(apply){
        backupStatus('已恢复。'+details+'。请手动刷新后使用。');
        if(data.changed){invalidate();window.configurationEvents.published(data);}
      }else if(Object.values(n).some(x=>x>0)){
        restorePlan={archive,revision:data.revision};$('backup-restore').disabled=false;
        backupStatus('预计新增 '+details+'。相同项跳过 '+data.unchanged+' 项，尚未保存。');
      }else backupStatus('无需恢复，备份中没有需要新增的内容。');
    }catch(e){backupStatus((apply?'未收到成功确认，请核对本地记录。':'无法预览恢复。')+e.message);}finally{freeze(false);}
  }
  $('backup-preview').onclick=()=>restoreBackup(false);
  $('backup-restore').onclick=()=>restoreBackup(true);
  let mergeEpoch=0,fileReadEpoch=0;const mergePanel=document.createElement('div');$('json-input').after(mergePanel);
  async function previewMerge(incoming,resolutions={}) {
    const epoch=++mergeEpoch,snapshot=clone(state),data=await request('/customization/merge-preview',{state:snapshot,incoming,base_revision:baseRevision,resolutions});
    if(epoch!==mergeEpoch)return;if(data.status==='invalid')throw configurationFailure(data,'incoming');
    mergePanel.innerHTML=`${data.skipped_instructions?.length?'<p>以下指令因未采用该关联而不会保留：'+data.skipped_instructions.map(esc).join('、')+'</p>':''}<h3>合并预览</h3><p>新增 ${esc(data.counts?.added||0)} · 相同去重 ${esc(data.counts?.unchanged||0)} · 冲突 ${esc(data.conflicts?.length||0)}</p>`;
    for(const conflict of data.conflicts||[]) {
      const row=document.createElement('section');row.innerHTML=`<h4>${esc(conflict.kind)} · ${esc(conflict.id)}</h4>${window.configurationFeedback?.diffMarkup(conflict.current,conflict.incoming)||''}<details><summary>完整JSON对照</summary><h5>当前</h5><pre>${esc(JSON.stringify(conflict.current,null,2))}</pre><h5>导入</h5><pre>${esc(JSON.stringify(conflict.incoming,null,2))}</pre></details><label>冲突处理<select><option value="">请选择</option><option value="current">保留当前</option><option value="incoming">采用导入</option></select></label>`;
      row.querySelector('select').value=resolutions[conflict.key]||'';row.querySelector('select').onchange=event=>{if(event.target.value)resolutions[conflict.key]=event.target.value;else delete resolutions[conflict.key];apply.disabled=true;};mergePanel.append(row);
    }
    const rerun=document.createElement('button');rerun.textContent='更新合并预览';rerun.onclick=()=>previewMerge(incoming,resolutions).catch(e=>{status(e.message,true);showConfigurationFailure(e);});mergePanel.append(rerun);
    const apply=document.createElement('button');apply.textContent='确认合并到草稿';apply.disabled=data.status!=='merged';apply.onclick=()=>{if(JSON.stringify(state)!==JSON.stringify(snapshot)){status('草稿已变化，请重新生成合并预览。',true);return;}state=clone(data.state);changed();mergePanel.replaceChildren();};mergePanel.append(apply);
  }
  function fileFeedback(message=''){
    $('file-feedback').textContent=message;
    $('file-feedback').hidden=!message;
  }
  $('import').onclick=async()=>{if(busy)return;fileReadEpoch++;fileFeedback();freeze(true);try{const parsed=window.importFiles.parse($('json-input').value,'config');await previewMerge(parsed.state||parsed);}catch(error){fileFeedback(error.message);status('导入失败：'+error.message,true);showConfigurationFailure(error);}finally{freeze(false);}};
  function clearLegacy(){legacyReview=undefined;$('legacy-publish').disabled=true;$('legacy-review').textContent='';}
  $('json-input').oninput=()=>{fileFeedback();fileReadEpoch++;invalidate();clearLegacy();mergeEpoch++;mergePanel.replaceChildren();};
  $('json-file').onchange=async event=>{
    const sequence=++fileReadEpoch,file=event.target.files[0],previous=$('json-input').value;
    event.target.value='';if(!file)return;
    fileFeedback();
    if(file.size>8*1024*1024){status('读取文件最多 8 MiB，去除排版空白后由后台校验合并配置（最多 1 MiB）。',true);return;}
    invalidate();clearLegacy();mergeEpoch++;mergePanel.replaceChildren();
    const current=()=>sequence===fileReadEpoch&&$('json-input').value===previous;
    try{
      const {text,notice}=await window.importFiles.read(file);
      if(!current())return;
      window.importFiles.parse(text,'config');
      $('json-input').value=text;
      fileFeedback(notice);
    }
    catch(error){if(current()){fileFeedback(error.message+' 原输入已保留。');status('文件读取失败：'+error.message,true);}}
  };
  async function legacy(publish){if(busy||publish&&!legacyReview)return;const previous=legacyReview;freeze(true);clearLegacy();invalidate();try{const parsed=publish?null:window.importFiles.parse($('json-input').value,'config');const devices=publish?previous.devices:Array.isArray(parsed)?parsed:parsed.devices;if(!Array.isArray(devices))throw Error('请提供旧风机设备数组。');const data=await request('/device-import/'+(publish?'publish':'validate'),{devices,...(publish?{revision:previous.revision}:{})});$('legacy-review').textContent=JSON.stringify(data,null,2);if(data.status==='invalid')throw Error((data.errors||[]).map(e=>e.message).join('；'));if(data.status===(publish?'published':'validated')){if(publish){persist();window.configurationEvents.published(data);status(dirty?'旧风机设备已导入，未保存草稿仍保留。请先导出备份，再手动刷新后合并。':'旧风机设备已导入，请手动刷新后使用新配置。');}else{legacyReview={devices,revision:data.revision};$('legacy-publish').disabled=false;status('旧风机文件校验通过，请核对后确认导入。');}}else throw Error('未收到明确结果。');}catch(error){status(error.message,true);}finally{freeze(false);}}
  $('legacy-validate').onclick=()=>{fileReadEpoch++;return legacy(false);};$('legacy-publish').onclick=()=>{fileReadEpoch++;return legacy(true);};
  switchTab(new URLSearchParams(location.search).get('tab'));
  let saved;try{
    let content=sessionStorage.getItem(storageKey);
    if(!content){content=localStorage.getItem(storageKey);if(content){sessionStorage.setItem(storageKey,content);localStorage.removeItem(storageKey);}}
    saved=JSON.parse(content||'null');
  }catch{}
  load().then(()=>{if(saved?.dirty&&saved.state){state=saved.state;baseRevision=saved.base_revision;dirty=true;render();persist();status('已恢复浏览器中的未保存草稿。请重新校验；如版本冲突，请先导出备份，再点击“放弃草稿并重载”读取最新版本后合并。');}else status('选择设备或指令开始编辑，全部修改统一校验保存。');}).catch(error=>{if(saved?.dirty&&saved.state){state=saved.state;baseRevision=saved.base_revision;dirty=true;render();}status('无法读取自定义配置：'+error.message+'。草稿已保留，可先导出备份。',true);freeze(false);});
})();
