const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const code=fs.readFileSync('frontend/import-files.js','utf8')+'\n'+fs.readFileSync('frontend/clause-import.js','utf8');
function fixture(){
 const nodes=new Map(),node=id=>{if(!nodes.has(id))nodes.set(id,{value:'',disabled:false,textContent:'',dataset:{},innerHTML:'',addEventListener(name,fn){this[name]=fn;}});return nodes.get(id);};
 node('clause-format').value='text';let previewResolve;
 const context={TextDecoder,window:{},document:{getElementById:node,querySelectorAll:()=>[]},URLSearchParams,location:{search:''},AbortSignal,AbortController,Blob,URL,setTimeout,
 sessionStorage:{getItem:()=>null,setItem(){}},fetch:async(url)=>url.endsWith('/preview')||url.endsWith('/import')||url.endsWith('/decompose')?new Promise(resolve=>previewResolve=resolve):{ok:true,json:async()=>({clauses:[]})}};
 vm.runInNewContext(code,context);return {context,node,resolve:value=>previewResolve({ok:true,json:async()=>value})};
}
test('successful import survives list failure and retry never imports twice',async()=>{
 const f=fixture();f.node('clause-input').value='原文';let pending=f.node('clause-preview').onclick();
 f.resolve({status:'validated',revision:'r',clauses:[],added:1,unchanged:0});await pending;
 pending=f.node('clause-publish').onclick();
 let reads=0;f.context.fetch=async()=>{reads++;if(reads===1)throw Error('list offline');return {ok:true,json:async()=>({clauses:[]})};};
 f.resolve({status:'published',added:1,unchanged:0});await pending;
 assert.match(f.node('clause-status').textContent,/已保存在本地.*列表刷新失败/);
 assert.equal(f.node('clause-status').dataset.error,'false');
 assert.equal(f.node('clause-publish').disabled,true);
 await f.node('clause-reload-list').onclick();assert.equal(reads,2);
 assert.match(f.node('clause-status').textContent,/已保存在本地/);
});
test('JSON single row, array and wrapper preserve explicit metadata and accept BOM',()=>{
 const f=fixture(),parse=f.context.window.parseClauseImport;
 for(const value of [{content:'正文'},[{content:'正文'}],{clauses:[{content:'正文'}]}]){
  const rows=parse('\uFEFF'+JSON.stringify(value),'json',{standard_id:'LOCAL',version:'2026',clause_number:'1'});
  assert.equal(rows[0].standard_id,'LOCAL');assert.equal(rows[0].content,'正文');
 }
 assert.equal(parse('多段\n\n原文','text',{})[0].content,'多段\n\n原文');
});
test('edited input cannot publish an old preview returned later',async()=>{
 const f=fixture();f.node('clause-input').value='原文';const pending=f.node('clause-preview').onclick();
 f.node('clause-input').value='新原文';f.node('clause-input').input();
 f.resolve({status:'validated',revision:'old',clauses:[{content:'原文'}],added:1,unchanged:0});await pending;
 assert.equal(f.node('clause-publish').disabled,true);assert.doesNotMatch(f.node('clause-review').innerHTML,/原文/);
});

test('editing while importing never hides a failed publication',async()=>{
 const f=fixture();f.node('clause-input').value='原文';let pending=f.node('clause-preview').onclick();
 f.resolve({status:'validated',revision:'old',clauses:[],added:1,unchanged:0});await pending;
 pending=f.node('clause-publish').onclick();f.node('clause-input').value='新输入';f.node('clause-input').input();
 f.resolve({status:'invalid',errors:[{message:'磁盘保存失败'}]});await pending;
 assert.match(f.node('clause-status').textContent,/磁盘保存失败/);assert.equal(f.node('clause-input').value,'新输入');
});

test('search reaches earlier pages and cancelling an edit does not save',async()=>{
 const f=fixture(),rows=Array.from({length:31},(_,i)=>({standard_id:'TEST',version:'1',clause_number:String(i),content:'正文'+i}));
 f.context.fetch=async url=>({ok:true,json:async()=>url.endsWith('/preview')?{status:'validated',revision:'1',clauses:rows}:url.endsWith('/import')?{status:'published',added:31}:{clauses:rows}});
 await f.node('clause-preview').onclick();await f.node('clause-publish').onclick();
 assert.doesNotMatch(f.node('clause-list').innerHTML,/正文0</);
 f.node('clause-next').onclick();assert.match(f.node('clause-list').innerHTML,/正文0</);
 f.node('clause-search').value='正文0';f.node('clause-search').oninput();
 assert.match(f.node('clause-count').textContent,/匹配 1 条/);
 f.node('clause-editor').showModal=()=>{};let closed=false;f.node('clause-editor').close=()=>{closed=true;};
 f.node('clause-list').onclick({target:{closest:()=>({dataset:{editRow:'0'}})}});
 f.node('clause-edit-content').value='修改';f.node('clause-edit-cancel').onclick();
 assert.equal(closed,true);assert.match(f.node('clause-list').innerHTML,/正文0</);
});

test('new source discards a late rule draft, and editing a rule invalidates the preview',async()=>{
 const f=fixture(),input=f.node('clause-input'),auto=f.node('new-rules-auto');
 input.value='原正文';
 const pending=auto.onclick();
 input.value='新正文';input.oninput();
 f.resolve({status:'draft',rules:[{content:'原正文'}]});await pending;
 assert.doesNotMatch(f.node('new-rules-rows').innerHTML,/原正文/);
 const current=auto.onclick();
 f.resolve({status:'draft',rules:[{content:'新正文',action:'检查'}]});await current;
 assert.match(f.node('new-rules-rows').innerHTML,/检查/);
 const preview=f.node('clause-preview').onclick();
 f.resolve({status:'validated',revision:'r',clauses:[],added:1});await preview;
 assert.equal(f.node('clause-publish').disabled,false);
 f.node('new-rules-rows').oninput({target:{dataset:{key:'action'},value:'复核',closest:()=>({dataset:{index:0}})}});
 assert.equal(f.node('clause-publish').disabled,true);
});


test('rule fields use one editor and preserve existing values when splitting manually',()=>{
 const f=fixture(); f.node('clause-input').value='检查滤网';f.node('clause-action').value='检查';
 f.node('new-rules-add').onclick();
 assert.equal(f.node('clause-action').disabled,true);
 assert.match(f.node('new-rules-rows').innerHTML,/>检查<\/textarea>/);
});
test('supplement preview shows both values and cancelling leaves review available',async()=>{
 const f=fixture();f.node('clause-input').value='原文';
 const pending=f.node('clause-preview').onclick();
 f.resolve({status:'validated',revision:'r',clauses:[],added:0,unchanged:0,updates:[{
 current:{keywords:['旧关键词']},updated:{keywords:['新关键词']},changed:['keywords']}]});await pending;
 assert.match(f.node('clause-review').innerHTML,/旧关键词.*新关键词/);
 f.context.window.confirm=()=>false;
 await f.node('clause-publish').onclick();
 assert.equal(f.node('clause-publish').disabled,false);
});

function loadFile(f,name,text){
 return f.node('clause-file').onchange({target:{files:[{name,size:text.length,arrayBuffer:async()=>Buffer.from(text)}]}});
}
test('file replacement explicitly clears, keeps or cancels common values',async()=>{
 for(const choice of ['clear','keep','cancel']){
  const f=fixture(),n=f.node,dialog=n('clause-file-choice');
  n('clause-standard_id').value='OLD';
  n('clause-version').value='2025';
  n('clause-keywords').value='旧关键词';
  n('clause-input').value='原正文';
  dialog.showModal=()=>{dialog.returnValue=choice;dialog.onclose()};
  await loadFile(f,'new.json','[{"content":"新正文","version":"2026"}]');
  if(choice==='cancel'){assert.equal(n('clause-input').value,'原正文');continue;}
  let row;
  f.context.fetch=async(url,options)=>{
   row=JSON.parse(options.body).clauses[0];
   return {ok:true,json:async()=>({status:'validated',clauses:[row],added:1})};
  };
  await n('clause-preview').onclick();
  assert.equal(row.version,'2026');
  assert.equal(row.standard_id,choice==='keep'?'OLD':'');
  assert.equal(row.keywords.length,choice==='keep'?1:0);
  assert.equal(n('clause-review').innerHTML.includes('标准编号（OLD）'),choice==='keep');
 }
});

test('cancel releases both rule editors and stale completions cannot unlock a new run',async()=>{
 for(const prefix of ['new-rules','edit-rules']){
  const f=fixture(),n=f.node,auto=n(prefix+'-auto'),requests=[];
  n(prefix==='new-rules'?'clause-input':'clause-edit-content').value='条款';
  f.context.fetch=async(url,opts)=>new Promise(resolve=>requests.push({signal:opts.signal,
   finish:value=>resolve({ok:true,json:async()=>({status:'draft',rules:[{content:value}]})})}));
  const old=auto.onclick();
  n(prefix+'-stop').onclick();
  assert.ok(requests[0].signal.aborted);
  assert.equal(auto.disabled,false);
  const next=auto.onclick();
  requests[0].finish('旧响应');await old;
  assert.equal(auto.disabled,true);
  requests[1].finish('新响应');await next;
  assert.match(n(prefix+'-rows').innerHTML,/新响应/);
  assert.doesNotMatch(n(prefix+'-rows').innerHTML,/旧响应/);
  assert.equal(auto.disabled,false);
 }
});

test('storage failure keeps a recoverable backup of current fields and rules',async()=>{
 const f=fixture(),n=f.node;
 f.context.sessionStorage.setItem=()=>{throw Error('quota')};
 n('clause-input').value='新原文';n('clause-version').value='2026';
 n('new-rules-add').onclick();
 assert.equal(n('clause-storage-warning').hidden,false);
 let blob;
 const link={click(){}};
 f.context.document.createElement=()=>link;
 f.context.URL={createObjectURL:b=>{blob=b;return 'url'},revokeObjectURL(){}};
 f.context.setTimeout=fn=>fn();
 n('clause-export-draft').onclick();
 const next=fixture();
 await loadFile(next,link.download,await blob.text());
 assert.equal(next.node('clause-version').value,'2026');
 assert.equal(next.node('clause-input').value,'新原文');
 assert.match(next.node('new-rules-rows').innerHTML,/新原文/);
 assert.equal(next.node('clause-publish').disabled,true);
 assert.equal(next.node('clause-storage-warning').hidden,true);
});

test('Chinese text encodings load without replacement characters and a broken file preserves input',async()=>{
 const f=fixture(),n=f.node;
 for(const bytes of [Buffer.from('\uFEFF设备检查'),Buffer.from('\uFEFF设备检查','utf16le'),Buffer.from('c9e8b1b8bcecb2e9','hex')]){
  await loadFile(f,'说明.txt',bytes);
  assert.equal(n('clause-input').value,'设备检查');
 }
 assert.match(n('clause-status').textContent,/GBK/);
 await loadFile(f,'损坏.txt',Buffer.from([255]));
 assert.match(n('clause-status').textContent,/编码/);
 assert.equal(n('clause-input').value,'设备检查');
});

test('renamed clause draft restores fields and rules while an ordinary JSON file with a draft name stays an import',async()=>{
 const f=fixture(),n=f.node;
 const draft={draftVersion:1,format:'text',raw:'正文',common:{standard_id:'TEST',keywords:['核对']},rules:[{content:'测试规则'}]};
 await loadFile(f,'工作备份.json',JSON.stringify(draft));
 assert.equal(n('clause-standard_id').value,'TEST');
 assert.equal(n('clause-input').value,'正文');
 assert.match(n('new-rules-rows').innerHTML,/测试规则/);
 assert.equal(n('clause-publish').disabled,true);
 const other=fixture();
 await loadFile(other,'local.clause-draft.json','{"content":"普通条款"}');
 assert.equal(other.node('clause-format').value,'json');
});
test('wrong files and invalid drafts cannot replace clause text',async()=>{
 const f=fixture(),n=f.node;
 f.context.window.confirm=()=>true;
 n('clause-input').value='原文';
 for(const data of [{format:'electrical-tools.local.v1',state:{},clauses:[]},{devices:[]},{draftVersion:1,raw:'错',format:'text'}]){
  await loadFile(f,'来源.json',JSON.stringify(data));
  assert.equal(n('clause-input').value,'原文');
  assert.equal(n('clause-status').dataset.error,'true');
 }
});
test('legacy sample values are identified exactly, blank template fields can use common sources',()=>{
 const parse=fixture().context.window.parseClauseImport;
 assert.throws(()=>parse('{"content":"粘贴完整条款原文"}','json',{}),/第 1 条/);
 const row=parse('{"standard_id":"","content":"应填写标准编号。"}','json',{standard_id:'TEST'})[0];
 assert.equal(row.standard_id,'TEST');
 assert.equal(row.content,'应填写标准编号。');
});
