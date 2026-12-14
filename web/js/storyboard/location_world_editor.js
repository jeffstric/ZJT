// ============================
// location_world_editor.js - 场景（location）级 3D 空间查看/编辑器
//
// 位置：剧本工作台「查看场景」弹窗（只读）与「编辑场景」表单（可改）的
// 「3D 空间」入口（script_writer.js setupLocationWorldEntry 接线）。
//
// 能力（location_3d_space_design.md §5.2）：
//   1. 渲染 location.three_scene_code 布景世界（复用
//      storyboard/spatial_3d_preview.js 的沙箱重放 replayWorldCode，与分镜
//      3D 渲染零差异）；左键拖拽旋转 / 滚轮缩放 / 右键或 Shift 拖拽平移；
//   2. 双锚点机位（§2.4：0° default 蓝 / 180° opposite 红）gizmo + 3D 拖拽
//      改位（拖「眼高」水平面改 eye 的 XZ，target 不动），拖改实时写回
//      setAnchor 行；不含演员——演员站位在分镜里（§2.1）；
//   3. 世界代码文本编辑（makeStage/makeProp 是布景真源，文本编辑 = 布景
//      增删移；不含 setCamera，机位由 setAnchor 承载）；
//   4. 保存 PUT /api/locations/{id}（three_scene_code）：后端校验双锚点约束/
//      入口完整性/叙事态残留（全 warning 不阻断）；保存或删除后失效分镜
//      预览缓存、世界重放缓存与鸟瞰缓存；
//   5. 「返回初始」：location.three_scene_code_initial（首次上提的世界副本）；
//   6. 「删除 3D 空间」DELETE /api/locations/{id}/spatial（§4.5）：世界 /
//      初始副本 / 门位登记整体清空，场景回到「从未上提」状态；
//   7. 暂无 3D 空间的空态提示；
//   8. 「生成 3D 空间」POST /api/locations/{id}/spatial/generate（§4.6）：
//      视觉模型看场景默认图生成布景世界，不依赖剧本拆分；已有世界时二次
//      确认覆盖。入口行可带 autoGenerate 打开编辑器后直接开始。
//
// 鉴权：token / user_id 由入口显式传入（opts.authToken / opts.userId），
// 缺 token 回退 localStorage。本页 script_writer.js 的 AUTH_TOKEN / USER_ID
// 是经典脚本顶层 const（词法作用域，不挂 window）——不能读 window.AUTH_TOKEN：
// undefined 会被拼成 "Bearer undefined"，服务端当作无效 token 且跳过
// cookie 翻译 → 422/401（2026-11-23 真机复现的入口失效根因）。
//
// 会话隔离：SESSION 全局共享，open/close 递增单调 epoch；所有跨 await 的
// 操作（open/ensureEngine/空间 GET/replay/generate/save/delete）捕获
// {epoch, locationId} 并在 await 后校验——「生成 A→关闭→打开 B→A 晚到」
// 的旧回调不得写 B 的代码框/savedCode/诊断/状态/root/RAF/busy；缓存失效与
// location-world-changed 通知显式携带捕获的 locationId/worldCode 照发。
// ============================

(function () {
  'use strict';

  const ANCHOR_HANDLE_RADIUS = 0.38;  // 锚点拖拽把手半径（米）：pin 本体太小不好点中
  const ORBIT_MIN_RADIUS = 2;
  const ORBIT_MAX_RADIUS = 60;
  const UP = { x: 0, y: 1, z: 0 };

  const SESSION = {
    epoch: 0,             // 单调会话序号：每次 open/close 递增，旧会话的异步回调据此作废
    locationId: null,
    locationName: '',
    readonly: false,
    auth: { token: '', userId: '' },
    worldCode: '',          // 世界代码框当前内容（重放 / 保存的代码真源）
    savedCode: '',          // 库里当前的世界代码（未保存修改的判定基准）
    initialCode: '',
    hasWorld: false,        // false = 「暂无 3D 空间」空态
    referenceImage: '',     // 场景默认图（生成 3D 空间的输入；空 = 不能生成）
    generating: false,      // 正在按默认图生成（按钮文案 / 加载态）
    modifying: false,       // 正在按修改意见改写（不改库，只回填代码框 + 重放）
    autoGenerate: false,    // 入口带 autoGenerate：打开并加载完成后直接开始生成
    anchors: { default: null, opposite: null },
    diagnostics: [],
    THREE: null,
    scene: null,
    camera: null,
    renderer: null,
    raycaster: null,
    root: null,
    anchorHandles: [],
    dragMode: null,         // 'anchor' | 'orbit' | 'pan' | null
    dragTarget: null,
    dragStart: null,
    orbit: { theta: 0.6, phi: 1.05, radius: 10, target: { x: 0, y: 0.8, z: 0 } },
    raf: null,
    busy: false,
    confirmYes: null,
    confirmNo: null,
    chatPending: false,   // 对话调整请求进行中（允许关闭弹窗，晚到回调按会话作废）
    chatHistory: [],      // 本次打开后的对话 [{role, content}]，给 LLM 理解指代
    chatUndo: [],         // 每次应用对话调整前的代码快照（最多 10 份）
  };

  // ---------- 会话戳（防「A 生成→关闭→打开 B→A 晚到写 B UI」竞态） ----------
  //
  // SESSION 是全局共享的：生成 A 途中关闭弹窗再打开 B，A 的 await 回调晚到
  // 时 SESSION 里已是 B 的 locationId/代码框——旧回调若直接写 SESSION/DOM，
  // 会把 A 的世界写进 B 的编辑器，用户再点保存就覆盖 B。所有跨 await 的
  // 操作在发起时捕获 {epoch, locationId}，await 后先校验再写；缓存失效与
  // location-world-changed 通知显式携带捕获值（生成中允许关闭，完成后仍要
  // 落库通知），但不触碰新会话的 UI/状态。

  /** 捕获当前会话戳（异步操作发起时调用）。 */
  function captureSession() {
    return { epoch: SESSION.epoch, locationId: SESSION.locationId };
  }

  /** await 后校验会话是否仍是发起时的那一个（open/close 都会使旧戳作废）。 */
  function isCurrentSession(stamp) {
    return !!stamp && SESSION.epoch === stamp.epoch && SESSION.locationId === stamp.locationId;
  }

  // ---------- 纯逻辑（window.__lweInternals 暴露给 vitest） ----------

  /** 初始轨道方位角（纯函数，供 vitest）：优先取 default 锚点（=0° 场景照片
   *  拍摄点，setAnchor 双锚点 §2.4）相对取景中心的方位——编辑器一打开就从
   *  「照片那一侧」看向房间，左右/0°180° 与故事板预览及参考照片一致。
   *  2026-12-01 真机：固定 theta=0.6 从对角看，几何正确的世界也呈现「桌右
   *  床左、0°/180° 颠倒」的镜像观感（305室内投诉根因）。无锚点/退化时回退 0.6。 */
  function initialOrbitTheta(anchorEye, center) {
    const cx = Number(center && center.x) || 0;
    const cz = Number(center && center.z) || 0;
    const ex = Number(anchorEye && anchorEye.x);
    const ez = Number(anchorEye && anchorEye.z);
    const dx = ex - cx;
    const dz = ez - cz;
    if (!Number.isFinite(dx) || !Number.isFinite(dz) || Math.hypot(dx, dz) < 1e-3) {
      return 0.6;
    }
    return Math.atan2(dx, dz);
  }

  /** 归一化文本：null/undefined/空串/'undefined'/'null' 一律视为「没有」。 */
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
      if (anchors && anchors[name]) lines.push(formatSetAnchorLine(name, anchors[name]));
    }
    return lines.join('\n');
  }

  /** 世界代码概览（入口状态行用）：是否有世界、布景/道具数量、锚点名。
   * 只做字符串级统计，整行注释不计。 */
  function summarizeWorldCode(code) {
    const text = String(code == null ? '' : code).replace(/^\s*\/\/.*$/gm, '');
    const count = (pattern) => {
      const re = new RegExp(pattern.source, 'g');
      let total = 0;
      while (re.exec(text)) total += 1;
      return total;
    };
    const anchorNames = [];
    const anchorRe = /(?:^|[^A-Za-z0-9_$])setAnchor\s*\(\s*['"]([^'"]+)['"]/g;
    let match;
    while ((match = anchorRe.exec(text))) anchorNames.push(match[1]);
    return {
      hasWorld: text.trim() !== '',
      stageCount: count(/(?:^|[^A-Za-z0-9_$])makeStage\s*\(/),
      propCount: count(/(?:^|[^A-Za-z0-9_$])makeProp\s*\(/),
      anchorNames,
    };
  }

  /** 代码文本换行归一化为 LF。库里可能存 CRLF（浏览器 FormData 发文本字段
   *  时规范要求 CRLF；2026-11-24 之前编辑器保存的世界即如此），而 textarea
   *  读出恒为 LF——不归一则「未保存修改 / 已是初始世界」的逐字比较永远不成立。 */
  function normalizeCodeText(text) {
    return String(text == null ? '' : text).replace(/\r\n?/g, '\n');
  }

  /** 诊断项归一化：非对象/无消息的项丢弃，缺 severity 按 warning。 */
  function normalizeDiagnostics(items) {
    const list = Array.isArray(items) ? items : [];
    return list
      .filter((item) => item && typeof item === 'object' && typeof item.message === 'string' && item.message.trim())
      .map((item) => ({
        code: cleanText(item.code),
        // 三级：error / warning / info；info 是说明性消息（入口候选、锚点来源），
        // 不能降级成 warning——否则说明文字会被渲染成黄色告警
        severity: ['error', 'warning', 'info'].includes(item.severity) ? item.severity : 'warning',
        message: item.message.trim(),
      }));
  }

  /** 「生成 3D 空间」按钮的文案与可用性（纯函数，vitest 覆盖）。
   *  只读模式整组编辑按钮隐藏，这里不判断。*/
  function generateButtonState(state) {
    const source = state || {};
    if (source.generating) return { text: 'generating', disabled: true };
    if (!source.referenceImage) return { text: source.hasWorld ? 'regenerate' : 'generate', disabled: true };
    return { text: source.hasWorld ? 'regenerate' : 'generate', disabled: !!source.busy };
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

  // 弹窗静态文案：元素 id → [i18n 键, 中文兜底]
  const UI_TEXT = {
    'lwe-reload-btn': ['lwe_btn_reload', '🔄 重放预览'],
    'lwe-frame-btn': ['lwe_btn_frame', '🎯 复位视角'],
    'lwe-initial-btn': ['lwe_btn_initial', '↩️ 返回初始'],
    'lwe-delete-btn': ['lwe_btn_delete', '🗑 删除 3D 空间'],
    'lwe-save-btn': ['lwe_btn_save', '💾 保存世界'],
    'lwe-modify-send': ['lwe_modify_send', '整段改写'],
    'lwe-confirm-no': ['lwe_btn_cancel', '取消'],
    'lwe-code-summary': ['lwe_code_summary',
      '世界代码（布景真源：startScene + makeStage/makeProp + setAnchor 双锚点）'],
    'lwe-close-btn': ['lwe_close', '✕'],
    'lwe-chat-title': ['lwe_chat_title', '💬 对话调整布景'],
    'lwe-chat-send': ['lwe_chat_send', '发送'],
    'lwe-chat-undo': ['lwe_chat_undo', '↩️ 撤销上次调整'],
    'lwe-chat-hint': ['lwe_chat_hint',
      '可增加、删除、移动场景里的物件/体块；调整先在预览生效，点「保存世界」后同步到所有分镜。Enter 发送，Shift+Enter 换行。'],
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
    // 静态骨架（不含动态内容，文案由 renderTexts 以 textContent 写入）；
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
            <canvas class="lwe-canvas" id="lwe-canvas"></canvas>
            <div class="lwe-legend" id="lwe-hint"></div>
            <div class="lwe-state" id="lwe-state" hidden>
              <div class="lwe-state-title" id="lwe-state-title"></div>
              <div class="lwe-state-desc" id="lwe-state-desc"></div>
            </div>
            <div class="lwe-warnings" id="lwe-warnings"></div>
          </div>
          <div class="lwe-chatbar" id="lwe-chatbar">
            <input class="lwe-modify-input" id="lwe-modify-input" type="text"
              maxlength="500" autocomplete="off" spellcheck="false">
            <button class="btn btn-primary btn-sm lwe-modify-send" id="lwe-modify-send" type="button"></button>
          </div>
          <details class="lwe-code-details" id="lwe-code-details">
            <summary id="lwe-code-summary"></summary>
            <textarea class="lwe-code" id="lwe-code" spellcheck="false"></textarea>
          </details>
          <div class="lwe-confirm" id="lwe-confirm" hidden>
            <span class="lwe-confirm-text" id="lwe-confirm-text"></span>
            <button class="btn btn-secondary btn-sm" id="lwe-confirm-no" type="button"></button>
            <button class="btn lwe-btn-danger is-armed btn-sm" id="lwe-confirm-yes" type="button"></button>
          </div>
          <div class="lwe-toolbar">
            <button class="btn lwe-btn-generate btn-sm" id="lwe-generate-btn" type="button"></button>
            <button class="btn btn-secondary btn-sm" id="lwe-reload-btn" type="button"></button>
            <button class="btn btn-secondary btn-sm" id="lwe-frame-btn" type="button"></button>
            <button class="btn btn-secondary btn-sm" id="lwe-initial-btn" type="button"></button>
            <span class="lwe-toolbar-spacer"></span>
            <button class="btn lwe-btn-danger btn-sm" id="lwe-delete-btn" type="button"></button>
            <button class="btn btn-primary btn-sm" id="lwe-save-btn" type="button"></button>
          </div>
          <div class="lwe-status" id="lwe-status" role="status" aria-live="polite"></div>
          <div class="lwe-chat" id="lwe-chat">
            <div class="lwe-chat-head">
              <span class="lwe-chat-title" id="lwe-chat-title"></span>
              <button class="btn btn-secondary btn-sm lwe-chat-undo" id="lwe-chat-undo" type="button" hidden></button>
            </div>
            <div class="lwe-chat-messages" id="lwe-chat-messages" aria-live="polite" hidden></div>
            <div class="lwe-chat-input-row">
              <textarea class="lwe-chat-input" id="lwe-chat-input" rows="1"
                maxlength="500" spellcheck="false"></textarea>
              <button class="btn btn-primary btn-sm" id="lwe-chat-send" type="button"></button>
            </div>
            <p class="lwe-chat-hint" id="lwe-chat-hint"></p>
          </div>
          <p class="lwe-note" id="lwe-note"></p>
        </div>
      </div>`;
    document.body.appendChild(wrap);
    document.getElementById('lwe-close-btn').addEventListener('click', requestClose);
    document.getElementById('lwe-close-btn').title = tr('lwe_close_title', '关闭');
    document.getElementById('lwe-overlay').addEventListener('click', requestClose);
    document.getElementById('lwe-confirm-no').addEventListener('click', () => {
      const onNo = SESSION.confirmNo;
      hideConfirm();
      if (typeof onNo === 'function') onNo();
    });
    document.getElementById('lwe-confirm-yes').addEventListener('click', () => {
      const action = SESSION.confirmYes;
      hideConfirm();
      if (typeof action === 'function') action();
    });
    document.getElementById('lwe-generate-btn').addEventListener('click', generateWorldFlow);
    document.getElementById('lwe-reload-btn').addEventListener('click', () => replayFromEditor());
    document.getElementById('lwe-frame-btn').addEventListener('click', () => frameAll());
    document.getElementById('lwe-initial-btn').addEventListener('click', restoreInitialWorld);
    document.getElementById('lwe-delete-btn').addEventListener('click', confirmDeleteWorld);
    document.getElementById('lwe-save-btn').addEventListener('click', saveWorld);
    document.getElementById('lwe-modify-send').addEventListener('click', () => sendWorldModify());
    document.getElementById('lwe-modify-input').addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        sendWorldModify();
      }
    });
    document.getElementById('lwe-chat-send').addEventListener('click', sendChatAdjust);
    document.getElementById('lwe-chat-undo').addEventListener('click', undoChatAdjust);
    document.getElementById('lwe-chat-input').addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        sendChatAdjust();
      }
    });
    document.getElementById('lwe-chat-input').addEventListener('input', refreshChatControls);
    document.getElementById('lwe-code').addEventListener('input', () => {
      SESSION.worldCode = readEditorCode();
    });
    document.addEventListener('keydown', (event) => {
      // Esc 关闭（有未保存修改同样走二次确认）
      if (event.key === 'Escape' && isModalOpen()) requestClose();
    });
    try {
      if (window.ZJTi18n && typeof window.ZJTi18n.on === 'function') {
        // 输入条占位文案在 refreshControls 里按世界状态取，切换语言时一起刷新
        window.ZJTi18n.on('locale-changed', () => {
          renderTexts();
          refreshControls();
        });
      }
    } catch (_) { /* i18n 事件总线不可用时保持当前语言 */ }
  }

  function isModalOpen() {
    const modal = document.getElementById('location-world-editor-modal');
    return !!(modal && modal.classList.contains('show'));
  }

  /** 弹窗内随模式/语言变化的文案（标题、模式徽标、按钮、说明、图例、空态）。 */
  function renderTexts() {
    const s = SESSION;
    for (const id of Object.keys(UI_TEXT)) {
      const el = document.getElementById(id);
      if (el) el.textContent = tr(UI_TEXT[id][0], UI_TEXT[id][1]);
    }
    const generateBtn = document.getElementById('lwe-generate-btn');
    if (generateBtn) {
      const state = generateButtonState(s);
      generateBtn.textContent = state.text === 'generating'
        ? tr('lwe_btn_generating', '⏳ 生成中…')
        : (state.text === 'regenerate'
          ? tr('lwe_btn_regenerate', '✨ 按默认图重新生成')
          : tr('lwe_btn_generate', '✨ 生成 3D 空间'));
      generateBtn.title = s.referenceImage
        ? tr('lwe_generate_title', '让视觉模型看场景默认图，自动搭出 3D 布景世界')
        : tr('lwe_no_reference_image', '该场景没有默认图：请先在「编辑场景」里上传默认图并保存，再来生成 3D 空间。');
    }
    const title = document.getElementById('lwe-title');
    if (title) {
      title.textContent = s.locationName
        ? `${tr('lwe_title', '🌍 3D 空间')} — ${s.locationName}`
        : tr('lwe_title', '🌍 3D 空间');
    }
    const badge = document.getElementById('lwe-mode-badge');
    if (badge) {
      badge.textContent = s.readonly
        ? tr('lwe_mode_view', '只读查看')
        : tr('lwe_mode_edit', '可编辑');
    }
    const note = document.getElementById('lwe-note');
    if (note) {
      note.textContent = s.readonly
        ? tr('lwe_note_view', '只读查看：布景世界、双锚点与世界代码均不可修改；需要修改请到「编辑场景」。')
        : tr('lwe_note_edit', '布景增删移直接编辑世界代码，改完点「重放预览」。保存或删除会影响引用本场景的'
          + '所有故事板（演员站位属分镜，不在这里）。');
    }
    const closeBtn = document.getElementById('lwe-close-btn');
    if (closeBtn) closeBtn.title = tr('lwe_close_title', '关闭');
    const chatInput = document.getElementById('lwe-chat-input');
    if (chatInput) {
      chatInput.placeholder = tr('lwe_chat_placeholder',
        '如：把咖啡桌向左移 1 米、删掉左边的两个纸箱、在门口加一个台阶…');
    }
    const chatBox = document.getElementById('lwe-chat');
    if (chatBox) chatBox.hidden = s.readonly;
    refreshChatControls();
    renderLegend();
    const state = document.getElementById('lwe-state');
    if (state && !state.hidden && state.dataset.kind === 'empty') renderEmptyState();
  }

  /** 画布居中浮层：kind 为空表示隐藏。 */
  function showState(kind, title, desc) {
    const box = document.getElementById('lwe-state');
    if (!box) return;
    box.hidden = !kind;
    if (!kind) {
      delete box.dataset.kind;
      return;
    }
    box.dataset.kind = kind;
    box.className = 'lwe-state'
      + (kind === 'error' ? ' is-error' : (kind === 'loading' ? ' is-loading' : ''));
    document.getElementById('lwe-state-title').textContent = title || '';
    document.getElementById('lwe-state-desc').textContent = desc || '';
  }

  function renderEmptyState() {
    showState('empty',
      tr('lwe_empty_title', '本场景暂无 3D 空间'),
      SESSION.readonly
        ? tr('lwe_empty_desc_view', '重新拆分引用本场景的剧本时，会按段首镜布景自动上提 3D 空间。')
        : tr('lwe_empty_desc_edit', '点「✨ 生成 3D 空间」按场景默认图自动生成；\n'
          + '也可以重新拆分引用本场景的剧本自动上提，或在下方世界代码中手写布景后保存。'));
  }

  function renderLegend() {
    const box = document.getElementById('lwe-hint');
    if (!box) return;
    const s = SESSION;
    const controls = tr('lwe_legend_controls', '左键拖拽旋转 · 滚轮缩放 · 右键/Shift 拖拽平移');
    if (s.anchors.default || s.anchors.opposite) {
      box.textContent = tr('lwe_legend_anchor',
        '蓝点 = 0° 场景照片拍摄点，红点 = 180° 桶图拍摄点{drag}；{controls}', {
          drag: s.readonly ? '' : tr('lwe_legend_drag', '（可拖拽）'),
          controls,
        });
    } else {
      box.textContent = controls;
    }
  }

  /** 诊断浮层：已保存诊断 + 本次重放的即时诊断（extra）。 */
  function renderDiagnostics(extra) {
    const list = normalizeDiagnostics(SESSION.diagnostics).concat(normalizeDiagnostics(extra));
    const box = document.getElementById('lwe-warnings');
    if (!box) return;
    const escapeHtml = window.escapeHtml;
    // info（入口候选、锚点来源等说明）灰色 ℹ，warning 黄色 ⚠，error 红色 ⚠
    const iconOf = (item) => (item.severity === 'info' ? 'ℹ' : '⚠');
    if (typeof escapeHtml !== 'function') {
      // 权威转义未加载时退回纯文本（不留未转义的 innerHTML 路径）
      box.textContent = list.map((item) => `${iconOf(item)} ${item.message}`).join('\n');
      return;
    }
    box.innerHTML = list.map((item) => (
      `<div class="${item.severity === 'info' ? 'is-info' : (item.severity === 'error' ? 'is-error' : '')}">`
      + `${iconOf(item)} ${escapeHtml(item.message)}</div>`
    )).join('');
  }

  /** 二次确认条：破坏性动作（删除 / 放弃未保存修改）统一走这里。 */
  function askConfirm(text, yesLabel, onYes, onNo) {
    SESSION.confirmYes = onYes;
    SESSION.confirmNo = typeof onNo === 'function' ? onNo : null;
    document.getElementById('lwe-confirm-text').textContent = text;
    document.getElementById('lwe-confirm-yes').textContent = yesLabel;
    document.getElementById('lwe-confirm').hidden = false;
  }

  function hideConfirm() {
    SESSION.confirmYes = null;
    SESSION.confirmNo = null;
    const box = document.getElementById('lwe-confirm');
    if (box) box.hidden = true;
  }

  function readEditorCode() {
    const box = document.getElementById('lwe-code');
    return box ? normalizeCodeText(box.value) : '';
  }

  function writeEditorCode(code) {
    const box = document.getElementById('lwe-code');
    box.value = normalizeCodeText(code);
    SESSION.worldCode = box.value;
  }

  function hasUnsavedChanges() {
    return !SESSION.readonly && readEditorCode().trim() !== SESSION.savedCode.trim();
  }

  function setBusy(busy) {
    SESSION.busy = !!busy;
    refreshControls();
  }

  /** 按模式 / 世界状态刷新按钮可见性与可用性。 */
  function refreshControls() {
    const s = SESSION;
    const editable = !s.readonly && !s.busy;
    const rules = {
      // 生成：需要场景默认图；生成中禁用
      'lwe-generate-btn': !s.readonly && !generateButtonState(s).disabled,
      'lwe-reload-btn': editable,
      'lwe-frame-btn': true,
      'lwe-initial-btn': editable && !!s.initialCode.trim(),
      'lwe-delete-btn': editable && s.hasWorld,
      'lwe-save-btn': editable,
    };
    for (const id of Object.keys(rules)) {
      const el = document.getElementById(id);
      if (!el) continue;
      el.disabled = !rules[id];
      // 只读模式只留「复位视角」
      el.hidden = s.readonly && id !== 'lwe-frame-btn';
    }
    // 修改意见输入条：只读模式整条隐藏；没有世界时不可输入（先按默认图生成）
    const chatBar = document.getElementById('lwe-chatbar');
    const chatInput = document.getElementById('lwe-modify-input');
    const chatSend = document.getElementById('lwe-modify-send');
    const canChat = editable && s.hasWorld && !s.modifying;
    if (chatBar) chatBar.hidden = s.readonly;
    if (chatInput) {
      chatInput.disabled = !canChat;
      chatInput.placeholder = s.hasWorld
        ? tr('lwe_modify_placeholder', '输入修改意见，如：把床移到窗边、再加一张沙发、房间改大一点')
        : tr('lwe_modify_placeholder_no_world', '本场景还没有 3D 空间：请先点「✨ 生成 3D 空间」');
    }
    if (chatSend) chatSend.disabled = !canChat;
    refreshChatControls();
  }

  /** 对话区控件：请求/生成期间整体禁用；无撤销快照时隐藏撤销按钮。 */
  function refreshChatControls() {
    const s = SESSION;
    const input = document.getElementById('lwe-chat-input');
    const send = document.getElementById('lwe-chat-send');
    const undo = document.getElementById('lwe-chat-undo');
    const disabled = s.readonly || s.busy;
    if (input) input.disabled = disabled;
    if (send) {
      send.disabled = disabled || !(input && String(input.value || '').trim());
    }
    if (undo) {
      undo.hidden = s.readonly || !s.chatUndo.length;
      undo.disabled = disabled;
    }
  }

  // ---------- 接口 ----------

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

  /** 世界变更后的失效链（§5.1）：分镜 previewCache、世界重放缓存、鸟瞰缓存。
   *  locationId 显式传入（请求发起时捕获）：旧会话晚到的完成回调失效的是
   *  旧场景的缓存，不能读 SESSION 里新场景的 id。 */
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

  /** 通知宿主页面：编辑表单的 3D 状态行据此刷新。detail 显式携带请求发起时
   *  捕获的 locationId/hasWorld/worldCode——晚到的旧会话回调不得读 SESSION
   * （里面已是新会话的场景）。 */
  function notifyChanged(action, detail) {
    const info = detail || {};
    try {
      document.dispatchEvent(new CustomEvent('location-world-changed', {
        detail: {
          locationId: info.locationId,
          action,
          hasWorld: !!info.hasWorld,
          worldCode: typeof info.worldCode === 'string' ? info.worldCode : '',
        },
      }));
    } catch (_) { /* 宿主未监听时无影响 */ }
  }

  /** 以库里的世界为准回填编辑器（打开 / 保存 / 删除后）。
   *  换行统一 LF 后再存 savedCode / initialCode，供逐字比较。 */
  function applyPersisted(worldCode, initialCode, diagnostics) {
    const s = SESSION;
    const world = normalizeCodeText(worldCode);
    s.savedCode = world;
    s.initialCode = normalizeCodeText(initialCode);
    s.hasWorld = world.trim() !== '';
    s.diagnostics = diagnostics || [];
    writeEditorCode(world);
    refreshControls();
  }

  // ---------- 3D 会话 ----------

  function disposeRoot(root) {
    if (!root) return;
    root.traverse((node) => {
      if (node.geometry) node.geometry.dispose();
      const materials = Array.isArray(node.material) ? node.material : [node.material];
      for (const material of materials) {
        if (!material) continue;
        if (material.map) material.map.dispose();
        material.dispose();
      }
    });
  }

  function clearWorld() {
    const s = SESSION;
    if (s.scene && s.root) s.scene.remove(s.root);
    disposeRoot(s.root);
    s.root = null;
    s.anchorHandles = [];
    s.dragMode = null;
    s.dragTarget = null;
    s.dragStart = null;
  }

  /** 渲染器只建一次并复用：每次打开都 new WebGLRenderer 会在同一 canvas 上
   * 累积 WebGL 上下文，反复开关后浏览器会强制回收最旧的上下文。 */
  async function ensureEngine() {
    const s = SESSION;
    const { loadThree } = await import('/js/storyboard/spatial_3d_preview.js');
    const THREE = await loadThree();
    s.THREE = THREE;
    if (!s.renderer) {
      const canvas = document.getElementById('lwe-canvas');
      s.renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
      s.renderer.setClearColor(0x101826, 0.92);
      s.scene = new THREE.Scene();
      s.scene.add(new THREE.AmbientLight(0xffffff, 0.72));
      const sun = new THREE.DirectionalLight(0xffffff, 0.85);
      sun.position.set(6, 10, 8);
      s.scene.add(sun);
      s.camera = new THREE.PerspectiveCamera(50, 1, 0.05, 300);
      s.raycaster = new THREE.Raycaster();
    }
    resizeRenderer();
  }

  function cloneAnchor(anchor) {
    if (!anchor || !anchor.eye || !anchor.target) return null;
    return {
      eye: { x: Number(anchor.eye.x), y: Number(anchor.eye.y), z: Number(anchor.eye.z) },
      target: { x: Number(anchor.target.x), y: Number(anchor.target.y), z: Number(anchor.target.z) },
      fov: Number(anchor.fov) || 45,
    };
  }

  /** 按 SESSION.worldCode 重放世界并重建双锚点 gizmo。
   *  extraDiagnostics：调用方附加的诊断（如按修改意见改写返回的服务端 warnings）。
   *  返回 { ...replay, replayErrors }：「按修改意见改写」读 replayErrors，「对话调整
   *  布景」读 ctx.replayErrors；未就绪或会话已失效时返回 null（两个调用方都按空处理）。 */
  async function replayWorld(extraDiagnostics) {
    const s = SESSION;
    const THREE = s.THREE;
    if (!s.renderer || !s.scene) return null;
    // await 前捕获会话戳与世界代码：动态 import 让出事件循环期间，用户可能
    // 继续改代码，或关闭弹窗打开别的场景——晚到的重放不得写新会话的
    // root/锚点/诊断/浮层
    const stamp = captureSession();
    const code = s.worldCode;
    clearWorld();
    hideConfirm();

    const { replayWorldCode, makeAnchorGizmo } = await import('/js/storyboard/spatial_3d_preview.js');
    if (!isCurrentSession(stamp)) return null;
    const replay = replayWorldCode(THREE, code);
    s.anchors = {
      default: cloneAnchor(replay.ctx.anchors.default),
      opposite: cloneAnchor(replay.ctx.anchors.opposite),
    };
    const replayErrors = Array.isArray(replay.ctx.replayErrors) ? replay.ctx.replayErrors : [];
    const extra = replayErrors
      .map((item) => ({
        code: 'location_world_replay_error',
        severity: 'error',
        message: `${tr('lwe_replay_error', '世界代码执行出错')}：${(item && item.message) || item}`,
      }));
    if (Array.isArray(extraDiagnostics) && extraDiagnostics.length) {
      extra.push(...normalizeDiagnostics(extraDiagnostics));
    }
    const hasAnyAnchor = !!(s.anchors.default || s.anchors.opposite);
    s.root = replay.ctx.root;
    for (const name of ['default', 'opposite']) {
      const anchor = s.anchors[name];
      if (!anchor) continue;
      const gizmo = makeAnchorGizmo(THREE, name, anchor);
      if (gizmo) s.root.add(gizmo);
      // 拖拽把手：眼高点位的透明大球。dragKind 与 anchorName 都写在把手自身
      // userData 上——拖拽命中的就是它，不依赖 gizmo 子节点顺序。
      const handle = new THREE.Mesh(
        new THREE.SphereGeometry(ANCHOR_HANDLE_RADIUS, 8, 6),
        new THREE.MeshBasicMaterial({ visible: false }),
      );
      handle.position.set(anchor.eye.x, anchor.eye.y, anchor.eye.z);
      handle.userData = { dragKind: 'anchor', anchorName: name };
      s.root.add(handle);
      s.anchorHandles.push(handle);
    }
    s.scene.add(s.root);
    s.scene.updateMatrixWorld(true);

    // 空态 / 锚点提示看的是代码框当前内容，不是库里的状态——空态场景手写
    // 布景后「重放预览」必须正常出图，不能还盖着「暂无 3D 空间」浮层
    const hasCode = readEditorCode().trim() !== '';
    if (hasCode && !hasAnyAnchor && !extra.length) {
      extra.push({
        code: 'location_anchor_missing',
        severity: 'warning',
        message: tr('lwe_anchor_missing', '世界代码没有 setAnchor 双锚点，保存时系统会自动补齐'),
      });
    }
    renderDiagnostics(extra);
    renderLegend();
    if (hasCode) showState(null);
    else renderEmptyState();
    frameAll();
    return { ...replay, replayErrors };
  }

  /** 取景到布景包围盒（只算布景网格：12m 参考网格、把手不计）。目标点抬到
   *  墙半高附近并留足余量——画布是宽扁比例，否则墙顶会被上沿裁掉。 */
  function frameAll() {
    const s = SESSION;
    const THREE = s.THREE;
    if (!s.camera) return;
    let minX = -3;
    let maxX = 3;
    let minZ = -3;
    let maxZ = 3;
    if (s.root && THREE.Box3) {
      const box = new THREE.Box3();
      s.root.traverse((node) => {
        if (node.isMesh && !(node.userData && node.userData.dragKind === 'anchor')) {
          box.expandByObject(node);
        }
      });
      if (!box.isEmpty()) {
        minX = box.min.x;
        maxX = box.max.x;
        minZ = box.min.z;
        maxZ = box.max.z;
      }
    }
    const diagonal = Math.hypot(maxX - minX, maxZ - minZ);
    const centerX = (minX + maxX) / 2;
    const centerZ = (minZ + maxZ) / 2;
    // 初始方位从 0° 锚点（照片拍摄点）一侧看进房间：与故事板预览/参考照片
    // 左右一致；无 default 锚点时回退原固定值 0.6（见 initialOrbitTheta）。
    const anchorEye = s.anchors && s.anchors.default && s.anchors.default.eye;
    s.orbit = {
      theta: initialOrbitTheta(anchorEye, { x: centerX, z: centerZ }),
      phi: 1.08,
      radius: Math.min(Math.max(diagonal * 1.2, 6), ORBIT_MAX_RADIUS),
      target: { x: centerX, y: 0.9, z: centerZ },
    };
    applyOrbit();
  }

  function applyOrbit() {
    const s = SESSION;
    if (!s.camera) return;
    const o = s.orbit;
    s.camera.position.set(
      o.target.x + o.radius * Math.sin(o.phi) * Math.sin(o.theta),
      o.target.y + o.radius * Math.cos(o.phi),
      o.target.z + o.radius * Math.sin(o.phi) * Math.cos(o.theta),
    );
    s.camera.lookAt(o.target.x, o.target.y, o.target.z);
  }

  /** 屏幕像素位移 → 沿地面平移观察目标（右拖场景右移、下拖场景下移）。 */
  function panBy(dxPx, dyPx) {
    const s = SESSION;
    const THREE = s.THREE;
    if (!s.camera) return;
    const forward = new THREE.Vector3();
    s.camera.getWorldDirection(forward);
    forward.y = 0;
    if (forward.lengthSq() < 1e-8) return;
    forward.normalize();
    const right = new THREE.Vector3().crossVectors(forward, new THREE.Vector3(UP.x, UP.y, UP.z)).normalize();
    const scale = s.orbit.radius * 0.0016;
    s.orbit.target.x += -dxPx * scale * right.x + dyPx * scale * forward.x;
    s.orbit.target.z += -dxPx * scale * right.z + dyPx * scale * forward.z;
    applyOrbit();
  }

  function animate() {
    if (!SESSION.renderer) return;
    SESSION.raf = requestAnimationFrame(animate);
    SESSION.renderer.render(SESSION.scene, SESSION.camera);
  }

  function resizeRenderer() {
    const s = SESSION;
    if (!s.renderer || !s.camera) return;
    const wrap = document.getElementById('lwe-canvas-wrap');
    const width = (wrap && wrap.clientWidth) || 800;
    const height = (wrap && wrap.clientHeight) || 480;
    s.renderer.setSize(width, height, false);
    s.camera.aspect = width / Math.max(height, 1);
    s.camera.updateProjectionMatrix();
  }

  // ---------- 指针交互（锚点拖拽 / 轨道旋转 / 平移） ----------

  function setPointerRay(event) {
    const s = SESSION;
    const canvas = document.getElementById('lwe-canvas');
    if (!canvas || !s.raycaster || !s.camera) return false;
    const rect = canvas.getBoundingClientRect();
    s.raycaster.setFromCamera({
      x: ((event.clientX - rect.left) / Math.max(rect.width, 1)) * 2 - 1,
      y: -((event.clientY - rect.top) / Math.max(rect.height, 1)) * 2 + 1,
    }, s.camera);
    return true;
  }

  /** 指针下的锚点把手（可编辑模式才有把手；没有返回 null）。 */
  function pickAnchorHandle(event) {
    const s = SESSION;
    if (s.readonly || !s.anchorHandles.length || !setPointerRay(event)) return null;
    const hits = s.raycaster.intersectObjects(s.anchorHandles, false);
    return hits.length ? hits[0].object : null;
  }

  function canvasWrap() {
    return document.getElementById('lwe-canvas-wrap');
  }

  function onPointerDown(event) {
    const s = SESSION;
    if (!s.renderer || s.dragMode) return;
    const pan = event.button === 2 || (event.button === 0 && event.shiftKey);
    const handle = (!pan && event.button === 0) ? pickAnchorHandle(event) : null;
    if (handle) {
      s.dragMode = 'anchor';
      s.dragTarget = handle;
    } else if (pan) {
      s.dragMode = 'pan';
    } else if (event.button === 0) {
      s.dragMode = 'orbit';
    } else {
      return;
    }
    s.dragStart = { x: event.clientX, y: event.clientY, theta: s.orbit.theta, phi: s.orbit.phi };
    const wrap = canvasWrap();
    if (wrap) wrap.classList.add('is-dragging');
    event.preventDefault();
  }

  function onPointerMove(event) {
    const s = SESSION;
    if (!s.renderer) return;
    if (!s.dragMode) {
      // 悬停反馈：指针在锚点把手上时换成手型
      const wrap = canvasWrap();
      if (wrap) wrap.classList.toggle('is-over-anchor', !!pickAnchorHandle(event));
      return;
    }
    if (s.dragMode === 'anchor') {
      const anchor = s.dragTarget ? s.anchors[s.dragTarget.userData.anchorName] : null;
      // 射线与「眼高」水平面求交，只改 eye 的 XZ（target 不动）
      if (!anchor || !setPointerRay(event)) return;
      const origin = s.raycaster.ray.origin;
      const dir = s.raycaster.ray.direction;
      if (Math.abs(dir.y) < 1e-5) return;
      const distance = (anchor.eye.y - origin.y) / dir.y;
      if (distance <= 0) return;
      anchor.eye.x = Number((origin.x + dir.x * distance).toFixed(2));
      anchor.eye.z = Number((origin.z + dir.z * distance).toFixed(2));
      writeEditorCode(rewriteAnchorLines(s.worldCode, s.anchors));
      s.dragTarget.position.set(anchor.eye.x, anchor.eye.y, anchor.eye.z);
      return;
    }
    const start = s.dragStart;
    const dx = event.clientX - start.x;
    const dy = event.clientY - start.y;
    if (s.dragMode === 'pan') {
      panBy(dx, dy);
      s.dragStart = { x: event.clientX, y: event.clientY, theta: start.theta, phi: start.phi };
      return;
    }
    s.orbit.theta = start.theta - dx * 0.008;
    s.orbit.phi = Math.min(Math.max(start.phi - dy * 0.006, 0.15), Math.PI - 0.15);
    applyOrbit();
  }

  function onPointerUp() {
    const s = SESSION;
    if (!s.dragMode) return;
    const movedAnchor = s.dragMode === 'anchor';
    s.dragMode = null;
    s.dragTarget = null;
    s.dragStart = null;
    const wrap = canvasWrap();
    if (wrap) wrap.classList.remove('is-dragging');
    if (movedAnchor) {
      // 松手重放：锚点短线/地面圆片随 eye 实时反映
      replayWorld();
    }
  }

  function onWheel(event) {
    const s = SESSION;
    if (!s.camera) return;
    s.orbit.radius = Math.min(
      Math.max(s.orbit.radius + event.deltaY * 0.01, ORBIT_MIN_RADIUS), ORBIT_MAX_RADIUS);
    applyOrbit();
    event.preventDefault();
  }

  function onContextMenu(event) {
    // 右键拖拽是平移，屏蔽画布上的浏览器右键菜单
    event.preventDefault();
  }

  function bindPointer() {
    unbindPointer();
    const canvas = document.getElementById('lwe-canvas');
    if (!canvas) return;
    canvas.addEventListener('pointerdown', onPointerDown);
    canvas.addEventListener('contextmenu', onContextMenu);
    canvas.addEventListener('wheel', onWheel, { passive: false });
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerUp);
    window.addEventListener('resize', resizeRenderer);
  }

  function unbindPointer() {
    const canvas = document.getElementById('lwe-canvas');
    if (canvas) {
      canvas.removeEventListener('pointerdown', onPointerDown);
      canvas.removeEventListener('contextmenu', onContextMenu);
      canvas.removeEventListener('wheel', onWheel);
    }
    window.removeEventListener('pointermove', onPointerMove);
    window.removeEventListener('pointerup', onPointerUp);
    window.removeEventListener('resize', resizeRenderer);
  }

  // ---------- 动作 ----------

  async function replayFromEditor() {
    const s = SESSION;
    if (s.readonly || s.busy) return;
    s.worldCode = readEditorCode();
    await replayWorld();
  }

  function restoreInitialWorld() {
    const s = SESSION;
    if (s.readonly || s.busy || !s.initialCode.trim()) return;
    if (readEditorCode().trim() === s.initialCode.trim()) {
      setStatus(tr('lwe_already_initial', '当前已是初始世界'), 'info');
      return;
    }
    writeEditorCode(s.initialCode);
    setStatus(tr('lwe_restored', '已载入初始世界（尚未保存）'), 'info');
    return replayWorld();
  }

  function confirmDeleteWorld() {
    const s = SESSION;
    if (s.readonly || s.busy || !s.hasWorld) return;
    askConfirm(
      tr('lwe_delete_confirm',
        '确定删除本场景的 3D 空间？引用本场景的所有故事板分镜将失去 3D 世界（预览为空），'
        + '重新拆分时按段首镜布景自动重建；场景参考图不受影响。'),
      tr('lwe_delete_confirm_yes', '确认删除'),
      deleteWorld,
    );
  }

  async function saveWorld() {
    const s = SESSION;
    if (s.readonly || s.busy) return;
    const stamp = captureSession();
    const code = readEditorCode();
    if (!code.trim()) {
      if (s.hasWorld) {
        // 世界代码清空后保存 = 删除 3D 空间（与后端语义一致），先二次确认
        askConfirm(
          tr('lwe_empty_save_confirm',
            '世界代码为空：保存将删除本场景的 3D 空间（与「删除 3D 空间」相同）。确定继续？'),
          tr('lwe_empty_save_confirm_yes', '清空并保存'),
          deleteWorld,
        );
      } else {
        setStatus(tr('lwe_save_empty', '世界代码为空，没有可保存的内容'), 'warning');
      }
      return;
    }
    setBusy(true);
    try {
      const form = new FormData();
      form.append('three_scene_code', code);
      // URL 用捕获的 locationId：await 期间会话可能已切换到别的场景
      const data = await requestJson(`/api/locations/${stamp.locationId}`, { method: 'PUT', body: form });
      const row = data.data && typeof data.data === 'object' ? data.data : {};
      // 服务端可能补锚点/规范化代码：以响应里的世界为准回填代码框
      const persistedCode = typeof row.three_scene_code === 'string' ? row.three_scene_code : code;
      if (isCurrentSession(stamp)) {
        applyPersisted(
          persistedCode,
          row.three_scene_code_initial != null ? row.three_scene_code_initial : s.initialCode,
          normalizeDiagnostics(data.world_warnings),
        );
      }
      await invalidateCaches(stamp.locationId);
      if (isCurrentSession(stamp)) {
        await replayWorld();
        setStatus(tr('lwe_saved',
          '场景 3D 世界已保存——本场景所有故事板的分镜共享此世界，'
          + '已生成的 3D 截图已过期，建议重新生成'), 'success');
      }
      notifyChanged('saved', {
        locationId: stamp.locationId,
        hasWorld: persistedCode.trim() !== '',
        worldCode: persistedCode,
      });
    } catch (error) {
      if (isCurrentSession(stamp)) {
        setStatus(`${tr('lwe_save_fail', '保存失败')}: ${(error && error.message) || error}`, 'error');
      }
    } finally {
      // 只清自己会话的状态：会话已切换时 busy 属于新会话，不得动
      if (isCurrentSession(stamp)) setBusy(false);
    }
  }

  async function deleteWorld() {
    const s = SESSION;
    if (s.readonly || s.busy) return;
    const stamp = captureSession();
    setBusy(true);
    try {
      const data = await requestJson(`/api/locations/${stamp.locationId}/spatial`, { method: 'DELETE' });
      if (isCurrentSession(stamp)) applyPersisted('', '', []);
      await invalidateCaches(stamp.locationId);
      const noop = data.cleared === false;
      if (isCurrentSession(stamp)) {
        await replayWorld();
        setStatus(
          noop
            ? tr('lwe_delete_noop', '本场景本就没有 3D 空间')
            : tr('lwe_deleted', '场景 3D 空间已删除——重新拆分引用本场景的剧本即可自动重建'),
          noop ? 'info' : 'success',
        );
      }
      notifyChanged('deleted', { locationId: stamp.locationId, hasWorld: false, worldCode: '' });
    } catch (error) {
      if (isCurrentSession(stamp)) {
        setStatus(`${tr('lwe_delete_fail', '删除失败')}: ${(error && error.message) || error}`, 'error');
      }
    } finally {
      if (isCurrentSession(stamp)) setBusy(false);
    }
  }

  // ---------- 根据默认图生成 3D 空间（§4.6） ----------

  /** POST /api/locations/{id}/spatial/generate：视觉模型看场景默认图生成布景世界。
   *  不依赖弹窗，入口行可直接调用。返回 {worldCode, initialCode, diagnostics,
   *  generated}；失败抛 Error（message 可展示），error.code = 服务端 error_code。 */
  async function generateWorld(options) {
    const opts = options || {};
    const locationId = Number(opts.locationId) || 0;
    const payload = { overwrite: opts.overwrite === true };
    if (opts.modelHint && typeof opts.modelHint === 'object') Object.assign(payload, opts.modelHint);
    const response = await fetch(`/api/locations/${locationId}/spatial/generate`, {
      method: 'POST',
      headers: {
        ...buildAuthHeaders({ token: opts.authToken, userId: opts.userId }),
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
    });
    let data = null;
    try {
      data = await response.json();
    } catch (_) {
      data = null;
    }
    if (!response.ok || (data && data.code != null && data.code !== 0)) {
      const error = new Error(responseErrorMessage(data, response.status));
      error.code = (data && data.error_code) || `http_${response.status}`;
      error.status = response.status;
      throw error;
    }
    const row = data && data.data && typeof data.data === 'object' ? data.data : {};
    return {
      worldCode: normalizeCodeText(row.three_scene_code),
      initialCode: normalizeCodeText(row.three_scene_code_initial),
      diagnostics: Array.isArray(data && data.world_warnings) ? data.world_warnings : [],
      generated: (data && data.generated) || {},
    };
  }

  // 3D 空间商业能力位（/api/edition 的 storyboard_spatial_generation）。
  // 本文件是经典脚本（IIFE），不能 import storyboard/state.js——自行惰性
  // 拉取一次；旧响应未带该字段 / 拉取失败时按 false（与后端 fail-closed 一致）。
  var _spatialCaps = null;
  function ensureSpatialGenerationAvailable() {
    if (_spatialCaps !== null) return Promise.resolve(_spatialCaps);
    return fetch('/api/edition')
      .then(function (resp) { return resp.ok ? resp.json() : {}; })
      .then(function (payload) {
        var data = (payload && payload.data) || {};
        _spatialCaps = data.storyboard_spatial_generation === true;
        return _spatialCaps;
      })
      .catch(function () {
        _spatialCaps = false;
        return false;
      });
  }

  function startGenerateWorld() {
    return (async () => {
      const s = SESSION;
      const stamp = captureSession();
      // 生成 3D 空间是商业操作：能力位关闭时直接提示（后端同口径 403）。
      if (!(await ensureSpatialGenerationAvailable())) {
        s.generating = false;
        s.busy = false;
        refreshControls();
        setStatus(tr('lwe_capability_unavailable', '3D 空间生成能力不可用（商业版功能）'), 'error');
        showState('error', tr('lwe_capability_unavailable', '3D 空间生成能力不可用（商业版功能）'), '');
        return;
      }
      s.generating = true;
      s.busy = true;
      refreshControls();
      renderTexts();
      hideConfirm();
      setStatus(tr('lwe_generating',
        '正在根据默认图生成 3D 空间，通常需要 30～90 秒，请不要关闭窗口…'), 'info');
      showState('loading', tr('lwe_generating_title', '正在根据默认图生成 3D 空间…'),
        tr('lwe_generating_desc', '视觉模型看默认图自动搭出布景世界，通常需要 30～90 秒，请不要关闭窗口。'));
      try {
        const result = await generateWorld({
          locationId: stamp.locationId,
          authToken: s.auth.token,
          userId: s.auth.userId,
          overwrite: true,
        });
        if (!result.worldCode.trim()) {
          throw new Error(tr('lwe_generate_empty', '生成结果为空，请重试'));
        }
        // 生成由服务端落库：生成中允许关闭弹窗，完成后缓存失效与入口通知
        // 必须照发（显式携带捕获的 locationId / worldCode），但不写新会话 UI
        await invalidateCaches(stamp.locationId);
        if (isCurrentSession(stamp)) {
          // 以服务端落库的世界为准回填（含系统双锚点），再重放
          applyPersisted(result.worldCode, result.initialCode, result.diagnostics);
          await replayWorld();
          const generated = result.generated || {};
          setStatus(tr('lwe_generated', '已根据默认图生成 3D 空间（模型 {model}，布景 {stage} 块）', {
            model: (generated.model && generated.model.name) || '—',
            stage: generated.stage_count != null
              ? generated.stage_count
              : summarizeWorldCode(result.worldCode).stageCount,
          }), 'success');
        }
        notifyChanged('generated', {
          locationId: stamp.locationId,
          hasWorld: true,
          worldCode: result.worldCode,
        });
      } catch (error) {
        // 失败时库没变：代码框回到库里的版本，画布回到生成前的状态
        // （仅当前会话；旧会话的代码框/状态行属于新场景，不得回写）
        if (isCurrentSession(stamp)) {
          writeEditorCode(s.savedCode);
          setStatus(`${tr('lwe_generate_fail', '生成失败')}: ${(error && error.message) || error}`, 'error');
          if (s.hasWorld) showState(null);
          else renderEmptyState();
        }
      } finally {
        // 只清自己会话的状态：旧会话晚到的 finally 不得解锁新会话的按钮
        if (isCurrentSession(stamp)) {
          s.generating = false;
          s.busy = false;
          refreshControls();
          renderTexts();
        }
      }
    })();
  }

  /** 「生成 / 重新生成」入口：校验默认图 → 未保存修改确认 → 覆盖确认 → 生成。 */
  function generateWorldFlow() {
    const s = SESSION;
    if (s.readonly || s.busy || !s.locationId) return Promise.resolve();
    if (!s.referenceImage) {
      setStatus(tr('lwe_no_reference_image',
        '该场景没有默认图：请先在「编辑场景」里上传默认图并保存，再来生成 3D 空间。'), 'warning');
      return Promise.resolve();
    }
    const dirty = hasUnsavedChanges();
    const start = () => {
      writeEditorCode(s.savedCode);
      return startGenerateWorld();
    };
    if (dirty && s.hasWorld) {
      askConfirm(
        tr('lwe_generate_overwrite_dirty_confirm', '重新生成会覆盖当前 3D 空间和代码框里未保存的修改。确定继续？'),
        tr('lwe_generate_overwrite_yes', '覆盖并生成'),
        start,
      );
      return Promise.resolve();
    }
    if (dirty) {
      askConfirm(
        tr('lwe_generate_discard_confirm', '生成会覆盖代码框里未保存的修改。确定继续？'),
        tr('lwe_generate_discard_yes', '放弃修改并生成'),
        start,
      );
      return Promise.resolve();
    }
    if (s.hasWorld) {
      askConfirm(
        tr('lwe_generate_overwrite_confirm',
          '重新生成会用默认图重新建一个 3D 空间，覆盖当前的空间（包括手动修改过的内容）。确定继续？'),
        tr('lwe_generate_overwrite_yes', '覆盖并生成'),
        start,
      );
      return Promise.resolve();
    }
    return start();
  }

  // ---------- 按修改意见改写（§4.7） ----------

  /** 输入条发送：把「代码框当前世界 + 修改意见」交给后端 LLM 整段重写。
   *  **不落库**：新代码只写回代码框并重放预览，用户点「保存世界」才写库。
   *  基准用代码框当前内容（含未保存改动），连续改写天然链式。 */
  async function sendWorldModify() {
    const s = SESSION;
    if (s.readonly || s.busy || s.modifying || !s.locationId) return;
    const input = document.getElementById('lwe-modify-input');
    const message = String((input && input.value) || '').trim();
    if (!message) {
      setStatus(tr('lwe_modify_empty', '请先输入修改意见'), 'warning');
      return;
    }
    const baseCode = readEditorCode();
    if (!baseCode.trim()) {
      setStatus(tr('lwe_modify_no_world',
        '本场景还没有 3D 空间：请先点「✨ 生成 3D 空间」，再输入修改意见'), 'warning');
      return;
    }
    const stamp = captureSession();
    const auth = { token: s.auth.token, userId: s.auth.userId };
    s.modifying = true;
    setBusy(true);
    hideConfirm();
    setStatus(tr('lwe_modify_modifying',
      '正在按修改意见改写 3D 空间，通常需要 20～60 秒，请不要关闭窗口…'), 'info');
    let applied = false;
    try {
      // 3D 空间是商业能力：能力位关闭时直接提示（后端同口径 403）
      if (!(await ensureSpatialGenerationAvailable())) {
        if (isCurrentSession(stamp)) {
          setStatus(tr('lwe_capability_unavailable', '3D 空间生成能力不可用（商业版功能）'), 'error');
        }
        return;
      }
      const data = await requestJson(`/api/locations/${stamp.locationId}/spatial/modify`, {
        method: 'POST',
        headers: { ...buildAuthHeaders(auth), 'Content-Type': 'application/json' },
        body: JSON.stringify({ message, world_code: baseCode }),
      });
      // 会话已切换（关闭/打开别的场景）：结果作废——库里没变，无需回滚
      if (!isCurrentSession(stamp)) return;
      const row = data && data.data && typeof data.data === 'object' ? data.data : {};
      const newCode = normalizeCodeText(row.three_scene_code);
      if (!newCode.trim()) {
        throw new Error(tr('lwe_modify_empty_result', '改写结果为空，请换种说法重试'));
      }
      if (newCode.trim() === baseCode.trim()) {
        setStatus(tr('lwe_modify_no_change',
          '修改意见没有产生空间改动（可换个说法，或直接改世界代码）'), 'warning');
        return;
      }
      writeEditorCode(newCode);
      applied = true;
      const replay = await replayWorld(normalizeDiagnostics(row.world_warnings));
      if (!isCurrentSession(stamp)) return;
      const replayErrors = (replay && replay.replayErrors) || [];
      if (replayErrors.length) {
        const first = replayErrors[0];
        throw new Error(`${tr('lwe_modify_replay_fail', '改写结果无法执行，已恢复原 3D 空间')}：`
          + `${(first && first.message) || first}`);
      }
      setStatus(tr('lwe_modify_applied',
        '已按修改意见更新预览（尚未保存）——确认无误后点「💾 保存世界」'), 'success');
      if (input) input.value = '';
    } catch (error) {
      if (isCurrentSession(stamp)) {
        if (applied) {
          // 跑不起来的代码不能留在代码框：回滚到改写前并重放
          writeEditorCode(baseCode);
          try {
            await replayWorld();
          } catch (_) { /* 回滚重放失败不覆盖原始错误 */ }
        }
        setStatus(`${tr('lwe_modify_fail', '按修改意见改写失败')}：${(error && error.message) || error}`, 'error');
      }
    } finally {
      // 只清自己会话的锁：旧会话晚到的 finally 不得解锁新会话
      if (isCurrentSession(stamp)) {
        s.modifying = false;
        setBusy(false);
      }
    }
  }

  // ---------- 对话调整布景（移动 / 删除 / 新增） ----------

  function clearChatMessages() {
    const box = document.getElementById('lwe-chat-messages');
    if (box) {
      box.textContent = '';
      box.hidden = true;
    }
    const input = document.getElementById('lwe-chat-input');
    if (input) input.value = '';
    SESSION.chatHistory = [];
    SESSION.chatUndo = [];
    SESSION.chatPending = false;
    refreshChatControls();
  }

  /** 追加一条对话气泡；内容一律走 textContent（LLM 文本不当 HTML 解析）。 */
  function appendChatMessage(role, text) {
    const box = document.getElementById('lwe-chat-messages');
    if (!box || !text) return;
    const row = document.createElement('div');
    row.className = `lwe-chat-msg is-${role === 'user' ? 'user' : 'assistant'}`;
    const bubble = document.createElement('span');
    bubble.className = 'lwe-chat-bubble';
    bubble.textContent = String(text);
    row.appendChild(bubble);
    box.appendChild(row);
    box.hidden = false;
    box.scrollTop = box.scrollHeight;
  }

  function summarizeApplied(applied) {
    const labels = { move: '移动', delete: '删除', add: '新增' };
    const counts = { move: 0, delete: 0, add: 0 };
    for (const item of applied || []) {
      if (counts[item.action] != null) counts[item.action] += 1;
    }
    const summary = Object.keys(labels)
      .filter((action) => counts[action] > 0)
      .map((action) => `${labels[action]} ${counts[action]} 个对象`)
      .join('，');
    const linkedCount = (applied || []).filter((item) => item.linked).length;
    if (linkedCount > 0) {
      return `${summary}${tr('lwe_chat_linked_count', '，其中 {count} 个为桌椅联动', {
        count: linkedCount,
      })}`;
    }
    return summary;
  }

  function formatCoordValue(value) {
    const number = Math.round(Number(value) * 100) / 100;
    return Number.isFinite(number) ? String(number) : '?';
  }

  /** 移动明细：主对象 x 坐标变化 + 联动椅子名称，避免“到底移动了谁”看不清。 */
  function describeMoveDetails(applied) {
    const moves = (applied || []).filter((item) => item.action === 'move');
    if (!moves.length) return '';
    const primary = moves.find((item) => !item.linked) || moves[0];
    const bits = [];
    if (primary.from && primary.to) {
      bits.push(tr('lwe_chat_move_coord', '{name} x {from} → {to}', {
        name: primary.name || primary.target || '?',
        from: formatCoordValue(primary.from.x),
        to: formatCoordValue(primary.to.x),
      }));
    }
    const linked = moves.filter((item) => item.linked);
    if (linked.length) {
      bits.push(tr('lwe_chat_linked_names', '联动：{names}', {
        names: linked.map((item) => item.name || item.target).join('、'),
      }));
    }
    return bits.join('；');
  }

  async function sendChatAdjust() {
    const s = SESSION;
    if (s.readonly || s.busy || !s.locationId) return;
    const input = document.getElementById('lwe-chat-input');
    const message = input ? String(input.value || '').trim() : '';
    if (!message) return;
    const baseCode = readEditorCode();
    if (!baseCode.trim()) {
      setStatus(tr('lwe_chat_empty_world', '当前没有可调整的布景，请先生成或手写世界代码'), 'warning');
      return;
    }

    const stamp = captureSession();
    if (input) input.value = '';
    appendChatMessage('user', message);
    s.chatHistory.push({ role: 'user', content: message });
    // 只带最近 6 条（后端还会再截断），避免多轮后 prompt 无限增长
    s.chatHistory = s.chatHistory.slice(-6);
    const history = s.chatHistory.slice(0, -1);

    s.chatPending = true;
    setBusy(true);
    setStatus(tr('lwe_chat_thinking', '正在理解调整指令并计算物件位置…'), 'info');
    try {
      const data = await requestJson(`/api/locations/${stamp.locationId}/spatial/adjust`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message, world_code: baseCode, history }),
      });
      if (!isCurrentSession(stamp)) return;
      const operations = Array.isArray(data.operations) ? data.operations : [];
      if (!operations.length) {
        const reason = cleanText(data.reason)
          || tr('lwe_chat_no_change', '指令未产生可执行的布景改动');
        appendChatMessage('assistant', reason);
        s.chatHistory.push({ role: 'assistant', content: reason });
        setStatus(reason, 'warning');
        return;
      }

      const codeEdit = await import('/js/storyboard/three_scene_code_edit.js');
      if (!isCurrentSession(stamp)) return;

      // 删除桌椅等关联家具前先二次确认：只删除用户明确点名的对象，
      // 邻近但未点名的桌椅会保留，并在确认文案中列清楚。
      const relations = codeEdit.findDeleteGroupRelations(baseCode, operations);
      const confirmation = buildDeleteConfirmation(operations, relations);
      if (confirmation) {
        askConfirm(confirmation.text, confirmation.yesLabel, () => {
          applyChatOperations(stamp, baseCode, operations, codeEdit);
        }, () => {
          if (isCurrentSession(stamp)) {
            setStatus(tr('lwe_chat_delete_cancelled', '已取消删除，未修改任何对象'), 'info');
          }
        });
        setStatus(tr('lwe_chat_delete_confirm_pending',
          '请确认删除范围；点「取消」不会删除任何对象'), 'warning');
        return;
      }
      await applyChatOperations(stamp, baseCode, operations, codeEdit);
    } catch (error) {
      if (isCurrentSession(stamp)) {
        // 失败轮不进入历史，恢复输入便于重试
        const last = s.chatHistory[s.chatHistory.length - 1];
        if (last && last.role === 'user') s.chatHistory.pop();
        if (input && !input.value) input.value = message;
        const reason = `${tr('lwe_chat_fail', '调整失败')}: ${(error && error.message) || error}`;
        appendChatMessage('assistant', reason);
        setStatus(reason, 'error');
      }
    } finally {
      if (isCurrentSession(stamp)) {
        s.chatPending = false;
        setBusy(false);
        refreshChatControls();
      }
    }
  }

  /** 删除确认：所有能定位到的删除都要确认；有邻近桌椅时额外注明保留对象。 */
  function buildDeleteConfirmation(operations, relations) {
    const deletable = relations || [];
    if (!deletable.length) return null;
    const grouped = deletable.filter((item) => item.related.length);
    const deleteTargets = [];
    const explicitKeys = new Set();
    for (const item of deletable) {
      if (item.name && !deleteTargets.includes(item.name)) deleteTargets.push(item.name);
    }
    for (const op of operations || []) {
      if (!op || op.action !== 'delete') continue;
      explicitKeys.add(String(op.target || ''));
      explicitKeys.add(String(op.name || ''));
    }
    const kept = [];
    for (const item of grouped) {
      for (const related of item.related) {
        // 用户已在 operations 里明确点名删除的关联对象不再列为“保留”
        if (explicitKeys.has(String(related.target)) || explicitKeys.has(String(related.name))) continue;
        if (!kept.includes(related.name)) kept.push(related.name);
      }
    }
    const targets = deleteTargets.join('、');
    const text = kept.length
      ? tr('lwe_chat_delete_group_confirm',
        '将删除 {targets}；关联的 {kept} 会保留，不会一起删除。确认继续？',
        { targets, kept: kept.join('、') })
      : tr('lwe_chat_delete_confirm',
        '将删除 {targets}。确认继续？', { targets });
    return {
      text,
      yesLabel: tr('lwe_chat_delete_confirm_yes', '确认删除'),
    };
  }

  /** 应用已通过确认的对话操作；等待确认期间代码被手改则拒绝执行。 */
  async function applyChatOperations(stamp, baseCode, operations, codeEdit) {
    const s = SESSION;
    if (!isCurrentSession(stamp)) return;
    if (readEditorCode() !== baseCode) {
      setStatus(tr('lwe_chat_code_changed',
        '等待删除确认期间世界代码已被修改，本次调整已作废，请重新发送指令'), 'warning');
      return;
    }
    setBusy(true);
    try {
      const result = codeEdit.applyWorldOperations(baseCode, operations);
      if (!result.applied.length) {
        const reason = tr('lwe_chat_target_missing',
          '模型点名的对象在当前代码里未找到，请换个说法或直接编辑世界代码');
        appendChatMessage('assistant', reason);
        s.chatHistory.push({ role: 'assistant', content: reason });
        setStatus(reason, 'warning');
        return;
      }

      // 先存撤销快照；若新代码重放报错则回滚，避免把画布改坏
      s.chatUndo.push(baseCode);
      if (s.chatUndo.length > 10) s.chatUndo.shift();
      writeEditorCode(result.code);
      const replay = await replayWorld();
      if (!isCurrentSession(stamp)) return;
      const replayErrors = replay && replay.ctx && Array.isArray(replay.ctx.replayErrors)
        ? replay.ctx.replayErrors : [];
      if (replayErrors.length) {
        s.chatUndo.pop();
        writeEditorCode(baseCode);
        await replayWorld();
        const reason = tr('lwe_chat_replay_failed', '调整后的世界代码无法执行，已回滚；请换个说法或手动修改代码');
        appendChatMessage('assistant', reason);
        s.chatHistory.push({ role: 'assistant', content: reason });
        setStatus(reason, 'error');
        return;
      }

      const summary = summarizeApplied(result.applied);
      const moveDetail = describeMoveDetails(result.applied);
      const skipped = result.skipped.length
        ? tr('lwe_chat_skipped', '；另有 {count} 个对象未找到而跳过', { count: result.skipped.length })
        : '';
      const reason = `${summary}${moveDetail ? `；${moveDetail}` : ''}${skipped}。`
        + tr('lwe_chat_not_saved', '尚未保存，确认效果后点「保存世界」');
      appendChatMessage('assistant', reason);
      s.chatHistory.push({ role: 'assistant', content: reason });
      setStatus(tr('lwe_chat_applied', '已调整布景（{summary}），确认效果后点「保存世界」', {
        summary,
      }), 'success');
    } catch (error) {
      if (isCurrentSession(stamp)) {
        const reason = `${tr('lwe_chat_fail', '调整失败')}: ${(error && error.message) || error}`;
        appendChatMessage('assistant', reason);
        setStatus(reason, 'error');
      }
    } finally {
      if (isCurrentSession(stamp)) setBusy(false);
    }
  }

  /** 恢复最近一次对话调整前的代码（仅代码框，仍需点保存才落库）。 */
  async function undoChatAdjust() {
    const s = SESSION;
    if (s.readonly || s.busy || !s.chatUndo.length) return;
    const previous = s.chatUndo.pop();
    const stamp = captureSession();
    setBusy(true);
    try {
      writeEditorCode(previous);
      await replayWorld();
      if (!isCurrentSession(stamp)) return;
      const reason = tr('lwe_chat_undone', '已撤销上一次对话调整（尚未保存）');
      appendChatMessage('assistant', reason);
      setStatus(reason, 'info');
    } finally {
      if (isCurrentSession(stamp)) setBusy(false);
    }
  }

  // ---------- 开关 ----------

  async function openLocationWorldEditor(options) {
    const opts = options || {};
    buildModal();
    const s = SESSION;
    // 打开即递增会话序号：此前会话（含已关闭但请求仍在后台的）全部作废
    s.epoch += 1;
    let storedToken = '';
    try {
      storedToken = localStorage.getItem('auth_token') || '';
    } catch (_) {
      storedToken = '';
    }
    s.locationId = Number(opts.locationId) || 0;
    const stamp = captureSession();
    s.locationName = cleanText(opts.locationName);
    s.readonly = !!opts.readonly;
    s.auth = {
      token: cleanText(opts.authToken) || cleanText(storedToken),
      userId: cleanText(opts.userId),
    };
    s.busy = false;
    s.generating = false;
    s.modifying = false;
    // 入口行带 autoGenerate：加载完成后直接开始按默认图生成（只读模式忽略）
    s.autoGenerate = !!opts.autoGenerate && !s.readonly;
    s.referenceImage = '';
    applyPersisted('', '', []);
    clearChatMessages();
    hideConfirm();
    setStatus('');
    showState(null);
    renderDiagnostics([]);
    const codeBox = document.getElementById('lwe-code');
    codeBox.readOnly = s.readonly;
    document.getElementById('lwe-code-details').open = false;
    const modifyInput = document.getElementById('lwe-modify-input');
    if (modifyInput) modifyInput.value = '';
    renderTexts();

    const modal = document.getElementById('location-world-editor-modal');
    modal.classList.add('show');
    bindPointer();
    if (s.raf) cancelAnimationFrame(s.raf);

    if (!s.locationId) {
      showState('error', tr('lwe_missing_location', '该场景尚未入库（无场景 ID），请先保存场景'), '');
      return;
    }
    try {
      await ensureEngine();
    } catch (error) {
      if (isCurrentSession(stamp)) {
        showState('error', tr('lwe_load_fail', '3D 空间加载失败'), (error && error.message) || String(error));
      }
      return;
    }
    // ensureEngine 的 await 期间可能已关闭并打开别的场景：旧会话不得再
    // 启动 RAF、发 GET 或写任何 UI
    if (!isCurrentSession(stamp)) return;
    animate();
    if (!s.auth.userId) {
      showState('error', tr('lwe_missing_user', '缺少用户标识（user_id），无法访问 3D 空间'), '');
      return;
    }
    showState('loading', tr('lwe_loading', '正在加载 3D 空间…'), '');
    try {
      const data = await requestJson(`/api/locations/${stamp.locationId}/spatial`);
      if (!isCurrentSession(stamp)) return;
      applyPersisted(data.three_scene_code, data.three_scene_code_initial, data.diagnostics);
      // 场景默认图是「生成 3D 空间」的输入：没有就不能生成
      s.referenceImage = cleanText(data.reference_image);
      refreshControls();
      renderTexts();
      await replayWorld();
      if (!isCurrentSession(stamp)) return;
      if (s.autoGenerate) {
        s.autoGenerate = false;
        generateWorldFlow();
      }
    } catch (error) {
      if (!isCurrentSession(stamp)) return;
      applyPersisted('', '', []);
      renderDiagnostics([]);
      showState('error', tr('lwe_load_fail', '3D 空间加载失败'), (error && error.message) || String(error));
      setStatus(`${tr('lwe_load_fail', '3D 空间加载失败')}: ${(error && error.message) || error}`, 'error');
    }
  }

  function requestClose() {
    const s = SESSION;
    // 生成/对话请求中允许关闭：生成会在后台继续落库并通知入口；对话调整
    // 不落库，晚到响应因会话戳失效而直接丢弃，不会写新场景的 UI。
    if (s.generating || s.chatPending) {
      closeLocationWorldEditor();
      return;
    }
    if (s.busy) return;
    if (hasUnsavedChanges()) {
      askConfirm(
        tr('lwe_discard_confirm', '有未保存的修改，确定放弃并关闭？'),
        tr('lwe_discard_confirm_yes', '放弃修改'),
        closeLocationWorldEditor,
      );
      return;
    }
    closeLocationWorldEditor();
  }

  function closeLocationWorldEditor() {
    const s = SESSION;
    // 关闭同样递增会话序号：生成中允许关闭（请求在后台继续），晚到的完成
    // 回调据此判定会话失效——只发缓存失效与入口通知，不再写弹窗 UI/状态
    s.epoch += 1;
    const modal = document.getElementById('location-world-editor-modal');
    if (modal) modal.classList.remove('show');
    hideConfirm();
    unbindPointer();
    if (s.raf) cancelAnimationFrame(s.raf);
    s.raf = null;
    s.busy = false;
    s.modifying = false;
    // 释放本次世界的几何/材质；渲染器与 WebGL 上下文保留复用
    clearWorld();
    setStatus('');
    clearChatMessages();
  }

  function describeWorld(code) {
    const summary = summarizeWorldCode(code);
    if (!summary.hasWorld) return tr('lwe_entry_absent', '暂无 3D 空间');
    return tr('lwe_entry_present', '已有 3D 空间（布景 {stage} · 道具 {prop}）', {
      stage: summary.stageCount,
      prop: summary.propCount,
    });
  }

  // 纯逻辑测试钩子（仅 vitest 使用，生产不依赖）
  window.__lweInternals = {
    buildAuthHeaders,
    cleanText,
    initialOrbitTheta,
    formatSetAnchorLine,
    normalizeCodeText,
    normalizeDiagnostics,
    generateButtonState,
    responseErrorMessage,
    rewriteAnchorLines,
    summarizeWorldCode,
    buildDeleteConfirmation,
  };

  window.openLocationWorldEditor = openLocationWorldEditor;
  window.closeLocationWorldEditor = closeLocationWorldEditor;
  // 宿主页面（script_writer.js）入口状态行用；generate 供不打开弹窗直接生成
  window.LocationWorldEditor = {
    open: openLocationWorldEditor,
    describeWorld,
    summarizeWorldCode,
    generate: generateWorld,
  };
})();
