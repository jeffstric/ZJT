/* CDP 探测：无头 Chrome 打开 editor.html，检查 genBtn wiring 并模拟点击。
 * 用法: node cdp_probe.js <url>  （Chrome 需已带 --remote-debugging-port=9223 启动） */
'use strict';
const WebSocket = require('/d/code/comfyui_server18/node_modules/ws'.replace('/d/', 'D:/'));

const TARGET_URL = process.argv[2] || 'http://localhost:13018/editor.html?location_id=1&name=403';
const PORT = 9223;

function getWsUrl() {
  return fetch(`http://127.0.0.1:${PORT}/json/list`).then(r => r.json()).then(list => {
    const page = list.find(t => t.type === 'page');
    if (!page) throw new Error('no page target');
    return page.webSocketDebuggerUrl;
  });
}

(async () => {
  const wsUrl = await getWsUrl();
  const ws = new WebSocket(wsUrl);
  let id = 0;
  const pending = new Map();
  const events = [];
  ws.on('message', (raw) => {
    const msg = JSON.parse(raw);
    if (msg.id && pending.has(msg.id)) {
      pending.get(msg.id)(msg);
      pending.delete(msg.id);
    } else if (msg.method) {
      events.push(msg);
    }
  });
  const send = (method, params = {}) => new Promise((resolve) => {
    const mid = ++id;
    pending.set(mid, resolve);
    ws.send(JSON.stringify({ id: mid, method, params }));
  });
  const evaluate = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.result && r.result.exceptionDetails) {
      return { __error: r.result.exceptionDetails.exception && r.result.exceptionDetails.exception.description || JSON.stringify(r.result.exceptionDetails) };
    }
    return r.result && r.result.result ? r.result.result.value : null;
  };
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));

  await new Promise(r => ws.on('open', r));
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Page.navigate', { url: TARGET_URL });
  await sleep(4000);

  const probe = await evaluate(`JSON.stringify({
    readyState: document.readyState,
    genBtnExists: !!document.getElementById('genBtn'),
    genBtnOnclick: !!(document.getElementById('genBtn') || {}).onclick,
    genRowHidden: (document.getElementById('genRow') || {}).hidden,
    genOverlayExists: !!document.getElementById('genOverlay'),
    statusText: (document.getElementById('status') || {}).textContent,
    canvasCount: document.querySelectorAll('canvas').length,
    title: document.title
  })`);
  console.log('PROBE:', probe);

  // 模拟点击「生成 3D 场景」
  const clickResult = await evaluate(`(function(){
    var b = document.getElementById('genBtn');
    if (!b) return 'no-btn';
    b.click();
    return 'clicked';
  })()`);
  console.log('CLICK:', clickResult);
  await sleep(1500);

  const after = await evaluate(`JSON.stringify({
    overlayHidden: document.getElementById('genOverlay').hidden,
    overlayText: document.getElementById('genOverlayText').textContent,
    statusText: document.getElementById('status').textContent,
    genBtnDisabled: document.getElementById('genBtn').disabled
  })`);
  console.log('AFTER-CLICK:', after);

  const errs = events.filter(e => e.method === 'Runtime.exceptionThrown' || e.method === 'Log.entryAdded');
  for (const e of errs) {
    const d = e.params.exceptionDetails || e.params.entry;
    console.log('PAGE-EVENT:', JSON.stringify(d).slice(0, 400));
  }
  ws.close();
  process.exit(0);
})().catch(e => { console.error('PROBE-FAIL:', e.message); process.exit(1); });