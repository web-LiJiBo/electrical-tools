const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const code=fs.readFileSync('frontend/clause-import.js','utf8');
function fixture(){
 const nodes=new Map(),node=id=>{if(!nodes.has(id))nodes.set(id,{value:'',disabled:false,textContent:'',dataset:{},innerHTML:'',addEventListener(name,fn){this[name]=fn;}});return nodes.get(id);};
 node('clause-format').value='text';let previewResolve;
 const context={window:{},document:{getElementById:node,querySelectorAll:()=>[]},URLSearchParams,location:{search:''},AbortSignal,Blob,URL,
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
