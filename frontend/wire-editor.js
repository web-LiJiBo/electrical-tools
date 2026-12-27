(() => {
 const clone=value=>structuredClone(value),esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const optionMarkup=(items,selected)=>Object.entries(items).map(([key,label])=>`<option value="${esc(key)}" ${String(key)===String(selected)?'selected':''}>${esc(label)}</option>`).join('');
 function dialog(title){if(!document.getElementById('wire-editor-style')){const style=document.createElement('style');style.id='wire-editor-style';style.textContent='.wire-editor{width:min(1020px,calc(100vw - 32px));max-height:90vh;overflow:auto;padding:24px;border:1px solid #b9c8c3;border-radius:8px}.wire-editor .form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.wire-editor fieldset{grid-column:1/-1;border:1px solid #dbe4e1;padding:14px;margin:12px 0}.wire-editor input[type=checkbox]{width:auto}.wire-editor::backdrop{background:#172b2570}@media(max-width:680px){.wire-editor .form-grid{grid-template-columns:1fr}}';document.head.append(style);}const d=document.createElement('dialog');d.className='wire-editor';d.innerHTML=`<form><h2>${esc(title)}</h2><div class="dialog-body"></div><div class="dialog-footer"><p class="dialog-error error" role="alert"></p><button type="button" data-cancel>取消</button><button type="submit" class="primary">确认报文配置</button></div></form>`;document.body.append(d);d.addEventListener('input',()=>{d.querySelector('.dialog-error').textContent='';});d.querySelector('[data-cancel]').onclick=()=>d.close();d.addEventListener('close',()=>d.remove());d.showModal();return d;}
  window.buildWireDraft=function(target,item,protocol,presets=[],shared){
    const result=item.fields?.find(f=>f.key===item.action?.result_field),binary=result?.type==='boolean'||(!result&&(['start','stop','trip','close'].includes(item.action?.action)||typeof item.value==='boolean'));
    const dtype=binary?'bool':result?.type==='integer'?'int32':'float32';
    const candidates=presets.filter(p=>p.wire?.protocol===protocol);
    const preset=(candidates.find(p=>p.action===item.action?.action&&p.wire.command?.data_type===dtype)||candidates.find(p=>p.action===item.action?.action)||candidates.find(p=>p.wire.command?.data_type===dtype)||candidates[0])?.wire;
    const wire=preset?clone(preset):{protocol,communication:{host:'',port:502},command:{protocol,direction:'write',slave_id:1,address:0,function_code:16,data_type:dtype,scale:1,byte_order:'big',word_order:'big'},feedback:{protocol,direction:'read',slave_id:1,address:0,function_code:3,data_type:dtype,scale:1,byte_order:'big',word_order:'big',field:''}};
    wire.communication.host='';delete wire.communication.profile_id;
    if(shared?.protocol===protocol)wire.communication=clone(shared.communication);
    else if(target.protocol===protocol&&target.communication)wire.communication=clone(target.communication);
    for(const map of [wire.command,wire.feedback]){delete map.host;delete map.port;map.protocol=protocol;map.data_type=dtype;map.unit=result?.unit??item.unit??'';delete map.value_encoding;delete map.point;for(const key of ['domain_id','item_id','object_reference'])if(key in map)map[key]='';if('address'in map)map.address=0;}
    wire.feedback.field=result?result.section+'.'+result.key:'';
    if(protocol==='Modbus'){wire.command.function_code=binary?5:16;wire.feedback.function_code=binary?1:3;wire.command.scale=wire.feedback.scale=1;}
    else {wire.command.value_shape=binary?'primitive':'analogue';wire.command.service='Operate';wire.feedback.service='Read';}
    return wire;
  };
  window.openWireEditor=function(target, item, initial, done, presets=[], bindings=[]) {
    const d=dialog('完整报文配置 · '+target.display_name),body=d.querySelector('.dialog-body');
    const own=presets?.find(p=>p.device_id===target.device_id&&p.action===item.action?.action)?.wire;
    const shared=bindings.find(b=>b.device_id===target.device_id&&b.wire)?.wire;
    let wire=clone(initial||own||window.buildWireDraft(target,item,shared?.protocol||target.protocol||'Modbus',presets,shared));
    if(wire.protocol==='IEC61850'){wire.command.service='Operate';wire.feedback.service='Read';}
    for(const mapping of [wire.command,wire.feedback]){if(mapping){delete mapping.host;delete mapping.port;}}
    const labels={host:'目标主机',port:'通信端口',slave_id:'单元标识',address:'点位地址（从0计数）',function_code:'功能码',data_type:'数据类型',scale:'倍率',byte_order:'字节序',word_order:'字序',domain_id:'逻辑设备MMS域',item_id:'MMS变量标识',object_reference:'对象引用',control_model:'控制模型',service:'服务',value_shape:'控制值结构',include_ctl_num:'包含控制序号',include_oper_time:'包含计划操作时间',control_cancel_supported:'支持取消服务',selection_timeout_ms:'选择超时（毫秒）',field:'反馈写入状态字段',association:'MMS关联参数',communication:'通信',command:'写入报文映射',feedback:'读回报文映射'};
    const choices={data_type:['bool','uint16','int16','uint32','int32','float32','enum'],byte_order:['big','little'],word_order:['big','little'],control_model:['direct-with-normal-security','direct-with-enhanced-security','sbo-with-normal-security','sbo-with-enhanced-security'],value_shape:['primitive','analogue']};
    function unitField(){
      if(wire.protocol!=='Modbus')return '';
      const ids=[wire.command,wire.feedback].flatMap(m=>[m.slave_id,m.unit_id]).filter(v=>v!=null);
      const conflict=new Set(ids).size>1;
      return (conflict?'<p class="notice">旧配置存在不同的单元标识（'+esc([...new Set(ids)].join('、'))+'），请核对并填写统一值。</p>':'')
        + '<label>单元标识（写入和读回共用，0～255）<input data-path="command.slave_id" required type="number" min="0" max="255" step="1" value="'+esc(conflict?'':ids[0]??'')+'"></label>';
    }
    function fields(object,path=''){return Object.entries(object).map(([key,value])=>{
      if(wire.protocol==='Modbus'&&['command','feedback'].includes(path)&&['slave_id','unit_id'].includes(key))return '';
      const name=path?path+'.'+key:key;if(value&&typeof value==='object')return `<fieldset><legend>${esc(labels[key]||key)}</legend><div class="form-grid">${fields(value,name)}</div></fieldset>`;const fixed=['protocol','direction','simulation_only','profile_id'].includes(key)||(wire.protocol==='IEC61850'&&['command.service','feedback.service'].includes(name));return `<label>${esc(labels[key]||key)}${typeof value==='boolean'?`<input data-path="${esc(name)}" type="checkbox" ${value?'checked':''} ${fixed?'disabled':''}>`:choices[key]?`<select data-path="${esc(name)}">${optionMarkup(Object.fromEntries([...new Set([value,...choices[key]])].map(v=>[v,v])),value)}</select>`:`<input data-path="${esc(name)}" ${typeof value==='number'?'type="number" step="any"':''} value="${esc(value)}" ${fixed?'readonly':''} ${key==='unit'?'':'required'}>`}</label>`;}).join('');}
    function draw(){body.innerHTML=`<p class="hint">点位与通信参数仅属于 ${esc(target.device_id)}。写入与读回均须配置；地址由设备定义确认。</p><label>协议<select data-protocol>${optionMarkup({Modbus:'Modbus TCP',IEC61850:'IEC 61850 / MMS'},wire.protocol)}</select></label><div data-wire>${unitField()}${fields(wire)}</div>`;body.querySelector('[data-protocol]').onchange=e=>{wire=window.buildWireDraft(target,item,e.target.value,presets,shared);draw();};}
    draw();
    if(target.protocol){body.querySelector('[data-protocol]').disabled=true;body.insertAdjacentHTML('afterbegin','<p class="hint">已生效设备协议已锁定。通信配置由整台设备共用，修改会影响其他动作；写入和读回点位分别属于当前动作。</p>');}
    d.querySelector('form').onsubmit=e=>{e.preventDefault();try{for(const input of body.querySelectorAll('[data-path]')){const parts=input.dataset.path.split('.'),key=parts.pop();let object=wire;for(const part of parts)object=object[part];object[key]=input.type==='checkbox'?input.checked:input.type==='number'?Number(input.value):input.value.trim();}
      if(wire.protocol==='Modbus'){
        wire.feedback.slave_id=wire.command.slave_id;
        delete wire.command.unit_id;
        delete wire.feedback.unit_id;
      }
      done(clone(wire));d.close();}catch(error){d.querySelector('.dialog-error').textContent=error.message;}};
    return d;
  }
})();
