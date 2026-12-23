const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('frontend/customization.js','utf8').replace(/\}\)\(\);\s*$/,
 'window.review={save(s){state=s;dirty=true;persist();},seedLibrary(v){library=v;},allDevices,seedDevices(rows){publishedDevices=new Set(rows.filter(r=>r.readonly===false).map(r=>r.device_id));options={actions:{},device_types:{},scenarios:{}};catalog=rows;},removeDevice,allInstructions,read:()=>state,rememberRelations,setBindings,compatible,fieldUsageMarkup,removeInstruction:typeof removeInstruction==="function"?removeInstruction:undefined};})();');
function tab(local=new Map(),session=new Map(),confirm=()=>true){
 const nodes=new Map(),node=id=>{if(!nodes.has(id))nodes.set(id,{value:'',dataset:{},after(){},replaceChildren(){}});return nodes.get(id);};
 const storage=map=>({getItem:k=>map.get(k)||null,setItem:(k,v)=>map.set(k,v),removeItem:k=>map.delete(k)});
 const ctx={window:{confirm},document:{getElementById:node,querySelectorAll:()=>[],createElement:()=>({})},structuredClone,URL,URLSearchParams,
 location:{search:'',href:'http://localhost/customization.html'},history:{replaceState(){}},AbortSignal,localStorage:storage(local),sessionStorage:storage(session),fetch:()=>new Promise(()=>{})};
 vm.runInNewContext(source,ctx);return ctx.window.review;
}
const draft=id=>({devices:[],instructions:[{instruction_id:id,display_name:id}],bindings:[]});

for(const [key,value] of [['section','state'],['type','integer'],['unit','MW']]){
 test('field usage and association agree about '+key+' conflicts',()=>{
  const a=tab(),declared={key:'permission',label:'控制许可',section:'runtime_facts',type:'boolean',unit:'',value:true};
  const i={device_type:'cooling_fan',display_name:'启动',fields:[declared],action:{result_field:'permission',conditions:[{field:'permission',operator:'==',value:true}]}};
  const fields=[{...declared,[key]:value}],reason=a.compatible({device_type:'cooling_fan',fields},i);
  assert.equal(reason,'字段定义冲突：控制许可');
  const markup=a.fieldUsageMarkup(fields,i,false);
  assert.ok(markup.includes(reason));
  assert.doesNotMatch(markup,/与模板默认值相同/);
  assert.match(markup,/已填写.*不符合/);
  const repaired=a.fieldUsageMarkup([declared],i,false);
  assert.doesNotMatch(repaired,/字段定义冲突/);
  assert.match(repaired,/与模板默认值相同.*控制许可/);
 });
}
test('field checklist distinguishes requirements, effects, unused fields, defaults and incomplete wires',()=>{
 const fields=[{key:'output',label:'有功出力',type:'number',unit:'MW',value:100},
   {key:'limit',label:'功率上限<script>',type:'number',unit:'MW',value:150}];
 const item={display_name:'有功调整',fields:[fields[0],{key:'permission',label:'控制许可',type:'boolean',unit:'',value:true}],
   action:{result_field:'output',conditions:[{field:'permission',operator:'==',value:true}]}};
 const markup=tab().fieldUsageMarkup(fields,item,false);
 assert.match(markup,/必填状态字段.*缺少：控制许可/);
 assert.match(markup,/参与前置条件.*控制许可 == 是/);
 assert.match(markup,/动作更新字段.*有功出力/);
 assert.match(markup,/未被该动作使用.*功率上限&lt;script&gt;/);
 assert.match(markup,/与模板默认值相同.*有功出力 100 MW/);
 assert.match(markup,/尚未配置模拟写入和读回报文/);
 const filled=tab().fieldUsageMarkup([...fields,{...item.fields[1],value:false}],item,true);
 assert.doesNotMatch(filled,/缺少：控制许可|默认值相同[^<]*控制许可|尚未配置/);
 assert.match(filled,/已填写模拟写入和读回报文/);
});
test('two local windows preserve separate drafts through refresh',()=>{
 const local=new Map(),sa=new Map(),sb=new Map();const a=tab(local,sa),b=tab(local,sb);a.save(draft('A'));b.save(draft('B'));
 assert.equal(JSON.parse(sa.get('electrical-customization-8000')).state.instructions[0].instruction_id,'A');
 assert.equal(JSON.parse(sb.get('electrical-customization-8000')).state.instructions[0].instruction_id,'B');
});
test('unlinking temporarily keeps the template for reuse',()=>{
 const a=tab();a.save({devices:[],instructions:[{instruction_id:'I',display_name:'启动'}],bindings:[{device_id:'D',instruction_id:'I',wire:{}}]});
 a.setBindings('device_id','D',new Set());assert.equal(a.read().instructions.length,1);assert.equal(a.read().bindings.length,0);
});
test('declining removal keeps the original associations and instruction',()=>{
 const a=tab(new Map(),new Map(),()=>false);a.save({devices:[],instructions:[{instruction_id:'I',display_name:'启动'}],bindings:[{device_id:'D',instruction_id:'I',wire:{}}]});
 a.removeInstruction('I');assert.equal(a.read().instructions.length,1);assert.equal(a.read().bindings.length,1);
});
test('delete an unbound draft instruction without changing other entries',()=>{
 const a=tab();const d=draft('I');d.instructions.push({instruction_id:'OTHER',display_name:'Other'});a.save(d);a.removeInstruction('I');
 assert.equal(a.read().instructions.length,1);assert.equal(a.read().instructions[0].instruction_id,'OTHER');
});

test('deleted custom instructions cannot reappear from the published library',()=>{
 const a=tab(),d=draft('I');a.save(d);a.seedLibrary([{instruction_id:'I',display_name:'I'},{instruction_id:'PRESET:D:start',readonly:true}]);
 a.removeInstruction('I');assert.equal(a.allInstructions().length,1);assert.equal(a.allInstructions()[0].instruction_id,'PRESET:D:start');
});

test('the old shared local draft is migrated once without overwriting another window',()=>{
 const content=JSON.stringify({state:draft('LEGACY'),dirty:true}),local=new Map([['electrical-customization-8000',content]]),session=new Map();
 tab(local,session);assert.equal(session.get('electrical-customization-8000'),content);assert.equal(local.has('electrical-customization-8000'),false);
});

test('removing a draft instruction preserves the device for rebinding',()=>{
 const a=tab();a.save({devices:[{device_id:'D',display_name:'设备D'}],instructions:[{instruction_id:'I',display_name:'启动'}],bindings:[{device_id:'D',instruction_id:'I',wire:{}}]});
 a.removeInstruction('I');assert.equal(a.read().bindings.length,0);assert.equal(a.read().devices.length,1);
});


test('instruction editor permits temporary unlinking',()=>{
 const a=tab(),d={devices:[{device_id:'D',display_name:'一号柜'}],instructions:[],bindings:[{device_id:'D',instruction_id:'I',wire:{}}]};
 a.save(d);
 a.setBindings('instruction_id','I',new Set());assert.equal(a.read().bindings.length,0);
 a.setBindings('instruction_id','I',new Set(['D']),new Map([['D',{}]]));
 assert.equal(a.read().bindings.length,1);
});
test('removing a draft keeps preset devices and shared instructions',()=>{
 const a=tab(),d={devices:[{device_id:'D'},{device_id:'P'}],instructions:[{instruction_id:'I'},{instruction_id:'J'}],
 bindings:[{device_id:'D',instruction_id:'I'},{device_id:'D',instruction_id:'J'},{device_id:'P',instruction_id:'I'}]};
 a.save(d);a.seedDevices([{device_id:'P'}]);
 assert.throws(()=>a.removeDevice('P'),/预置设备/);
 a.removeDevice('D');
 assert.deepEqual(a.read().devices,[{device_id:'P'}]);
 assert.deepEqual(a.read().instructions,[{instruction_id:'I'}]);
 assert.equal(a.read().bindings.length,1);
});

test('retired custom devices are not resurrected from the old catalog',()=>{
 const a=tab(),device={device_id:'D',readonly:false};
 a.seedDevices([device,{device_id:'P',readonly:true}]);
 a.save({devices:[device],instructions:[],bindings:[]});
 a.removeDevice('D');
 assert.equal(a.allDevices().length,1);
 assert.equal(a.allDevices()[0].device_id,'P');
});

test('switching back restores the last selection, including deliberate unlinks',()=>{
 const a=tab(),kind={value:'fan'},selected=new Set(['start','stop']),renders=[];
 a.rememberRelations(kind,selected,()=>renders.push([...selected]));
 selected.delete('start');
 kind.value='pump';kind.onchange();
 assert.equal(selected.size,0);
 selected.add('reset');
 kind.value='fan';kind.onchange();
 assert.deepEqual([...selected],['stop']);
 selected.clear();
 kind.value='pump';kind.onchange();
 kind.value='fan';kind.onchange();
 assert.deepEqual(renders,[[],['stop'],['reset'],[]]);
});
