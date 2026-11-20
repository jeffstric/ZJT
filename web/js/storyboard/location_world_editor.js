// ============================
// location_world_editor.js - 场景（location）级 3D 布景世界编辑器
//
// 位置：剧本工作台场景查看/编辑处的「3D 空间」入口
// （script_writer.js showLocationViewer/showLocationEditor 注入按钮）。
//
// 能力（location_3d_space_design.md §5.2）：
//   1. 渲染 location.three_scene_code 布景世界（复用
//      storyboard/spatial_3d_preview.js 的沙箱重放：startScene/makeStage/
//      makeProp/setAnchor 与分镜 3D 渲染零差异）；
//   2. 双锚点机位（§2.4：0° default 蓝 / 180° opposite 红）只读 gizmo +
//      3D 拖拽改位（拖 XZ 平面改 eye，target 不动），拖改实时反映在
//      setAnchor 行；不含演员——演员站位在分镜里（§2.1）；
//   3. 世界代码文本编辑（布景增删移的入口：makeStage/makeProp 是代码真源，
//      文本编辑 = 布景编辑；不含 setCamera，机位由 setAnchor 承载）；
//   4. 保存 PUT /api/locations/{id}（body 带 three_scene_code）：后端校验
//      双锚点约束/入口完整性/叙事态残留（全 warning 不阻断），保存响应
//      world_updated=true 时失效分镜预览缓存、世界重放缓存与鸟瞰缓存，
//      并提示「本场景所有故事板的分镜 3D 截图已过期」；
//   5. 「返回初始」：location.three_scene_code_initial（首次上提的世界
//      副本，手编后一键回退）。
// ============================

(function () {
  'use strict';

  const SESSION = {
    locationId: null,
    locationName: '',
    worldCode: '',
    initialCode: '',
    anchors: { default: null, opposite: null },
    THREE: null,
    scene: null,
    camera: null,
    renderer: null,
    root: null,
    raycaster: null,
    dragTarget: null,
    dragging: false,
    orbit: { theta: 0.6, phi: 1.05, radius: 10, target: { x: 0, y: 0.8, z: 0 } },
    raf: null,
    dirty: false,
  };

  function tr(key, fallback) {
    return (window.t && window.t(key) !== key) ? window.t(key) : fallback;
  }

  function toast(message, kind) {
    if (typeof window.showToast === 'function') {
      window.showToast(message, kind || 'info');
      return;
    }
    // script_writer 页面兜底
    console.log('[' + (kind || 'info') + ']', message);
  }

  function escHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function formatSetAnchorLine(name, anchor) {
    const e = anchor.eye;
    const t = anchor.target;
    const n = (v) => (Number(v) || 0).toFixed(3);
    return `setAnchor('${name}', ${n(e.x)}, ${n(e.y)}, ${n(e.z)}, ${n(t.x)}, ${n(t.y)}, ${n(t.z)}, ${(Number(anchor.fov) || 45).toFixed(1)});`;
  }

  /** 锚点改动写回世界代码：剥掉旧 setAnchor 行，追加新行到末尾（§2.4 载体）。 */
  function rewriteAnchorLines(worldCode, anchors) {
    const lines = String(worldCode || '').split('\n')
      .filter((line) => !/setAnchor\s*\(/.test(line));
    for (const name of ['default', 'opposite']) {
      if (anchors[name]) lines.push(formatSetAnchorLine(name, anchors[name]));
    }
    return lines.join('\n');
  }

  // ---------- DOM ----------

  function buildModal() {
    if (document.getElementById('location-world-editor-modal')) return;
    const wrap = document.createElement('div');
    wrap.id = 'location-world-editor-modal';
    wrap.className = 'modal';
    wrap.style.display = 'none';
    wrap.innerHTML = `
      <div class="modal-overlay" id="lwe-overlay"></div>
      <div class="modal-dialog" style="width: min(1080px, 94vw); max-height: 92vh;">
        <div class="modal-header">
          <h3 class="modal-title" id="lwe-title">🌍 3D 空间</h3>
          <button class="modal-close-btn" id="lwe-close-btn" type="button">✕</button>
        </div>
        <div class="modal-body" style="padding: 12px;">
          <div id="lwe-canvas-wrap" style="position: relative; height: 52vh; min-height: 320px;
              border-radius: 8px; overflow: hidden; background: #101826; cursor: grab;">
            <canvas id="lwe-canvas" style="width: 100%; height: 100%; display: block;"></canvas>
            <div id="lwe-hint" style="position: absolute; left: 10px; top: 10px; font-size: 12px;
                color: #cbd5e1; background: rgba(16,24,38,.72); padding: 6px 10px; border-radius: 6px;
                pointer-events: none; line-height: 1.6;"></div>
            <div id="lwe-warnings" style="position: absolute; left: 10px; bottom: 10px; right: 10px;
                font-size: 12px; color: #fbbf24; pointer-events: none;"></div>
          </div>
          <details id="lwe-code-details" style="margin-top: 10px;">
            <summary style="cursor: pointer; font-size: 13px; color: #94a3b8;">
              世界代码（布景真源：startScene + makeStage/makeProp + setAnchor 双锚点）</summary>
            <textarea id="lwe-code" spellcheck="false" style="width: 100%; height: 180px; margin-top: 8px;
                font-family: Consolas, Menlo, monospace; font-size: 12px; border-radius: 6px;
                background: #0b1220; color: #e2e8f0; border: 1px solid #334155; padding: 8px;"></textarea>
          </details>
          <div style="display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap;">
            <button type="button" class="btn btn-secondary" id="lwe-reload-btn">🔄 重放预览</button>
            <button type="button" class="btn btn-secondary" id="lwe-initial-btn">↩️ 返回初始</button>
            <span style="flex: 1;"></span>
            <button type="button" class="btn btn-primary" id="lwe-save-btn">💾 保存世界</button>
          </div>
          <p id="lwe-note" style="font-size: 12px; color: #64748b; margin-top: 8px; line-height: 1.7;"></p>
        </div>
      </div>`;
    document.body.appendChild(wrap);
    document.getElementById('lwe-close-btn').addEventListener('click', closeLocationWorldEditor);
    document.getElementById('lwe-overlay').addEventListener('click', closeLocationWorldEditor);
    document.getElementById('lwe-reload-btn').addEventListener('click', () => reloadPreview(true));
    document.getElementById('lwe-initial-btn').addEventListener('click', restoreInitialWorld);
    document.getElementById('lwe-save-btn').addEventListener('click', saveWorld);
  }

  // ---------- 3D 会话 ----------

  function disposeRoot(root, THREE) {
    if (!root) return;
    root.traverse((node) => {
      if (node.userData && (node.userData.isWorldClone || node.userData.isCameraGizmo)) return;
      if (node.geometry) node.geometry.dispose();
      const materials = Array.isArray(node.material) ? node.material : [node.material];
      for (const material of materials) {
        if (!material) continue;
        if (material.map) material.map.dispose();
        material.dispose();
      }
    });
  }

  async function reloadPreview(fromCodeText) {
    const s = SESSION;
    if (fromCodeText) {
      const box = document.getElementById('lwe-code');
      s.worldCode = String(box.value || '').trim();
      s.dirty = true;
    }
    const THREE = s.THREE;
    // 清理旧场景对象
    if (s.scene && s.root) {
      s.scene.remove(s.root);
      disposeRoot(s.root, THREE);
      s.root = null;
    }
    // 重放世界（独立会话：编辑器代码真源在本模块，不走分镜预览缓存）
    const { replayWorldCode } = await import('/js/storyboard/spatial_3d_preview.js');
    const replay = replayWorldCode(THREE, s.worldCode);
    s.anchors = {
      default: replay.ctx.anchors.default || null,
      opposite: replay.ctx.anchors.opposite || null,
    };
    s.root = replay.ctx.root;
    s.scene.add(s.root);
    // 双锚点 gizmo（可拖：dragKind='anchor'）
    const { makeAnchorGizmo } = await import('/js/storyboard/spatial_3d_preview.js');
    for (const name of ['default', 'opposite']) {
      const gizmo = makeAnchorGizmo(THREE, name, s.anchors[name]);
      if (!gizmo) continue;
      gizmo.userData.anchorName = name;
      const pin = gizmo.children[gizmo.children.length - 2]; // pin（label 前）
      if (pin && pin.position) pin.userData = { ...(pin.userData || {}), dragKind: 'anchor' };
      s.root.add(gizmo);
    }
    renderWarnings();
    frameAll();
  }

  function renderWarnings() {
    const s = SESSION;
    const box = document.getElementById('lwe-warnings');
    const warnings = (window.__lweSavedWarnings || []).filter((w) => w && w.severity !== 'error');
    if (!warnings.length) {
      box.textContent = '';
      return;
    }
    box.innerHTML = warnings.map((w) => `⚠ ${escHtml(w.message)}`).join('<br>');
  }

  function frameAll() {
    const s = SESSION;
    const THREE = s.THREE;
    const box = new THREE.Box3 ? null : null; // r128 Box3 在 UMD 全量包内
    let minX = Infinity, maxX = -Infinity, minZ = Infinity, maxZ = -Infinity;
    s.root.traverse((node) => {
      if (!node.position) return;
      minX = Math.min(minX, node.position.x - 1);
      maxX = Math.max(maxX, node.position.x + 1);
      minZ = Math.min(minZ, node.position.z - 1);
      maxZ = Math.max(maxZ, node.position.z + 1);
    });
    if (!isFinite(minX)) { minX = -3; maxX = 3; minZ = -3; maxZ = 3; }
    s.orbit.target = { x: (minX + maxX) / 2, y: 0.8, z: (minZ + maxZ) / 2 };
    s.orbit.radius = Math.max(Math.hypot(maxX - minX, maxZ - minZ) * 0.9, 6);
    applyOrbit();
  }

  function applyOrbit() {
    const s = SESSION;
    const o = s.orbit;
    const eye = {
      x: o.target.x + o.radius * Math.sin(o.phi) * Math.sin(o.theta),
      y: o.target.y + o.radius * Math.cos(o.phi),
      z: o.target.z + o.radius * Math.sin(o.phi) * Math.cos(o.theta),
    };
    s.camera.position.set(eye.x, eye.y, eye.z);
    s.camera.lookAt(o.target.x, o.target.y, o.target.z);
  }

  function animate() {
    const s = SESSION;
    if (!SESSION.renderer) return;
    SESSION.raf = requestAnimationFrame(animate);
    SESSION.renderer.render(SESSION.scene, SESSION.camera);
  }

  // ---------- 拖拽（锚点 gizmo + 轨道） ----------

  function pointerPos(event) {
    const canvas = document.getElementById('lwe-canvas');
    const rect = canvas.getBoundingClientRect();
    return {
      x: ((event.clientX - rect.left) / rect.width) * 2 - 1,
      y: -((event.clientY - rect.top) / rect.height) * 2 + 1,
    };
  }

  function onPointerDown(event) {
    const s = SESSION;
    if (!s.raycaster) return;
    const pos = pointerPos(event);
    s.raycaster.setFromCamera({ x: pos.x, y: pos.y }, s.camera);
    const anchorsRoot = s.root;
    if (!anchorsRoot) return;
    // 先试锚点拖拽（gizmo pin 带 dragKind='anchor'），未命中走轨道旋转
    const hits = s.raycaster.intersectObject(anchorsRoot, true);
    for (const hit of hits || []) {
      let node = hit.object;
      while (node) {
        if (node.userData && node.userData.dragKind === 'anchor') {
          s.dragTarget = node;
          s.dragging = true;
          document.getElementById('lwe-canvas-wrap').style.cursor = 'grabbing';
          event.preventDefault();
          return;
        }
        node = node.parent;
      }
    }
    s.dragTarget = null;
    s.dragging = true; // 轨道模式
    s._orbitStart = { x: event.clientX, y: event.clientY, theta: s.orbit.theta, phi: s.orbit.phi };
  }

  function onPointerMove(event) {
    const s = SESSION;
    if (!s.dragging) return;
    if (s.dragTarget) {
      // 拖锚点：射线与地面 (y=eye.y) 平面求交，改 eye（target 不动）
      const pos = pointerPos(event);
      s.raycaster.setFromCamera({ x: pos.x, y: pos.y }, s.camera);
      const origin = s.raycaster.ray.origin;
      const dir = s.raycaster.ray.direction;
      const planeY = s.dragTarget.position.y;
      if (Math.abs(dir.y) < 1e-5) return;
      const t = (planeY - origin.y) / dir.y;
      if (t <= 0) return;
      const name = s.dragTarget.userData.anchorName;
      const anchor = s.anchors[name];
      if (!anchor) return;
      anchor.eye.x = Number((origin.x + dir.x * t).toFixed(2));
      anchor.eye.z = Number((origin.z + dir.z * t).toFixed(2));
      s.worldCode = rewriteAnchorLines(s.worldCode, s.anchors);
      document.getElementById('lwe-code').value = s.worldCode;
      s.dirty = true;
      // 实时反映 gizmo 位置（短线随 eye 变化需重建——轻量重放由松手触发，
      // 拖动中只挪 pin）
      s.dragTarget.position.set(anchor.eye.x, anchor.eye.y, anchor.eye.z);
      return;
    }
    if (s._orbitStart) {
      const dx = event.clientX - s._orbitStart.x;
      const dy = event.clientY - s._orbitStart.y;
      s.orbit.theta = s._orbitStart.theta - dx * 0.008;
      s.orbit.phi = Math.min(Math.max(s._orbitStart.phi - dy * 0.006, 0.15), Math.PI - 0.15);
      applyOrbit();
    }
  }

  function onPointerUp() {
    const s = SESSION;
    if (!s.dragging) return;
    const movedAnchor = s.dragTarget;
    s.dragging = false;
    s.dragTarget = null;
    s._orbitStart = null;
    const wrap = document.getElementById('lwe-canvas-wrap');
    if (wrap) wrap.style.cursor = 'grab';
    if (movedAnchor) reloadPreview(false); // 松手重放：锚点短线/朝向实时反映
  }

  function onWheel(event) {
    const s = SESSION;
    if (!s.camera) return;
    s.orbit.radius = Math.min(Math.max(s.orbit.radius + event.deltaY * 0.01, 2), 60);
    applyOrbit();
    event.preventDefault();
  }

  // ---------- 动作 ----------

  function restoreInitialWorld() {
    const s = SESSION;
    if (!s.initialCode) {
      toast(tr('lwe_no_initial', '本场景没有初始世界副本（首次上提前手编的世界无法回退）'), 'info');
      return;
    }
    s.worldCode = s.initialCode;
    document.getElementById('lwe-code').value = s.worldCode;
    s.dirty = true;
    reloadPreview(false);
    toast(tr('lwe_restored', '已载入初始世界（尚未保存）'), 'info');
  }

  async function saveWorld() {
    const s = SESSION;
    const code = String(document.getElementById('lwe-code').value || '').trim();
    try {
      const form = new FormData();
      form.append('three_scene_code', code);
      const response = await fetch(`/api/locations/${s.locationId}`, {
        method: 'PUT',
        headers: {
          'Authorization': `Bearer ${window.AUTH_TOKEN}`,
          'X-User-Id': String(window.USER_ID || ''),
        },
        body: form,
      });
      const data = await response.json();
      if (!response.ok || (data.code != null && data.code !== 0)) {
        throw new Error(data.message || data.error || `HTTP ${response.status}`);
      }
      s.worldCode = code;
      window.__lweSavedWarnings = data.world_warnings || [];
      renderWarnings();
      // 世界保存后的失效链（§5.1/§7）：分镜 previewCache、世界重放缓存、
      // 鸟瞰缓存；已落库的机位截图是旧世界像素，提示用户重新生成
      try {
        const spatial = await import('/js/storyboard/spatial_3d_preview.js');
        spatial.invalidateSpatialPreviewCache();
        spatial.invalidateWorldReplayCache(s.locationId);
      } catch (_) { /* 分镜模块不可用（剧本工作台无分镜缓存）时跳过 */ }
      try {
        const topview = await import('/js/storyboard/three_topview_capture.js');
        if (typeof topview.resetTopViewCache === 'function') topview.resetTopViewCache();
      } catch (_) { /* 工作流页面才需要鸟瞰缓存失效 */ }
      toast(tr('lwe_saved', '场景 3D 世界已保存——本场景所有故事板的分镜共享此世界，'
        + '已生成的 3D 截图已过期，建议重新生成'), 'success');
      s.dirty = false;
    } catch (error) {
      toast(`${tr('lwe_save_fail', '保存失败')}: ${error.message || error}`, 'error');
    }
  }

  // ---------- 开关 ----------

  async function openLocationWorldEditor(options) {
    const opts = options || {};
    if (!opts.locationId) {
      toast(tr('lwe_missing_location', '该场景尚未入库（无场景 ID），请先保存场景'), 'error');
      return;
    }
    buildModal();
    const modal = document.getElementById('location-world-editor-modal');
    modal.style.display = 'block';
    document.getElementById('lwe-title').textContent =
      `🌍 3D 空间 — ${opts.locationName || ''}`;
    document.getElementById('lwe-note').textContent = tr('lwe_note',
      '蓝点 = 0° 场景库照片拍摄点（可拖拽），红点 = 180° 桶图拍摄点；演员站位不在这里'
      + '（属分镜叙事态）。布景增删移直接编辑世界代码，改完点「重放预览」。保存会影响'
      + '引用本场景的所有故事板。');
    window.__lweSavedWarnings = [];
    renderWarnings();

    // 拉取世界
    const response = await fetch(`/api/locations/${opts.locationId}/spatial`, {
      headers: {
        'Authorization': `Bearer ${window.AUTH_TOKEN}`,
        'X-User-Id': String(window.USER_ID || ''),
      },
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.success === false) {
      toast(data.message || `HTTP ${response.status}`, 'error');
      return;
    }
    SESSION.locationId = opts.locationId;
    SESSION.locationName = (data.location && data.location.name) || opts.locationName || '';
    SESSION.worldCode = String(data.three_scene_code || '');
    SESSION.initialCode = String(data.three_scene_code_initial || '');
    const codeBox = document.getElementById('lwe-code');
    codeBox.value = SESSION.worldCode;
    codeBox.addEventListener('change', () => { SESSION.dirty = true; });

    // 3D 初始化（three.js r128 UMD 懒加载）
    const { loadThree } = await import('/js/storyboard/spatial_3d_preview.js');
    const THREE = await loadThree();
    SESSION.THREE = THREE;
    const canvas = document.getElementById('lwe-canvas');
    if (SESSION.renderer) {
      SESSION.renderer.dispose();
      cancelAnimationFrame(SESSION.raf);
    }
    SESSION.renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
    SESSION.renderer.setClearColor(0x101826, 0.92);
    SESSION.scene = new THREE.Scene();
    SESSION.scene.add(new THREE.AmbientLight(0xffffff, 0.72));
    const sun = new THREE.DirectionalLight(0xffffff, 0.85);
    sun.position.set(6, 10, 8);
    SESSION.scene.add(sun);
    SESSION.camera = new THREE.PerspectiveCamera(50, 1, 0.05, 300);
    SESSION.raycaster = new THREE.Raycaster();
    resizeRenderer();
    bindPointer();
    await reloadPreview(false);
    cancelAnimationFrame(SESSION.raf);
    animate();
  }

  function resizeRenderer() {
    const s = SESSION;
    if (!s.renderer || !s.camera) return;
    const canvas = document.getElementById('lwe-canvas');
    const wrap = document.getElementById('lwe-canvas-wrap');
    const width = wrap.clientWidth || 800;
    const height = wrap.clientHeight || 480;
    s.renderer.setSize(width, height, false);
    s.camera.aspect = width / Math.max(height, 1);
    s.camera.updateProjectionMatrix();
  }

  function bindPointer() {
    const canvas = document.getElementById('lwe-canvas');
    canvas.removeEventListener('pointerdown', onPointerDown);
    canvas.addEventListener('pointerdown', onPointerDown);
    window.removeEventListener('pointermove', onPointerMove);
    window.addEventListener('pointermove', onPointerMove);
    window.removeEventListener('pointerup', onPointerUp);
    window.addEventListener('pointerup', onPointerUp);
    canvas.removeEventListener('wheel', onWheel);
    canvas.addEventListener('wheel', onWheel, { passive: false });
    window.removeEventListener('resize', resizeRenderer);
    window.addEventListener('resize', resizeRenderer);
  }

  function closeLocationWorldEditor() {
    const modal = document.getElementById('location-world-editor-modal');
    if (modal) modal.style.display = 'none';
    if (SESSION.raf) cancelAnimationFrame(SESSION.raf);
    SESSION.raf = null;
    if (SESSION.renderer) {
      SESSION.renderer.dispose();
      SESSION.renderer = null;
    }
    SESSION.dragging = false;
    SESSION.dragTarget = null;
  }

  // 纯逻辑测试钩子（仅 vitest 使用，生产不依赖）
  window.__lweInternals = {
    formatSetAnchorLine,
    rewriteAnchorLines,
  };

  window.openLocationWorldEditor = openLocationWorldEditor;
  window.closeLocationWorldEditor = closeLocationWorldEditor;
})();
