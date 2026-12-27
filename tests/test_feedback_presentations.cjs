const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
function helper(file,name){assert.equal(fs.existsSync(file),true,'缺少反馈展示模块');const ctx={};vm.createContext(ctx);vm.runInContext(fs.readFileSync(file,'utf8'),ctx);return ctx[name];}
test('configuration diff identifies one field and preserves zero false null and missing',()=>{
 const ui=helper('frontend/configuration-feedback.js','configurationFeedback');
 const a={fields:[{key:'power',unit:'kW',value:0}],enabled:false,empty:null},b={fields:[{key:'power',unit:'MW',value:0}],enabled:true};
 const rows=ui.diff(a,b);assert.equal(rows.length,3);assert.deepEqual(Array.from(rows[0].path),['fields','power','unit']);
 const html=ui.diffMarkup(a,b);assert.match(html,/kW/);assert.match(html,/MW/);assert.match(html,/否/);assert.match(html,/空值/);assert.match(html,/未提供/);
});
test('unchanged object field order does not invent configuration conflicts',()=>{
 const ui=helper('frontend/configuration-feedback.js','configurationFeedback');assert.equal(ui.diff({a:0,b:false},{b:false,a:0}).length,0);
});
test('configuration errors escape values and only enable known location targets',()=>{
 const ui=helper('frontend/configuration-feedback.js','configurationFeedback');
 const html=ui.errorsMarkup([{message:'错误<script>',device_id:'SIM-A',path:['bindings',0,'wire','command','unit'],current:'MW',expected:'kW'}]);
 assert.match(html,/错误&lt;script&gt;/);assert.match(html,/工程单位/);assert.match(html,/data-locate-error="0"/);
 assert.doesNotMatch(ui.errorsMarkup([{message:'文件无效'}]),/data-locate-error/);
});
test('missing target guidance does not imply a missing device action or initial state',()=>{
 const ui=helper('frontend/instruction-feedback.js','instructionFeedback');
 const d={intent_classification:{intent:'instruction'},advice:{generation_issues:[{device_id:'SIM-A',action:'set',reason_code:'parameter_unresolved',reason:'请补充目标功率，单位kW'}]}};
 const rows=ui.rows(d);assert.equal(rows.length,1);assert.equal(rows[0].category,'parameter');
 const html=ui.detailsMarkup(rows);assert.match(html,/业务参数/);assert.doesNotMatch(html,/设备未保存|补齐初始状态|新增动作/);
});
test('independent generated and blocked items retain their own actual outcomes',()=>{
 const ui=helper('frontend/instruction-feedback.js','instructionFeedback');
 const d={simulation_batch:{items:[{device_id:'A',action:'start',preview:{status:'generated',simulation_execution_allowed:true}},
 {device_id:'B',action:'set',parameter_error:'缺少目标',preview:{status:'blocked',reason_code:'parameter_unresolved',explanation:'缺少目标'}}]}};
 const rows=ui.rows(d);assert.deepEqual(Array.from(rows,r=>r.status),['generated','blocked']);assert.match(ui.detailsMarkup(rows),/尚未执行/);
});
test('source refusal retains the original reason and never recommends a direct-route bypass',()=>{
 const ui=helper('frontend/instruction-feedback.js','instructionFeedback');
 const rows=ui.rows({advice:{generation_issues:[{device_id:'A',action:'start',reason_code:'source_not_supporting',reason:'所引条款不支持启动'}]}});
 assert.equal(rows[0].reason,'所引条款不支持启动');assert.equal(rows[0].category,'source');assert.doesNotMatch(ui.detailsMarkup(rows),/直接生成|补充动作|修改条款/);
});
test('sequential unexposed future steps remain waiting and are not diagnosed as missing configuration',()=>{
 const ui=helper('frontend/instruction-feedback.js','instructionFeedback');
 const rows=ui.rows({simulation_plan:{status:'active',next_step:1,steps:[{device_id:'A',action:'start',preview:{status:'generated'}},{device_id:'B',action:'start'}]}});
 assert.equal(rows[1].status,'waiting');assert.doesNotMatch(ui.detailsMarkup([rows[1]]),/缺少|补充/);
});
test('ambiguous checks and arbitrary missing fields are not guessed as state or wire failures',()=>{
 const ui=helper('frontend/instruction-feedback.js','instructionFeedback');
 const rows=ui.rows({simulation_preview:{status:'blocked',reason_code:'device_conditions_not_met',explanation:'动作参数无效',candidate:{missing_fields:['power_kw']}}});
 assert.equal(rows[0].category,'unknown');assert.doesNotMatch(ui.detailsMarkup(rows),/联锁条件|通信、写入/);
});
test('field list reordering is visible without pairing different fields by position',()=>{
 const ui=helper('frontend/configuration-feedback.js','configurationFeedback');
 const rows=ui.diff({fields:[{key:'a',unit:'kW'},{key:'b',unit:'V'}]},{fields:[{key:'b',unit:'V'},{key:'a',unit:'kW'}]});
 assert.equal(rows.length,1);assert.equal(rows[0].path.at(-1),'排列顺序');
});
test('specific failure metadata enriches one generic blocked row without duplicating it',()=>{
 const ui=helper('frontend/instruction-feedback.js','instructionFeedback');
 const rows=ui.rows({simulation_batch:{items:[{device_id:'A',action:'set',preview:{status:'blocked'}}]},advice:{generation_issues:[{device_id:'A',action:'set',reason_code:'parameter_unresolved',reason:'缺少目标功率'}]}});
 assert.equal(rows.length,1);assert.equal(rows[0].category,'parameter');assert.equal(rows[0].reason,'缺少目标功率');
});
test('unknown execution feedback is not relabeled as an unexecuted generated preview',()=>{
 const ui=helper('frontend/instruction-feedback.js','instructionFeedback');
 const rows=ui.rows({simulation_preview:{status:'generated'},simulation_execution:{status:'unknown'}});
 assert.equal(rows[0].status,'unknown');
});
test('a plan with an unknown current execution preserves earlier successful steps',()=>{
 const ui=helper('frontend/instruction-feedback.js','instructionFeedback');
 const rows=ui.rows({simulation_plan:{status:'active',next_step:2,execution_unknown:true,steps:[{device_id:'A',action:'start',preview:{status:'generated'},execution:{status:'succeeded'}},{device_id:'B',action:'start',preview:{status:'generated'},execution:{status:'unknown'}},{device_id:'C',action:'start'}]}});
 assert.deepEqual(Array.from(rows,r=>r.status),['executed','unknown','waiting']);
});
test('the current unpreviewed step offers preview instead of claiming generation failed',()=>{
 const ui=helper('frontend/instruction-feedback.js','instructionFeedback');
 const rows=ui.rows({simulation_plan:{status:'active',next_step:2,steps:[{device_id:'A',action:'start',execution:{status:'succeeded'}},{device_id:'B',action:'start',preview:null,execution:null}]}});
 assert.equal(rows[1].status,'awaiting_preview');assert.match(ui.detailsMarkup([rows[1]]),/预览本步/);assert.equal(ui.summaryMarkup(rows),'');
});
test('a generic unsupported proposal does not invent a clause refusal',()=>{
 const ui=helper('frontend/instruction-feedback.js','instructionFeedback');
 const rows=ui.rows({advice:{generation_issues:[{device_id:'A',action:'start',reason_code:'no_supported_proposal',reason:'本次尚未形成通过校验的操作草案；不代表目录一定缺少动作或条款。'}]}});
 assert.equal(rows[0].category,'unknown');assert.doesNotMatch(ui.detailsMarkup(rows),/依据未通过/);
});

test('instruction basis uses only the selected preview and preserves source qualifiers and zero', () => {
  const ui = helper('frontend/instruction-feedback.js', 'instructionFeedback');
  const row = {
    display_name: '演示设备', action_name: '分闸',
    preview: {
      status: 'generated',
      analysis_evidence: [{rule_id:'A', source_text:'辅助设备（如有）应分闸。', quote:'辅助设备应分闸。'}],
      candidate: {target:'SIM-A', protocol:'Modbus', payload:{
        requested_action:'trip', engineering_value:false, slave_id:1, function_code:5, address:0
      }}
    }
  };
  const data = {advice:{instructions:[
    {device_id:'SIM-B', action:'trip', rule_ids:['A'], support:{reason:'其他设备'}},
    {device_id:'SIM-A', action:'trip', rule_ids:['A'], support:{reason:'对应动作',quotes:[{rule_id:'A',quote:'辅助设备应分闸。'}]}}
  ]}};
  const html = ui.basisMarkup(data,row);
  assert.match(html,/（如有）/);
  assert.match(html,/对应动作/);
  assert.doesNotMatch(html,/其他设备/);
  assert.match(html,/写入目标<\/dt><dd>0/);
  assert.match(html,/地址 0/);
  row.preview.analysis_evidence=[];
  assert.doesNotMatch(ui.basisMarkup(data,row),/对应动作|条款原文/);
  row.preview.status='blocked';
  assert.equal(ui.basisMarkup(data,row),'');
});

test('a failed precondition keeps its unit-bearing reason once and gives a relevant next step',()=>{
 const ui=helper('frontend/instruction-feedback.js','instructionFeedback');
 const reason='支路电流当前为 20 A，要求至少为 100 A';
 const rows=ui.rows({simulation_preview:{status:'blocked',explanation:reason,candidate:{precondition_trace:[{status:'fail',message:'条件不满足'}]}}});
 assert.equal(rows[0].category,'condition');
 assert.match(ui.detailsMarkup(rows),/100 A/);
 assert.doesNotMatch(ui.detailsMarkup(rows,reason),/100 A|没有足够信息/);
});
