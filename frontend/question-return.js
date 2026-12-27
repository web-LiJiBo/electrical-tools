// Keep only input values within this tab. Never restore an answer or a command.
(() => {
  const params = new URLSearchParams(location.search);
  const port = params.get('backend_port') === '8001' ? '8001' : '8000';
  const key = 'electrical-tools:question-return:' + port;
  const revision = () => localStorage.getItem('electrical-tools:configuration:' + port);
  const get = id => document.getElementById(id);
  const link = get('customization-link');
  if (!link) {
    if (location.hash === '#question') get('home').hash = 'question';
    return;
  }
  const reloadKey=key+':reload';
  function save(bucket){
    const draft={
      query:get('query').value,params:get('params').value,open:get('extra-input').open,
      scenario:get('scenario').value,simulation:get('simulation-mode').checked,
      revision:revision(),changed:!!window.configurationEvents?.isStale()
    };
    sessionStorage.setItem(bucket,JSON.stringify(draft));
  }
  get('query').addEventListener('input',()=>get('query').setCustomValidity(''));
  window.addEventListener('pagehide',()=>{
    try {sessionStorage.removeItem(reloadKey);save(reloadKey);} catch {}
  });
  link.addEventListener('click',event=>{
    link.hash='';
    try {sessionStorage.removeItem(key);save(key);link.hash='question';}
    catch {if(!confirm('浏览器无法暂存输入，离开后可能丢失。仍要进入自定义配置吗？'))event.preventDefault();}
  });
  const returning=location.hash==='#question';
  const reload=performance.getEntriesByType('navigation')[0]?.type==='reload';
  if(returning)history.replaceState(history.state,'',location.pathname+location.search);
  if(params.has('device_id')||params.has('from'))return;
  let draft,changed;
  try {
    const raw=sessionStorage.getItem(returning?key:reloadKey);
    sessionStorage.removeItem(reloadKey);
    if(returning)sessionStorage.removeItem(key);
    if(!returning&&!reload)return;
    draft=JSON.parse(raw);
    if(!draft)return;
    changed=draft.changed||!!(draft.revision&&draft.revision!==revision());
  } catch {return;}
  get('scenario').value = draft.scenario;
  get('query').value = draft.query;
  get('params').value = changed?'{}':draft.params;
  get('extra-input').open = draft.open;
  get('simulation-mode').checked = draft.simulation;
  if (changed || draft.query || draft.params !== '{}') {
    const note = document.createElement('p');
    note.className = 'hint';
    note.textContent = changed?'配置已更新，请复核问题并重新填写业务参数。':'已恢复上次输入，请核对后再分析。';
    get('query').after(note);
    get('query').addEventListener('input', () => note.remove(), {once:true});
  }
})();
