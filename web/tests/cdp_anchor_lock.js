// 锚点锁定回归（Image #82 用户要求：生成出来之后不可移动）：
//   1. 锚点编辑 UI（摆点/原位/状态行/清除按钮）必须整体不存在；
//   2. 宿主 postMessage 下发的已存锚点仍被只读接收并渲染静态标记；
//   3. 「保存场景」的 FormData 只含 glb_file + spatial_json，绝不带
//      anchor_json——scene-asset 端点字段缺省时保持库内锚点不动（DB 锁死）；
//   4. 全程无页面异常。
// fetch 全桩，绝不触达服务器。用法: node cdp_anchor_lock.js [pageUrl]
const WebSocket = require('D:/code/comfyui_server18/node_modules/ws');

const PAGE_URL = process.argv[2] || 'http://127.0.0.1:13018/editor.html?location_id=999999&name=anchor-lock-regression';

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

  // ① 锚点编辑 UI 必须整体不存在（红框功能已移除）
  const ui = await evalJS(`JSON.stringify(
    ['anchorRow','anchorResetRow','anchorStateRow','anchorDefaultBtn','anchorOppositeBtn',
     'anchorResetDefaultBtn','anchorResetOppositeBtn','anchorClearBtn','anchorStateText']
      .filter(id => document.getElementById(id))
  )`);
  const residualUi = JSON.parse(ui);

  // ② 建场景 → 宿主下发已存锚点（只读接收 + 静态标记渲染）
  await evalJS('window.__editorDebug.buildSceneFromSpec(' + JSON.stringify(SPEC) + ')');
  await sleep(400);   // 等一帧 rAF：相机矩阵更新后再断言，避免投影/布局未就绪
  await evalJS(`
    window.postMessage({
      type: 'zjt-editor-auth', token: 'probe', userId: '1',
      anchors: {
        default:  { eye: { x: 0, y: 1.6, z: 3.5 },  target: { x: 0, y: 1.2, z: 0 }, fov: 45 },
        opposite: { eye: { x: 0, y: 1.6, z: -3.5 }, target: { x: 0, y: 1.2, z: 0 }, fov: 45 }
      }
    }, '*');
    true;
  `);
  await sleep(300);
  const markers = await evalJS(`JSON.stringify({
    markerCount: window.__editorDebug.anchorRoot ? window.__editorDebug.anchorRoot.children.length : -1,
    def: !!window.__editorDebug.anchorState.default,
    opp: !!window.__editorDebug.anchorState.opposite
  })`);
  const mk = JSON.parse(markers);

  // ③ 保存：FormData 键集合断言（fetch 全桩，绝不落库）
  await evalJS(`
    window.__saveCalls = [];
    window.fetch = function (url, opts) {
      const body = opts && opts.body;
      window.__saveCalls.push({
        url: String(url),
        method: opts && opts.method,
        bodyKeys: (body instanceof FormData) ? Array.from(body.keys()) : null
      });
      return Promise.resolve(new Response(
        JSON.stringify({ code: 0, data: { glb_url: 'http://stub/x.glb', anchor_json: null } }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }));
    };
    true;
  `);
  await evalJS("document.getElementById('sendBackBtn').click(); true;");
  await sleep(3000);  // GLB 导出是异步回调
  const save = await evalJS(`JSON.stringify({
    status: document.getElementById('status').textContent,
    calls: window.__saveCalls
  })`);
  const sv = JSON.parse(save);
  const call = (sv.calls || [])[0];

  // ④ 提示文案不再提「摆锚点/拖锚点」
  const hint = await evalJS("document.getElementById('hint').textContent");

  const ok = residualUi.length === 0
    && mk.markerCount === 6 && mk.def && mk.opp          // 2 锚点 × (眼球+目标球+连线)
    && sv.calls.length === 1
    && call.method === 'POST'
    && call.bodyKeys && call.bodyKeys.indexOf('glb_file') >= 0
    && call.bodyKeys.indexOf('spatial_json') >= 0
    && call.bodyKeys.indexOf('anchor_json') < 0           // 锚点不上送 → DB 锁死
    && sv.status.indexOf('已保存') >= 0
    && hint.indexOf('锚点') < 0
    && errors.length === 0;

  console.log(JSON.stringify({
    ok, residualUi, markers: mk,
    saveKeys: call ? call.bodyKeys : null, status: sv.status,
    hint, pageErrors: errors
  }));
  ws.close();
  process.exit(ok ? 0 : 1);
})().catch(e => { console.error('FATAL', e.message); process.exit(1); });