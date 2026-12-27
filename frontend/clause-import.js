/* Imported clauses are knowledge resources, not device/action bindings. */
(() => {
 const $=id=>document.getElementById(id),esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const port=new URLSearchParams(location.search).get('backend_port')==='8001'?'8001':'8000';
 const api='http://127.0.0.1:'+port+'/knowledge/local-clauses',key='electrical-local-clauses-draft:'+port;
 const fields=['standard_id','standard_name','version','clause_number','subject','keywords','action','condition','constraint'];
 let review=null,epoch=0,busy=false;
 window.parseClauseImport=(raw,format,common)=>{
  if(format==='text')return [{...common,content:raw.trim()}];
  return clauseRows(window.importFiles.parse(raw,'clause'),common);
 };
 function clauseRows(data,common){
  if(Object.hasOwn(data,'draftVersion'))throw Error('请通过“选择 TXT / JSON”恢复条款草稿。');
  const rows=Array.isArray(data)?data:data?.clauses??[data];
  if(!Array.isArray(rows)||rows.some(r=>!r||typeof r!=='object'||Array.isArray(r)))throw Error('JSON须为条款对象、数组或包含clauses数组的对象。');
  const samples={standard_id:'填写标准编号',standard_name:'填写标准名称',version:'填写版本',clause_number:'填写条款号',content:'粘贴完整条款原文'};
  return rows.map((row,index)=>{
   const pending=Object.keys(samples).filter(k=>row[k]?.trim?.()===samples[k]);
   if(pending.length)throw Error('第 '+(index+1)+' 条仍有模板示例文字，请替换或清空：'+pending.map(k=>samples[k]).join('、'));
   const merged={...common,...row};
   for(const k of fields)if(row[k]==='' && common[k])merged[k]=common[k];
   return merged;
  });
 };
 function common(){return Object.fromEntries(fields.map(name=>[name,name==='keywords'?$('clause-'+name).value.split(/[,，、\n]/).map(s=>s.trim()).filter(Boolean):$('clause-'+name).value.trim()]));}
 function snapshot(){return JSON.stringify({format:$('clause-format').value,raw:$('clause-input').value,common:common(),rules:newRules.read()});}
 function status(message,error=false){$('clause-status').textContent=message;$('clause-status').dataset.error=String(error);}
 function persist(){
  const warning=$('clause-storage-warning');
  try{sessionStorage.setItem(key,snapshot());warning.hidden=true;}
  catch(_){warning.hidden=false;}
 }
 $('clause-export-draft').onclick=()=>{
  const content=JSON.stringify({draftVersion:1,...JSON.parse(snapshot())});
  const url=URL.createObjectURL(new Blob([content],{type:'application/json'}));
  const link=document.createElement('a');
  link.href=url;link.download='local.clause-draft.json';link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
 };
 function invalidate(){epoch++;review=null;$('clause-publish').disabled=true;$('clause-review').innerHTML='';persist();}
 function freeze(value){busy=value;$('new-rules-panel').disabled=value;$('clause-preview').disabled=value;$('clause-publish').disabled=value||!review;}
 async function request(suffix='',body,cancelSignal){
  const timeout=AbortSignal.timeout(['/import','/edit/save','/decompose'].includes(suffix)?120000:30000);
  const signal=cancelSignal?AbortSignal.any([cancelSignal,timeout]):timeout;
  const response=await fetch(api+suffix,{signal,...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{cache:'no-store'})});
  const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'条款请求未完成');return data;
 }
 function rowsHtml(rows){return rows.map(r=>`<article class="card"><h3>${esc(r.standard_id)} · ${esc(r.version)} · ${esc(r.clause_number)}</h3><p>${esc(r.standard_name)}</p><pre>${esc(r.content)}</pre>${r.rules?.length?`<pre>${esc(formatRules(r.rules))}</pre>`:''}</article>`).join('');}
 const labels={standard_name:'标准名称',content:'条款正文',subject:'主体',action:'动作',condition:'条件',constraint:'约束',keywords:'关键词'};
 const editFields=Object.keys(labels);
 const ruleLabels={content:'规则原文',subject:'主体',action:'动作',condition:'条件',constraint:'约束'};
 function formatRules(rules=[]){
  return rules.map((rule,i)=>[String(i+1)+'. '+rule.content,...Object.keys(ruleLabels)
   .filter(k=>k!=='content'&&rule[k]).map(k=>ruleLabels[k]+'：'+rule[k])].join('\n')).join('\n\n');
 }
 function rulePanel(prefix,source,changed){
  const rows=$(prefix+'-rows'),notice=$(prefix+'-notice'),auto=$(prefix+'-auto');
  const cancel=$(prefix+'-stop');
  let rules=[],pending=null;
  cancel.onclick=stop;
  function release(){
   pending=null;auto.disabled=false;cancel.hidden=true;
  }
  function read(){return rules.map(rule=>({...rule}));}
  function render(){
   const base=prefix==='new-rules'?'clause-':'clause-edit-';
   const active=rules.length>0&&(prefix==='edit-rules'||$('clause-format').value==='text');
   for(const field of ['subject','action','condition','constraint']){
    const input=$(base+field);
    input.disabled=active;
    const label=input.closest?.('label');
    if(label)label.hidden=active;
   }
   rows.innerHTML=rules.map((rule,i)=>`<article class="card" data-index="${i}">
    <div class="section-head"><strong>规则 ${i+1}</strong><button type="button" data-remove>移除此规则</button></div>
    <label>规则原文<textarea rows="2" data-key="content">${esc(rule.content)}</textarea></label>
    <div class="form-grid">${Object.keys(ruleLabels).slice(1).map(k=>
      `<label>${ruleLabels[k]}<textarea rows="1" data-key="${k}">${esc(rule[k])}</textarea></label>`).join('')}</div>
    </article>`).join('');
   notice.textContent=rules.length?'请逐项核对。入库时采用下方规则中的主体、动作、条件和约束。':'';
   auto.textContent=rules.length?'重新分解':'自动分解';
  }
  function reset(items=[]){
   stop();
   rules=items.map(r=>({...r}));
   render();
  }
  rows.oninput=event=>{
   const key=event.target.dataset.key;
   if(!key)return;
   rules[event.target.closest('[data-index]').dataset.index][key]=event.target.value;
   stop();
   changed();
  };
  rows.onclick=event=>{
   if(!event.target.closest('[data-remove]'))return;
   rules.splice(Number(event.target.closest('[data-index]').dataset.index),1);
   reset(rules);changed();
  };
  $(prefix+'-add').onclick=()=>{
   const base=prefix==='new-rules'?'clause-':'clause-edit-';
   const seed=rules.length?{}:Object.fromEntries(Object.keys(ruleLabels).slice(1).map(k=>[k,$(base+k).value]));
   reset([...rules,{...seed,content:rules.length?'':source()}]);changed();
  };
  auto.onclick=async()=>{
   const content=source().trim();
   if(!content){notice.textContent='请先输入条款正文。';return;}
   if(rules.length&&!window.confirm('重新分解将替换当前规则草稿，是否继续？'))return;
   if(pending)return;
   const controller=new AbortController();
   pending=controller;cancel.hidden=false;auto.disabled=true;changed();
   notice.textContent='正在分解条款…';
   try{
    const data=await request('/decompose',{content},controller.signal);
    if(pending!==controller||content!==source().trim())return;
    if(data.status!=='draft')throw Error(data.errors?.[0]?.message||'分解未完成');
    release();reset(data.rules);changed();
   }catch(error){
    if(pending===controller)notice.textContent=error.message+' 可继续手动编辑。';
   }finally{if(pending===controller)release();}
  };
  function stop(){
   if(!pending)return;
   pending.abort();release();
   notice.textContent='本次分解已取消，保留原草稿。';
  }
  return {read,reset,stop,render};
 }
 const newRules=rulePanel('new-rules',()=>$('clause-input').value,invalidate);
 const editRules=rulePanel('edit-rules',()=>$('clause-edit-content').value,clearEditReview);
 labels.rules='分解规则';
 const display=value=>Array.isArray(value)?value.join('、'):value||'';
 let records=[],page=0,original=null,editReview=null,saving=false,loadSequence=0;
 function renderList(){
  const term=$('clause-search').value.trim().toLowerCase();
  const matches=records.map((row,index)=>({row,index})).reverse().filter(({row})=>
   [row.standard_id,row.standard_name,row.version,row.clause_number,row.content].some(v=>String(v||'').toLowerCase().includes(term)));
  const pages=Math.max(1,Math.ceil(matches.length/30));
  page=Math.min(page,pages-1);
  $('clause-count').textContent=`本地共 ${records.length} 条，匹配 ${matches.length} 条，第 ${page+1} / ${pages} 页。`;
  $('clause-prev').disabled=page===0;
  $('clause-next').disabled=page+1>=pages;
  $('clause-list').innerHTML=matches.slice(page*30,page*30+30).map(({row,index})=>
   `<article class="card"><h3>${esc(row.standard_id)} · ${esc(row.version)} · ${esc(row.clause_number)}</h3><p>${esc(row.standard_name)}</p><pre>${esc(row.content)}</pre><button data-edit-row="${index}">编辑条款</button></article>`).join('');
 }
 async function load(){
  const sequence=++loadSequence,data=await request();
  if(sequence===loadSequence){records=data.clauses||[];renderList();}
 }
 $('clause-search').oninput=()=>{page=0;renderList();};
 $('clause-prev').onclick=()=>{if(page>0)page--;renderList();};
 $('clause-next').onclick=()=>{page++;renderList();};
 const dialog=$('clause-editor');
 function clearEditReview(){
  editReview=null;$('clause-edit-save').disabled=true;
  $('clause-edit-diff').innerHTML='';$('clause-edit-status').textContent='';
 }
 function fillEditor(row){
  editRules.reset(row.rules);
  for(const key of editFields)$('clause-edit-'+key).value=display(row[key]);
 }
 $('clause-edit-fields').innerHTML=editFields.map(key=>
  `<label>${labels[key]}<textarea id="clause-edit-${key}" rows="${key==='content'?5:1}"></textarea></label>`).join('');
 $('clause-list').onclick=event=>{
  const button=event.target.closest('[data-edit-row]');
  if(!button)return;
  original=records[Number(button.dataset.editRow)];
  clearEditReview();fillEditor(original);
  $('clause-edit-id').textContent=[original.standard_id,original.version,original.clause_number].join(' · ');
  dialog.showModal();
 };
 $('clause-edit-fields').oninput=()=>{editRules.stop();clearEditReview();};
 dialog.onclose=()=>editRules.stop();
 $('clause-edit-cancel').onclick=()=>dialog.close();
 dialog.oncancel=event=>{if(saving)event.preventDefault();};
 function editDraft(){
  const row={...original,rules:editRules.read()};
  for(const key of editFields){
   if($('clause-edit-'+key).disabled)continue;
   const value=$('clause-edit-'+key).value.trim();
   row[key]=key==='keywords'?(value===display(original.keywords)?original.keywords:value.split(/[,，、\n]/).map(s=>s.trim()).filter(Boolean)):value;
  }
  return row;
 }
 const shown=(key,row)=>key==='rules'?formatRules(row.rules):display(row[key]);
 function diffHtml(keys,before,after){
  return keys.map(key=>`<article class="card"><strong>${labels[key]}</strong><p>原值</p><pre>${esc(shown(key,before)||'（空）')}</pre><p>修改后</p><pre>${esc(shown(key,after)||'（已清空）')}</pre></article>`).join('');
 }
 async function submitEdit(publish){
  if(saving||!original||publish&&!editReview)return;
  if($('edit-rules-auto').disabled){$('clause-edit-status').textContent='请等待条款分解完成。';return;}
  editRules.stop();
  const draft=editDraft(),payload={original,updated:draft};
  if(publish)payload.revision=editReview.revision;
  clearEditReview();
  saving=true;$('edit-rules-panel').disabled=true;
  for(const id of ['fields','preview','cancel'])$('clause-edit-'+id).disabled=true;
  try{
   const result=await request(publish?'/edit/save':'/edit/preview',payload);
   if(result.status==='conflict'){
    const latest=result.current;
    const keys=[...editFields,'rules'].filter(k=>JSON.stringify(latest[k])!==JSON.stringify(original[k]));
    $('clause-edit-status').textContent='本条款已在其他窗口修改。请核对下列变更后继续。';
    $('clause-edit-diff').innerHTML=diffHtml(keys,original,latest)+'<button id="clause-edit-merge">载入最新值并保留我的修改</button>';
    $('clause-edit-merge').onclick=()=>{
     const combined={...latest};
     for(const k of [...editFields,'rules'])if(JSON.stringify(original[k])!==JSON.stringify(draft[k]))combined[k]=draft[k];
     original=latest;fillEditor(combined);clearEditReview();
     $('clause-edit-status').textContent='请重新预览并核对修改。';
    };
   }else if(result.status===(publish?'published':'validated')){
    if(publish){
     ++loadSequence;
     const index=records.findIndex(row=>['standard_id','version','clause_number'].every(k=>row[k]===original[k]));
     if(index>=0)records[index]=result.updated;
     dialog.close();renderList();status('修改已保存，重新提问可使用。');
    }else{
     editReview=result;$('clause-edit-save').disabled=false;
     $('clause-edit-diff').innerHTML=diffHtml(result.changed,original,result.updated);
    }
   }else throw Error((result.errors||[]).map(e=>e.message).join('，')||'编辑未完成');
  }catch(error){$('clause-edit-status').textContent=error.message;}
  finally{saving=false;$('edit-rules-panel').disabled=false;for(const id of ['fields','preview','cancel'])$('clause-edit-'+id).disabled=false;}
 }
 $('clause-edit-preview').onclick=()=>submitEdit(false);
 $('clause-edit-save').onclick=()=>submitEdit(true);
 async function perform(publish){
  if(busy||publish&&!review)return;
  if($('new-rules-auto').disabled){status('请等待条款分解完成。');return;}
  newRules.stop();
  const current=snapshot(),sequence=epoch,previous=review;
  const confirmUpdates=publish&&previous.updates>0;
  if(confirmUpdates&&!window.confirm('确认按预览更新已有的 '+previous.updates+' 条条款？列出的新值将替换原值，未提供的字段保持不变。'))return;
  freeze(true);
  try{
   const parsed=JSON.parse(current),rows=publish?previous.rows:window.parseClauseImport(parsed.raw,parsed.format,parsed.common);
   if(!publish&&parsed.format==='text'&&parsed.rules.length)rows[0].rules=parsed.rules;
   if(publish&&previous.snapshot!==current)throw Error('条款输入已变化，请重新预览。');
   status(publish?'正在保存并更新条款索引…':'正在校验条款…');
   const data=await request(publish?'/import':'/preview',{clauses:rows,...(publish?{revision:previous.revision,confirm_updates:confirmUpdates}:{})});
   if(!publish&&(sequence!==epoch||snapshot()!==current))return;
   if(data.status==='conflicts'){
    $('clause-review').innerHTML=(data.conflicts||[]).map(c=>`<article class="card"><h3>内容冲突：${esc(c.standard_id)} · ${esc(c.version)} · ${esc(c.clause_number)}</h3><p>已有内容</p><pre>${esc(c.current)}</pre><p>本次内容</p><pre>${esc(c.incoming)}</pre></article>`).join('');
    throw Error('同版本同条款号内容不同，本批未保存。请核对版本或条款号后重新预览。');
   }
   if(data.status!== (publish?'published':'validated'))throw Error((data.errors||[]).map(e=>e.message).join('；')||'未收到明确的条款处理结果');
   if(publish){review=null;const receipt=`本批已处理：新增${data.added||0}条，更新${data.updates?.length||0}条，重复${data.unchanged||0}条。已保存在本地，新问答可使用。`;status(receipt);try{await load();}catch(error){status(receipt+' 列表刷新失败，可点击刷新列表重试；不要重复导入。');$('clause-review').innerHTML='<button type="button" id="clause-reload-list">刷新列表（不重复导入）</button>';$('clause-reload-list').onclick=async()=>{try{await load();status(receipt);$('clause-review').innerHTML='';}catch(e){status(receipt+' 列表仍未刷新：'+e.message);}};return;}
    if(sequence!==epoch||snapshot()!==current){status('条款已导入，新输入已保留；如需继续导入请重新预览。');return;}
    $('clause-review').innerHTML='<p>本批导入完成；原问答结果保持不变，重新提问时使用更新后的知识库。</p>';}
   else{
    const originals=parsed.format==='json'?window.parseClauseImport(parsed.raw,'json',{}):[];
    const names={...labels,standard_id:'标准编号',version:'版本',clause_number:'条款号'};
    const supplied=originals.map((row,index)=>{
     const used=fields.filter(k=>!Object.hasOwn(row,k)&&parsed.common[k].length);
     return used.length?'第'+(index+1)+'条：'+used.map(k=>names[k]+'（'+esc(display(parsed.common[k]))+'）').join('、'):'';
    }).filter(Boolean);
    const provenance=supplied.length?'<details><summary>使用表单公共信息补充了 '+supplied.length+' 条，点击核对</summary>'+supplied.map(line=>'<p>'+line+'</p>').join('')+'</details>':'';
    const updates=data.updates||[];
    const diff=updates.map(u=>`<h3>更新已有条款 · ${esc(u.current.standard_id)} · ${esc(u.current.version)} · ${esc(u.current.clause_number)}</h3>${diffHtml(u.changed,u.current,u.updated)}`).join('');
    review={rows,revision:data.revision,snapshot:current,updates:updates.length};$('clause-review').innerHTML=`<p>新增${data.added}条，更新${updates.length}条，重复${data.unchanged}条。${data.merged_count?`同批次归并了 ${data.merged_count} 条记录。`:""}关键词自动合并。分段一致时保留未填写的原有规则字段，重新分段时请核对整组规则。</p>${provenance}${diff}<div class="cards">${rowsHtml(data.clauses)}</div>`;status('预览完成，尚未写入本地文件。');}
  }catch(error){if(publish||sequence===epoch)status(error.message,true);review=null;}
  finally{freeze(false);}
 }
 for(const id of [...fields.map(f=>'clause-'+f),'clause-format','clause-input']){
  $(id).addEventListener('input',invalidate);$(id).addEventListener('change',invalidate);
 }
 function syncFormat(){
  newRules.stop();newRules.render();
  $('new-rules-panel').hidden=$('clause-format').value!=='text';
 }
 $('clause-format').onchange=syncFormat;
 $('clause-input').oninput=()=>newRules.stop();
 $('clause-preview').onclick=()=>perform(false);$('clause-publish').onclick=()=>perform(true);
 function chooseCommon(){
  const dialog=$('clause-file-choice');
  dialog.returnValue='cancel';
  return new Promise(resolve=>{
   dialog.onclose=()=>resolve(dialog.returnValue);
   dialog.showModal();
  });
 }
 function restoreDraft(saved){
  if(!saved||!['text','json'].includes(saved.format)||typeof saved.raw!=='string'||
     !saved.common||Array.isArray(saved.common)||!Array.isArray(saved.rules)||saved.rules.some(r=>!r||typeof r!=='object'||Array.isArray(r))||
     !Array.isArray(saved.common.keywords))throw Error('条款草稿格式无效');
  $('clause-format').value=saved.format;
  $('clause-input').value=saved.raw;
  for(const name of fields)$('clause-'+name).value=display(saved.common[name]);
  newRules.reset(saved.rules);
 }
 $('clause-file').onchange=async event=>{
  const file=event.target.files[0];event.target.value='';if(!file)return;
  if(!/\.(txt|json)$/i.test(file.name)){status('当前支持TXT正文和JSON条款文件。',true);return;}
  const json=/\.json$/i.test(file.name);
  const limit=2*1024*1024;
  // A rule draft can contain escaped JSON and separate editable rules in addition to the source.
  const draftLimit=32*1024*1024;
  if(file.size>(json?draftLimit:limit)){status('文件过大，请拆分后导入。',true);return;}
  newRules.stop();invalidate();const sequence=epoch;
  try{
   const {text,notice}=await window.importFiles.read(file);
   if(sequence!==epoch)return;
   const saved=json?window.importFiles.parse(text,'clause'):null;
   const backup=json&&Object.hasOwn(saved,'draftVersion');
   if(!backup&&file.size>limit)throw Error('文件超过2MB，请拆分后导入。');
   const hasCommon=Object.values(common()).some(v=>v.length);
   if(backup){
    if(saved.draftVersion!==1)throw Error('不支持的草稿版本');
    if(($('clause-input').value||hasCommon||newRules.read().length)&&!window.confirm('用备份中的条款草稿替换当前输入和规则？'))return;
    restoreDraft(saved);
   }else{
    if(json)clauseRows(saved,{});
    if(hasCommon){
     const choice=await chooseCommon();
     if(sequence!==epoch||!['clear','keep'].includes(choice))return;
     if(choice==='clear')for(const name of fields)$('clause-'+name).value='';
    }
    $('clause-format').value=/\.json$/i.test(file.name)?'json':'text';
    $('clause-input').value=text;newRules.reset();
   }
   syncFormat();invalidate();status(notice+(backup?'已恢复条款草稿，请重新预览。':'文件已载入，请补齐来源信息后预览。'));
  }catch(error){if(sequence===epoch)status('读取失败：'+error.message,true);}
 };
 $('clause-example').onclick=()=>{
  const example={clauses:[{standard_id:'',standard_name:'',version:'',clause_number:'',content:'',subject:'',keywords:[],action:'',condition:'',constraint:''}]};
  const url=URL.createObjectURL(new Blob([JSON.stringify(example,null,2)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download='clause-import-template.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
 };
 try{const saved=JSON.parse(sessionStorage.getItem(key)||'null');if(saved)restoreDraft(saved);}
 catch(_){$('clause-storage-warning').hidden=false;}
 syncFormat();
 load().catch(error=>status('无法读取本地条款：'+error.message,true));
})();
