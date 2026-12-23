const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
function fixture(){
 const nodes=new Map(),el=id=>{if(!nodes.has(id))nodes.set(id,{value:'',dataset:{},disabled:false,after(){},replaceChildren(){}});return nodes.get(id);};
 const storage={getItem:()=>null,setItem(){},removeItem(){}};
 vm.runInNewContext(fs.readFileSync('frontend/customization.js','utf8'),{window:{},document:{getElementById:el,querySelectorAll:()=>[],createElement:()=>({replaceChildren(){}})},structuredClone,URL,URLSearchParams,AbortSignal,location:{search:'',href:'http://localhost/customization.html'},history:{replaceState(){}},sessionStorage:storage,localStorage:storage,fetch:()=>new Promise(()=>{})});
 function read(size=10){let resolve,reject;const text=new Promise((a,b)=>{resolve=a;reject=b;});const done=el('json-file').onchange({target:{files:[{size,text:()=>text}],value:''}});return {resolve,reject,done};}
 return {el,read};
}
test('later file selection wins even when earlier read finishes last',async()=>{
 const a=fixture(),first=a.read(),second=a.read();second.resolve('new-B');await second.done;first.resolve('old-A');await first.done;
 assert.equal(a.el('json-input').value,'new-B');
});
test('editing the import text discards a pending file read',async()=>{
 const a=fixture(),file=a.read();a.el('json-input').value='typed';a.el('json-input').oninput();file.resolve('old');await file.done;
 assert.equal(a.el('json-input').value,'typed');
});
test('starting import cancels a pending file read even if visible JSON is invalid',async()=>{
 const a=fixture(),file=a.read();a.el('json-input').value='{invalid';await a.el('import').onclick();file.resolve('old');await file.done;
 assert.equal(a.el('json-input').value,'{invalid');
});
test('a stale read failure cannot replace the current status',async()=>{
 const a=fixture(),first=a.read(),second=a.read();second.resolve('new');await second.done;a.el('status').textContent='current';first.reject(Error('old failure'));await first.done;
 assert.equal(a.el('status').textContent,'current');
});
test('latest file still loads and its own error is visible',async()=>{
 const a=fixture(),file=a.read();file.resolve('new');await file.done;assert.equal(a.el('json-input').value,'new');
 const failed=a.read();failed.reject(Error('read failure'));await failed.done;assert.match(a.el('status').textContent,/读取失败/);
});


test('older formatted backups can exceed one MiB but oversized files are blocked before reading',async()=>{
 const a=fixture(),backup=a.read(1083899);backup.resolve('backup');await backup.done;
 assert.equal(a.el('json-input').value,'backup');
 const large=a.read(8*1024*1024+1);large.resolve('oversize');await large.done;
 assert.equal(a.el('json-input').value,'backup');
 assert.match(a.el('status').textContent,/8 MiB/);
});
