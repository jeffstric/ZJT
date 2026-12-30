// ============================
// storyboard_asset_sync.js - 故事板 → 画布 增量资产同步（前端合并）
//
// 背景（见 docs/storyboard/storyboard_workflow_conversion.md）：
// 「故事板→工作流」为一次性转换——已关联画布直接返回，不覆盖画布内容。
// 故事板后续生成的分镜图/视频因此永远不会出现在画布上（停在转换时刻的
// 快照）。修复：已关联时 to-workflow 附带只读资产包（sync_assets），由
// 故事板页暂存 sessionStorage，画布页 loadWorkflow 完成后在内存态合并。
//
// 为什么在前端合并：画布保存模型是"前端内存态整体覆盖 workflow_data"
// （content_version 乐观锁 + last_write_id 会话互判 409）。后端直写会被
// 持有旧内存态的前端下一次 autoSave 静默回滚；前端合并则画布的唯一写者
// 仍是当前会话，多标签页并发交由既有 409 机制兜底，无新增并发类。
//
// 合并语义（与一次性转换一致，只增不改不删）：
// - 补缺失：故事板资产 URL 在画布该分镜的连线下挂节点中不存在时新建节点
// - 选中跟随故事板（入口=从故事板跳画布，故事板是最后操作端）：
//   previewImageUrl + 首帧端口连线指向选中图；选中视频连线重排到首位
//   （W→S 回转落库选中取连线第一，往返闭环）
// - 画布上删除过的节点会被再次补回（只增语义）；匹配不到分镜帧的场景跳过
// - 3D 空间（three_scene_code / three_scene_seq_start）写入分镜帧 shotJson 并补渲染
//   导演台按钮；**仅同源分镜帧才写**（isSameSourceFrame：sb_scene_id 标记或描述
//   文本比对）——画布先于故事板拆分存在时两边是两套独立拆分，shot_id 可能相同
//   也可能错位、内容完全不同，盲目回写会把 A 镜的站位机位套到 B 镜。不同源时
//   不写并 toast 告知（删除画布重新转换即可拿到 3D 空间）
// - 新建节点走画布的「带数据恢复」构造器（createImageNodeWithData /
//   createVideoNodeWithData，与重新加载画布同一条路径）：裸构造器只建空
//   节点，事后改 data.url 不会刷新标题与缩略图。数据形态与后端一次性转换
//   生成的节点一致（api/storyboard_conversion.py）
// - 新图通知分镜帧刷新候选菜单（notifyNewImages）；只在写入了选中首帧时才
//   updatePreview——没有选中首帧时它会从已连图片里随机挑一张当首帧，
//   故事板「已生成未确认」的候选不能被画布代选
// ============================

(function () {
  'use strict';

  var STORAGE_KEY = 'sb_to_canvas_asset_sync';

  /** URL 归一化：剥当前 origin 前缀，画布节点 URL 与资产包 URL 才可比对。 */
  function normalizeUrl(url) {
    var s = String(url || '');
    try {
      if (typeof location !== 'undefined' && location.origin && s.indexOf(location.origin) === 0) {
        return s.slice(location.origin.length);
      }
    } catch (e) { /* 非浏览器环境（测试）忽略 */ }
    return s;
  }

  function shotNumberOf(frame) {
    var d = (frame && frame.data) || {};
    var shot = d.shotJson || d.shotData || {};
    return shot.shot_number || '';
  }

  /** 按 shot_id 找画布分镜帧（资产包 source_shot_key = 场景 source_shot_key）。 */
  function findFrameByShotId(st, shotId) {
    var key = String(shotId || '');
    if (!key) return null;
    return (st.nodes || []).find(function (n) {
      if (!n || n.type !== 'shot_frame') return false;
      var d = n.data || {};
      var shot = d.shotJson || d.shotData || {};
      return String(shot.shot_id || '') === key;
    }) || null;
  }

  /**
   * 找场景对应的分镜帧：按 shot_id 精确匹配（资产包 source_shot_key = 场景
   * source_shot_key）。**不做 shot_number 之类的回退匹配**——画布先于故事板
   * 拆分存在时两边是两套独立拆分产物，顺序/编号对不上，回退只会张冠李戴。
   */
  function findFrameForScene(st, scene) {
    if (!scene) return null;
    return findFrameByShotId(st, scene.source_shot_key);
  }

  /** 去空白归一化（同源文本比对用）。 */
  function normalizeText(text) {
    return String(text == null ? '' : text).replace(/\s+/g, '');
  }

  /**
   * 该分镜帧是否由本故事板场景转换而来（同源判定）。
   *
   * 3D 空间是分镜级空间语义（站位/机位），只能回写到同源分镜帧：画布先于
   * 故事板拆分存在时，两边是两套独立拆分，shot_id 可能相同也可能错位 1~2 镜、
   * 内容完全不同（实测画布 304 与故事板 138：21 镜描述全不一致），盲目回写会
   * 把 A 镜的站位机位套到 B 镜。
   *
   * 判定顺序：
   *   1. 双方都有 sb_scene_id（一次性转换写入的来源标记）→ 按 id 比对；
   *   2. 存量帧无标记 → 描述文本比对（转换产物 description = video_prompt or
   *      scene_desc or title，见 api/storyboard_conversion.py _scene_to_shot）。
   */
  function isSameSourceFrame(frame, scene) {
    var d = (frame && frame.data) || {};
    var shot = d.shotJson || d.shotData || {};
    var sbId = scene && scene.sb_scene_id;
    if (sbId != null && shot.sb_scene_id != null) {
      return Number(shot.sb_scene_id) === Number(sbId);
    }
    var desc = normalizeText(shot.description);
    if (!desc) return false;
    return (scene && scene.match_texts || []).some(function (t) {
      var candidate = normalizeText(t);
      return !!candidate && candidate === desc;
    });
  }

  /**
   * 收集分镜帧连线下挂的某类型节点（按连线顺序）。
   * 返回 [{node, url, connIndex}]。
   */
  function connectedNodesOf(st, frameId, type) {
    var out = [];
    (st.connections || []).forEach(function (conn, idx) {
      if (conn.from !== frameId) return;
      var node = (st.nodes || []).find(function (n) { return n.id === conn.to; });
      if (node && node.type === type) {
        out.push({ node: node, url: normalizeUrl((node.data || {}).url), connIndex: idx });
      }
    });
    return out;
  }

  /** 该帧同列已有节点的最大 y（追加新节点用），无则返回 frame.y。 */
  function nextColumnY(st, frame, type) {
    var base = frame.y;
    var max = null;
    connectedNodesOf(st, frame.id, type).forEach(function (entry) {
      if (max === null || entry.node.y > max) max = entry.node.y;
    });
    return max === null ? base : max + 280;
  }

  /**
   * 纯逻辑：计算单个分镜帧的同步计划（可测）。
   * scenePayload: {first_frames:[{id,url}], videos:[{id,url}],
   *                selected_first_frame_url, selected_video_url, last_frame_url}
   * frameUrls: {images: Set(url), videos: Set(url)} 画布已有的 URL 集合
   */
  function planFrameSync(scenePayload, frameUrls) {
    var plan = {
      addImages: [],
      addVideos: [],
      selectFirstFrameUrl: '',
      selectVideoUrl: '',
      lastFrameUrl: '',
    };
    (scenePayload.first_frames || []).forEach(function (item) {
      var url = normalizeUrl(item && item.url);
      if (url && !frameUrls.images.has(url)) plan.addImages.push(url);
    });
    (scenePayload.videos || []).forEach(function (item) {
      var url = normalizeUrl(item && item.url);
      if (url && !frameUrls.videos.has(url)) plan.addVideos.push(url);
    });
    // 选中图若画布上没有（被删过），也要补建后才能指向
    var selImg = normalizeUrl(scenePayload.selected_first_frame_url);
    if (selImg) {
      plan.selectFirstFrameUrl = selImg;
      if (!frameUrls.images.has(selImg) && plan.addImages.indexOf(selImg) < 0) {
        plan.addImages.push(selImg);
      }
    }
    var selVid = normalizeUrl(scenePayload.selected_video_url);
    if (selVid) {
      plan.selectVideoUrl = selVid;
      if (!frameUrls.videos.has(selVid) && plan.addVideos.indexOf(selVid) < 0) {
        plan.addVideos.push(selVid);
      }
    }
    plan.lastFrameUrl = normalizeUrl(scenePayload.last_frame_url);
    return plan;
  }

  /**
   * 执行单个分镜帧的同步。ctx 见 applyPayload。
   * 返回 {images, videos, changed}：images/videos 新建数；changed 含选中/
   * 尾帧等无新增节点的变更（决定是否渲染保存）。
   */
  function syncFrame(frame, scenePayload, ctx) {
    var st = ctx.state;
    var shotNum = shotNumberOf(frame);
    var existingImages = connectedNodesOf(st, frame.id, 'image');
    var existingVideos = connectedNodesOf(st, frame.id, 'video');
    var frameUrls = {
      images: new Set(existingImages.map(function (e) { return e.url; })),
      videos: new Set(existingVideos.map(function (e) { return e.url; })),
    };
    var plan = planFrameSync(scenePayload, frameUrls);
    var addedImages = 0, addedVideos = 0;
    var addedImageIds = [];

    function createAssetNode(type, url, index) {
      var multi = (type === 'image'
        ? existingImages.length + plan.addImages.length
        : existingVideos.length + plan.addVideos.length) > 1;
      var label = type === 'image'
        ? '分镜' + shotNum + '图' + (multi ? String(index + 1) : '')
        : '分镜' + shotNum + '视频' + (multi ? String(index + 1) : '');
      var nodeData = {
        id: st.nextNodeId,
        type: type,
        title: type === 'video' ? '分镜视频' : label,
        x: frame.x + (type === 'image' ? 900 : 1340),
        y: nextColumnY(st, frame, type),
        data: type === 'image'
          ? { url: url, preview: url, name: label }
          : { url: url, name: label, project_id: null },
      };
      if (type === 'image') {
        ctx.createImageNodeWithData(nodeData);
        addedImageIds.push(nodeData.id);
      } else {
        ctx.createVideoNodeWithData(nodeData);
      }
      // nextNodeId 由构造器推进（≥ id + 1）
      st.connections.push({ id: st.nextConnId++, from: frame.id, to: nodeData.id });
      return nodeData.id;
    }

    plan.addImages.forEach(function (url, i) {
      createAssetNode('image', url, existingImages.length + i);
      addedImages++;
    });
    plan.addVideos.forEach(function (url, i) {
      createAssetNode('video', url, existingVideos.length + i);
      addedVideos++;
    });

    // 选中跟随故事板：首帧槽 + 首帧端口连线只指向选中图。
    // 实际变更检测：画布当前值已一致则不置 changed（避免每次跳转白保存）
    var selectionChanged = false;
    // 仅首帧槽/首帧端口连线发生变化时为 true（决定是否 updatePreview）
    var firstFrameChanged = false;
    if (plan.selectFirstFrameUrl) {
      if (frame.data.previewImageUrl !== plan.selectFirstFrameUrl) {
        frame.data.previewImageUrl = plan.selectFirstFrameUrl;
        selectionChanged = true;
        firstFrameChanged = true;
      }
      var selImgEntry = connectedNodesOf(st, frame.id, 'image').find(function (e) {
        return e.url === plan.selectFirstFrameUrl;
      });
      if (selImgEntry) {
        var portConn = (st.firstFrameConnections || []).find(function (c) { return c.to === frame.id; });
        if (!portConn || portConn.from !== selImgEntry.node.id) {
          st.firstFrameConnections = (st.firstFrameConnections || []).filter(function (c) {
            return c.to !== frame.id;
          });
          st.firstFrameConnections.push({
            id: st.nextFirstFrameConnId++, from: selImgEntry.node.id, to: frame.id,
          });
          selectionChanged = true;
          firstFrameChanged = true;
        }
      }
    }
    // 选中视频连线重排到该帧 video 连线首位（W→S 回转选中取连线第一）
    if (plan.selectVideoUrl) {
      var selVidEntry = connectedNodesOf(st, frame.id, 'video').find(function (e) {
        return e.url === plan.selectVideoUrl;
      });
      if (selVidEntry) {
        var vidConns = st.connections.filter(function (c) {
          if (c.from !== frame.id) return false;
          var toNode = (st.nodes || []).find(function (n) { return n.id === c.to; });
          return !!toNode && toNode.type === 'video';
        });
        if (!vidConns.length || vidConns[0].to !== selVidEntry.node.id) {
          st.connections.splice(selVidEntry.connIndex, 1);
          var firstVidIdx = st.connections.findIndex(function (c) {
            if (c.from !== frame.id) return false;
            var toNode = (st.nodes || []).find(function (n) { return n.id === c.to; });
            return !!toNode && toNode.type === 'video';
          });
          st.connections.splice(firstVidIdx < 0 ? st.connections.length : firstVidIdx, 0,
            { id: st.nextConnId++, from: frame.id, to: selVidEntry.node.id });
          selectionChanged = true;
        }
      }
    }
    // 尾帧：故事板有值才覆盖（空值不动画布已有尾帧）
    if (plan.lastFrameUrl && frame.data.lastFrameUrl !== plan.lastFrameUrl) {
      frame.data.lastFrameUrl = plan.lastFrameUrl;
      selectionChanged = true;
    }

    // 3D 空间：仅同源分镜帧才回写（故事板有值才覆盖，空值不动画布已有值）。
    // 导演台入口（分镜帧「创建/打开导演台（3D 空间）」按钮）依赖
    // shotJson.three_scene_code，不同步则故事板拆分产出的 3D 空间永远进不了
    // 已关联画布（见 docs/storyboard/storyboard_workflow_conversion.md）。
    // three_scene_seq_start 是导演台切段重放的依据；three_scene_world 是布景
    // 世界（location 行上提的 startScene + makeStage），缺失时导演台只有人偶与
    // 机位、没有场景体块——三者一起同步。
    var spatialChanged = false;
    var spatialSkipped = false;
    var spatialRepaired = false;
    var threeCode = typeof scenePayload.three_scene_code === 'string'
      ? scenePayload.three_scene_code : '';
    var threeWorld = typeof scenePayload.three_scene_world === 'string'
      ? scenePayload.three_scene_world : '';
    if (threeCode || threeWorld) {
      var shot = frame.data.shotJson || frame.data.shotData;
      if (!shot || typeof shot !== 'object') {
        console.warn('[故事板资产同步] 分镜帧缺少 shotJson，跳过 3D 空间同步:', frame.id);
        spatialSkipped = true;
      } else if (!isSameSourceFrame(frame, scenePayload)) {
        // 不同源（画布分镜非本故事板场景转换而来）：宁可不写也不错配
        spatialSkipped = true;
      } else {
        var seqStart = !!scenePayload.three_scene_seq_start;
        var codeChanged = !!threeCode
          && (shot.three_scene_code !== threeCode || shot.three_scene_seq_start !== seqStart);
        var worldChanged = !!threeWorld && shot.three_scene_world !== threeWorld;
        if (codeChanged) {
          shot.three_scene_code = threeCode;
          shot.three_scene_seq_start = seqStart;
        }
        if (worldChanged) shot.three_scene_world = threeWorld;
        spatialChanged = codeChanged || worldChanged;
      }
    }
    // 3D 代码是模板渲染期判定（按钮创建时按有无代码渲染），同步后需补渲染
    if (spatialChanged && typeof frame.refreshDirectorStageButton === 'function') {
      frame.refreshDirectorStageButton();
    }
    // 已关联导演台环境修复（2026-12-17「再次打开没有场景建模」防复发）：
    // 同步补来的代码带 loadEnv 而导演台 directorData 是修复前烘焙的空环境
    // 快照时，重放补 environment（只补环境，不动用户在导演台的摆位/机位）
    if (spatialChanged && typeof window.repairLinkedDirectorStageEnvironment === 'function') {
      try {
        if (window.repairLinkedDirectorStageEnvironment(frame.id)) spatialRepaired++;
      } catch (e) {
        console.warn('[故事板资产同步] 导演台环境修复异常:', e);
      }
    }

    // 刷新分镜帧：新建的节点不在恢复期，没有 restoreWorkflow 的统一回刷。
    // updatePreview 仅在本次改动了选中首帧时调用（此时 previewImageUrl 已有值，
    // 不会走到随机挑选分支）；notifyNewImages 与原生分镜图生成完成同款，
    // 只刷新候选菜单并打新图角标
    if (firstFrameChanged && typeof frame.updatePreview === 'function') {
      frame.updatePreview();
    }
    if (addedImageIds.length && typeof frame.notifyNewImages === 'function') {
      frame.notifyNewImages(addedImageIds);
    }

    return {
      images: addedImages,
      videos: addedVideos,
      spatial: spatialChanged,
      spatialSkipped: spatialSkipped,
      spatialRepaired: spatialRepaired,
      changed: (addedImages + addedVideos > 0) || selectionChanged || spatialChanged,
    };
  }

  /**
   * 应用整个资产包。ctx: {state, createImageNodeWithData, createVideoNodeWithData,
   * renderAllConnections, renderMinimap, safeAutoSave, showToast}（测试注入用；
   * 生产默认取画布全局函数）。返回 {addedImages, addedVideos, spatialFrames,
   * spatialSkipped, spatialRepaired, skippedScenes}。spatialRepaired：同步补来
   * loadEnv 代码后实际修复了 GLB 环境的关联导演台数（2026-12-17 防复发）。
   */
  function applyPayload(payload, ctx) {
    var scenes = (payload && payload.scenes) || [];
    var addedImages = 0, addedVideos = 0, spatialFrames = 0, spatialSkipped = 0;
    var envRepaired = 0;
    var skippedScenes = 0, changed = false;
    scenes.forEach(function (scene) {
      var frame = findFrameForScene(ctx.state, scene);
      if (!frame) { skippedScenes++; return; }
      var res = syncFrame(frame, scene, ctx);
      addedImages += res.images;
      addedVideos += res.videos;
      if (res.spatial) spatialFrames++;
      if (res.spatialSkipped) spatialSkipped++;
      if (res.spatialRepaired) envRepaired++;
      changed = changed || res.changed || res.spatialRepaired;
    });
    // 有新增节点或选中/尾帧/3D 空间同步过 → 渲染并保存；否则画布已最新，静默
    if (changed) {
      if (ctx.renderAllConnections) ctx.renderAllConnections();
      if (ctx.renderMinimap) ctx.renderMinimap();
      if (ctx.safeAutoSave) ctx.safeAutoSave();
    }
    if (ctx.showToast && (addedImages || addedVideos || spatialFrames || envRepaired)) {
      var parts = [];
      if (addedImages || addedVideos) {
        parts.push(addedImages + ' 张分镜图 / ' + addedVideos + ' 个视频');
      }
      if (spatialFrames) parts.push(spatialFrames + ' 镜 3D 空间');
      if (envRepaired) parts.push(envRepaired + ' 个导演台已补场景环境');
      ctx.showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_f2a90735520b") : "已从故事板同步 ") + parts.join('、'), 'success');
    }
    // 不同源未同步 3D：明确告知（否则用户只会看到导演台按钮始终不出现）
    if (ctx.showToast && spatialSkipped) {
      ctx.showToast(
        (typeof window !== 'undefined' && window.t ? window.t("legacy_a6815db95ff5") : "有 ") + spatialSkipped + (typeof window !== 'undefined' && window.t ? window.t("legacy_0e2e06074fc9") : " 镜 3D 空间未同步：画布分镜不是由该故事板场景转换而来（画布先于故事板拆分）。")
        + (typeof window !== 'undefined' && window.t ? window.t("legacy_587a540b11ba") : "如需在导演台使用 3D 空间，请删除该画布后从故事板重新转换。"),
        'warning'
      );
    }
    return {
      addedImages: addedImages,
      addedVideos: addedVideos,
      spatialFrames: spatialFrames,
      spatialSkipped: spatialSkipped,
      spatialRepaired: envRepaired,
      skippedScenes: skippedScenes,
      changed: changed,
    };
  }

  /** 画布全局 state/函数（state.js 顶层 const：裸引用 + typeof 保护）。 */
  function defaultCtx() {
    return {
      state: (typeof state !== 'undefined' && state && Array.isArray(state.nodes)) ? state : null,
      createImageNodeWithData: (typeof createImageNodeWithData === 'function') ? createImageNodeWithData : null,
      createVideoNodeWithData: (typeof createVideoNodeWithData === 'function') ? createVideoNodeWithData : null,
      renderAllConnections: (typeof renderAllConnections === 'function') ? renderAllConnections : null,
      renderMinimap: (typeof renderMinimap === 'function') ? renderMinimap : null,
      safeAutoSave: (typeof safeAutoSave === 'function') ? safeAutoSave : null,
      showToast: (typeof showToast === 'function') ? showToast : null,
    };
  }

  window.StoryboardAssetSync = {
    /** 故事板页跳转前暂存资产包（payload 需带 workflow_id 供画布页校验）。 */
    stash: function (payload) {
      try {
        sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ ts: Date.now(), payload: payload }));
      } catch (e) {
        console.warn('[故事板资产同步] sessionStorage 暂存失败:', e);
      }
    },

    /**
     * 画布页 loadWorkflow 后调用：workflow_id 匹配才合并，读完即清
     * （幂等：资产包重复应用无副作用，节点 URL 去重）。
     */
    applyPending: function (workflowId) {
      var raw = null;
      try { raw = sessionStorage.getItem(STORAGE_KEY); } catch (e) { return null; }
      if (!raw) return null;
      try {
        var entry = JSON.parse(raw);
        var payload = entry && entry.payload;
        if (!payload || Number(payload.workflow_id) !== Number(workflowId)) return null;
        try { sessionStorage.removeItem(STORAGE_KEY); } catch (e) { /* 尽力清理 */ }
        var ctx = defaultCtx();
        if (!ctx.state || !ctx.createImageNodeWithData || !ctx.createVideoNodeWithData) {
          console.warn('[故事板资产同步] 画布环境不完整，跳过合并');
          return null;
        }
        return applyPayload(payload, ctx);
      } catch (e) {
        console.warn('[故事板资产同步] 合并失败:', e);
        return null;
      }
    },
  };

  // 纯逻辑测试钩子（仅 vitest 使用，生产不依赖）
  window.StoryboardAssetSync._internals = {
    normalizeUrl: normalizeUrl,
    normalizeText: normalizeText,
    planFrameSync: planFrameSync,
    findFrameByShotId: findFrameByShotId,
    findFrameForScene: findFrameForScene,
    isSameSourceFrame: isSameSourceFrame,
    applyPayload: applyPayload,
  };
})();
