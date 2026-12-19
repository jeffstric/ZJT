// 无头真机验证：serializeSceneToSpec 对 GLB 嵌套层级必须扫得到家具。
// 流程：buildSceneFromSpec 建场景 → GLTFExporter 导出二进制 GLB → 清空
// modelRoot → GLTFLoader.parse 回灌（= 重开已保存场景的嵌套层级）→
// serializeSceneToSpec 必须非 null 且含全部家具名 + rotation_y。
// 回归守护：只扫 modelRoot.children 第一层的旧实现会返回 null（误判新建
// 模式整屋重建，用户实测 bug）。用法: node cdp_serialize.js [pageUrl]
const WebSocket = require('D:/code/comfyui_server18/node_modules/ws');

// 时间戳防 Chrome 启发式缓存（editor.html 无 Cache-Control，profile 内会复用旧副本）
const PAGE_URL = process.argv[2]
  || 'http://127.0.0.1:13018/editor.html?t=' + Date.now();

const SPEC = {
  room: { width: 5.0, depth: 4.0, height: 2.8 },
  floor_color: '#8a7a66',
  wall_color: '#d8d2c8',
  objects: [
    { name: '床', type: 'box', size: [1.5, 0.5, 2.0], position: [-1.0, 0.25, -1.0], color: '#a08060' },
    { name: '电视机', type: 'box', size: [0.6, 0.5, 0.4], position: [1.0, 0.25, 0.5], color: '#707070', rotation_y: 1.57 },
    { name: '折叠旧桌子', type: 'box', size: [1.0, 0.75, 0.6], position: [0.0, 0.375, 1.0], color: '#907050' }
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
    if (r.exceptionDetails) {
      return { __exc: (r.exceptionDetails.exception && r.exceptionDetails.exception.description)
        || r.exceptionDetails.text };
    }
    if (!r.result) return { __cdpErr: JSON.stringify(r.error || r).slice(0, 300) };
    return r.result.result ? r.result.result.value : undefined;
  };

  await new Promise(res => ws.on('open', res));
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Page.navigate', { url: PAGE_URL });

  let ready = false;
  for (let i = 0; i < 40 && !ready; i++) {
    await sleep(500);
    ready = await evalJS('!!(window.__editorDebug && window.__editorDebug.serializeSceneToSpec)');
  }
  if (!ready) { console.log(JSON.stringify({ ok: false, why: 'editorDebug not ready', errors })); process.exit(3); }

  // 1) 建场景 2) 导出 GLB 3) 清空 modelRoot 4) parse 回灌（嵌套层级=重开已保存场景）
  const roundTrip = await evalJS(`(async () => {
    const D = window.__editorDebug;
    D.buildSceneFromSpec(${JSON.stringify(SPEC)});
    const mr = D.modelRoot;
    const pre = mr.children.map(c => c.name + ':' + c.type + (c.isMesh ? ':mesh' : ''));
    // 直接序列化（✨生成拼装形态：家具为直接子级 Mesh）
    const direct = D.serializeSceneToSpec();
    const directNames = direct ? direct.objects.map(o => o.name) : null;
    const directTv = direct ? (direct.objects || []).find(o => o.name === '电视机') : null;
    const ab = await new Promise((res, rej) => {
      try { new THREE.GLTFExporter().parse(mr, (b) => res(b), { binary: true }); }
      catch (e) { rej(e); }
    });
    while (mr.children.length) mr.remove(mr.children[0]);
    await new Promise((res, rej) => {
      new THREE.GLTFLoader().parse(ab, '', (g) => { mr.add(g.scene); res(); }, (e) => rej(e));
    });
    const post = [];
    mr.traverse(o => post.push(o.name + ':' + o.type + (o.isMesh ? ':mesh' : '')));
    const s = D.serializeSceneToSpec();
    if (!s) return { null: true, pre, post };
    const tv = (s.objects || []).find(o => o.name === '电视机');
    // 家具节点选择语义：大纲行不含部件 Mesh；部件 Mesh 能解析回所属家具 Group
    const furnNames = D.listFurnitureNodes().map(n => n.name);
    let partResolved = null;
    mr.traverse(o => {
      if (!partResolved && o.isMesh && /^mesh_/.test(o.name)) {
        const top = D.furnitureNode(o);
        partResolved = { part: o.name, top: top.name, topIsGroup: !!top.isGroup };
      }
    });
    return {
      null: false,
      names: (s.objects || []).map(o => o.name),
      tvRotation: tv ? tv.rotation_y : null,
      directNames, directTvRotation: directTv ? directTv.rotation_y : null,
      furnNames, partResolved,
      room: s.room, pre, post
    };
  })()`);

  const rt = roundTrip || {};
  // 5) modify 差量应用守护：旋转电视+删除桌子 → 不整屋重建，精细部件保留
  const applyCheck = await evalJS(`(() => {
    const D = window.__editorDebug;
    if (typeof D.applyModifySpec !== 'function') return { exc: 'no applyModifySpec' };
    const countParts = (name) => {
      const n = D.listFurnitureNodes().find(x => x.name === name);
      if (!n) return -1;
      let c = 0; n.traverse(o => { if (o.isMesh) c++; });
      return c;
    };
    const oldS = D.serializeSceneToSpec();
    if (!oldS) return { null: true };
    const tvPartsBefore = countParts('电视机');
    const bedBefore = D.listFurnitureNodes().find(n => n.name === '床');
    const bedPos = bedBefore ? bedBefore.position.toArray() : null;
    const newS = JSON.parse(JSON.stringify(oldS));
    newS.objects = newS.objects.filter(o => o.name !== '折叠旧桌子');
    const tvE = newS.objects.find(o => o.name === '电视机');
    tvE.rotation_y = 0.7;
    const applied = D.applyModifySpec(oldS, newS);
    const names = D.listFurnitureNodes().map(n => n.name);
    const tv = D.listFurnitureNodes().find(n => n.name === '电视机');
    const bed = D.listFurnitureNodes().find(n => n.name === '床');
    return {
      applied, names,
      tvRot: tv ? +tv.rotation.y.toFixed(3) : null,
      tvPartsBefore, tvPartsAfter: countParts('电视机'),
      bedUnmoved: !!(bed && bedPos &&
        bed.position.distanceTo(new THREE.Vector3().fromArray(bedPos)) < 1e-6),
      tableGone: !names.includes('折叠旧桌子')
    };
  })()`);
  const ap = applyCheck || {};
  const applyOk = !ap.null && ap.applied >= 2
    && Math.abs((ap.tvRot || 0) - 0.7) < 0.01
    && ap.tvPartsAfter === ap.tvPartsBefore && ap.tvPartsBefore > 1
    && ap.bedUnmoved && ap.tableGone
    && (ap.names || []).includes('床');

  // 6) 旋转操作守护：属性面板旋转 XYZ 字段齐全（r128 Euler 无 getComponent
  //    曾导致面板截断）+ 快速旋转按钮绕 Y 步进生效
  const rotCheck = await evalJS(`(() => {
    const D = window.__editorDebug;
    const tv = D.listFurnitureNodes().find(n => n.name === '电视机');
    if (!tv) return { exc: 'no tv' };
    D.select(tv);
    const props = document.getElementById('props');
    const labels = [...props.querySelectorAll('label span')].map(s => s.textContent);
    const before = tv.rotation.y;
    document.getElementById('rotP90').click();
    return { labels, before: +before.toFixed(3), after: +tv.rotation.y.toFixed(3) };
  })()`);
  const rc = rotCheck || {};
  const rotOk = (rc.labels || []).includes('旋转X(°)') && (rc.labels || []).includes('旋转Y(°)')
    && (rc.labels || []).includes('旋转Z(°)') && (rc.labels || []).includes('缩放Z')
    && Math.abs((rc.after - rc.before) - Math.PI / 2) < 0.01;

  // 7) 球面四方向手柄守护：旋转模式显示球 + 恰好 4 个方向手柄；
  //    rotateSelDir(90) 绕 Y 步进 π/2；⇆ 按钮移动/旋转互切
  const sphereCheck = await evalJS(`(() => {
    const D = window.__editorDebug;
    const tv = D.listFurnitureNodes().find(n => n.name === '电视机');
    if (!tv) return { exc: 'no tv' };
    D.select(tv);
    document.getElementById('mRot').click();
    const sphVisible = !!D.rotSphere.visible;
    const handles = D.rotHandles.length;   // 用户定稿：球面四方向 −90/+90/−15/+15
    const degs = D.rotHandles.map(h => h.userData.deg).sort((a, b) => a - b);
    const y0 = tv.rotation.y;
    const stepped = D.rotateSelDir(90);
    const dy = +(tv.rotation.y - y0).toFixed(3);
    document.getElementById('mToggle').click();   // rotate → translate
    const modeAfter1 = D.gizmoMode;
    const sphHiddenAfter = !D.rotSphere.visible;
    document.getElementById('mToggle').click();   // translate → rotate
    const modeAfter2 = D.gizmoMode;
    document.getElementById('mMove').click();     // 收尾回移动模式
    return { sphVisible, handles, degs, stepped, dy, modeAfter1, sphHiddenAfter, modeAfter2 };
  })()`);
  const sc = sphereCheck || {};
  const sphereOk = sc.sphVisible === true && sc.handles === 4
    && JSON.stringify(sc.degs) === JSON.stringify([-90, -15, 15, 90])
    && sc.stepped === true && Math.abs(sc.dy - Math.PI / 2) < 0.01
    && sc.modeAfter1 === 'translate' && sc.sphHiddenAfter === true
    && sc.modeAfter2 === 'rotate';

  // 8) 真鼠标点按球面方向箭头：dispatchMouseEvent 点中某个手柄 → 步进旋转生效。
  //    命中点用网格 raycast 反查手柄弧段（等两帧保证 matrixWorld 最新）。
  const dragPre = await evalJS(`(async () => {
    const D = window.__editorDebug;
    const tv = D.listFurnitureNodes().find(n => n.name === '电视机');
    if (!tv) return { exc: 'no tv' };
    D.select(tv);
    document.getElementById('mRot').click();
    if (!D.rotSphere.visible) return { exc: 'sphere not visible' };
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    const rc = D.canvas.getBoundingClientRect();   // 注意：#view 里第一个 canvas 是方位指示器 axisGizmo
    const ray = new THREE.Raycaster();
    let hit = null;
    for (let gy = 0.1; gy <= 0.9 && !hit; gy += 0.02) {
      for (let gx = 0.1; gx <= 0.9 && !hit; gx += 0.02) {
        ray.setFromCamera(new THREE.Vector2(gx * 2 - 1, 1 - gy * 2), D.camera);
        const hs = ray.intersectObjects(D.rotHandles, true);
        if (hs.length) {
          let g = hs[0].object;
          while (g && g.userData.deg === undefined) g = g.parent;
          if (g) hit = { x: rc.left + gx * rc.width, y: rc.top + gy * rc.height, deg: g.userData.deg };
        }
      }
    }
    if (!hit) return { exc: 'no on-screen handle point' };
    return { x: hit.x, y: hit.y, deg: hit.deg, y0: tv.rotation.y };
  })()`);
  const dp = dragPre || {};
  let dragOk = false;
  if (!dp.exc && dp.x != null) {
    await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: dp.x, y: dp.y, button: 'left', buttons: 1, clickCount: 1 });
    await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: dp.x, y: dp.y, button: 'left', buttons: 0, clickCount: 1 });
    const dragPost = await evalJS(`(() => {
      const D = window.__editorDebug;
      const tv = D.listFurnitureNodes().find(n => n.name === '电视机');
      return { y1: tv.rotation.y,
               status: document.getElementById('status').textContent };
    })()`);
    dragOk = !!(dragPost && Math.abs((dragPost.y1 - dp.y0) - dp.deg * Math.PI / 180) < 0.01
      && /已旋转/.test(dragPost.status || ''));
    dp.dragPost = dragPost;
  }

  // 9) 选中物件默认回移动模式 + 左栏「移动/旋转」按钮可用且高亮同步
  const modeCheck = await evalJS(`(() => {
    const D = window.__editorDebug;
    const tv = D.listFurnitureNodes().find(n => n.name === '电视机');
    if (!tv) return { exc: 'no tv' };
    document.getElementById('lmRot').click();
    const rotOn = D.gizmoMode === 'rotate';
    const hintNoSel = /先点选物件/.test(document.getElementById('status').textContent) || !!D.rotSphere.visible;
    D.select(tv);
    const backToMove = D.gizmoMode === 'translate';
    const lmOn = document.getElementById('lmMove').classList.contains('on')
      && !document.getElementById('mRot').classList.contains('on');
    document.getElementById('lmMove').click();
    const moveWorks = D.gizmoMode === 'translate';
    return { rotOn, hintNoSel, backToMove, lmOn, moveWorks };
  })()`);
  const mc = modeCheck || {};
  const modeOk = mc.rotOn === true && mc.hintNoSel === true && mc.backToMove === true
    && mc.lmOn === true && mc.moveWorks === true;

  const FURN = ['床', '电视机', '折叠旧桌子'];
  const furnOk = FURN.every(n => (rt.furnNames || []).includes(n))
    && !(rt.furnNames || []).some(n => /^mesh_/.test(n));
  const partOk = !!rt.partResolved && FURN.includes(rt.partResolved.top)
    && rt.partResolved.topIsGroup;
  const good = !rt.null
    && (rt.names || []).includes('床') && (rt.names || []).includes('电视机')
    && (rt.names || []).includes('折叠旧桌子')
    && Math.abs((rt.tvRotation || 0) - 1.57) < 0.05
    && (rt.directNames || []).length === 3
    && Math.abs((rt.directTvRotation || 0) - 1.57) < 0.05
    && furnOk && partOk && applyOk && rotOk && sphereOk && dragOk && modeOk;
  console.log(JSON.stringify({
    ok: good, roundTrip, applyCheck: ap, rotCheck: rc, sphereCheck: sc,
    realDrag: dp, modeCheck: mc, pageErrors: errors
  }));
  process.exit(good ? 0 : 5);
})().catch(e => { console.error('FATAL', e.message); process.exit(1); });