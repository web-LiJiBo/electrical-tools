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

test('mixed answers use original spans, escape markup and keep the readout after a failed operation',()=>{
 const out={innerHTML:'',querySelectorAll:()=>[],insertAdjacentHTML(_,s){this.innerHTML+=s;}};
 const query={value:'查海缆周期，启动油泵<script>',addEventListener(){}};
 const data={decomposition:{operations:[{source_text:'启动油泵<script>',target_text:'油泵',action:'start'}]},
   query_results:[{source_query:'查海缆周期',query_kind:'device_status',requested_fields:['interval'],
     devices:[{display_name:'海缆',field_labels:{interval:'周期(s)'},runtime_facts:{interval:120,other:777}}]}],
   advice_output_review:{validation_error:'citations'}};
 const ctx={result:{data},render:()=>out.innerHTML='原回答',tab:'summary',esc:s=>String(s).replaceAll('<','&lt;'),
  displayFieldValue:String,displayActionName:()=>'启动',URLSearchParams,location:{search:''},
  document:{getElementById:id=>id==='output'?out:query}};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync('frontend/result-tasks.js','utf8'),ctx);
 ctx.render();
 assert.match(out.innerHTML,/共 2 个问题，已完成 1 个/);
 assert.match(out.innerHTML,/120 秒.*未生成指令.*条款引用/);
 assert.doesNotMatch(out.innerHTML,/<script>|777/);
 data.query_results=[];ctx.render();assert.equal(out.innerHTML,'原回答');
});

test('partial results bind a lone preview to the correct operation, even when last',()=>{
 const out={innerHTML:'',querySelectorAll:()=>[],insertAdjacentHTML(_,s){this.innerHTML+=s;}};
 const node={value:'启动甲，启动乙',addEventListener(){}};
 const data={decomposition:{operations:['甲','乙'].map(name=>({device_id:name,action:'start',target_text:name,source_text:'启动'+name}))},
  simulation_preview:{status:'generated',command_id:'1',expected_version:0,simulation_execution_allowed:true,
    candidate:{target:'乙',payload:{requested_action:'start'}}},
  advice:{unsupported_operations:[{device_id:'甲',action:'start',reason:'甲未获支持'}]},
  processing:{instruction_status:'generated',instruction_reason:'全局结果'}};
 const ctx={result:{data},render:()=>out.innerHTML='',tab:'summary',esc:String,displayActionName:()=>'启动',URLSearchParams,location:{search:''},
   document:{getElementById:id=>id==='output'?out:node}};
 vm.createContext(ctx);vm.runInContext(fs.readFileSync('frontend/result-tasks.js','utf8'),ctx);
 ctx.render();assert.match(out.innerHTML,/已完成 1 个.*未生成指令.*甲未获支持.*可预览.*启动乙/);
 assert.doesNotMatch(out.innerHTML,/全局结果/);
});
