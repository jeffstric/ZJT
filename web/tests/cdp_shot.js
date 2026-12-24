// 无头截图验证：加载 editor.html，用 __editorDebug.buildSceneFromSpec 拼装测试房间，
// 等渲染后 Page.captureScreenshot 存 PNG。用法: node cdp_shot.js <pageUrl> <outPng>
const WebSocket = require('D:/code/comfyui_server18/node_modules/ws');

const PAGE_URL = process.argv[2] || 'http://127.0.0.1:8767/editor.html';
const OUT = process.argv[3] || 'D:/code/comfyui_server18/web/tests/shot_lighting.png';
const SPEC_FILE = process.argv[4] || '';   // 可选：外部 spec JSON 文件
const fs = require('fs');

const SPEC = {
  room: { width: 5.0, depth: 6.0, height: 2.8 },
  floor_color: '#8a7a66',
  wall_color: '#d8d2c8',
  objects: [
    { name: '床', type: 'box', size: [1.5, 0.5, 2.0], position: [-1.4, 0.25, -1.8], color: '#c8b89a', rotation_y: 0 },
    { name: '衣柜', type: 'box', size: [1.2, 2.0, 0.6], position: [1.7, 1.0, -2.6], color: '#8a6a4a', rotation_y: 0 },
    { name: '书桌', type: 'box', size: [1.2, 0.75, 0.6], position: [1.5, 0.375, 1.0], color: '#a07850', rotation_y: 0 },
    { name: '椅子', type: 'cylinder', size: [0.4, 0.45, 0.4], position: [1.0, 0.225, 1.6], color: '#705030', rotation_y: 0 },
    { name: '床头柜', type: 'box', size: [0.45, 0.5, 0.4], position: [-0.4, 0.25, -2.6], color: '#907050', rotation_y: 0 },
    { name: '落地灯', type: 'cylinder', size: [0.3, 1.6, 0.3], position: [2.0, 0.8, -0.5], color: '#d0c090', rotation_y: 0 },
    { name: '箱子', type: 'box', size: [0.6, 0.4, 0.4], position: [-1.9, 0.2, 2.3], color: '#b09060', rotation_y: 0.4 },
    { name: '圆桌', type: 'cylinder', size: [0.9, 0.7, 0.9], position: [0, 0.35, 0.5], color: '#a08060', rotation_y: 0 }
  ]
};

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

(async () => {
  // 找到页面 target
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

  // 等测试缝出现（init 完成）
  let ready = false;
  for (let i = 0; i < 40 && !ready; i++) {
    await sleep(500);
    ready = await evalJS("!!(window.__editorDebug && window.__editorDebug.buildSceneFromSpec)");
  }
  if (!ready) { console.log(JSON.stringify({ ok: false, why: 'editorDebug not ready', errors })); process.exit(3); }

  // 拼装测试场景
  const spec = SPEC_FILE ? JSON.parse(fs.readFileSync(SPEC_FILE, 'utf8')) : SPEC;
  const count = await evalJS('window.__editorDebug.buildSceneFromSpec(' + JSON.stringify(spec) + ')');

  // 等几帧渲染 + 相机归位
  await sleep(1500);

  const shot = await send('Page.captureScreenshot', { format: 'png' });
  if (!shot.result || !shot.result.data) { console.log(JSON.stringify({ ok: false, why: 'capture failed', errors })); process.exit(4); }
  fs.writeFileSync(OUT, Buffer.from(shot.result.data, 'base64'));
  console.log(JSON.stringify({ ok: true, objectsPlaced: count, out: OUT, pageErrors: errors }));
  ws.close();
})().catch(e => { console.error('FATAL', e.message); process.exit(1); });