// ============================
// director_stage_from_storyboard.js - 故事板 3D 空间 → 导演台
//
// 故事板效果模式分镜的 3D 空间（three_scene_code，three.js 代码）在
// 「故事板 → 工作流」转换时随 shotJson 透传到分镜帧节点（见
// api/storyboard_conversion.py _scene_to_shot）。本模块在分镜帧的
// 「打开导演台」按钮触发时：
//   1. 轻量记录器重放：不依赖 three.js——helper 只记录参数，从该帧往前
//      找最近的空间序列首镜（three_scene_seq_start），按序重放到本镜，
//      得到该镜最终的角色站位与机位（增量链语义与
//      storyboard/spatial_3d_preview.js 的重放一致）；
//   2. 映射为导演台 directorData：makeActor → 人偶（两侧朝向约定一致：
//      度数、0°=+Z、90°=+X），setCamera → 机位1；makeStage → 场景体块 blocks
//      （只读展示：墙/桌/椅/灯等，随镜头预览/快照/录制出现，导演台不提供
//      体块编辑）；loadEnv → GLB 环境 environment{type:'glb'}（Blender 建模
//      真实房间，URL 解析在导演台编辑器侧走 spatial_env_glb.js 注册表）；
//      makeProp 导演台无对应概念，跳过并提示；无 loadEnv 时环境为空
//      （可在导演台手动接全景节点）。**空镜检查**：迁移后计算机位视锥内是否
//      有角色（cameraSeesActors，与故事板 3D 预览同款逻辑），全部在视野外
//      时 toast 警告"机位视野内无角色"——LLM 偶发产出机位背对角色的空镜，
//      可在导演台拖拽机位/预设修正。
//   3. 首次点击自动创建导演台节点（分镜帧右侧 + 连线），写入
//      directorData 后打开编辑器；再次点击直接打开（帧记住节点 id）。
//   4. 自动跟随（只建不打开编辑器）有三个时机：故事板一次性转换新建画布
//      （auto_director_stage 标记，autoCreateDirectorStagesForConvertedCanvas）、
//      画布拆分幕/分镜同步新建分镜帧（autoCreateDirectorStagesForShotFrames）、
//      分镜图生成成功后（shot_frame_generator.js）。
// ============================

(function () {
  'use strict';

  // ---- 轻量记录器重放（helper 契约与 LLM prompt / spatial_3d_preview.js 一一对应）----

  function propRecordKey(name, options) {
    var id = options && options.id != null ? String(options.id).trim() : '';
    return id || String(name);
  }

  function createRecorderContext() {
    var ctx = {
      actors: {},   // name -> {name, x, z, facing}
      props: {},    // id 或显示名 -> {name, x, z, y}
      stages: {},   // name -> {name, w, d, h, x, y, z, color}
      camera: null, // {eye:[x,y,z], target:[x,y,z], fov}
      env: null,    // loadEnv 记录 {key, options}（GLB 环境，后写覆盖）
      errors: [],
      // 隐式创建警告（moveActor/moveProp 引用未 make 的实体）——与
      // spatial_3d_preview.js 的 replayWarnings 同语义，不计入 errors
      replayWarnings: [],
    };
    var helpers = {
      startScene: function () {
        // 与重放语义一致：startScene 清空世界重建序列（环境同清，loadEnv 在
        // 首镜 startScene 之后调用，序列内后续镜天然复用——与预览侧一致）
        Object.keys(ctx.actors).forEach(function (k) { delete ctx.actors[k]; });
        Object.keys(ctx.props).forEach(function (k) { delete ctx.props[k]; });
        Object.keys(ctx.stages).forEach(function (k) { delete ctx.stages[k]; });
        ctx.env = null;
      },
      // GLB 环境（Blender 建模真实房间）：记录器只记场景标识与变换 options，
      // URL 解析在导演台编辑器侧做（dynamic import spatial_env_glb.js 注册表，
      // 与故事板 3D 预览同源）。必须注入——GLB 场景首镜代码带 loadEnv，
      // 缺注入会 ReferenceError 中断整段代码，其后的 setCamera 停摆
      //（与 moveActor 隐式创建同类的真机 bug 模式，见设计文档 §29.4）。
      loadEnv: function (nameOrUrl, options) {
        ctx.env = {
          key: String(nameOrUrl == null ? '' : nameOrUrl).trim(),
          options: (options && typeof options === 'object') ? options : {},
        };
      },
      // 场景图拍摄点（布景世界上提时系统追加）：导演台无对应概念，只记不渲染
      setAnchor: function () {},
      makeStage: function (name, w, d, x, z, options) {
        // 参数口径与 spatial_3d_preview.js makeStage 一致：宽/深 + 原点 x/z，
        // options.h 高度、options.y 底面离地、options.color 颜色
        options = options || {};
        ctx.stages[String(name)] = {
          name: String(name),
          w: Math.max(Number(w) || 0, 0.05),
          d: Math.max(Number(d) || 0, 0.05),
          h: Math.max(Number(options.h != null ? options.h : 1), 0.05),
          x: Number(x) || 0,
          z: Number(z) || 0,
          y: Number(options.y != null ? options.y : 0),
          color: options.color != null ? Number(options.color) : null,
        };
      },
      makeActor: function (name, x, z, options) {
        options = options || {};
        ctx.actors[String(name)] = {
          name: String(name),
          x: Number(x) || 0,
          z: Number(z) || 0,
          facing: options.facing != null ? Number(options.facing) : 0,
        };
      },
      makeProp: function (name, x, z, options) {
        options = options || {};
        var key = propRecordKey(name, options);
        ctx.props[key] = {
          name: String(name),
          x: Number(x) || 0,
          z: Number(z) || 0,
          y: options.y != null ? Number(options.y) : 0.3,
        };
      },
      moveActor: function (name, x, z, options) {
        // 对不存在的角色隐式创建（与 spatial_3d_preview.js moveActor 同语义，
        // 两侧必须同步）：LLM 偶发漏写 makeActor（真机案例：布景世界无人偶、
        // 分镜4 直接 moveActor('程野')），旧版抛错会**中断整段代码**——异常点
        // 之后的 setCamera 不执行，导演台机位停摆上一镜、人偶不落位，与故事
        // 板 3D 预览不一致（2026-12-10 真机：world3 第2集分镜4）。
        var key = String(name);
        if (!ctx.actors[key]) {
          ctx.replayWarnings.push('moveActor("' + name + '")：角色未 makeActor，已隐式创建');
          helpers.makeActor(name, x, z, options);
        }
        var a = ctx.actors[key];
        a.x = Number(x) || 0;
        a.z = Number(z) || 0;
        if (options && options.facing != null) a.facing = Number(options.facing);
      },
      moveProp: function (name, x, z, options) {
        // 同 moveActor：未 makeProp 的道具隐式创建，避免中断整段代码导致机位停摆
        var key = propRecordKey(name, options);
        if (!ctx.props[key]) {
          ctx.replayWarnings.push('moveProp("' + name + '")：道具未 makeProp，已隐式创建');
          helpers.makeProp(name, x, z, options);
        }
        var p = ctx.props[key];
        p.x = Number(x) || 0;
        p.z = Number(z) || 0;
        if (options && options.y != null) p.y = Number(options.y);
      },
      setCamera: function (ex, ey, ez, tx, ty, tz, fov) {
        ctx.camera = {
          eye: [Number(ex), Number(ey), Number(ez)],
          target: [Number(tx), Number(ty), Number(tz)],
          fov: Number(fov) || 50,
        };
      },
    };
    return { ctx: ctx, helpers: helpers };
  }

  function runRecorderCode(ctx, helpers, code, label) {
    try {
      // 参数表与 spatial_3d_preview.js runThreeCode 完全一致（代码里可能引用
      // THREE/scene/camera 等注入名；记录器路径下 LLM 代码不会真正用到它们）。
      // setAnchor / loadEnv 必须注入：布景世界代码带 setAnchor、GLB 场景首镜
      // 代码带 loadEnv，缺失会 ReferenceError 中断整段
      var runner = new Function(
        'THREE', 'scene', 'camera', 'actors', 'props', 'stage',
        'startScene', 'makeStage', 'makeActor', 'makeProp',
        'moveActor', 'moveProp', 'setCamera', 'setAnchor', 'loadEnv',
        '"use strict";\n' + String(code || '')
      );
      runner({}, {}, {}, ctx.actors, ctx.props, ctx.stages,
        helpers.startScene, helpers.makeStage, helpers.makeActor, helpers.makeProp,
        helpers.moveActor, helpers.moveProp, helpers.setCamera, helpers.setAnchor,
        helpers.loadEnv);
    } catch (err) {
      ctx.errors.push({ shot: label, message: err && err.message ? err.message : String(err) });
    }
  }

  // ---- 分镜帧链收集与重放 ----

  function shotNumber(frameNode) {
    var shot = (frameNode.data && frameNode.data.shotJson) || {};
    return Number(shot.shot_number) || 0;
  }

  function hasThreeCode(frameNode) {
    var shot = (frameNode.data && frameNode.data.shotJson) || {};
    return typeof shot.three_scene_code === 'string' && shot.three_scene_code.trim() !== '';
  }

  /** 分镜帧是否携带任何 3D 空间数据：分镜级代码或布景世界（场景级）。 */
  function hasSpatialData(frameNode) {
    if (hasThreeCode(frameNode)) return true;
    var shot = (frameNode.data && frameNode.data.shotJson) || {};
    return typeof shot.three_scene_world === 'string' && shot.three_scene_world.trim() !== '';
  }

  /** 分镜帧携带的布景世界代码（location 行上提的 startScene + makeStage/makeProp）。 */
  function worldCodeOf(frameNode) {
    var shot = (frameNode.data && frameNode.data.shotJson) || {};
    return typeof shot.three_scene_world === 'string' ? shot.three_scene_world : '';
  }

  function isSeqStart(frameNode) {
    var shot = (frameNode.data && frameNode.data.shotJson) || {};
    return shot.three_scene_seq_start === true;
  }

  /**
   * 从目标分镜帧往前找最近的空间序列首镜帧，顺序重放到目标帧。
   * 只认同一来源（同 storyboard 转换）的 shot_frame 链：按 shot_number
   * 升序排序后定位；无代码的帧（含旧 JSON 分镜）是链边界，从其后继续。
   */
  /**
   * 画布全局 state（state.js 顶层 const 声明：全局词法可访问但不挂
   * window，必须裸引用 + typeof 保护；vitest jsdom 环境下为 null）。
   */
  function canvasState() {
    return (typeof state !== 'undefined' && state && Array.isArray(state.nodes)) ? state : null;
  }

  function replayShotSpatialChain(frameNode) {
    var st = canvasState();
    var nodes = st ? st.nodes : [];
    // 链成员放宽为「有任意 3D 数据」（分镜代码或布景世界）：只有场景级布景
    // 世界、没有分镜级代码的分镜（如按默认图生成的场景 3D）也能进链，
    // 至少还原场景体块；无 code 的帧执行空串 no-op，不影响沿途帧增量。
    var frames = nodes
      .filter(function (n) { return n.type === 'shot_frame' && hasSpatialData(n); })
      .sort(function (a, b) { return shotNumber(a) - shotNumber(b); });
    var idx = frames.indexOf(frameNode);
    if (idx < 0) return null;

    var start = idx;
    for (var i = idx; i >= 0; i--) {
      if (isSeqStart(frames[i])) { start = i; break; }
      start = i; // 无显式首镜标记时退化为链内最早已知帧
    }

    var rec = createRecorderContext();
    var replayed = 0;
    // 布景世界先跑（seed）：新拆分产物把 startScene + makeStage 上提到 location
    // 行，分镜链只剩增量 + setCamera——不先跑世界就只有人偶没有场景体块。
    // 取目标帧的世界代码（转换时每镜都带），缺失时回退段首镜
    var worldCode = worldCodeOf(frameNode) || worldCodeOf(frames[start]);
    if (worldCode) {
      runRecorderCode(rec.ctx, rec.helpers, worldCode, '布景世界');
      rec.worldReplayed = true;
    }
    for (var j = start; j <= idx; j++) {
      var shot = frames[j].data.shotJson;
      runRecorderCode(rec.ctx, rec.helpers, shot.three_scene_code,
        frames[j].title || ('#' + shotNumber(frames[j])));
      replayed++;
    }
    rec.replayed = replayed;
    rec.chainStartNumber = shotNumber(frames[start]);
    return rec;
  }

  // ---- directorData 映射 ----

  function round2(v) { return Math.round(v * 100) / 100; }

  /**
   * 空镜检查：机位视锥内是否能看到角色（见 spatial_camera_edit.js 的
   * cameraSeesActors，两侧逻辑互为镜像，改动需同步）。
   * camera {eye:[x,y,z] 或 {x,y,z}, target:[...], fov}；actors [{x, z}]。
   * aspect 取画布当前画幅（工作流可能是 9:16 竖屏，不能硬编码 16:9）。
   */
  function aspectFromRatio(ratio, fallback) {
    fallback = fallback || 16 / 9;
    var m = /^(\d+(?:\.\d+)?)\s*[:/]\s*(\d+(?:\.\d+)?)$/.exec(String(ratio || '').trim());
    if (!m) return fallback;
    var w = Number(m[1]), h = Number(m[2]);
    return (isFinite(w) && isFinite(h) && w > 0 && h > 0) ? w / h : fallback;
  }

  function canvasAspect() {
    var st = canvasState();
    return aspectFromRatio(st && st.ratio, 16 / 9);
  }

  function cameraSeesActors(camera, actors, aspect) {
    aspect = aspect || canvasAspect();
    var list = Array.isArray(actors) ? actors : [];
    var total = list.length;
    if (!camera || !camera.eye || !camera.target) return { visible: 0, total: total };
    // eye/target 兼容数组与 {x,y,z} 对象两种格式（与 spatial_camera_edit.js 同步）
    var toArr = function (p) {
      return Array.isArray(p) ? p.map(Number) : [Number(p.x), Number(p.y), Number(p.z)];
    };
    var e = toArr(camera.eye), t = toArr(camera.target);
    var ex = e[0], ey = e[1], ez = e[2];
    var tx = t[0], ty = t[1], tz = t[2];
    if (![ex, ey, ez, tx, ty, tz].every(isFinite)) return { visible: 0, total: total };
    // three.js lookAt 基：相机 -Z 朝 target，+Z 指向后方 = normalize(eye - target)
    var zx = ex - tx, zy = ey - ty, zz = ez - tz;
    var zl = Math.hypot(zx, zy, zz);
    if (!zl) return { visible: 0, total: total };
    zx /= zl; zy /= zl; zz /= zl;
    // x = cross(up, z) = (zz, 0, -zx)；y = cross(z, x) = (zy*xaz, zz*xax - zx*xaz, -zy*xax)
    var xax = zz, xaz = -zx;
    var xl = Math.hypot(xax, xaz);
    if (!xl) return { visible: 0, total: total };
    xax /= xl; xaz /= xl;
    var yax = zy * xaz;
    var yay = zz * xax - zx * xaz;
    var yaz = -zy * xax;

    var tanV = Math.tan(((Number(camera.fov) || 50) * Math.PI) / 360);
    var tanH = tanV * aspect;
    var visible = 0;
    for (var i = 0; i < list.length; i++) {
      var a = list[i];
      if (!a || !isFinite(a.x) || !isFinite(a.z)) continue;
      var dx = a.x - ex, dy = 1.1 - ey, dz = a.z - ez; // 躯干代表点
      var vx = dx * xax + dz * xaz;
      var vy = dx * yax + dy * yay + dz * yaz;
      var vz = dx * zx + dy * zy + dz * zz;
      if (vz >= -1e-6) continue;
      if (Math.abs(vy / -vz) > tanV) continue;
      if (Math.abs(vx / -vz) > tanH) continue;
      visible++;
    }
    return { visible: visible, total: total };
  }

  /**
   * loadEnv 记录 → 导演台环境数据（type:'glb'）；无记录返回 null。
   * key 原样保留（场景名或 URL，编辑器侧 resolveEnvUrl 统一解析）；
   * options.rotationY（度）换算进 yaw，x/y/z 位移与 scale 留 options。
   */
  function buildGlbEnvironment(envRec) {
    if (!envRec || !envRec.key) return null;
    var opts = envRec.options || {};
    var out = { type: 'glb', name: envRec.key, yaw: round2(Number(opts.rotationY) || 0) };
    var pos = {
      x: Number(opts.x) || 0,
      y: Number(opts.y) || 0,
      z: Number(opts.z) || 0,
    };
    if (pos.x || pos.y || pos.z) out.options = { x: round2(pos.x), y: round2(pos.y), z: round2(pos.z) };
    var s = Number(opts.scale);
    if (isFinite(s) && s > 0 && s !== 1) {
      out.options = out.options || {};
      out.options.scale = round2(s);
    }
    return out;
  }

  /**
   * 重放结果 → 导演台 directorData（version 2，结构对齐
   * director_stage_editor.js serializeData）。
   * 无机位时给导演台默认机位（与编辑器初始 virtualCamCfg 一致）。
   * blocks 为场景体块（makeStage）：只读展示，导演台不提供体块编辑。
   */
  function buildDirectorData(rec) {
    var ctx = rec.ctx;
    var puppets = Object.keys(ctx.actors).map(function (name, i) {
      var a = ctx.actors[name];
      return {
        id: 'p_sb_' + (i + 1),
        name: a.name,
        bodyType: 'man',
        x: round2(a.x),
        z: round2(a.z),
        rotY: round2(a.facing),
        jointDeg: {},
      };
    });
    var blocks = Object.keys(ctx.stages).map(function (name, i) {
      var s = ctx.stages[name];
      return {
        id: 'b_sb_' + (i + 1),
        name: s.name,
        w: round2(s.w),
        d: round2(s.d),
        h: round2(s.h),
        x: round2(s.x),
        y: round2(s.y),
        z: round2(s.z),
        color: s.color,
      };
    });
    var cam = ctx.camera
      ? {
        pos: ctx.camera.eye.map(round2),
        target: ctx.camera.target.map(round2),
        fov: round2(ctx.camera.fov),
      }
      : { pos: [0, 1.5, 4.2], target: [0, 1.05, 0], fov: 35 };

    var tracks = [{
      kind: 'camera', id: 'cam1',
      keys: [{ t: 0, pos: cam.pos.slice(), target: cam.target.slice(), fov: cam.fov, cut: false, camId: 'cam1' }],
    }];
    puppets.forEach(function (p) {
      tracks.push({ kind: 'puppet', id: p.id, keys: [{ t: 0, x: p.x, z: p.z, rotY: p.rotY }] });
    });

    return {
      version: 2,
      puppets: puppets,
      blocks: blocks,   // 场景体块（墙/桌/椅/灯等），只读展示
      // GLB 环境（loadEnv）：type:'glb' + 场景标识；URL 解析交给编辑器
      // （注册表/直通两口径见 spatial_env_glb.resolveEnvUrl）。旋转换算到
      // yaw（度），位置/缩放留在 options 供编辑器一次性套用
      environment: buildGlbEnvironment(ctx.env),
      cameras: [{ id: 'cam1', name: '镜头 1', pos: cam.pos.slice(), target: cam.target.slice(), fov: cam.fov }],
      activeCameraId: 'cam1',
      camera: { pos: cam.pos.slice(), target: cam.target.slice(), fov: cam.fov },
      timeline: { duration: 10, tracks: tracks },
    };
  }

  // ---- 入口：分镜帧「打开导演台」 ----

  function tr(key, fallback) {
    return (window.t && window.t(key) !== key) ? window.t(key) : fallback;
  }

  window.openDirectorStageFromShotFrame = function (frameNodeId) {
    // 局部名避免遮蔽全局 state（state.js 顶层 const，词法全局）
    var st = canvasState() || { nodes: [], connections: [], nextConnId: 1 };
    var frameNode = st.nodes.find(function (n) { return n.id === frameNodeId; });
    if (!frameNode) return;

    // 已关联的导演台节点：直接打开（用户在导演台的摆位/快照已持久化）
    var linkedId = frameNode.data.directorStageNodeId;
    if (linkedId && st.nodes.some(function (n) { return n.id === linkedId; })) {
      // 打开前修复：代码已补 loadEnv 而导演台环境还是空快照（修复前的旧数据）
      // 时补上 GLB 环境（只补 environment，不动摆位/机位）
      window.repairLinkedDirectorStageEnvironment(frameNodeId);
      window.DirectorStageEditor.open(linkedId);
      return;
    }
    window.createDirectorStageFromShotFrame(frameNodeId, { open: true });
  };

  /**
   * 由分镜帧创建（并可选打开）关联的导演台节点。
   * 供三处调用：按钮点击（open=true）、分镜图生成成功后的自动跟随
   * （open=false，见 shot_frame_generator.js）、画布拆分幕/分镜同步后的批量
   * 自动创建（open=false + deferRender，见 autoCreateDirectorStagesForShotFrames）。
   * 返回新导演台节点 id；分镜无 3D 数据或创建失败返回 null。
   */
  window.createDirectorStageFromShotFrame = function (frameNodeId, opts) {
    var openEditor = !!(opts && opts.open);
    // silent=true：自动跟随/批量创建时不弹迁移提示 toast（多节点会叠层刷屏）
    var silent = !!(opts && opts.silent);
    // deferRender=true：批量创建时不在逐帧里重画连线/小地图，由调用方统一渲染
    var deferRender = !!(opts && opts.deferRender);
    var st = canvasState() || { nodes: [], connections: [], nextConnId: 1 };
    var frameNode = st.nodes.find(function (n) { return n.id === frameNodeId; });
    if (!frameNode) return null;

    // 幂等：已关联存活的导演台节点不重复创建（open=true 时直接打开）
    var linkedId = frameNode.data.directorStageNodeId;
    if (linkedId && st.nodes.some(function (n) { return n.id === linkedId; })) {
      if (openEditor) window.DirectorStageEditor.open(linkedId);
      return linkedId;
    }

    var rec = replayShotSpatialChain(frameNode);
    if (!rec) {
      showToast(tr('director_stage_from_sb_no_data', (typeof window !== 'undefined' && window.t ? window.t("legacy_2451f8694379") : "该分镜没有可用的 3D 空间数据")), 'error');
      return null;
    }
    if (rec.ctx.errors.length) {
      console.warn('[导演台转换] 代码重放异常:', rec.ctx.errors);
      showToast(tr('director_stage_from_sb_replay_warn', (typeof window !== 'undefined' && window.t ? window.t("legacy_4750546c15ee") : "部分空间代码执行异常，已按可用结果转换")), 'info');
    }

    var newNodeId = window.createDirectorStageNode({
      x: frameNode.x + 440,
      y: frameNode.y,
      checkCollision: true,
    });
    var node = st.nodes.find(function (n) { return n.id === newNodeId; });
    if (!node) {
      showToast(tr('director_stage_from_sb_create_fail', (typeof window !== 'undefined' && window.t ? window.t("legacy_32623d403f90") : "导演台节点创建失败")), 'error');
      return null;
    }

    node.data.directorData = buildDirectorData(rec);
    node.title = (frameNode.title || '分镜') + ' · ' + tr('director_stage_title_short', '导演台');

    // 分镜帧 → 导演台 连线（空间来源可追溯）
    st.connections.push({ id: st.nextConnId++, from: frameNodeId, to: newNodeId });

    if (!deferRender) {
      if (typeof renderAllConnections === 'function') renderAllConnections();
      if (typeof renderMinimap === 'function') renderMinimap();
    }
    if (typeof updateDirectorStageNodeShell === 'function') updateDirectorStageNodeShell(newNodeId);
    if (typeof safeAutoSave === 'function') safeAutoSave();

    // 记住关联：再次点击直接打开，不重复创建
    frameNode.data.directorStageNodeId = newNodeId;
    // 按钮文案即时翻转为「打开导演台」（关联状态决定文案，交回刷新函数统一处理）
    if (typeof frameNode.refreshDirectorStageButton === 'function') {
      frameNode.refreshDirectorStageButton();
    } else {
      var frameEl = document.querySelector('.node[data-node-id="' + frameNodeId + '"] .shot-frame-open-director-btn');
      if (frameEl) frameEl.textContent = tr('shot_frame_open_director_btn', '🎬 打开导演台（3D 空间）');
    }

    if (openEditor) {
      window.DirectorStageEditor.open(newNodeId);
    }

    // 迁移提示合并为一条 toast（体块已迁移 / 道具仍跳过 + 空镜警告）
    var msgs = [];
    var blockCount = Object.keys(rec.ctx.stages).length;
    var propCount = Object.keys(rec.ctx.props).length;
    if (blockCount > 0) {
      msgs.push(tr('director_stage_from_sb_blocks', '已迁移角色站位、机位与 {n} 个场景体块（只读展示）', { n: blockCount })
        .replace('{n}', String(blockCount)));
    }
    if (propCount > 0) {
      msgs.push(tr('director_stage_from_sb_skipped', '已迁移角色站位与机位（{n} 个道具暂不支持展示）', { n: propCount })
        .replace('{n}', String(propCount)));
    }
    // 只有布景世界、没有分镜级代码的分镜：导演台只有场景体块，人偶/机位需手动摆放
    if (!hasThreeCode(frameNode) && rec.ctx.errors.length === 0) {
      msgs.push(tr('director_stage_from_sb_world_only',
        '该分镜暂无分镜级 3D 代码，已载入场景布景；人偶与机位可在导演台手动摆放'));
    }
    // GLB 环境（loadEnv）已迁移：真实房间随导演台展示（编辑器解析 URL 加载）
    if (rec.ctx.env && rec.ctx.env.key) {
      msgs.push(tr('director_stage_from_sb_env',
        '已迁移 GLB 环境「{name}」（Blender 真实房间）')
        .replace('{name}', rec.ctx.env.key));
    }
    // 隐式创建（moveActor/moveProp 引用未 make 的实体）：提示但不算异常
    if (rec.ctx.replayWarnings && rec.ctx.replayWarnings.length) {
      msgs.push(tr('director_stage_from_sb_implicit_create',
        '{n} 处角色/道具未在 3D 代码中 makeActor/makeProp，已按移动位置补建')
        .replace('{n}', String(rec.ctx.replayWarnings.length)));
    }
    if (rec.ctx.camera) {
      var actorList = Object.keys(rec.ctx.actors).map(function (name) {
        return { x: rec.ctx.actors[name].x, z: rec.ctx.actors[name].z };
      });
      var seen = cameraSeesActors(rec.ctx.camera, actorList);
      if (actorList.length && !seen.visible) {
        // LLM 产出机位与站位矛盾（如分镜5：机位背对所有角色），空镜可修正
        msgs.push(tr('director_stage_from_sb_empty_shot',
          '机位视野内无角色，镜头预览为空景；可拖拽机位方块或点预设机位调整'));
      }
    }
    if (!silent && msgs.length) showToast(msgs.join('；'), 'info');

    return newNodeId;
  };

  /**
   * 故事板一次性转换新建画布：为带 3D 数据的分镜自动跟随创建导演台节点。
   *
   * 触发口径（有且仅有一次）：后端转换（storyboard → 新建画布）在分镜
   * shotJson 打 `auto_director_stage: true` 标记；本函数在画布首次加载恢复
   * 完成后调用，创建成功（或判定无需创建）后**立即清除标记**并持久化——
   * 用户此后删除导演台节点不会被重新补建，普通打开已有画布也不触发
   * （存量画布无标记）。
   * 返回本次新创建的导演台节点数；连接线渲染与持久化由调用方兜底。
   */
  window.autoCreateDirectorStagesForConvertedCanvas = function () {
    var st = canvasState();
    if (!st || !Array.isArray(st.nodes)) return 0;
    var created = 0;
    var dirty = false;
    st.nodes.forEach(function (frameNode) {
      if (!frameNode || frameNode.type !== 'shot_frame') return;
      var shot = frameNode.data && frameNode.data.shotJson;
      if (!shot || shot.auto_director_stage !== true) return;
      // 无论后续是否创建，标记只消费一次
      shot.auto_director_stage = false;
      dirty = true;
      // 幂等兜底：已关联存活的导演台（理论上不该出现在带标记的新画布）不重建
      if (window.shotFrameDirectorLinked && window.shotFrameDirectorLinked(frameNode)) return;
      if (typeof window.createDirectorStageFromShotFrame !== 'function') return;
      if (typeof window.shotFrameHasSpatialCode !== 'function') return;
      if (!window.shotFrameHasSpatialCode(frameNode)) return;
      if (window.createDirectorStageFromShotFrame(frameNode.id, { open: false, silent: true })) {
        created++;
      }
    });
    if (dirty && typeof safeAutoSave === 'function') safeAutoSave();
    return created;
  };

  /**
   * 画布拆分幕 / 分镜同步：为本次新建且携带 3D 空间数据的分镜帧自动跟随创建
   * 导演台节点（不打开编辑器、不弹提示），分镜帧按钮随即翻转为「打开导演台」。
   *
   * 画布拆分产物没有 auto_director_stage 标记（那是故事板一次性转换专用），
   * 触发点在分镜帧物化处（nodes.js syncShotFramesToShots）——「拆分幕」
   * 「拆分幕 + 宫格生图」、分镜组「生成分镜」都走那里。只认本次新建的帧：
   * 用户删掉的导演台不会因再次同步被补建（与故事板转换画布同口径）；
   * 已关联存活的导演台幂等跳过。
   *
   * 批量口径：逐帧创建期间不捕获撤销历史快照（否则 N 个导演台 = N 步撤销，
   * 还会把 historyLimit 内的用户历史挤掉），连线/小地图延迟到全部建完渲染
   * 一次；落盘由调用方随分镜帧一起保存。
   * frameNodeIds：本次新建的分镜帧节点 id（建议按分镜顺序）。返回新创建数。
   */
  window.autoCreateDirectorStagesForShotFrames = function (frameNodeIds) {
    var st = canvasState();
    if (!st || !Array.isArray(st.nodes)) return 0;
    var ids = Array.isArray(frameNodeIds) ? frameNodeIds : [];
    if (!ids.length) return 0;
    var created = 0;
    var wasRestoring = st.isRestoringHistory;
    st.isRestoringHistory = true;
    try {
      ids.forEach(function (frameNodeId) {
        var frameNode = st.nodes.find(function (n) { return n.id === frameNodeId; });
        if (!frameNode || frameNode.type !== 'shot_frame') return;
        if (window.shotFrameDirectorLinked(frameNode)) return;
        if (!window.shotFrameHasSpatialCode(frameNode)) return;
        if (window.createDirectorStageFromShotFrame(frameNode.id, { open: false, silent: true, deferRender: true })) {
          created++;
        }
      });
    } finally {
      st.isRestoringHistory = wasRestoring;
    }
    if (created > 0) {
      if (typeof renderAllConnections === 'function') renderAllConnections();
      if (typeof renderMinimap === 'function') renderMinimap();
    }
    return created;
  };

  /** 分镜帧是否显示「创建/打开导演台」按钮（携带分镜级 3D 代码或布景世界）。 */
  window.shotFrameHasSpatialCode = function (frameNode) {
    return !!(frameNode && frameNode.data && hasSpatialData(frameNode));
  };

  /**
   * 分镜帧是否已关联存活的导演台节点：已关联 → 按钮「打开导演台」，
   * 未关联 → 「创建导演台」（首次点击才新建节点）。
   */
  window.shotFrameDirectorLinked = function (frameNode) {
    if (!frameNode || !frameNode.data || !frameNode.data.directorStageNodeId) return false;
    var st = canvasState();
    if (!st) return false;
    return st.nodes.some(function (n) { return n.id === frameNode.data.directorStageNodeId; });
  };

  /**
   * 已关联导演台的 GLB 环境修复（2026-12-17「再次打开没有场景建模」防复发）。
   *
   * 场景：导演台节点创建于代码还缺 loadEnv 的时期（directorData.environment
   * 为空），其后故事板代码被补注入 loadEnv（转换/同步/重新生成侧），但已关联
   * 节点的 directorData 是创建时烘焙的快照，不会自动跟随。本函数重放分镜链：
   * 若重放得到 GLB 环境而节点环境为空，只补 environment 字段——人偶站位/机位/
   * 时间轴一律不动（保留用户在导演台里的手动编辑）。
   * 返回 true 表示本次实际补了环境；无需修复/无 GLB 环境返回 false。
   */
  window.repairLinkedDirectorStageEnvironment = function (frameNodeId) {
    var st = canvasState();
    if (!st || !Array.isArray(st.nodes)) return false;
    var frameNode = st.nodes.find(function (n) { return n.id === frameNodeId; });
    if (!frameNode) return false;
    var linkedId = frameNode.data && frameNode.data.directorStageNodeId;
    if (!linkedId) return false;
    var node = st.nodes.find(function (n) { return n.id === linkedId; });
    if (!node || node.type !== 'director_stage') return false;
    var dd = node.data && node.data.directorData;
    if (!dd || typeof dd !== 'object') return false;
    // 环境已有效不动（hasEnvData 同口径：GLB 有 name/url 即有效，全景有 url）
    var env = dd.environment;
    if (env && (env.url || (env.type === 'glb' && String(env.name || '').trim()))) return false;
    var rec = replayShotSpatialChain(frameNode);
    if (!rec || !rec.ctx.env || !rec.ctx.env.key) return false;
    dd.environment = buildGlbEnvironment(rec.ctx.env);
    if (typeof updateDirectorStageNodeShell === 'function') updateDirectorStageNodeShell(node.id);
    if (typeof safeAutoSave === 'function') safeAutoSave();
    return true;
  };

  // 纯逻辑测试钩子（仅 vitest 使用，生产不依赖）
  window.__dsFromSbInternals = {
    createRecorderContext: createRecorderContext,
    runRecorderCode: runRecorderCode,
    replayShotSpatialChain: replayShotSpatialChain,
    buildDirectorData: buildDirectorData,
    buildGlbEnvironment: buildGlbEnvironment,
    cameraSeesActors: cameraSeesActors,
    repairLinkedDirectorStageEnvironment: window.repairLinkedDirectorStageEnvironment,
  };
})();
