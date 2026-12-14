/* Display existing configuration failures and differences without choosing values. */
(() => {
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const own=(o,k)=>Object.hasOwn(o||{},k),object=v=>v!==null&&typeof v==='object';
  const labels={devices:'设备',instructions:'指令',bindings:'关联',wire:'模拟报文',communication:'通信配置',command:'写入报文',feedback:'读回报文',unit:'工程单位',fields:'状态字段',value:'初始值',enabled:'启用',type:'类型',section:'归类',device_id:'设备编号',instruction_id:'指令编号',display_name:'名称',action:'动作',host:'地址',port:'端口',address:'点位地址',scale:'倍率',data_type:'数据类型',conditions:'前置条件',result_field:'结果字段',definitions:'类型与单位'};
  const label=p=>p.map(k=>typeof k==='number'?'第'+(k+1)+'项':own(labels,k)?labels[k]:String(k)).join(' → ');
  function display(value,present=true){if(!present)return '未提供';if(value===null)return '空值（null）';if(value===false)return '否（false）';if(value===true)return '是（true）';if(value==='')return '空文本（""）';return object(value)?JSON.stringify(value):String(value);}
  function diff(current,incoming){
    const rows=[];
    function visit(a,b,path,hasA=true,hasB=true){
      if(rows.length>=200)return;
      if(hasA&&hasB&&a===b)return;
      if(hasA&&hasB&&object(a)&&object(b)&&Array.isArray(a)===Array.isArray(b)){
        if(Array.isArray(a)){
          const all=[...a,...b],key=['key','device_id','instruction_id','symbol','code'].find(k=>all.length&&all.every(r=>object(r)&&!Array.isArray(r)&&typeof r[k]==='string')&&new Set(a.map(r=>r[k])).size===a.length&&new Set(b.map(r=>r[k])).size===b.length);
          if(key){const left=new Map(a.map(r=>[r[key],r])),right=new Map(b.map(r=>[r[key],r]));if(a.length===b.length&&a.every(r=>right.has(r[key]))&&a.some((r,i)=>r[key]!==b[i][key]))rows.push({path:[...path,'排列顺序'],current:a.map(r=>r[key]),incoming:b.map(r=>r[key]),hasCurrent:true,hasIncoming:true});for(const id of new Set([...left.keys(),...right.keys()]))visit(left.get(id),right.get(id),[...path,id],left.has(id),right.has(id));}
          else for(let i=0;i<Math.max(a.length,b.length);i++)visit(a[i],b[i],[...path,i],i<a.length,i<b.length);
        }else for(const key of new Set([...Object.keys(a),...Object.keys(b)]))visit(a[key],b[key],[...path,key],own(a,key),own(b,key));
        return;
      }
      rows.push({path,current:a,incoming:b,hasCurrent:hasA,hasIncoming:hasB});
    }
    visit(current,incoming,[]);return rows;
  }
  function diffMarkup(a,b){const rows=diff(a,b);return `<div class="configuration-diff"><table><thead><tr><th>变化字段</th><th>当前值</th><th>导入值</th></tr></thead><tbody>${rows.map(r=>`<tr><th>${esc(label(r.path)||'整项配置')}</th><td>${esc(display(r.current,r.hasCurrent))}</td><td>${esc(display(r.incoming,r.hasIncoming))}</td></tr>`).join('')}</tbody></table></div>${rows.length===200?'<p class="hint">仅显示前200项差异，其余请展开完整JSON核对。</p>':''}`;}
  function errorsMarkup(errors,source='draft'){
    return errors.map((e,index)=>{
      const title=[e.device_name||e.device_id,e.instruction_name||e.instruction_id,e.action_label||e.action].filter(Boolean).join(' → ');
      const path=Array.isArray(e.path)?e.path:[];
      const locatable=Boolean(e.device_id||e.instruction_id||path.length);
      return `<section class="editor-row configuration-error" role="alert"><h3>${esc(title||'配置校验未通过')}</h3><p>${esc(e.message||'原因尚未明确，请查看详细配置。')}</p>${e.field_label||path.length?`<p>位置：${esc(e.field_label||label(path))}</p>`:''}${own(e,'current')?`<p>当前值：${esc(display(e.current))}</p>`:''}${own(e,'expected')?`<p>要求值：${esc(display(e.expected))}</p>`:''}${locatable?`<button type="button" data-locate-error="${index}">${source==='incoming'?'查看导入内容':'定位到配置'}</button>`:''}</section>`;
    }).join('');
  }
  globalThis.configurationFeedback={diff,diffMarkup,errorsMarkup,display,label};
})();
