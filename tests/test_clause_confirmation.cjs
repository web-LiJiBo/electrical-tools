const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const load=(name,ctx)=>vm.runInNewContext(fs.readFileSync('frontend/'+name+'.js','utf8'),ctx);
const esc=s=>String(s).replaceAll('<','&lt;');

test('confirmation fills only; changing devices restores inputs and disables previous offer',async()=>{
  const nodes={};
  const get=id=>nodes[id]??={value:'',addEventListener(k,f){this[k]=f},
    dispatchEvent(e){this[e.type]()},focus(){},insertAdjacentHTML(_,s){this.innerHTML+=s}};
  const original='{"device_facts":{}}';
  get('params').value=original;
  let requests=0;
  const ctx={Event,URLSearchParams,location:{search:''},document:{getElementById:get},
    displayActionName:()=> '限功率',esc,tab:'summary',render(){get('output').innerHTML=''},
    result:{data:{advice:{target_suggestion:{parameter:'limit_mw',action:'limit_power',
      device_id:'SIM-A',value:0,unit:'MW',quote:'<原文>'}}}}};
  get('run').onclick=()=>{requests++;ctx.render()};
  load('result-tasks',ctx);
  await get('run').onclick();
  assert.match(get('output').innerHTML,/&lt;原文/);
  const click=get('use-clause-target').onclick;
  click();
  assert.equal(requests,1);
  assert.deepEqual(JSON.parse(get('params').value),{device_facts:{},action_parameters:{limit_mw:0}});
  assert.match(get('output').innerHTML,/data-stale-answer/);
  get('query').value='SIM-B';
  get('query').input();
  click();
  assert.equal(get('params').value,original);
});

test('known false and zero are not missing on this device; block remains',()=>{
  const ctx={esc};
  load('instruction-feedback',ctx);
  const items=['A','B'].map(device_id=>({device_id,missing_fields:['state.ready','state.power']}));
  const rows=ctx.instructionFeedback.rows({simulation_batch:{items},simulation_inputs:{applied:[
    {device_id:'A',field:'state.ready',value:false},{device_id:'A',field:'state.power',value:0}]}});
  assert.equal(rows[0].known.length,2);
  assert.equal(rows[0].missing.length,0);
  assert.equal(rows[0].status,'blocked');
  assert.equal(rows[1].missing.length,2);
  assert.match(ctx.instructionFeedback.detailsMarkup(rows),/无需重复填写/);
});

test('typing redraws the stale answer only once per submission',async()=>{
 const nodes={},get=id=>nodes[id]??={value:'',addEventListener(k,f){this[k]=f},insertAdjacentHTML(){}};
 let count=0;
 const ctx={URLSearchParams,location:{search:''},document:{getElementById:get},esc,
  tab:'summary',render(){count++},result:{data:{answer:{text:'原答'}}}};
 get('run').onclick=async()=>{};
 load('result-tasks',ctx);
 for(let round=1;round<=2;round++){
  await get('run').onclick();
  for(let i=0;i<30;i++){get('query').value+='问';get('query').input();}
  get('params').input();
  assert.equal(count,round);
 }
});
