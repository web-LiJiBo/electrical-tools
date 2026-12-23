const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
test('independent knowledge survives blocked operations; edited question marks old answer',async()=>{
 const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,{value:'',listeners:{},addEventListener(k,f){this.listeners[k]=f;},insertAdjacentHTML(_,s){this.innerHTML+=s;},innerHTML:''});return nodes.get(id);};
 get('query').value='原问题';get('run').onclick=async()=>{};
 const ctx={render:()=>get('output').innerHTML='操作阻止',result:{data:{query_results:[{query_kind:'knowledge',status:'answered',data:{answer:{text:'独立答案<script>'},selected_rule:{rule_id:'R',content:'独立原文'}},evidence:[]}]}},tab:'summary',esc:s=>String(s).replaceAll('<','&lt;'),document:{getElementById:get},URLSearchParams,location:{search:''}};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync('frontend/result-tasks.js','utf8'),ctx);
 await get('run').onclick();ctx.render();assert.match(get('output').innerHTML,/独立答案&lt;script>/);assert.doesNotMatch(get('output').innerHTML,/独立原文/);
 ctx.tab='matching';ctx.render();assert.match(get('output').innerHTML,/独立原文/);ctx.tab='summary';
 get('query').value='新问题';get('query').listeners.input();assert.match(get('output').innerHTML,/对应上一问题.*原问题/);
});

test('device readouts do not add empty task cards while independent outcomes remain visible',()=>{
 const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,{value:'',addEventListener(){},insertAdjacentHTML(_,s){this.innerHTML+=s;},innerHTML:''});return nodes.get(id);};
 get('run').onclick=async()=>{};
 const ctx={render:()=>get('output').innerHTML='直接回答：有功500kW，无功0kvar',result:{data:{query_results:[
  {query_kind:'device_status',devices:[{device_id:'SIM-A',state:{active_power_kw:500}}]},
  {query_kind:'knowledge',status:'uncertain',data:{answer:{text:'没有适用条款，需补充试验条件'}}},
  {query_kind:'device_state',status:'answered',data:{answer:{text:'独立状态答复'}}}
 ]}},tab:'summary',esc:s=>String(s??''),document:{getElementById:get},URLSearchParams,location:{search:''}};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync('frontend/result-tasks.js','utf8'),ctx);ctx.render();
 assert.match(get('output').innerHTML,/有功500kW，无功0kvar/);
 assert.doesNotMatch(get('output').innerHTML,/请查看本项结果与依据|本项状态：未提供/);
 assert.doesNotMatch(get('output').innerHTML,/独立标准答复|设备状态子任务|本项状态/);
 assert.match(get('output').innerHTML,/没有适用条款，需补充试验条件/);
 assert.match(get('output').innerHTML,/独立状态答复/);
 ctx.tab='decomposition';ctx.render();
 assert.match(get('output').innerHTML,/本项状态：需补充或核验/);
 assert.match(get('output').innerHTML,/2\. 设备状态子任务/);
 assert.match(get('output').innerHTML,/独立状态答复/);
});
