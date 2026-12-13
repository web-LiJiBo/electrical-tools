const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
test('independent knowledge survives blocked operations; edited question marks old answer',async()=>{
 const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,{value:'',listeners:{},addEventListener(k,f){this.listeners[k]=f;},insertAdjacentHTML(_,s){this.innerHTML+=s;},innerHTML:''});return nodes.get(id);};
 get('query').value='原问题';get('run').onclick=async()=>{};
 const ctx={render:()=>get('output').innerHTML='操作阻止',result:{data:{query_results:[{query_kind:'knowledge',status:'answered',data:{answer:{text:'独立答案<script>'},selected_rule:{rule_id:'R',content:'独立原文'}},evidence:[]}]}},tab:'summary',esc:s=>String(s).replaceAll('<','&lt;'),document:{getElementById:get},URLSearchParams,location:{search:''}};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync('frontend/result-tasks.js','utf8'),ctx);
 await get('run').onclick();ctx.render();assert.match(get('output').innerHTML,/独立答案&lt;script>/);assert.match(get('output').innerHTML,/独立原文/);
 get('query').value='新问题';get('query').listeners.input();assert.match(get('output').innerHTML,/对应上一问题.*原问题/);
});
