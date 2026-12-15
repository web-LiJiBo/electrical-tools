/* Imported clauses are knowledge resources, not device/action bindings. */
(() => {
 const $=id=>document.getElementById(id),esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const port=new URLSearchParams(location.search).get('backend_port')==='8001'?'8001':'8000';
 const api='http://127.0.0.1:'+port+'/knowledge/local-clauses',key='electrical-local-clauses-draft:'+port;
 const fields=['standard_id','standard_name','version','clause_number','subject','keywords','action','condition','constraint'];
 let review=null,epoch=0,busy=false;
 window.parseClauseImport=(raw,format,common)=>{
  if(format==='text')return [{...common,content:raw.trim()}];
  const data=JSON.parse(raw.replace(/^\uFEFF/,'')),rows=Array.isArray(data)?data:data?.clauses??[data];
  if(!Array.isArray(rows)||rows.some(r=>!r||typeof r!=='object'||Array.isArray(r)))throw Error('JSON须为条款对象、数组或包含clauses数组的对象。');
  return rows.map(row=>({...common,...row}));
 };
 function common(){return Object.fromEntries(fields.map(name=>[name,name==='keywords'?$('clause-'+name).value.split(/[,，、\n]/).map(s=>s.trim()).filter(Boolean):$('clause-'+name).value.trim()]));}
 function snapshot(){return JSON.stringify({format:$('clause-format').value,raw:$('clause-input').value,common:common()});}
 function status(message,error=false){$('clause-status').textContent=message;$('clause-status').dataset.error=String(error);}
 function persist(){try{sessionStorage.setItem(key,snapshot());}catch(_){}}
 function invalidate(){epoch++;review=null;$('clause-publish').disabled=true;$('clause-review').innerHTML='';persist();}
 function freeze(value){busy=value;$('clause-preview').disabled=value;$('clause-publish').disabled=value||!review;}
 async function request(suffix='',body){
  const response=await fetch(api+suffix,{signal:AbortSignal.timeout((suffix==='/import'||suffix==='/edit/save')?120000:30000),...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{cache:'no-store'})});
  const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'条款请求未完成');return data;
 }
 function rowsHtml(rows){return rows.map(r=>`<article class="card"><h3>${esc(r.standard_id)} · ${esc(r.version)} · ${esc(r.clause_number)}</h3><p>${esc(r.standard_name)}</p><pre>${esc(r.content)}</pre></article>`).join('');}
 const labels={standard_name:'标准名称',content:'条款正文',subject:'主体',action:'动作',condition:'条件',constraint:'约束',keywords:'关键词'};
 const editFields=Object.keys(labels);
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
 $('clause-edit-fields').oninput=clearEditReview;
 $('clause-edit-cancel').onclick=()=>dialog.close();
 dialog.oncancel=event=>{if(saving)event.preventDefault();};
 function editDraft(){
  const row={...original};
  for(const key of editFields){
   const value=$('clause-edit-'+key).value.trim();
   row[key]=key==='keywords'?(value===display(original.keywords)?original.keywords:value.split(/[,，、\n]/).map(s=>s.trim()).filter(Boolean)):value;
  }
  return row;
 }
 function diffHtml(keys,before,after){
  return keys.map(key=>`<article class="card"><strong>${labels[key]}</strong><p>原值</p><pre>${esc(display(before[key])||'（空）')}</pre><p>修改后</p><pre>${esc(display(after[key])||'（已清空）')}</pre></article>`).join('');
 }
 async function submitEdit(publish){
  if(saving||!original||publish&&!editReview)return;
  const draft=editDraft(),payload={original,updated:draft};
  if(publish)payload.revision=editReview.revision;
  clearEditReview();
  saving=true;
  for(const id of ['fields','preview','cancel'])$('clause-edit-'+id).disabled=true;
  try{
   const result=await request(publish?'/edit/save':'/edit/preview',payload);
   if(result.status==='conflict'){
    const latest=result.current;
    const keys=editFields.filter(k=>JSON.stringify(latest[k])!==JSON.stringify(original[k]));
    $('clause-edit-status').textContent='本条款已在其他窗口修改。请核对下列变更后继续。';
    $('clause-edit-diff').innerHTML=diffHtml(keys,original,latest)+'<button id="clause-edit-merge">载入最新值并保留我的修改</button>';
    $('clause-edit-merge').onclick=()=>{
     const combined={...latest};
     for(const k of editFields)if(JSON.stringify(original[k])!==JSON.stringify(draft[k]))combined[k]=draft[k];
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
  finally{saving=false;for(const id of ['fields','preview','cancel'])$('clause-edit-'+id).disabled=false;}
 }
 $('clause-edit-preview').onclick=()=>submitEdit(false);
 $('clause-edit-save').onclick=()=>submitEdit(true);
 async function perform(publish){
  if(busy||publish&&!review)return;
  const current=snapshot(),sequence=epoch,previous=review;freeze(true);
  try{
   const parsed=JSON.parse(current),rows=publish?previous.rows:window.parseClauseImport(parsed.raw,parsed.format,parsed.common);
   if(publish&&previous.snapshot!==current)throw Error('条款输入已变化，请重新预览。');
   status(publish?'正在保存并更新条款索引…':'正在校验条款…');
   const data=await request(publish?'/import':'/preview',{clauses:rows,...(publish?{revision:previous.revision}:{})});
   if(!publish&&(sequence!==epoch||snapshot()!==current))return;
   if(data.status==='conflicts'){
    $('clause-review').innerHTML=(data.conflicts||[]).map(c=>`<article class="card"><h3>内容冲突：${esc(c.standard_id)} · ${esc(c.version)} · ${esc(c.clause_number)}</h3><p>已有内容</p><pre>${esc(c.current)}</pre><p>本次内容</p><pre>${esc(c.incoming)}</pre></article>`).join('');
    throw Error('同版本同条款号内容不同，本批未保存。请核对版本或条款号后重新预览。');
   }
   if(data.status!== (publish?'published':'validated'))throw Error((data.errors||[]).map(e=>e.message).join('；')||'未收到明确的条款处理结果');
   if(publish){review=null;const receipt=`本批已处理：新增${data.added||0}条，重复${data.unchanged||0}条。已保存在本地，新问答可使用。`;status(receipt);try{await load();}catch(error){status(receipt+' 列表刷新失败，可点击刷新列表重试；不要重复导入。');$('clause-review').innerHTML='<button type="button" id="clause-reload-list">刷新列表（不重复导入）</button>';$('clause-reload-list').onclick=async()=>{try{await load();status(receipt);$('clause-review').innerHTML='';}catch(e){status(receipt+' 列表仍未刷新：'+e.message);}};return;}
    if(sequence!==epoch||snapshot()!==current){status('条款已导入，新输入已保留；如需继续导入请重新预览。');return;}
    $('clause-review').innerHTML='<p>本批导入完成；原问答结果保持不变，重新提问时使用更新后的知识库。</p>';}
   else{review={rows,revision:data.revision,snapshot:current};$('clause-review').innerHTML=`<p>新增${data.added}条，重复${data.unchanged}条。核对原文后确认导入。</p><div class="cards">${rowsHtml(data.clauses)}</div>`;status('预览完成，尚未写入本地文件。');}
  }catch(error){if(publish||sequence===epoch)status(error.message,true);review=null;}
  finally{freeze(false);}
 }
 for(const id of [...fields.map(f=>'clause-'+f),'clause-format','clause-input']){
  $(id).addEventListener('input',invalidate);$(id).addEventListener('change',invalidate);
 }
 $('clause-preview').onclick=()=>perform(false);$('clause-publish').onclick=()=>perform(true);
 $('clause-file').onchange=async event=>{
  const file=event.target.files[0];event.target.value='';if(!file)return;invalidate();const sequence=epoch;
  if(!/\.(txt|json)$/i.test(file.name)){status('当前支持TXT正文和JSON条款文件。',true);return;}
  if(file.size>2*1024*1024){status('文件超过2MB，请拆分后导入。',true);return;}
  try{const text=await file.text();if(sequence!==epoch)return;$('clause-format').value=file.name.toLowerCase().endsWith('.json')?'json':'text';$('clause-input').value=text;invalidate();status('文件已载入，请补齐来源信息后预览。');}
  catch(error){status('读取失败：'+error.message,true);}
 };
 $('clause-example').onclick=()=>{
  const example={clauses:[{standard_id:'填写标准编号',standard_name:'填写标准名称',version:'填写版本',clause_number:'填写条款号',content:'粘贴完整条款原文',subject:'',keywords:[],action:'',condition:'',constraint:''}]};
  const url=URL.createObjectURL(new Blob([JSON.stringify(example,null,2)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download='clause-import-template.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
 };
 try{const saved=JSON.parse(sessionStorage.getItem(key)||'null');if(saved){$('clause-format').value=saved.format;$('clause-input').value=saved.raw;for(const f of fields)$('clause-'+f).value=f==='keywords'?(saved.common[f]||[]).join('、'):saved.common[f]||'';}}catch(_){}
 load().catch(error=>status('无法读取本地条款：'+error.message,true));
})();
