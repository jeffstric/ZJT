// 保存链路回归：加载 editor.html → 拼一个小场景 → 拦截 fetch（绝不落库）→
// 点「保存场景」→ 断言 POST 真的发出（headers 是对象）且状态条变为「已保存」。
// 旧 bug：postSceneAsset 里裸 `headers` → ReferenceError → 状态永远卡在「导出并保存中…」。
// 用法: node cdp_save.js [pageUrl]
const WebSocket = require('D:/code/comfyui_server18/node_modules/ws');

const PAGE_URL = process.argv[2] || 'http://127.0.0.1:13018/editor.html?location_id=999999&name=save-regression';
const fs = require('fs');

const SPEC = {
  room: { width: 4.0, depth: 5.0, height: 2.8 },
  floor_color: '#8a7a66',
  wall_color: '#d8d2c8',
  objects: [
    { name: '床', type: 'box', size: [1.5, 0.5, 2.0], position: [-1.0, 0.25, -1.2], color: '#c8b89a', rotation_y: 0 },
    { name: '桌子', type: 'box', size: [1.0, 0.75, 0.6], position: [1.2, 0.375, 1.5], color: '#a07850', rotation_y: 0 }
  ]
};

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
    return r.result && r.result.result ? r.result.result.value : undefined;
  };

  await new Promise(res => ws.on('open', res));
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Page.navigate', { url: PAGE_URL });

  let ready = false;
  for (let i = 0; i < 40 && !ready; i++) {
    await sleep(500);
    ready = await evalJS("!!(window.__editorDebug && window.__editorDebug.buildSceneFromSpec)");
  }
  if (!ready) { console.log(JSON.stringify({ ok: false, why: 'editorDebug not ready', errors })); process.exit(3); }

  await evalJS('window.__editorDebug.buildSceneFromSpec(' + JSON.stringify(SPEC) + ')');
  await sleep(500);

  // 拦截 fetch：记录调用参数，返回伪成功响应——绝不触达服务器
  await evalJS(`
    window.__saveCalls = [];
    window.fetch = function (url, opts) {
      window.__saveCalls.push({
        url: String(url),
        method: opts && opts.method,
        headersType: opts ? typeof opts.headers : 'none',
        headersKeys: opts && opts.headers ? Object.keys(opts.headers) : null,
        hasBody: !!(opts && opts.body)
      });
      return Promise.resolve(new Response(
        JSON.stringify({ code: 0, data: { glb_url: 'http://stub/x.glb', anchor_json: '{}' } }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }));
    };
    true;
  `);

  await evalJS("document.getElementById('sendBackBtn').click(); true;");
  await sleep(3000);  // GLB 导出是异步回调

  const result = await evalJS(`JSON.stringify({
    status: document.getElementById('status').textContent,
    calls: window.__saveCalls,
    btnDisabled: document.getElementById('sendBackBtn').disabled
  })`);
  const parsed = JSON.parse(result);
  const call = parsed.calls[0];
  const ok = parsed.calls.length === 1
    && call.method === 'POST'
    && call.headersType === 'object'
    && call.hasBody
    && parsed.status.indexOf('已保存') >= 0
    && !parsed.btnDisabled
    && errors.length === 0;
  console.log(JSON.stringify({ ok, ...parsed, pageErrors: errors }));
  ws.close();
  process.exit(ok ? 0 : 1);
})().catch(e => { console.error('FATAL', e.message); process.exit(1); });