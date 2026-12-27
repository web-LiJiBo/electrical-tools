const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const context={window:{},structuredClone};vm.runInNewContext(fs.readFileSync('frontend/wire-editor.js','utf8'),context);
const preset=(protocol,action,dtype,unit)=>({action,device_id:'other',wire:{protocol,communication:{host:'foreign-endpoint',port:protocol==='Modbus'?502:102,profile_id:'foreign'},command:{host:'old-map-host',port:99,data_type:dtype,unit,address:44,domain_id:'old',item_id:'old',object_reference:'old',value_shape:'analogue'},feedback:{host:'old-map-host',port:99,data_type:dtype,unit,address:45,field:'state.old'}}});
const presets=[preset('IEC61850','adjust_active_power','float32','MW'),preset('IEC61850','start','bool',''),preset('Modbus','adjust_active_power','float32','MW')];
test('switch to IEC for start uses bool command and feedback, fresh endpoints and local result field',()=>{const w=context.window.buildWireDraft({device_id:'new'},{action:{action:'start',result_field:'running'},fields:[{key:'running',section:'state',type:'boolean',unit:''}]},'IEC61850',presets);assert.equal(w.command.data_type,'bool');assert.equal(w.feedback.data_type,'bool');assert.equal(w.command.value_shape,'primitive');assert.equal(w.command.unit,'');assert.equal(w.communication.host,'');assert.equal(w.command.domain_id,'');assert.equal(w.feedback.field,'state.running');});
test('numeric kW action never inherits MW and uses multi-register float encoding',()=>{const w=context.window.buildWireDraft({device_id:'new'},{action:{action:'adjust_active_power',result_field:'power'},fields:[{key:'power',section:'state',type:'number',unit:'kW'}]},'Modbus',presets);assert.equal(w.command.unit,'kW');assert.equal(w.feedback.unit,'kW');assert.equal(w.command.function_code,16);assert.equal(w.command.data_type,'float32');assert.equal(w.command.address,0);assert.equal(w.feedback.address,0);assert.equal(w.communication.host,'');});

test('draft exposes endpoint only in communication and removes foreign mapping endpoints',()=>{const w=context.window.buildWireDraft({device_id:'new'},{action:{action:'start',result_field:'running'},fields:[{key:'running',section:'state',type:'boolean',unit:''}]},'IEC61850',presets);for(const mapping of [w.command,w.feedback]){assert.equal(Object.hasOwn(mapping,'host'),false);assert.equal(Object.hasOwn(mapping,'port'),false);}assert.equal(Object.hasOwn(w.communication,'host'),true);assert.equal(Object.hasOwn(w.communication,'port'),true);});
test('opening a saved wire removes duplicate endpoints without dropping other scalars or mutating input',()=>{const nodes={'.dialog-body':{innerHTML:'',querySelector(){return {};},querySelectorAll(){return [];}},'[data-cancel]':{},form:{}};const dialog={querySelector:k=>nodes[k],addEventListener(){},showModal(){},close(){}};context.document={getElementById:()=>true,createElement:()=>dialog,body:{append(){}}};const initial=structuredClone(presets[0].wire);initial.command.custom_scalar='preserve';initial.communication.host='current-device';let saved;context.window.openWireEditor({device_id:'new',display_name:'Device'},{action:{action:'start'}},initial,wire=>saved=wire,presets);nodes.form.onsubmit({preventDefault(){}});assert.equal(saved.command.host,undefined);assert.equal(saved.feedback.host,undefined);assert.equal(saved.command.port,undefined);assert.equal(saved.feedback.port,undefined);assert.equal(saved.communication.host,'current-device');assert.equal(saved.command.custom_scalar,'preserve');assert.equal(initial.command.host,'old-map-host');});

test('IEC services are derived from the operation and readback instead of inherited from a preset',()=>{const bad=structuredClone(presets);bad[1].wire.command.service='Read';bad[1].wire.feedback.service='Operate';const w=context.window.buildWireDraft({device_id:'new'},{action:{action:'start',result_field:'running'},fields:[{key:'running',section:'state',type:'boolean',unit:''}]},'IEC61850',bad);assert.equal(w.command.service,'Operate');assert.equal(w.feedback.service,'Read');});

test('IEC editor repairs saved services and renders them read only without changing the input',()=>{const nodes={'.dialog-body':{innerHTML:'',querySelector(){return {};},querySelectorAll(){return [];}},'[data-cancel]':{},form:{}};const dialog={querySelector:k=>nodes[k],addEventListener(){},showModal(){},close(){}};context.document={getElementById:()=>true,createElement:()=>dialog,body:{append(){}}};const initial=structuredClone(presets[1].wire);initial.command.service='Read';initial.feedback.service='Operate';let saved;context.window.openWireEditor({device_id:'new',display_name:'Device'},{action:{action:'start'}},initial,wire=>saved=wire,presets);assert.match(nodes['.dialog-body'].innerHTML,/<input data-path="command.service"[^>]*readonly/);assert.match(nodes['.dialog-body'].innerHTML,/<input data-path="feedback.service"[^>]*readonly/);nodes.form.onsubmit({preventDefault(){}});assert.equal(saved.command.service,'Operate');assert.equal(saved.feedback.service,'Read');assert.equal(initial.command.service,'Read');});

test('one Modbus unit input drives both mappings, including conflicting legacy drafts',()=>{
 const body={querySelector(){return {}},querySelectorAll(){return [
  {dataset:{path:'command.slave_id'},type:'number',value:'231'}]}};
 const nodes={'.dialog-body':body,'[data-cancel]':{},form:{}};
 const dialog={querySelector:k=>nodes[k],addEventListener(){},showModal(){},close(){}};
 context.document={getElementById:()=>true,createElement:()=>dialog,body:{append(){}}};
 const old={protocol:'Modbus',command:{unit_id:3,slave_id:231},feedback:{unit_id:3,slave_id:231}};
 let saved;
 context.window.openWireEditor({device_id:'new',display_name:'Device'},{action:{action:'start'}},old,w=>saved=w);
 assert.equal((body.innerHTML.match(/data-path="[^"]*_(?:id)"/g)||[]).length,1);
 assert.match(body.innerHTML,/旧配置存在不同的单元标识/);
 nodes.form.onsubmit({preventDefault(){}});
 for(const part of [saved.command,saved.feedback]){
   assert.equal(part.slave_id,231);
   assert.equal('unit_id' in part,false);
 }
 assert.equal(old.command.unit_id,3);
});
