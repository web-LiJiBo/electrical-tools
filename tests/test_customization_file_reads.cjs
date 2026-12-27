const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
function fixture(){
 const nodes=new Map(),el=id=>{if(!nodes.has(id))nodes.set(id,{value:'',dataset:{},disabled:false,after(){},replaceChildren(){}});return nodes.get(id);};
 const storage={getItem:()=>null,setItem(){},removeItem(){}};
 vm.runInNewContext(fs.readFileSync('frontend/import-files.js','utf8')+'\n'+fs.readFileSync('frontend/customization.js','utf8'),{TextDecoder,window:{},document:{getElementById:el,querySelectorAll:()=>[],createElement:()=>({replaceChildren(){}})},structuredClone,URL,URLSearchParams,AbortSignal,location:{search:'',href:'http://localhost/customization.html'},history:{replaceState(){}},sessionStorage:storage,localStorage:storage,fetch:()=>new Promise(()=>{})});
 function read(size=10){let resolve,reject;const text=new Promise((a,b)=>{resolve=a;reject=b;});const done=el('json-file').onchange({target:{files:[{size,arrayBuffer:async()=>Buffer.from(await text)}],value:''}});return {resolve,reject,done};}
 return {el,read};
}
test('later file selection wins even when earlier read finishes last',async()=>{
 const a=fixture(),first=a.read(),second=a.read();second.resolve('{"devices":[],"label":"new-B"}');await second.done;first.resolve('{"devices":[],"label":"old-A"}');await first.done;
 assert.equal(a.el('json-input').value,'{"devices":[],"label":"new-B"}');
});
test('editing the import text discards a pending file read',async()=>{
 const a=fixture(),file=a.read();a.el('json-input').value='typed';a.el('json-input').oninput();file.resolve('{"devices":[],"label":"old"}');await file.done;
 assert.equal(a.el('json-input').value,'typed');
});
test('starting import cancels a pending file read even if visible JSON is invalid',async()=>{
 const a=fixture(),file=a.read();a.el('json-input').value='{invalid';await a.el('import').onclick();file.resolve('{"devices":[],"label":"old"}');await file.done;
 assert.equal(a.el('json-input').value,'{invalid');
});
test('a stale read failure cannot replace the current status',async()=>{
 const a=fixture(),first=a.read(),second=a.read();second.resolve('{"devices":[],"label":"new"}');await second.done;a.el('status').textContent='current';first.reject(Error('old failure'));await first.done;
 assert.equal(a.el('status').textContent,'current');
});
test('latest file still loads and its own error is visible',async()=>{
 const a=fixture(),file=a.read();file.resolve('{"devices":[],"label":"new"}');await file.done;assert.equal(a.el('json-input').value,'{"devices":[],"label":"new"}');
 const failed=a.read();failed.reject(Error('read failure'));await failed.done;assert.match(a.el('status').textContent,/读取失败/);
});


test('older formatted backups can exceed one MiB but oversized files are blocked before reading',async()=>{
 const a=fixture(),backup=a.read(1083899);backup.resolve('{"devices":[],"label":"backup"}');await backup.done;
 assert.equal(a.el('json-input').value,'{"devices":[],"label":"backup"}');
 const large=a.read(8*1024*1024+1);large.resolve('{"devices":[],"label":"oversize"}');await large.done;
 assert.equal(a.el('json-input').value,'{"devices":[],"label":"backup"}');
 assert.match(a.el('status').textContent,/8 MiB/);
});

test('configuration intake rejects whole backups and clause drafts before replacing current JSON',async()=>{
 const a=fixture(),n=a.el;
 const archive=JSON.stringify({format:'electrical-tools.local.v1',state:{devices:[]},clauses:[]});
 n('json-input').value='原输入';
 for(const text of [archive,'{"draftVersion":1}','{"clauses":[]}','{invalid']){
  const file=a.read();file.resolve(text);await file.done;
  assert.equal(n('json-input').value,'原输入');
  assert.equal(n('file-feedback').hidden,false);
 }
 n('json-input').value=archive;
 await n('import').onclick();
 assert.match(n('file-feedback').textContent,/预览恢复/);
});
test('draft shortcut returns from clauses and focuses the existing validate control',()=>{
 const {el}=fixture();
 el('configuration-review').hidden=true;
 let focus=false,scroll=false;
 el('validate').focus=()=>{focus=true};
 el('validate').scrollIntoView=()=>{scroll=true};
 el('jump-validate').onclick();
 assert.equal(el('configuration-review').hidden,false);
 assert.equal(el('devices').hidden,false);
 assert.ok(focus&&scroll);
});
