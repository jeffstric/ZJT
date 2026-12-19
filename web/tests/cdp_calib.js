// 亮度标定：同一场景下逐组尝试 (intensity, distance) 组合并截图。
// 用法: node cdp_calib.js <pageUrl> <outDir>
const WebSocket = require('D:/code/comfyui_server18/node_modules/ws');
const fs = require('fs');

const PAGE_URL = process.argv[2] || 'http://127.0.0.1:8767/editor.html';
const OUT_DIR = process.argv[3] || 'D:/code/comfyui_server18/web/tests/calib';

const SPEC = {
  room: { width: 5.0, depth: 6.0, height: 2.8 },
  floor_color: '#8a7a66',
  wall_color: '#d8d2c8',
  objects: [
    { name: '床', type: 'box', size: [1.5, 0.5, 2.0], position: [-1.4, 0.25, -1.8], color: '#c8b89a', rotation_y: 0 },
    { name: '衣柜', type: 'box', size: [1.2, 2.0, 0.6], position: [1.7, 1.0, -2.6], color: '#8a6a4a', rotation_y: 0 },
    { name: '书桌', type: 'box', size: [1.2, 0.75, 0.6], position: [1.5, 0.375, 1.0], color: '#a07850', rotation_y: 0 },
    { name: '椅子', type: 'cylinder', size: [0.4, 0.45, 0.4], position: [1.0, 0.225, 1.6], color: '#705030', rotation_y: 0 },
    { name: '圆桌', type: 'cylinder', size: [0.9, 0.7, 0.9], position: [0, 0.35, 0.5], color: '#a08060', rotation_y: 0 }
  ]
};

// [label, keyIntensity, keyDistance, warmIntensity, warmDistance]
const COMBOS = [
  ['a_base_11_0', 11, 0, 6.3, 0],
  ['b_const_1_0', 1.0, 0, 0.6, 0],
  ['c_const_2_5_0', 2.5, 0, 1.5, 0],
  ['d_cut5_10', 10, 5, 6, 5],
  ['e_cut5_3_5', 3.5, 5, 2.0, 5],
  ['f_cut4_5_2_5', 2.5, 4.5, 1.5, 4.5]
];

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

(async () => {
  fs.mkdirSync(OUT_DIR, { recursive: true });
  let target = null;
  for (let i = 0; i < 20 && !target; i++) {
    try {
      const list = await (await fetch('http://127.0.0.1:9223/json/list')).json();
      target = list.find(t => t.type === 'page');
    } catch (e) {}
    if (!target) await sleep(500);
  }
  if (!target) { console.error('NO_CDP_TARGET'); process.exit(2); }

  const ws = new WebSocket(target.webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();
  ws.on('message', raw => {
    const msg = JSON.parse(raw.toString());
    if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
  });
  const send = (method, params) => new Promise(res => {
    const mid = ++id; pending.set(mid, res);
    ws.send(JSON.stringify({ id: mid, method, params: params || {} }));
  });
  const evalJS = async expr => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true });
    return r.result && r.result.result ? r.result.result.value : undefined;
  };

  await new Promise(res => ws.on('open', res));
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Page.navigate', { url: PAGE_URL });

  let ready = false;
  for (let i = 0; i < 40 && !ready; i++) {
    await sleep(500);
    ready = await evalJS('!!(window.__editorDebug && window.__editorDebug.buildSceneFromSpec)');
  }
  if (!ready) { console.error('NOT_READY'); process.exit(3); }

  await evalJS('window.__editorDebug.buildSceneFromSpec(' + JSON.stringify(SPEC) + ')');
  await sleep(800);

  const results = [];
  for (const [label, ki, kd, wi, wd] of COMBOS) {
    await evalJS(`(() => {
      const d = window.__editorDebug;
      d.keyLight.intensity = ${ki}; d.keyLight.distance = ${kd};
      d.warmLight.intensity = ${wi}; d.warmLight.distance = ${wd};
      return true;
    })()`);
    await sleep(300);
    const shot = await send('Page.captureScreenshot', { format: 'png' });
    const p = OUT_DIR + '/' + label + '.png';
    fs.writeFileSync(p, Buffer.from(shot.result.data, 'base64'));
    results.push(p);
  }
  console.log(JSON.stringify({ ok: true, shots: results }));
  ws.close();
})().catch(e => { console.error('FATAL', e.message); process.exit(1); });