// 重开布光回归：拼场景 → 页内导出 GLB → blob URL 走真实 loadGlbUrl 重载
// → 断言灯按包围盒标定（key 2.5 / warm 1.5 / distance>0），不再回退 26/16 恒定灯。
// 旧 bug：clearModel() 把灯重置为 26/16+distance=0（r128 无衰减），loadGlbUrl 不补标定
// → 保存后重开过曝白茫茫。
// 用法: node cdp_relight.js [pageUrl]
const WebSocket = require('D:/code/comfyui_server18/node_modules/ws');

const PAGE_URL = process.argv[2] || 'http://127.0.0.1:13018/editor.html?location_id=999999&name=relight-regression';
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

  // 1) 拼场景（此时灯已按 spec 房间标定）
  await evalJS('window.__editorDebug.buildSceneFromSpec(' + JSON.stringify(SPEC) + ')');
  await sleep(300);
  const before = await evalJS(`JSON.stringify({
    key: window.__editorDebug.keyLight.intensity,
    warm: window.__editorDebug.warmLight.intensity,
    dist: window.__editorDebug.keyLight.distance })`);

  // 2) 页内导出 GLB → blob URL → 真实 loadGlbUrl 重载（模拟「保存后重开」）
  const reloaded = await evalJS(`(async () => {
    const buf = await new Promise((res, rej) => {
      const ex = new THREE.GLTFExporter();
      ex.parse(window.__editorDebug.modelRoot, res, { binary: true });
    });
    const url = URL.createObjectURL(new Blob([buf], { type: 'model/gltf-binary' }));
    window.__editorDebug.loadGlbUrl(url);
    return true;
  })()`);
  if (reloaded !== true) { console.log(JSON.stringify({ ok: false, why: 'reload threw', errors })); process.exit(4); }
  await sleep(2500);

  const after = await evalJS(`JSON.stringify({
    key: window.__editorDebug.keyLight.intensity,
    warm: window.__editorDebug.warmLight.intensity,
    dist: window.__editorDebug.keyLight.distance,
    children: window.__editorDebug.modelRoot.children.length,
    status: document.getElementById('status').textContent })`);
  const a = JSON.parse(after);
  const b = JSON.parse(before);
  const ok = reloaded === true
    && b.key === 2.5 && b.dist > 0            // 拼场景后灯已标定
    && a.key === 2.5 && a.warm === 1.5        // 重载 GLB 后仍是标定灯（旧 bug 会变 26/16）
    && a.dist > 0
    && a.children > 0                         // GLB 真的装进来了
    && errors.length === 0;
  console.log(JSON.stringify({ ok, before: b, after: a, pageErrors: errors }));
  ws.close();
  process.exit(ok ? 0 : 1);
})().catch(e => { console.error('FATAL', e.message); process.exit(1); });