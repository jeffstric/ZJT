// 「保存场景落库」诊断探针（只读，绝不 POST）：
// 复现编辑器保存链路中除 fetch 之外的全部客户端环节——
//   ① 带真实 glb 参数打开 editor.html（等同 3D 面板 iframe 的实际加载方式）；
//   ② 等 GLB 导入完成（modelRoot 非空），记录状态栏文案；
//   ③ serializeSceneToSpec() 是否返回非 null（spatial_json 的来源）；
//   ④ exportGLBBlob() 能否产出 blob（glb_file 的来源）。
// 不点击「保存场景」、不 stub fetch、不触达任何写端点。
// 用法: node cdp_save_diag.js [pageUrl]
const WebSocket = require('D:/code/comfyui_server18/node_modules/ws');

const GLB_URL = 'http://localhost:13018/upload/scene/glb/scene_glb_96a1b882a9ef4b0286294ac20b283d4e.glb';
const PAGE_URL = process.argv[2] || ('http://127.0.0.1:13018/editor.html?location_id=3'
  + '&glb=' + encodeURIComponent(GLB_URL) + '&name=' + encodeURIComponent('一楼配电房'));

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

(async () => {
  let target = null;
  for (let i = 0; i < 20 && !target; i++) {
    try {
      const list = await (await fetch('http://127.0.0.1:9223/json/list')).json();
      target = list.find(t => t.type === 'page');
    } catch (e) { /* chrome 还没起来 */ }
    if (!target) await sleep(500);
  }
  if (!target) { console.error('NO_CDP_TARGET'); process.exit(2); }

  const ws = new WebSocket(target.webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();
  const errors = [];
  ws.on('message', (raw) => {
    const msg = JSON.parse(raw.toString());
    if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params.exceptionDetails;
      errors.push((d.exception && d.exception.description) || d.text);
    }
  });
  const send = (method, params) => new Promise(res => {
    const mid = ++id; pending.set(mid, res);
    ws.send(JSON.stringify({ id: mid, method, params: params || {} }));
  });
  const evalJS = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) errors.push('EVAL: ' + ((r.exceptionDetails.exception && r.exceptionDetails.exception.description) || r.exceptionDetails.text));
    return r.result && r.result.result ? r.result.result.value : undefined;
  };

  await new Promise(res => ws.on('open', res));
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Page.navigate', { url: PAGE_URL });

  let ready = false;
  for (let i = 0; i < 40 && !ready; i++) {
    await sleep(500);
    ready = await evalJS('!!(window.__editorDebug && window.__editorDebug.loadGlbUrl)');
  }
  if (!ready) { console.log(JSON.stringify({ ok: false, why: 'editorDebug not ready', errors })); process.exit(3); }

  // 等 GLB 导入完成（modelRoot 非空；loadGlbUrl 是异步 fetch+parse）
  let loaded = false;
  for (let i = 0; i < 40 && !loaded; i++) {
    await sleep(500);
    loaded = await evalJS('window.__editorDebug.modelRoot.children.length > 0');
  }

  const diag = await evalJS(`(async () => {
    const D = window.__editorDebug;
    const status = (document.getElementById('status') || {}).textContent || '';
    const childCount = D.modelRoot.children.length;
    const names = D.modelRoot.children.slice(0, 12).map(n => n.name || n.type);
    let meta = null, metaErr = null;
    try { meta = D.serializeSceneToSpec(); } catch (e) { metaErr = String((e && e.message) || e); }
    let exportInfo = null;
    try {
      exportInfo = await new Promise((res, rej) => {
        const to = setTimeout(() => rej(new Error('export timeout 25s')), 25000);
        D.exportGLBBlob(
          b => { clearTimeout(to); res({ ok: true, size: b.size, type: b.type || '' }); },
          m => { clearTimeout(to); rej(new Error(String(m))); });
      });
    } catch (e) { exportInfo = { ok: false, err: String((e && e.message) || e) }; }
    return {
      status, childCount, names,
      meta: meta ? { room: meta.room, objectCount: (meta.objects || []).length,
                     firstName: (meta.objects || [])[0] && (meta.objects || [])[0].name } : null,
      metaErr, exportInfo
    };
  })()`);

  const out = {
    ok: !!(loaded && diag && diag.meta && diag.exportInfo && diag.exportInfo.ok),
    glbLoaded: loaded,
    diag: diag || null,
    pageErrors: errors.slice(0, 5)
  };
  console.log(JSON.stringify(out, null, 1));
  ws.close();
  process.exit(out.ok ? 0 : 1);
})().catch(e => { console.error('PROBE_FAIL', e); process.exit(4); });