// Inspect imports before replacing form inputs. Preserve the original JSON text for restore.
(() => {
  async function read(file) {
    const bytes = new Uint8Array(await file.arrayBuffer());
    const bom = bytes[0] === 0xff && bytes[1] === 0xfe ? 'utf-16le'
      : bytes[0] === 0xfe && bytes[1] === 0xff ? 'utf-16be' : 'utf-8';
    let text, notice = '';
    try {
      text = new TextDecoder(bom, {fatal:true}).decode(bytes);
    } catch {
      if (bom !== 'utf-8' || (bytes[0] === 239 && bytes[1] === 187 && bytes[2] === 191))
        throw Error('文件编码异常，请核对原文后另存为 UTF-8。');
      try {
        text = new TextDecoder('gb18030', {fatal:true}).decode(bytes);
        notice = '已按中文编码（GBK / GB18030）读取，请核对文字。';
      } catch {
        throw Error('无法识别文件编码，请另存为 UTF-8 后重试。');
      }
    }
    if (/[\u0000\uFFFD]/.test(text)) throw Error('文件含无法识别的字符，请检查原文并另存为 UTF-8。');
    return {text, notice};
  }

  function parse(text, target) {
    let data;
    try { data = JSON.parse(text.replace(/^\uFEFF/, '')); }
    catch { throw Error('JSON 格式有误，请检查引号、逗号和括号。'); }
    if (!data || typeof data !== 'object') throw Error('请提供 JSON 对象或数组。');
    const backup = data.format === 'electrical-tools.local.v1' || (data.state && Array.isArray(data.clauses));
    const draft = Object.hasOwn(data,'draftVersion');
    if (backup && target !== 'backup')
      throw Error('这是整体备份。请到“批量导入 / 导出”选择备份文件，点击“预览恢复”，以同时核对配置和条款。');
    if (target === 'backup' && !backup)
      throw Error('请选择“下载整体备份”生成的文件。单独的配置或条款请从对应入口导入。');
    if (target === 'config' && (draft || data.clauses || data.content || (Array.isArray(data) && data[0]?.content)))
      throw Error('这是条款文件，请在“条款”页选择 TXT / JSON 文件。');
    if (target === 'clause' && (data.state || data.devices || data.instructions || data.bindings || data.definitions || (Array.isArray(data) && data[0]?.device_id)))
      throw Error('这是设备或指令配置，请在“批量导入 / 导出”页载入配置。');
    return data;
  }
  window.importFiles = {read, parse};
})();
