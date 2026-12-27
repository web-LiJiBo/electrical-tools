// Carry only unfinished inputs through the explicit customization round trip.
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
  link.addEventListener('click', event => {
    link.hash = '';
    try {
      sessionStorage.removeItem(key);
      const draft = {
        query: get('query').value, params: get('params').value,
        open: get('extra-input').open, scenario: get('scenario').value,
        simulation: get('simulation-mode').checked, revision: revision()
      };
      sessionStorage.setItem(key, JSON.stringify(draft));
      link.hash = 'question';
    } catch {
      if (!confirm('浏览器无法暂存输入，离开后可能丢失。仍要进入自定义配置吗？')) event.preventDefault();
    }
  });
  if (location.hash !== '#question') return;
  history.replaceState(history.state, '', location.pathname + location.search);
  if (params.has('device_id') || params.has('from')) return;
  let draft;
  try {
    draft = JSON.parse(sessionStorage.getItem(key));
    sessionStorage.removeItem(key);
    if (!draft || (draft.revision && draft.revision !== revision())) return;
  } catch { return; }
  get('scenario').value = draft.scenario;
  get('query').value = draft.query;
  get('params').value = draft.params;
  get('extra-input').open = draft.open;
  get('simulation-mode').checked = draft.simulation;
  if (draft.query || draft.params !== '{}') {
    const note = document.createElement('p');
    note.className = 'hint';
    note.textContent = '已恢复上次输入，请核对后再分析。';
    get('query').after(note);
    get('query').addEventListener('input', () => note.remove(), {once:true});
  }
})();
