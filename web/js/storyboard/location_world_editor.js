// ============================
// location_world_editor.js - 场景（location）3D 空间面板 = 网页版编辑器宿主
//
// §30 彻底替换（GLB 唯一权威）：本面板不再是世界代码编辑器——主体是常驻
// iframe（/editor.html 网页版简易 Blender），location.glb_url（场景 GLB）
// 与 location.anchor_json（生成后锁定的双锚点，编辑器只读展示）是场景 3D
// 的唯一权威源。
// three_scene_code / three_scene_code_initial 世界代码全链路停读写
// （列保留，不破坏性迁移）。
//
// 流程：
//   1. open(opts) → GET /api/locations/{id}/spatial 取 glb_url + anchors；读取
//      不触发锚点生成，但刚保存过、后台正在补锚点时（§30.7.27，响应
//      anchor_generation=pending）本面板短轮询等它到位；
//   2. iframe 装载 editor.html?location_id&name&glb&readonly；
//   3. postMessage 握手：编辑器 ready → 下发鉴权 + 已存锚点（只读）；编辑器
//      保存（POST /api/locations/{id}/scene-asset，GLB+空间元数据落库，锚点
//      不上送保持锁定）→ 回传 saved → 本面板失效分镜预览/鸟瞰缓存并广播
//      location-world-changed；
//   4. 建模/导入 GLB/保存全在编辑器内完成（editor.html），锚点为生成后锁定的
//      机位（Image #82），本面板只管会话、鉴权、缓存失效与宿主通知。
//
//   5. 关闭前未保存提醒：任何改场景内容的操作（✨生成 / 对话改建模 / 手动增删复制 /
//      导入 GLB / 属性面板 / 拖拽旋转缩放）都在编辑器内置未保存标记。关闭入口
//      （✕ / 遮罩 / Esc）先发 zjt-editor-query-dirty 查询，有未保存改动且可保存时
//      弹「保存 / 不保存 / 取消」：保存走 zjt-editor-save-request（复用编辑器
//      「💾 保存场景」同一条落库路径），等 zjt-editor-saved 才真正关闭；
//      zjt-editor-save-failed 或超时则保持打开并提示。
//   6. 0° 照片视角覆盖范围：打开时读场景照片（reference_image）实际宽高比下发
//      编辑器（随 auth / zjt-editor-photo-aspect），编辑器按 0° 锚点机位画半透明
//      视锥体 + 地面覆盖扇形并裁剪到房间边界；取不到照片尺寸时按 16:9 兜底。
//
// 鉴权：token / user_id 由入口显式传入（opts.authToken / opts.userId），
// 缺 token 回退 localStorage。script_writer.js 的 AUTH_TOKEN / USER_ID 是
// 经典脚本顶层 const（不挂 window）——不能读 window.AUTH_TOKEN，undefined
// 会拼成 "Bearer undefined" 导致 422/401（2026-11-23 真机根因）。
//
// 会话隔离：SESSION 全局共享，open/close 递增单调 epoch；跨 await 操作与
// iframe 消息都校验 {epoch, locationId}——「打开 A→关闭→打开 B→A 晚到」
// 的消息/响应不得写 B 的状态；缓存失效与 location-world-changed 通知显式
// 携带捕获的 locationId。
// ============================

(function () {
  'use strict';

  const SESSION = {
    epoch: 0,
    locationId: '',
    locationName: '',
    auth: { token: '', userId: '' },
    readonly: false,
    glbUrl: '',
    anchors: null,        // {default, opposite}（编辑器摆点，anchor_json 同构）
    frameListener: null,  // iframe postMessage 监听器（close 时解绑）
    dirty: null,          // 编辑器最近一次上报的未保存状态（null=未知，查询超时的兜底）
    photoAspect: null,    // 场景照片宽高比（number|null）
    waiter: null,         // 等待中的 iframe 回执 {types, stamp, settle}
    confirmCancel: null,  // 未保存确认框打开时的 Esc 取消钩子
    closing: false,       // 关闭流程进行中（防重入）
  };

  function captureSession() {
    return { epoch: SESSION.epoch, locationId: SESSION.locationId };
  }

  /** await 后校验会话是否仍是发起时的那一个（open/close 都会使旧戳作废）。 */
  function isCurrentSession(stamp) {
    return !!stamp && SESSION.epoch === stamp.epoch && SESSION.locationId === stamp.locationId;
  }

  // ---------- 纯逻辑（window.__lweInternals 暴露给 vitest） ----------

  /** 归一化文本：null/undefined/空串/'undefined'/'null' 一律视为「没有」。
   *  location_id=0 哨兵同理——'0' 是 truthy，拼进 iframe URL 会让编辑器
   *  误当有效场景（2026-12 发现的哨兵 bug 口径）。 */
  function cleanText(value) {
    if (value == null) return '';
    const text = String(value).trim();
    return (text === '' || text === 'undefined' || text === 'null') ? '' : text;
  }

  /** 接口鉴权头。没有 token 就不带 Authorization（空值让服务端 cookie 翻译
   * 中间接管），绝不发 "Bearer <空>"；没有 user_id 就不带 X-User-Id。 */
  function buildAuthHeaders(auth) {
    const source = auth || {};
    const headers = {};
    const token = cleanText(source.token);
    if (token) {
      headers.Authorization = token.toLowerCase().startsWith('bearer ') ? token : `Bearer ${token}`;
    }
    const userId = cleanText(source.userId);
    if (userId) headers['X-User-Id'] = userId;
    return headers;
  }

  /** 从接口错误体取可读信息（{message} / {error} / {detail: 字符串} /
   * FastAPI 422 的 {detail: [{loc, msg}]}），取不到回退 HTTP 状态码。 */
  function responseErrorMessage(data, status) {
    if (data && typeof data === 'object') {
      if (typeof data.message === 'string' && data.message.trim()) return data.message.trim();
      if (typeof data.error === 'string' && data.error.trim()) return data.error.trim();
      if (typeof data.detail === 'string' && data.detail.trim()) return data.detail.trim();
      if (Array.isArray(data.detail)) {
        const parts = data.detail.map((item) => {
          if (!item || typeof item !== 'object') return String(item || '');
          const loc = Array.isArray(item.loc) ? item.loc.join('.') : '';
          return loc ? `${loc}: ${item.msg || ''}` : String(item.msg || '');
        }).filter(Boolean);
        if (parts.length) return parts.join('; ');
      }
    }
    return `HTTP ${status}`;
  }

  /** 编辑器 iframe 地址：/editor.html?location_id&name&glb&readonly&v=<时间戳>。
   *  locationId='0' 视为无效（哨兵值不进 URL）；缺省参数不拼。
   *  v= 是每次打开必变的缓存指纹：iframe src 由 JS 动态拼接、不经过服务端
   *  HTML 指纹替换，Ctrl+F5 也只强化顶层文档资源树、不覆盖动态 iframe 导航；
   *  服务端 FileResponse 默认只发 etag+last-modified（无 Cache-Control）时，
   *  浏览器启发式缓存会拿旧 editor.html 数小时不重验（2026-12-17「锚点拖不
   *  动」事故根因）。每次打开都变 URL，保证面板永远装载当前代码。 */
  function buildEditorFrameSrc(opts) {
    const source = opts || {};
    const params = [];
    const id = cleanText(source.locationId);
    if (id && id !== '0') params.push(`location_id=${encodeURIComponent(id)}`);
    const name = cleanText(source.locationName);
    if (name) params.push(`name=${encodeURIComponent(name)}`);
    const glb = cleanText(source.glbUrl);
    if (glb) params.push(`glb=${encodeURIComponent(glb)}`);
    if (source.readonly) params.push('readonly=1');
    params.push(`v=${Date.now()}`);
    return `/editor.html?${params.join('&')}`;
  }

  function _validAnchor(a) {
    return !!(a && typeof a === 'object' && a.eye && a.target
      && Number.isFinite(Number(a.eye.x)) && Number.isFinite(Number(a.eye.y)) && Number.isFinite(Number(a.eye.z))
      && Number.isFinite(Number(a.target.x)) && Number.isFinite(Number(a.target.y)) && Number.isFinite(Number(a.target.z)));
  }

  /** 锚点集合归一化（anchor_json / GET spatial 的 anchors 字段同构）：
   *  dict 或 JSON 字符串 → {default, opposite}（非法侧 null）；整体非法 → null。 */
  function normalizeAnchorSet(raw) {
    let data = raw;
    if (typeof data === 'string') {
      const text = data.trim();
      if (!text) return null;
      try { data = JSON.parse(text); } catch (_) { return null; }
    }
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
    const out = {
      default: _validAnchor(data.default) ? data.default : null,
      opposite: _validAnchor(data.opposite) ? data.opposite : null,
    };
    return (out.default || out.opposite) ? out : null;
  }

  /** 场景 3D 资产概览（宿主入口状态行用，§30 GLB 唯一权威）：
   *  hasScene = 绑定 GLB；锚点侧信息仅作补充展示。 */
  function summarizeSceneAsset(info) {
    const source = info || {};
    const glbUrl = cleanText(source.glbUrl);
    const anchors = normalizeAnchorSet(source.anchors);
    const anchorNames = [];
    if (anchors) {
      if (anchors.default) anchorNames.push('0°');
      if (anchors.opposite) anchorNames.push('180°');
    }
    return {
      hasScene: !!glbUrl,
      glbUrl,
      anchorNames,
      hasAnchor: anchorNames.length > 0,
    };
  }

  /** 场景照片宽高比：宽高都得是正数，否则 null（编辑器按 16:9 兜底）。 */
  function normalizePhotoAspect(width, height) {
    const w = Number(width);
    const h = Number(height);
    if (!Number.isFinite(w) || !Number.isFinite(h) || w <= 0 || h <= 0) return null;
    return w / h;
  }

  /** 0° 照片地址：锚点由 location.reference_image 推导（glb_anchor_service），
   *  与 GET /spatial 的 reference_image 同源；空值返回 ''。 */
  function pickPhotoUrl(data) {
    return cleanText((data || {}).reference_image);
  }

  /** 关闭前决策（纯逻辑）：无未保存改动 / 不能保存 → 直接关；否则弹三选一。 */
  function unsavedPromptDecision(state) {
    const source = state || {};
    if (!source.dirty) return 'close';
    return source.canSave ? 'prompt' : 'close';
  }

  /** 保存回执判定（纯逻辑）：saved=成功可关闭；failed=保存没成；timeout=没等到回执。 */
  function saveWaitOutcome(reply) {
    if (!reply) return 'timeout';
    return reply.type === 'zjt-editor-saved' ? 'saved' : 'failed';
  }

  // ---------- 文案 ----------

  /** 取 i18n 文案；键缺失时用中文兜底并做 {name} 插值。 */
  function tr(key, fallback, params) {
    let out = key;
    try {
      out = window.t ? window.t(key, params || {}) : key;
    } catch (_) {
      out = key;
    }
    if (!out || out === key) {
      out = String(fallback);
      if (params) {
        out = out.replace(/\{\{?(\w+)\}?}/g, (m, name) => (params[name] !== undefined ? params[name] : m));
      }
    }
    return out;
  }

  const UI_TEXT = {
    'lwe-close-btn': ['lwe_close', '✕'],
  };

  function setStatus(message, kind) {
    const box = document.getElementById('lwe-status');
    if (!box) return;
    box.textContent = message || '';
    box.className = 'lwe-status' + (kind ? ` is-${kind}` : '');
  }

  // ---------- DOM ----------

  function buildModal() {
    if (document.getElementById('location-world-editor-modal')) return;
    const wrap = document.createElement('div');
    wrap.id = 'location-world-editor-modal';
    wrap.className = 'modal';
    wrap.setAttribute('role', 'dialog');
    wrap.setAttribute('aria-modal', 'true');
    wrap.setAttribute('aria-labelledby', 'lwe-title');
    // 静态骨架：主体 = 编辑器 iframe 常驻主画布（§30），无世界代码文本域/
    // 对话坞/重放工具条——建模、保存全在编辑器内完成（锚点生成后锁定）。
    // 样式见 css/location_world_editor.css
    wrap.innerHTML = `
      <div class="modal-overlay" id="lwe-overlay"></div>
      <div class="modal-dialog lwe-dialog">
        <div class="modal-header">
          <h3 class="modal-title" id="lwe-title"></h3>
          <span class="lwe-mode-badge" id="lwe-mode-badge"></span>
          <button class="modal-close-btn" id="lwe-close-btn" type="button" aria-label="close"></button>
        </div>
        <div class="modal-body lwe-body">
          <div class="lwe-canvas-wrap" id="lwe-canvas-wrap">
            <iframe class="lwe-editor-frame" id="lwe-frame" title="3D 场景编辑器"></iframe>
            <div class="lwe-state" id="lwe-state" hidden>
              <div class="lwe-state-title" id="lwe-state-title"></div>
              <div class="lwe-state-desc" id="lwe-state-desc"></div>
            </div>
          </div>
          <div class="lwe-status" id="lwe-status" role="status" aria-live="polite"></div>
          <p class="lwe-note" id="lwe-note"></p>
        </div>
        <div class="lwe-confirm" id="lwe-confirm" hidden>
          <div class="lwe-confirm-box" role="alertdialog" aria-modal="true"
               aria-labelledby="lwe-confirm-title" aria-describedby="lwe-confirm-desc">
            <div class="lwe-confirm-title" id="lwe-confirm-title"></div>
            <div class="lwe-confirm-desc" id="lwe-confirm-desc"></div>
            <div class="lwe-confirm-actions">
              <button type="button" class="lwe-confirm-btn is-danger" id="lwe-confirm-discard"></button>
              <button type="button" class="lwe-confirm-btn" id="lwe-confirm-cancel"></button>
              <button type="button" class="lwe-confirm-btn is-primary" id="lwe-confirm-save"></button>
            </div>
          </div>
        </div>
      </div>`;
    document.body.appendChild(wrap);
    document.getElementById('lwe-close-btn').addEventListener('click', requestClose);
    document.getElementById('lwe-close-btn').title = tr('lwe_close_title', '关闭');
    document.getElementById('lwe-overlay').addEventListener('click', requestClose);
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || !isModalOpen()) return;
      // 确认框开着时 Esc = 取消确认（不触发关闭流程）
      if (SESSION.confirmCancel) { SESSION.confirmCancel(); return; }
      requestClose();
    });
    try {
      if (window.ZJTi18n && typeof window.ZJTi18n.on === 'function') {
        window.ZJTi18n.on('locale-changed', () => renderTexts());
      }
    } catch (_) { /* i18n 事件总线不可用时保持当前语言 */ }
  }

  function isModalOpen() {
    const modal = document.getElementById('location-world-editor-modal');
    return !!(modal && modal.classList.contains('show'));
  }

  /** 弹窗内随会话/语言变化的文案（标题、模式徽标、说明）。 */
  function renderTexts() {
    const s = SESSION;
    for (const id of Object.keys(UI_TEXT)) {
      const el = document.getElementById(id);
      if (el) el.textContent = tr(UI_TEXT[id][0], UI_TEXT[id][1]);
    }
    const title = document.getElementById('lwe-title');
    if (title) {
      title.textContent = tr('lwe_title', '3D 空间 — {name}', { name: s.locationName || '' });
    }
    const badge = document.getElementById('lwe-mode-badge');
    if (badge) {
      badge.textContent = s.readonly
        ? tr('lwe_mode_view', '仅查看')
        : tr('lwe_mode_edit', '可编辑');
    }
    const note = document.getElementById('lwe-note');
    if (note) {
      note.textContent = s.readonly
        ? tr('lwe_note_view', '网页版 3D 编辑器：左键拖拽转视角 · 滚轮缩放 · 右键平移。蓝色半透明视锥与地面扇形 = 0° 场景照片的视角覆盖范围。本场景 3D 以 GLB 为唯一权威。')
        : tr('lwe_note_edit', '网页版 3D 编辑器：建模/导入 GLB，点「💾 保存场景」落库（GLB + 世界坐标空间元数据）；0°/180° 锚点为生成后锁定的机位，编辑器内不可改动。蓝色半透明视锥与地面扇形 = 0° 场景照片的视角覆盖范围。左键拖拽转视角 · 滚轮缩放 · 右键平移。');
    }
  }

  function showState(kind, title, desc) {
    const box = document.getElementById('lwe-state');
    if (!box) return;
    box.hidden = false;
    const titleEl = document.getElementById('lwe-state-title');
    const descEl = document.getElementById('lwe-state-desc');
    if (titleEl) titleEl.textContent = title || '';
    if (descEl) descEl.textContent = desc || '';
    box.className = 'lwe-state' + (kind ? ` is-${kind}` : '');
  }

  function hideState() {
    const box = document.getElementById('lwe-state');
    if (box) box.hidden = true;
  }

  // ---------- 网络与通知 ----------

  async function requestJson(url, options) {
    const opts = options || {};
    const response = await fetch(url, {
      ...opts,
      headers: { ...buildAuthHeaders(SESSION.auth), ...(opts.headers || {}) },
    });
    let data = null;
    try {
      data = await response.json();
    } catch (_) {
      data = null;
    }
    const failed = !response.ok
      || (data && data.success === false)
      || (data && data.code != null && data.code !== 0);
    if (failed) throw new Error(responseErrorMessage(data, response.status));
    return data || {};
  }

  /** 场景 3D 资产变更后的失效链：分镜 previewCache、世界重放缓存、鸟瞰缓存。
   *  locationId 显式传入（捕获自会话）：旧会话晚到的回调失效的是旧场景缓存。 */
  async function invalidateCaches(locationId) {
    try {
      const spatial = await import('/js/storyboard/spatial_3d_preview.js');
      spatial.invalidateSpatialPreviewCache();
      spatial.invalidateWorldReplayCache(locationId);
    } catch (_) { /* 分镜模块不可用（本页无分镜缓存）时跳过 */ }
    try {
      const topview = await import('/js/storyboard/three_topview_capture.js');
      if (typeof topview.resetTopViewCache === 'function') topview.resetTopViewCache();
    } catch (_) { /* 鸟瞰缓存属工作流页面，缺失不影响本页 */ }
  }

  /** 通知宿主页面：3D 状态行据此刷新。detail 显式携带捕获的
   *  locationId/glbUrl/anchors——晚到的旧会话回调不得读 SESSION。 */
  function notifyChanged(action, info) {
    const detail = info || {};
    try {
      document.dispatchEvent(new CustomEvent('location-world-changed', {
        detail: {
          locationId: detail.locationId,
          action,
          hasScene: !!detail.hasScene,
          glbUrl: cleanText(detail.glbUrl),
          anchors: detail.anchors || null,
        },
      }));
    } catch (_) { /* 宿主未监听时无影响 */ }
  }

  // ---------- iframe 会话 ----------

  function unbindFrameListener() {
    if (SESSION.frameListener) {
      window.removeEventListener('message', SESSION.frameListener);
      SESSION.frameListener = null;
    }
  }

  /** iframe postMessage 握手（§30）：
   *  ready → 下发鉴权 + 已存锚点；saved → 更新会话资产、失效缓存、广播。
   *  只认本弹窗 iframe 的 source 与当前 locationId（旧场景晚到消息丢弃）。 */
  function bindFrameListener() {
    unbindFrameListener();
    const listener = (event) => {
      if (event.origin !== window.location.origin) return;
      const frame = document.getElementById('lwe-frame');
      if (!frame || !frame.contentWindow || event.source !== frame.contentWindow) return;
      const s = SESSION;
      const d = event.data || {};
      const id = cleanText(d.location_id);
      if (id && s.locationId && id !== s.locationId) return;
      // 关闭前「保存 / 查询」在等的回执：命中即结算（会话已换则作废）
      const waiter = s.waiter;
      const settleWaiter = (type) => {
        if (waiter && waiter.types.includes(type) && isCurrentSession(waiter.stamp)) {
          waiter.settle(d);
        }
      };
      if (d.type === 'zjt-editor-dirty') {   // 编辑器主动上报（查询超时时的兜底依据）
        s.dirty = !!d.dirty;
        return;
      }
      if (d.type === 'zjt-editor-dirty-state' || d.type === 'zjt-editor-save-failed') {
        settleWaiter(d.type);
        return;
      }
      if (d.type === 'zjt-editor-ready') {
        try {
          frame.contentWindow.postMessage({
            type: 'zjt-editor-auth',
            token: s.auth.token,
            userId: s.auth.userId,
            anchors: s.anchors,
            photoAspect: s.photoAspect,
          }, window.location.origin);
        } catch (_) { /* iframe 未就绪时丢弃（编辑器会重试或用户重开） */ }
        return;
      }
      if (d.type === 'zjt-editor-saved') {
        s.dirty = false;
        s.glbUrl = cleanText(d.glbUrl);
        s.anchors = normalizeAnchorSet(d.anchors);
        const stamp = captureSession();
        setStatus(tr('lwe_saved', '✅ 场景 3D 资产已保存'), 'success');
        invalidateCaches(stamp.locationId).then(() => {
          if (!isCurrentSession(stamp)) return;
          notifyChanged('saved', {
            locationId: stamp.locationId,
            hasScene: !!s.glbUrl,
            glbUrl: s.glbUrl,
            anchors: s.anchors,
          });
        });
        // 首次保存的 GLB 场景还没有锚点：服务端保存后即后台生成（§30.7.27），轮询等它到位
        if (!s.anchors && s.glbUrl) startAnchorPolling(stamp, 'pending');
        settleWaiter(d.type);   // 关闭前选「保存」等的就是这条回执
      }
    };
    SESSION.frameListener = listener;
    window.addEventListener('message', listener);
  }

  // ---------- 锚点后台生成轮询（§30.7.27） ----------

  // 轮询窗口须盖住 VL 整链最坏耗时（真机单次 15~37 秒，链路总超时 100 秒），
  // 否则锚点稍后到手了面板却已收手
  const ANCHOR_POLL_DELAY_MS = 3000;
  const ANCHOR_POLL_MAX_ATTEMPTS = 40;

  /** 单次轮询的决策（纯逻辑，vitest）：apply=锚点到手；wait=仍在生成；
   *  stop=服务端不在生成（没保存过 / 布局为空 / 生成失败退避 / 非创建者），收手。 */
  function anchorPollDecision(data) {
    const source = data || {};
    const anchors = normalizeAnchorSet(
      source.anchors != null ? source.anchors : source.anchor_json);
    if (anchors) return { action: 'apply', anchors };
    return {
      action: cleanText(source.anchor_generation) === 'pending' ? 'wait' : 'stop',
      anchors: null,
    };
  }

  /** 把锚点下发给编辑器 iframe（专用消息，编辑器按 changed 重画静态标记）。 */
  function postAnchorsToFrame(anchors) {
    const frame = document.getElementById('lwe-frame');
    if (!frame || !frame.contentWindow) return;
    try {
      frame.contentWindow.postMessage(
        { type: 'zjt-editor-anchors', anchors }, window.location.origin);
    } catch (_) { /* iframe 已卸载时丢弃（下次打开面板会重新下发） */ }
  }

  /** 锚点由服务端在创建者**保存场景**时后台按世界元数据补（VL 看场景照片
   *  推照片机位，生成后锁定；摆完再首次保存，读取不触发），结果晚于首屏到达。
   *  generation=pending（刚保存过、后台正在生成）才轮询；到手即下发 iframe、
   *  失效 3D 缓存并通知宿主页面。旧会话晚到的响应一律丢弃。 */
  async function startAnchorPolling(stamp, generation) {
    if (cleanText(generation) !== 'pending' || !stamp || !stamp.locationId) return;
    setStatus(tr('lwe_anchor_generating', '⏳ 正在按场景照片生成 0°/180° 锚点…'));
    for (let attempt = 0; attempt < ANCHOR_POLL_MAX_ATTEMPTS; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, ANCHOR_POLL_DELAY_MS));
      if (!isCurrentSession(stamp)) return;
      let data = null;
      let failed = false;
      try {
        data = await requestJson(`/api/locations/${stamp.locationId}/spatial`);
      } catch (_) {
        failed = true;
      }
      if (!isCurrentSession(stamp)) return;
      if (failed) {
        setStatus(tr('lwe_anchor_failed', '锚点暂未生成，在编辑器里重新「保存场景」即可重试'), 'warning');
        return;
      }
      const decision = anchorPollDecision(data);
      if (decision.action === 'wait') continue;
      if (decision.action === 'apply') {
        SESSION.anchors = decision.anchors;
        postAnchorsToFrame(decision.anchors);
        setStatus(tr('lwe_anchor_generated', '✅ 场景锚点已生成并锁定'), 'success');
        await invalidateCaches(stamp.locationId);
        if (!isCurrentSession(stamp)) return;
        notifyChanged('saved', {
          locationId: stamp.locationId,
          hasScene: !!SESSION.glbUrl,
          glbUrl: SESSION.glbUrl,
          anchors: decision.anchors,
        });
        return;
      }
      setStatus(tr('lwe_anchor_failed', '锚点暂未生成，在编辑器里重新「保存场景」即可重试'), 'warning');
      return;
    }
    if (isCurrentSession(stamp)) {
      setStatus(tr('lwe_anchor_slow', '锚点仍在生成，稍后重新打开本面板查看'), 'warning');
    }
  }

  function setFrameSrc() {
    const frame = document.getElementById('lwe-frame');
    if (!frame) return;
    frame.src = buildEditorFrameSrc({
      locationId: SESSION.locationId,
      locationName: SESSION.locationName,
      glbUrl: SESSION.glbUrl,
      readonly: SESSION.readonly,
    });
  }

  // ---------- 打开 / 关闭 ----------

  async function openLocationWorldEditor(opts) {
    buildModal();
    const s = SESSION;
    s.epoch += 1;
    s.locationId = cleanText(opts && opts.locationId);
    s.locationName = cleanText(opts && opts.locationName);
    s.auth = {
      token: cleanText(opts && opts.authToken),
      userId: cleanText(opts && opts.userId),
    };
    s.readonly = !!(opts && opts.readonly);
    s.glbUrl = '';
    s.anchors = null;
    s.dirty = null;
    s.photoAspect = null;
    // 会话戳必须在字段赋值之后捕获：GET /spatial 用 stamp.locationId，
    // 捕获早了会拿上一个场景的 id（首次打开为空 → /api/locations//spatial）
    const stamp = captureSession();

    setStatus('');
    renderTexts();
    bindFrameListener();
    const frame = document.getElementById('lwe-frame');
    if (frame) frame.src = 'about:blank';
    const modal = document.getElementById('location-world-editor-modal');
    if (modal) modal.classList.add('show');

    if (!s.locationId || s.locationId === '0') {
      showState('error', tr('lwe_missing_location', '该场景尚未入库（无场景 ID），请先保存场景'), '');
      return;
    }
    if (!s.auth.userId) {
      showState('error', tr('lwe_missing_user', '缺少用户标识（user_id），无法访问 3D 空间'), '');
      return;
    }

    showState('loading', tr('lwe_loading', '正在加载 3D 空间…'), '');
    try {
      const data = await requestJson(`/api/locations/${stamp.locationId}/spatial`);
      // await 期间可能已关闭并打开别的场景：旧会话不得再写 iframe/状态
      if (!isCurrentSession(stamp)) return;
      s.glbUrl = cleanText(data.glb_url);
      s.anchors = normalizeAnchorSet(
        data.anchors != null ? data.anchors : data.anchor_json);
      hideState();
      setFrameSrc();
      // 0° 照片视角覆盖范围的画幅：按场景照片实际尺寸取（取不到 → 编辑器 16:9 兜底）
      loadPhotoAspect(pickPhotoUrl(data)).then((aspect) => {
        if (!isCurrentSession(stamp)) return;
        s.photoAspect = aspect;
        if (aspect) postToFrame({ type: 'zjt-editor-photo-aspect', photoAspect: aspect });
      });
      // 刚保存过、后台正在补锚点（§30.7.27）：弹窗内短轮询等它到位；读取本身不触发生成
      startAnchorPolling(stamp, data.anchor_generation);
    } catch (error) {
      if (!isCurrentSession(stamp)) return;
      showState('error', tr('lwe_load_fail', '3D 空间加载失败'),
        (error && error.message) || String(error));
      setStatus(`${tr('lwe_load_fail', '3D 空间加载失败')}: ${(error && error.message) || error}`, 'error');
    }
  }

  // ---------- 未保存确认框（保存 / 不保存 / 取消） ----------

  /** 弹三选一确认框，resolve 'save' | 'discard' | 'cancel'。
   *  Esc 走 SESSION.confirmCancel（= 取消）；弹窗被别处直接关掉时也按取消结算。 */
  function askUnsaved() {
    return new Promise((resolve) => {
      const box = document.getElementById('lwe-confirm');
      if (!box) { resolve('cancel'); return; }
      const title = document.getElementById('lwe-confirm-title');
      const desc = document.getElementById('lwe-confirm-desc');
      const btnSave = document.getElementById('lwe-confirm-save');
      const btnDiscard = document.getElementById('lwe-confirm-discard');
      const btnCancel = document.getElementById('lwe-confirm-cancel');
      if (title) title.textContent = tr('lwe_unsaved_title', '场景有未保存的改动');
      if (desc) desc.textContent = tr('lwe_unsaved_desc', '关闭前要先保存吗？不保存的话，这些改动会丢失。');
      if (btnSave) btnSave.textContent = tr('lwe_unsaved_save', '保存');
      if (btnDiscard) btnDiscard.textContent = tr('lwe_unsaved_discard', '不保存');
      if (btnCancel) btnCancel.textContent = tr('lwe_unsaved_cancel', '取消');
      const finish = (choice) => {
        SESSION.confirmCancel = null;
        box.hidden = true;
        btnSave.onclick = btnDiscard.onclick = btnCancel.onclick = null;
        resolve(choice);
      };
      btnSave.onclick = () => finish('save');
      btnDiscard.onclick = () => finish('discard');
      btnCancel.onclick = () => finish('cancel');
      SESSION.confirmCancel = () => finish('cancel');
      box.hidden = false;
      btnSave.focus();
    });
  }

  // ---------- 与编辑器 iframe 的回执配对（查询未保存 / 请求保存） ----------

  const DIRTY_QUERY_TIMEOUT_MS = 800;     // 查询未保存状态：编辑器没回就按最近一次上报兜底
  const SAVE_WAIT_TIMEOUT_MS = 90000;     // 保存 = 导出 GLB + 上传，给足时间；超时不算成功
  const PHOTO_ASPECT_TIMEOUT_MS = 8000;   // 读场景照片尺寸的上限

  /** 等编辑器回执：types 命中其一即结算；超时 / 会话失效回 null。 */
  function waitForFrameMessage(types, timeoutMs) {
    const wanted = Array.isArray(types) ? types : [types];
    return new Promise((resolve) => {
      const stamp = captureSession();
      let timer = null;
      const waiter = {
        types: wanted,
        stamp,
        settle: (value) => {
          if (timer) clearTimeout(timer);
          if (SESSION.waiter === waiter) SESSION.waiter = null;
          resolve(value);
        },
      };
      SESSION.waiter = waiter;
      timer = setTimeout(() => waiter.settle(null), timeoutMs);
    });
  }

  function postToFrame(message) {
    const frame = document.getElementById('lwe-frame');
    if (!frame || !frame.contentWindow) return false;
    try {
      frame.contentWindow.postMessage(message, window.location.origin);
      return true;
    } catch (_) {
      return false;   // iframe 已卸载 / 跨源：本次请求作废
    }
  }

  /** 关闭前问编辑器有没有未保存改动。查询超时（iframe 未就绪 / 卡住）时按最近一次
   *  上报兜底：曾报过 dirty 且没收到过清除 → 当作有未保存，宁可多问一次也不丢改动。 */
  async function queryEditorDirty() {
    const wait = waitForFrameMessage('zjt-editor-dirty-state', DIRTY_QUERY_TIMEOUT_MS);
    if (!postToFrame({ type: 'zjt-editor-query-dirty' })) {
      return { dirty: SESSION.dirty === true, canSave: !SESSION.readonly };
    }
    const reply = await wait;
    if (reply) {
      SESSION.dirty = !!reply.dirty;
      return { dirty: !!reply.dirty, canSave: !!reply.canSave };
    }
    return { dirty: SESSION.dirty === true, canSave: !SESSION.readonly };
  }

  /** 请编辑器保存（复用「💾 保存场景」同一条落库路径），等回执判定结果。 */
  async function requestEditorSave() {
    const wait = waitForFrameMessage(
      ['zjt-editor-saved', 'zjt-editor-save-failed'], SAVE_WAIT_TIMEOUT_MS);
    if (!postToFrame({ type: 'zjt-editor-save-request' })) {
      return { outcome: 'failed', reason: '' };
    }
    setStatus(tr('lwe_saving', '⏳ 正在保存场景…'));
    const reply = await wait;
    return { outcome: saveWaitOutcome(reply), reason: cleanText(reply && reply.reason) };
  }

  /** 读场景照片实际尺寸 → 宽高比（number|null）。照片与锚点生成同源
   *  （location.reference_image，静态目录直出），<img> 即可取尺寸，不需要鉴权头。 */
  function loadPhotoAspect(url) {
    const src = cleanText(url);
    if (!src) return Promise.resolve(null);
    return new Promise((resolve) => {
      const img = new Image();
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        resolve(value);
      };
      const timer = setTimeout(() => finish(null), PHOTO_ASPECT_TIMEOUT_MS);
      img.onload = () => finish(normalizePhotoAspect(img.naturalWidth, img.naturalHeight));
      img.onerror = () => finish(null);
      img.src = src;
    });
  }

  /** 关闭入口（✕ / 遮罩 / Esc）：有未保存改动先问「保存 / 不保存 / 取消」。
   *  关闭流程进行中忽略重复触发；任何一步回来会话已换（弹窗被别处关掉）即收手。 */
  async function requestClose() {
    if (!isModalOpen() || SESSION.closing) return;
    SESSION.closing = true;
    const stamp = captureSession();
    try {
      const state = await queryEditorDirty();
      if (!isCurrentSession(stamp)) return;
      if (unsavedPromptDecision(state) === 'close') {
        closeLocationWorldEditor();
        return;
      }
      const choice = await askUnsaved();
      if (!isCurrentSession(stamp)) return;
      if (choice === 'discard') {
        closeLocationWorldEditor();
        return;
      }
      if (choice !== 'save') return;   // 取消：弹窗保持打开
      const result = await requestEditorSave();
      if (!isCurrentSession(stamp)) return;
      if (result.outcome === 'saved') {
        closeLocationWorldEditor();
        return;
      }
      if (result.outcome === 'timeout') {
        setStatus(tr('lwe_save_unconfirmed',
          '保存结果未确认，弹窗保持打开——请在编辑器里确认是否已保存'), 'warning');
      } else {
        setStatus(tr('lwe_save_failed', '保存失败，弹窗保持打开：{reason}', {
          reason: result.reason || tr('lwe_save_failed_unknown', '未知原因'),
        }), 'error');
      }
    } catch (error) {
      // 关闭流程自身出错：保持打开（不静默丢改动），提示后用户可再点一次关闭
      try { console.error('[lwe] requestClose failed', error); } catch (_) { /* noop */ }
      if (isCurrentSession(stamp)) {
        setStatus(tr('lwe_close_error', '关闭流程出错，弹窗保持打开——请再点一次关闭'), 'error');
      }
    } finally {
      SESSION.closing = false;
    }
  }

  function closeLocationWorldEditor() {
    const s = SESSION;
    // 确认框 / 等待中的回执一并作废（按取消 / 无回执结算，避免悬挂）
    if (s.confirmCancel) s.confirmCancel();
    if (s.waiter) s.waiter.settle(null);
    // 关闭递增会话序号：晚到的 GET 响应/iframe 消息据此判定会话失效
    s.epoch += 1;
    unbindFrameListener();
    const modal = document.getElementById('location-world-editor-modal');
    if (modal) modal.classList.remove('show');
    const frame = document.getElementById('lwe-frame');
    // 停掉编辑器 WebGL 上下文（about:blank 卸载 iframe 文档）
    if (frame) frame.src = 'about:blank';
    hideState();
    setStatus('');
    s.glbUrl = '';
    s.anchors = null;
    s.dirty = null;
    s.photoAspect = null;
    s.closing = false;
  }

  /** 宿主入口状态行文案（§30 GLB 唯一权威）：有 GLB = 已有 3D 空间。 */
  function describeScene(info) {
    const summary = summarizeSceneAsset(info);
    if (!summary.hasScene) return tr('lwe_entry_absent', '暂无 3D 空间');
    return tr('lwe_entry_present_glb', '已有 3D 空间（GLB 环境）');
  }

  // 纯逻辑测试钩子（仅 vitest 使用，生产不依赖）
  window.__lweInternals = {
    anchorPollDecision,
    buildAuthHeaders,
    buildEditorFrameSrc,
    cleanText,
    normalizeAnchorSet,
    normalizePhotoAspect,
    pickPhotoUrl,
    responseErrorMessage,
    saveWaitOutcome,
    summarizeSceneAsset,
    unsavedPromptDecision,
  };

  window.openLocationWorldEditor = openLocationWorldEditor;
  window.closeLocationWorldEditor = closeLocationWorldEditor;
  // 宿主页面（script_writer.js）入口状态行用
  window.LocationWorldEditor = {
    open: openLocationWorldEditor,
    close: closeLocationWorldEditor,
    describeScene,
    summarizeSceneAsset,
  };
})();