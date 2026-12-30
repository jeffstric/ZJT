    // ============ 时间轴功能 ============

    // ============ v2 多轨布局数据层（渲染/交互见 timeline_tracks.js） ============
    // clip 新增字段：start（时间轴绝对位置，秒）、track（轨号）。
    // 旧数据（仅柱子+order）加载后由 migrateTimelineToV2 一次性换算成绝对位置。

    // 片段在时间轴上的可视时长（剪切后实际播放时长）
    function clipVisualDuration(c) {
      const dur = (c.endTime || c.duration) - (c.startTime || 0);
      return dur > 0.05 ? dur : Math.max(0.1, c.duration || 0.1);
    }

    // 全时间轴总时长（所有片段 max(start + 可视时长)）。
    // 注意：这里不叠加尾部空柱，避免播放器/导出预估把尚未生成的尾部镜头算成黑场。
    function getTimelineTotalDuration() {
      let total = 0;
      state.timeline.clips.forEach(c => {
        if (typeof c.start !== 'number') return;
        total = Math.max(total, c.start + clipVisualDuration(c));
      });
      state.timeline.audioClips.forEach(c => {
        if (typeof c.start !== 'number') return;
        total = Math.max(total, c.start + clipVisualDuration(c));
      });
      return total;
    }

    // 画布滚动内容时长：包含全部分镜柱（含空柱），用于让未生成镜头也有可见空位。
    function getTimelineContentDuration() {
      const occupied = getTimelineTotalDuration();
      const layout = computePillarLayout();
      return Math.max(occupied, layout.total || 0);
    }

    // 在同一轨道上把 start 向右平移到第一个不与现有片段重叠的位置
    function nudgeUntilFree(startSec, durationSec, type, track, excludeClipId) {
      const clips = (type === 'video' ? state.timeline.clips : state.timeline.audioClips)
        .filter(c => (c.track || 0) === track && c.id !== excludeClipId);
      let s = Math.max(0, startSec);
      let guard = 0;
      while (guard++ < 500) {
        const overlap = clips.find(c => {
          if (typeof c.start !== 'number') return false;
          const cs = c.start;
          const ce = cs + clipVisualDuration(c);
          return s < ce - 0.01 && cs < s + durationSec - 0.01;
        });
        if (!overlap) break;
        s = overlap.start + clipVisualDuration(overlap);
      }
      return s;
    }

    /**
     * 拖拽落位：无重叠时保持用户落点；发生重叠时按指针位置判断插到目标片段
     * 之前还是之后，并把插入点后的同轨片段整体顺延（ripple）。
     *
     * 与 nudgeUntilFree 的区别：nudge 只会把片段向右推，导致密集序列里无法
     * 拖到前一个片段之前；这里允许向左插入，且不会改变其它轨道。
     */
    function placeDraggedClipWithRipple(clip, startSec, type, track) {
      const arr = type === 'video' ? state.timeline.clips : state.timeline.audioClips;
      const duration = clipVisualDuration(clip);
      const requested = Math.max(0, Number(startSec) || 0);
      const others = arr
        .filter(c => c.id !== clip.id && (Number(c.track) || 0) === track && typeof c.start === 'number')
        .sort((a, b) => a.start - b.start);

      const overlaps = others.some(c => {
        const cs = c.start;
        const ce = cs + clipVisualDuration(c);
        return requested < ce - 0.01 && cs < requested + duration - 0.01;
      });
      if (!overlaps) return requested;

      // 以“落点起点是否越过其它片段中点”决定插前/插后。
      let insertAt = 0;
      while (insertAt < others.length) {
        const c = others[insertAt];
        const midpoint = c.start + clipVisualDuration(c) / 2;
        if (requested < midpoint) break;
        insertAt += 1;
      }

      const sequence = [...others];
      sequence.splice(insertAt, 0, clip);
      const prev = insertAt > 0 ? sequence[insertAt - 1] : null;
      let cursor = prev
        ? Math.max(requested, prev.start + clipVisualDuration(prev))
        : requested;

      const orderCounters = new Map();
      sequence.slice(0, insertAt).forEach(item => {
        const key = `${item.pillarId || ''}::${Number(item.track) || 0}`;
        orderCounters.set(key, (orderCounters.get(key) || 0) + 1);
      });
      sequence.slice(insertAt).forEach(item => {
        item.start = cursor;
        cursor += clipVisualDuration(item);
        // order 按“分镜柱 + 轨道”记录新顺序，避免后续 v3 归位又把顺序改回去。
        const key = `${item.pillarId || ''}::${Number(item.track) || 0}`;
        const order = orderCounters.get(key) || 0;
        item.order = order;
        orderCounters.set(key, order + 1);
      });
      return clip.start;
    }

    // 在 [startSec, startSec+dur) 区间寻找第一个空闲轨道（按 0..count-1 顺序）。
    // 全忙则回退到 0 号轨并向右平移。返回 {track, start}
    function resolveClipPlacement(startSec, durationSec, type) {
      const countKey = type === 'video' ? 'videoTrackCount' : 'audioTrackCount';
      const count = Math.max(1, state.timeline[countKey] || 1);
      for (let t = 0; t < count; t++) {
        const clips = (type === 'video' ? state.timeline.clips : state.timeline.audioClips)
          .filter(c => (c.track || 0) === t && typeof c.start === 'number');
        const busy = clips.some(c => {
          const cs = c.start;
          const ce = cs + clipVisualDuration(c);
          return startSec < ce - 0.01 && cs < startSec + durationSec - 0.01;
        });
        if (!busy) return { track: t, start: Math.max(0, startSec) };
      }
      return { track: 0, start: nudgeUntilFree(startSec, durationSec, type, 0) };
    }

    // 追加片段到时间轴末尾（垃圾桶恢复时柱子已清的片段用）
    function placeClipAtTimelineEnd(clip, type) {
      const dur = clipVisualDuration(clip);
      const end = getTimelineTotalDuration();
      const placement = resolveClipPlacement(end, dur, type);
      clip.start = placement.start;
      clip.track = placement.track;
    }

    // 旧数据一次性迁移到 v2 多轨绝对定位布局。
    // 换算规则与旧柱子渲染（renderTimelineWithPillars）完全一致：
    // 柱子按（自由柱最前 → scriptId → shotNumber）排序累加，柱内按 order 排列，
    // 每个片段 start = 柱子起点 + 柱内累计时长，track = 0（旧版只有单轨）。
    function migrateTimelineToV2() {
      const clips = state.timeline.clips;
      const audioClips = state.timeline.audioClips;
      const currentVersion = Number(state.timeline.version) || 0;
      const needMigrate = currentVersion < 2
        || clips.some(c => typeof c.start !== 'number')
        || audioClips.some(c => typeof c.start !== 'number');
      if (!needMigrate) return false;

      const sortedPillars = [...state.timeline.pillars].sort((a, b) => {
        if (a.id === '__free__') return -1;
        if (b.id === '__free__') return 1;
        if (a.scriptId !== b.scriptId) return (a.scriptId || 0) - (b.scriptId || 0);
        return (a.shotNumber || 0) - (b.shotNumber || 0);
      });

      const pillarStart = new Map();
      let acc = 0;
      sortedPillars.forEach(pillar => {
        pillarStart.set(pillar.id, acc);
        acc += getPillarActualDuration(pillar);
      });

      const layout = (clipsArr) => {
        // 柱内片段按 order 排列
        const byPillar = new Map();
        clipsArr.forEach(clip => {
          const pid = clip.pillarId || '__none__';
          if (!byPillar.has(pid)) byPillar.set(pid, []);
          byPillar.get(pid).push(clip);
        });
        byPillar.forEach(list => list.sort((a, b) => (a.order || 0) - (b.order || 0)));

        sortedPillars.forEach(pillar => {
          const list = byPillar.get(pillar.id);
          if (!list) return;
          let pillarClipTime = 0;
          list.forEach(clip => {
            clip.start = pillarStart.get(pillar.id) + pillarClipTime;
            clip.track = 0;
            pillarClipTime += clipVisualDuration(clip);
          });
        });

        // 不属于任何已知柱子的片段：追加到末尾
        const orphans = clipsArr.filter(c => typeof c.start !== 'number');
        orphans.forEach(clip => {
          placeClipAtTimelineEnd(clip, 'video');
        });
      };

      layout(clips);
      layout(audioClips);

      state.timeline.videoTrackCount = Math.max(1, state.timeline.videoTrackCount || 1);
      state.timeline.audioTrackCount = Math.max(1, state.timeline.audioTrackCount || 1);
      if (!state.timeline.zoom) state.timeline.zoom = 40;
      if (currentVersion < 2) state.timeline.version = 2;
      console.log('[时间轴v2] 旧数据已迁移为多轨绝对定位布局');
      return true;
    }

    // ============ 柱子(Pillar)系统 ============
    // 柱子是时间轴的基本分区单位，每个柱子对应一个分镜(shot)
    // 柱子标识格式: {scriptId}_{shotNumber}
    // 特殊柱子 "__free__" 用于容纳未关联任何分镜的独立片段
    // 片段可以在不同柱子之间移动
    
    /**
     * 创建或更新柱子
     * @param {number} scriptId - 剧本节点ID
     * @param {number} shotNumber - 分镜编号
     * @param {number} defaultDuration - 默认时长（来自分镜组最长时长）
     * @returns {object} 柱子对象
     */
    function createOrUpdatePillar(scriptId, shotNumber, defaultDuration) {
      const pillarId = `${scriptId}_${shotNumber}`;
      let pillar = state.timeline.pillars.find(p => p.id === pillarId);
      
      if (!pillar) {
        // 创建新柱子
        pillar = {
          id: pillarId,
          scriptId: scriptId,
          shotNumber: shotNumber,
          defaultDuration: defaultDuration || 15,
          videoClipIds: [],      // 该柱子内的视频片段ID列表
          audioClipIds: [],      // 该柱子内的音频片段ID列表
        };
        state.timeline.pillars.push(pillar);
        console.log(`[柱子系统] 创建柱子: ${pillarId}, 默认时长: ${defaultDuration}秒`);
      } else {
        // 更新现有柱子的默认时长
        pillar.defaultDuration = defaultDuration || pillar.defaultDuration;
      }
      
      return pillar;
    }

    /**
     * 获取或创建自由柱子（用于容纳未关联任何分镜的独立片段）
     * 自由柱子 ID 为 "__free__"，scriptId 和 shotNumber 为 null
     * @returns {object} 自由柱子对象
     */
    function getOrCreateFreePillar() {
      let pillar = state.timeline.pillars.find(p => p.id === '__free__');
      if (!pillar) {
        pillar = {
          id: '__free__',
          scriptId: null,
          shotNumber: null,
          defaultDuration: 15,
          videoClipIds: [],
          audioClipIds: [],
        };
        state.timeline.pillars.push(pillar);
        console.log('[柱子系统] 创建自由柱子: __free__');
      }
      return pillar;
    }

    /**
     * 清理空的自由柱子（当自由柱子内没有任何片段时移除它）
     */
    function cleanupFreePillarIfEmpty() {
      const freePillar = state.timeline.pillars.find(p => p.id === '__free__');
      if (freePillar && freePillar.videoClipIds.length === 0 && freePillar.audioClipIds.length === 0) {
        state.timeline.pillars = state.timeline.pillars.filter(p => p.id !== '__free__');
        console.log('[柱子系统] 清理空自由柱子');
      }
    }

    /**
     * 跨柱子移动片段：从源柱子移到目标柱子
     * @param {number} clipId - 片段ID
     * @param {string} targetPillarId - 目标柱子ID
     * @param {string} trackType - 轨道类型 ('video' 或 'audio')
     * @param {number} insertOrder - 在目标柱子内的插入顺序（默认追加到末尾）
     */
    function moveClipToPillar(clipId, targetPillarId, trackType, insertOrder) {
      // 从源柱子移除
      removeClipFromPillar(clipId, trackType);

      // 添加到目标柱子
      const targetPillar = state.timeline.pillars.find(p => p.id === targetPillarId);
      if (!targetPillar) {
        console.warn('[柱子系统] 目标柱子不存在:', targetPillarId);
        return;
      }
      addClipToPillar(targetPillar, clipId, trackType);

      // 更新片段的 pillarId
      const clips = trackType === 'video' ? state.timeline.clips : state.timeline.audioClips;
      const clip = clips.find(c => c.id === clipId);
      if (clip) {
        clip.pillarId = targetPillarId;
      }

      // 在目标柱子内重新排序
      const clipIds = trackType === 'video' ? targetPillar.videoClipIds : targetPillar.audioClipIds;
      clipIds.forEach((id, index) => {
        const c = clips.find(cl => cl.id === id);
        if (c) c.order = index;
      });

      // 如果指定了插入顺序，调整位置
      if (insertOrder !== undefined && insertOrder !== null && clip) {
        const currentOrder = clip.order;
        if (insertOrder < currentOrder) {
          // 向前移动：将插入位置之后的片段往后推
          clipIds.forEach((id, index) => {
            const c = clips.find(cl => cl.id === id);
            if (c && c.id !== clipId && c.order >= insertOrder && c.order < currentOrder) {
              c.order++;
            }
          });
          clip.order = insertOrder;
        }
      }

      // 清理可能变为空的源柱子（如果是自由柱子）
      cleanupFreePillarIfEmpty();

      renderTimeline();
      safeAutoSave();
    }

    /**
     * 获取柱子的实际时长（考虑内部片段）
     * @param {object} pillar - 柱子对象
     * @returns {number} 实际时长（秒）
     */
    function getPillarActualDuration(pillar) {
      if (!pillar) return 0;
      
      // 计算视频轨道的时长
      let videoTrackDuration = 0;
      pillar.videoClipIds.forEach(clipId => {
        const clip = state.timeline.clips.find(c => c.id === clipId);
        if (clip) {
          const actualDuration = (clip.endTime || clip.duration) - (clip.startTime || 0);
          videoTrackDuration += actualDuration;
        }
      });
      
      // 计算音频轨道的时长
      let audioTrackDuration = 0;
      pillar.audioClipIds.forEach(clipId => {
        const clip = state.timeline.audioClips.find(c => c.id === clipId);
        if (clip) {
          const actualDuration = (clip.endTime || clip.duration) - (clip.startTime || 0);
          audioTrackDuration += actualDuration;
        }
      });
      
      // 优先使用实际媒体时长（视频和音频的最大值）
      // 只有在完全没有媒体时，才使用默认时长作为占位
      if (videoTrackDuration > 0 || audioTrackDuration > 0) {
        return Math.max(videoTrackDuration, audioTrackDuration);
      }
      return pillar.defaultDuration;
    }

    // 柱子排序：自由柱最前，其次剧本/分镜组 id、镜号。与旧柱迁移口径一致。
    function getSortedTimelinePillars() {
      return [...(state.timeline.pillars || [])].sort((a, b) => {
        if (a.id === '__free__') return -1;
        if (b.id === '__free__') return 1;
        const aScript = Number(a.scriptId) || 0;
        const bScript = Number(b.scriptId) || 0;
        if (aScript !== bScript) return aScript - bScript;
        return (Number(a.shotNumber) || 0) - (Number(b.shotNumber) || 0);
      });
    }

    function getPillarClipsForLayout(pillar, type) {
      if (!pillar) return [];
      const isVideo = type === 'video';
      const all = isVideo ? state.timeline.clips : state.timeline.audioClips;
      const memberIds = new Set(isVideo ? (pillar.videoClipIds || []) : (pillar.audioClipIds || []));
      return all.filter(c => c.pillarId === pillar.id || memberIds.has(c.id));
    }

    // 柱子时长：空柱用 defaultDuration 占位；一旦加入视频/音频，就以各轨真实
    // 顺序总长为准。否则 4.5s 视频仍按 5s 默认宽显示，蓝色分镜起点无法随素材调整。
    // 多轨按“每轨分别求和后取最大值”，避免同时播放的轨道被重复累加。
    function getPillarLayoutDuration(pillar) {
      let mediaMax = 0;
      let hasMedia = false;
      ['video', 'audio'].forEach(type => {
        const clips = getPillarClipsForLayout(pillar, type);
        if (clips.length > 0) hasMedia = true;
        const byTrack = new Map();
        clips.forEach(c => {
          const track = Number(c.track) || 0;
          byTrack.set(track, (byTrack.get(track) || 0) + clipVisualDuration(c));
        });
        byTrack.forEach(dur => { mediaMax = Math.max(mediaMax, dur); });
      });
      if (hasMedia) return Math.max(0.1, mediaMax);
      const fallback = Number(pillar.defaultDuration);
      return Math.max(0.1, Number.isFinite(fallback) && fallback > 0 ? fallback : 0);
    }

    /**
     * 计算全部分镜柱的连续时间槽。
     * 空柱也占宽，后续柱子的 start 由前面所有柱子的时长累加得到。
     */
    function computePillarLayout() {
      const starts = new Map();
      const entries = [];
      let cursor = 0;
      getSortedTimelinePillars().forEach(pillar => {
        const isFree = pillar.id === '__free__';
        const hasClips = getPillarClipsForLayout(pillar, 'video').length > 0
          || getPillarClipsForLayout(pillar, 'audio').length > 0;
        // 没有片段的自由柱没有默认时长，不应在片头凭空占 5 秒。
        if (isFree && !hasClips) return;
        const duration = getPillarLayoutDuration(pillar);
        const entry = {
          pillarId: pillar.id,
          pillar,
          scriptId: pillar.scriptId,
          shotNumber: pillar.shotNumber,
          isFree,
          start: cursor,
          end: cursor + duration,
          duration,
        };
        entries.push(entry);
        starts.set(pillar.id, entry.start);
        cursor += duration;
      });
      return { entries, starts, total: cursor };
    }

    /**
     * 一次性把柱内片段按“轨道 + order”放回柱子的时间槽。
     * 不同轨可同时从柱首开始；同轨片段顺序拼接。用于修复历史数据中
     * “后生成的镜头先加入 → 吸附到片头/错误镜头后”的乱序。
     */
    function reflowClipsToPillarLayout(layout) {
      let moved = 0;
      (layout || computePillarLayout()).entries.forEach(entry => {
        ['video', 'audio'].forEach(type => {
          const clips = getPillarClipsForLayout(entry.pillar, type);
          clips.sort((a, b) => {
            const ta = Number(a.track) || 0;
            const tb = Number(b.track) || 0;
            if (ta !== tb) return ta - tb;
            const oa = Number(a.order) || 0;
            const ob = Number(b.order) || 0;
            if (oa !== ob) return oa - ob;
            return (Number(a.id) || 0) - (Number(b.id) || 0);
          });
          const offsets = new Map();
          clips.forEach(clip => {
            const track = Number(clip.track) || 0;
            const offset = offsets.get(track) || 0;
            const nextStart = entry.start + offset;
            if (typeof clip.start !== 'number' || Math.abs(clip.start - nextStart) > 0.001) {
              clip.start = nextStart;
              moved++;
            }
            offsets.set(track, offset + clipVisualDuration(clip));
          });
        });
      });
      return moved;
    }

    // v5：空柱保留 defaultDuration，有片段的柱子按真实媒体时长重新归位，
    // 让蓝色分镜起点与视频实际长度一致；v3/v4 旧数据也执行一次。
    function migrateTimelinePillarLayoutV5() {
      if (state.timeline.version >= 5) return false;
      const hasPillars = (state.timeline.pillars || []).some(p => p.id !== '__free__');
      if (!hasPillars) return false;
      const layout = computePillarLayout();
      reflowClipsToPillarLayout(layout);
      state.timeline.version = 5;
      return true;
    }

    /**
     * 根据节点信息获取对应的柱子
     * @param {number} nodeId - 节点ID
     * @returns {object|null} 柱子对象或null
     */
    function getPillarForNode(nodeId) {
      const node = state.nodes.find(n => n.id === nodeId);
      if (!node) {
        return null;
      }
      
      let scriptId = null;
      let shotNumber = null;
      
      // 如果是视频节点，需要找到它的父节点（分镜节点或图生视频节点）
      if (node.type === 'video') {
        // 优先查找普通连接（分镜节点生成视频时使用的是普通连接）
        const normalConn = state.connections.find(c => c.to === nodeId);
        if (normalConn) {
          const parentNode = state.nodes.find(n => n.id === normalConn.from);
          if (parentNode) {
            // 递归查找父节点的柱子
            return getPillarForNode(parentNode.id);
          }
        }
        
        // 查找视频连接（从分镜节点或图生视频节点到视频节点）
        const videoConn = state.videoConnections.find(c => c.to === nodeId);
        if (videoConn) {
          const parentNode = state.nodes.find(n => n.id === videoConn.from);
          if (parentNode) {
            // 递归查找父节点的柱子
            return getPillarForNode(parentNode.id);
          }
        }
        
        // 如果没有视频连接，尝试查找图片连接（图生视频的情况）
        const imageConn = state.imageConnections.find(c => c.to === nodeId);
        if (imageConn) {
          const parentNode = state.nodes.find(n => n.id === imageConn.from);
          if (parentNode) {
            return getPillarForNode(parentNode.id);
          }
        }
        
        return null;
      }
      
      // 如果是图生视频节点，查找它的父节点（分镜节点）
      if (node.type === 'image_to_video') {
        const imageConn = state.imageConnections.find(c => c.to === nodeId);
        if (imageConn) {
          const parentNode = state.nodes.find(n => n.id === imageConn.from);
          if (parentNode) {
            return getPillarForNode(parentNode.id);
          }
        }
        return null;
      }
      
      // 如果是分镜节点
      if (node.type === 'shot_frame') {
        // 兼容两种数据结构：shotData（新）和 shotJson（旧）
        const shotInfo = node.data.shotData || node.data.shotJson;

        if (shotInfo) {
          shotNumber = shotInfo.shot_number;

          // 查找父分镜组节点
          const parentConn = state.connections.find(c => c.to === nodeId);

          if (parentConn) {
            const shotGroupNode = state.nodes.find(n => n.id === parentConn.from);

            if (shotGroupNode && shotGroupNode.type === 'shot_group') {
              // 查找祖父剧本节点（沿连接优先，再认 scriptNodeId 字段）
              const grandParentConn = state.connections.find(c => c.to === shotGroupNode.id);

              if (grandParentConn) {
                const scriptNode = state.nodes.find(n => n.id === grandParentConn.from);

                if (scriptNode && scriptNode.type === 'script') {
                  scriptId = scriptNode.id;
                }
              }
              if (scriptId === null && shotGroupNode.data && shotGroupNode.data.scriptNodeId) {
                const linkedScript = state.nodes.find(
                  n => n.id === shotGroupNode.data.scriptNodeId && n.type === 'script'
                );
                if (linkedScript) scriptId = linkedScript.id;
              }
              // 无剧本节点的画布（如无剧本故事板转出的画布）：以分镜组节点 id
              // 兜底，与 autoMigratePillars/服务端转换的柱子 id 口径一致
              if (scriptId === null) {
                scriptId = shotGroupNode.id;
              }
            }
          }
        }
      }
      
      // 如果是对话组节点：优先从入边分镜节点解析柱子（分镜节点自身带有剧本与镜号）
      if (node.type === 'dialogue_group') {
        const incomingConns = state.connections.filter(c => c.to === nodeId);
        for (const conn of incomingConns) {
          const sourceNode = state.nodes.find(n => n.id === conn.from);
          if (sourceNode && sourceNode.type === 'shot_frame') {
            const pillar = getPillarForNode(sourceNode.id);
            if (pillar) return pillar;
          }
        }
      }

      // 如果是文字转语音节点：通过来源关联线/音色线向上找对话组，再追溯到分镜
      if (node.type === 'text_to_speech') {
        const linkConn = (state.audioConnections || []).find(c =>
          c.to === nodeId && (c.portType === 'dialogue_link' || c.portType === 'voice')
        );
        if (linkConn) {
          const parentNode = state.nodes.find(n => n.id === linkConn.from);
          if (parentNode && parentNode.type === 'dialogue_group') {
            const pillar = getPillarForNode(parentNode.id);
            if (pillar) return pillar;
          }
        }
      }

      // 如果是音频节点（文字转语音生成，或来自对话组的独立音频节点）
      if (node.type === 'audio') {
        // 1) 文字转语音生成的音频节点：优先沿产出连线向上追溯
        const ttsConn = (state.audioConnections || []).find(c => c.to === nodeId && !c.portType);
        if (ttsConn) {
          const pillar = getPillarForNode(ttsConn.from);
          if (pillar) return pillar;
        }
        if (node.data.ttsNodeId != null) {
          const pillar = getPillarForNode(node.data.ttsNodeId);
          if (pillar) return pillar;
        }
        // 2) 通过 sourceNodeId 找到父对话组节点
        let dialogueGroupNode = null;
        if (node.data.sourceNodeId) {
          const byIdNode = state.nodes.find(n => n.id === node.data.sourceNodeId);
          if (byIdNode && byIdNode.type === 'dialogue_group') dialogueGroupNode = byIdNode;
        }
        // 3) 如果 sourceNodeId 不存在，尝试通过音频连接线查找父对话组
        if (!dialogueGroupNode) {
          const audioConn = (state.audioConnections || []).find(c => c.to === nodeId);
          if (audioConn) {
            const parentNode = state.nodes.find(n => n.id === audioConn.from);
            if (parentNode && parentNode.type === 'dialogue_group') {
              dialogueGroupNode = parentNode;
            }
          }
        }
        // 找到对话组后，递归查找其对应的分镜柱子
        if (dialogueGroupNode && dialogueGroupNode.type === 'dialogue_group') {
          return getPillarForNode(dialogueGroupNode.id);
        }
      }
      
      if (scriptId && shotNumber) {
        const pillarId = `${scriptId}_${shotNumber}`;
        const pillar = state.timeline.pillars.find(p => p.id === pillarId);
        return pillar;
      }
      
      return null;
    }
    
    /**
     * 将片段添加到柱子
     * @param {object} pillar - 柱子对象
     * @param {number} clipId - 片段ID
     * @param {string} trackType - 轨道类型 ('video' 或 'audio')
     */
    function addClipToPillar(pillar, clipId, trackType) {
      if (!pillar) return;
      
      if (trackType === 'video') {
        if (!pillar.videoClipIds.includes(clipId)) {
          pillar.videoClipIds.push(clipId);
          console.log(`[柱子系统] 添加视频片段 ${clipId} 到柱子 ${pillar.id}`);
        }
      } else if (trackType === 'audio') {
        if (!pillar.audioClipIds.includes(clipId)) {
          pillar.audioClipIds.push(clipId);
          console.log(`[柱子系统] 添加音频片段 ${clipId} 到柱子 ${pillar.id}`);
        }
      }
    }
    
    /**
     * 从柱子移除片段
     * @param {number} clipId - 片段ID
     * @param {string} trackType - 轨道类型 ('video' 或 'audio')
     */
    function removeClipFromPillar(clipId, trackType) {
      state.timeline.pillars.forEach(pillar => {
        if (trackType === 'video') {
          pillar.videoClipIds = pillar.videoClipIds.filter(id => id !== clipId);
        } else if (trackType === 'audio') {
          pillar.audioClipIds = pillar.audioClipIds.filter(id => id !== clipId);
        }
      });
    }
    
    /**
     * 获取片段所属的柱子
     * @param {number} clipId - 片段ID
     * @param {string} trackType - 轨道类型 ('video' 或 'audio')
     * @returns {object|null} 柱子对象或null
     */
    function getPillarForClip(clipId, trackType) {
      return state.timeline.pillars.find(pillar => {
        if (trackType === 'video') {
          return pillar.videoClipIds.includes(clipId);
        } else if (trackType === 'audio') {
          return pillar.audioClipIds.includes(clipId);
        }
        return false;
      });
    }
    
    /**
     * 检查片段是否可以移动到目标位置（柱子约束检查）
     * 允许跨柱子移动，只要源和目标都有柱子即可
     * @param {number} clipId - 片段ID
     * @param {number} targetClipId - 目标片段ID
     * @param {string} trackType - 轨道类型
     * @returns {boolean} 是否允许移动
     */
    function canMoveClipTo(clipId, targetClipId, trackType) {
      const sourcePillar = getPillarForClip(clipId, trackType);
      const targetPillar = getPillarForClip(targetClipId, trackType);

      // 如果没有柱子系统，允许自由移动（向后兼容）
      if (!sourcePillar && !targetPillar) return true;

      // 允许跨柱子移动（只要源和目标都有柱子）
      return sourcePillar && targetPillar;
    }
    
    /**
     * 解析分镜组节点对应的柱子 scriptId 维度（与 getPillarForNode 追溯口径一致）：
     * 沿连接找剧本节点 → 认 data.scriptNodeId 字段 → 无剧本时兜底分镜组节点自身 id
     */
    function resolveShotGroupPillarScriptId(shotGroupNode) {
      const conn = state.connections.find(c => c.to === shotGroupNode.id);
      if (conn) {
        const scriptNode = state.nodes.find(n => n.id === conn.from && n.type === 'script');
        if (scriptNode) return scriptNode.id;
      }
      const linkedId = shotGroupNode.data && shotGroupNode.data.scriptNodeId;
      if (linkedId) {
        const linked = state.nodes.find(n => n.id === linkedId && n.type === 'script');
        if (linked) return linked.id;
      }
      return shotGroupNode.id;
    }

    /**
     * 自动迁移历史数据：扫描画布节点，创建缺失的柱子
     * 来源一：剧本节点的解析结果 parsedData（画布内拆分的正常链路）
     * 来源二：分镜组节点的 shots 数组（「故事板→画布」转换等无 parsedData 的产物）
     */
    function autoMigratePillars() {
      // 已存在分镜柱子时不需要迁移。不能只看 pillars.length：视频落入自由柱时
      // getOrCreateFreePillar 会把 __free__ 塞进 pillars 并随 autoSave 持久化，
      // pillars=['__free__'] 正是"缺分镜柱"的受损形态（转换产物视频误落 __free__），
      // 必须照常迁移，否则该类画布重载后永远补不回分镜格子
      if (state.timeline.pillars.some(p => p.id !== '__free__')) {
        console.log('[柱子迁移] 已存在部分分镜柱子，继续扫描并补齐缺失项');
      }

      let totalPillarsCreated = 0;

      // 来源一：剧本节点解析结果
      const scriptNodes = state.nodes.filter(n => n.type === 'script' && n.data.parsedData);

      scriptNodes.forEach(scriptNode => {
        const scriptId = scriptNode.id;
        const parsedData = scriptNode.data.parsedData;
        const maxGroupDuration = parsedData.max_group_duration || 15;

        if (parsedData.shot_groups && Array.isArray(parsedData.shot_groups)) {
          parsedData.shot_groups.forEach((shotGroup) => {
            if (shotGroup.shots && Array.isArray(shotGroup.shots)) {
              shotGroup.shots.forEach((shot) => {
                if (shot.shot_number) {
                  const pillarId = `${scriptId}_${shot.shot_number}`;
                  const existed = state.timeline.pillars.some(p => p.id === pillarId);
                  createOrUpdatePillar(scriptId, shot.shot_number, shot.duration || maxGroupDuration);
                  if (!existed) totalPillarsCreated++;
                }
              });
            }
          });
        }
      });

      // 来源二：画布上的分镜组节点（转换产物可能没有剧本节点/parsedData）
      const shotGroupNodes = state.nodes.filter(
        n => n.type === 'shot_group' && n.data && Array.isArray(n.data.shots)
      );

      shotGroupNodes.forEach((shotGroupNode) => {
        const scriptId = resolveShotGroupPillarScriptId(shotGroupNode);
        shotGroupNode.data.shots.forEach((shot) => {
          if (shot.shot_number) {
            const pillarId = `${scriptId}_${shot.shot_number}`;
            // 来源一已建过的不重复计数（createOrUpdatePillar 本身幂等）
            if (state.timeline.pillars.some(p => p.id === pillarId)) return;
            createOrUpdatePillar(scriptId, shot.shot_number, shot.duration || 15);
            totalPillarsCreated++;
          }
        });
      });

      if (totalPillarsCreated > 0) {
        console.log(`[柱子迁移] 成功迁移：共创建 ${totalPillarsCreated} 个柱子`);
        const movedClips = reassignFreePillarClips();
        if (movedClips > 0) {
          console.log(`[柱子迁移] 已将 ${movedClips} 个误落自由柱的片段归位到分镜柱`);
        }
        state.timeline.visible = true;
        return true;
      }

      console.log('[柱子迁移] 未找到可推导柱子的剧本/分镜组节点');
      return false;
    }

    /**
     * 把误落在 __free__ 柱的片段归位到分镜柱（迁移补建柱子后调用）。
     * 受损画布（柱子缺失期加入时间轴的视频/音频）当时被 getOrCreateFreePillar
     * 兜底进 __free__；柱子补建后按 nodeId → getPillarForNode 重新归属，
     * 解析不到分镜柱的片段保持独立片段语义不动。
     * @returns {number} 成功归位的片段数
     */
    function reassignFreePillarClips() {
      const freePillar = state.timeline.pillars.find(p => p.id === '__free__');
      if (!freePillar) return 0;

      let moved = 0;
      const trackDefs = [
        { trackType: 'video', clipIds: freePillar.videoClipIds, clips: state.timeline.clips, orderBase: p => p.videoClipIds.length },
        { trackType: 'audio', clipIds: freePillar.audioClipIds, clips: state.timeline.audioClips, orderBase: p => p.audioClipIds.length },
      ];

      trackDefs.forEach(({ trackType, clipIds, clips, orderBase }) => {
        clipIds.slice().forEach(clipId => {
          const clip = clips.find(c => c.id === clipId);
          if (!clip) return;
          const pillar = getPillarForNode(clip.nodeId);
          if (!pillar || pillar.id === '__free__') return;
          removeClipFromPillar(clipId, trackType);
          clip.pillarId = pillar.id;
          clip.order = orderBase(pillar);
          addClipToPillar(pillar, clipId, trackType);
          moved++;
        });
      });

      return moved;
    }
    
    // ============ 柱子系统结束 ============
    
    // 添加视频到时间轴
    function addToTimeline(nodeId) {
      const node = state.nodes.find(n => n.id === nodeId);
      if (!node || node.type !== 'video' || !node.data.url) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_8c9ebecac499") : "请先生成或上传视频"), 'error');
        return;
      }
      
      // 即使节点上缓存了 duration，也重新探测真实媒体时长：旧数据可能是
      // Math.round 后的整数或生成请求档位，直接使用会把视频截短。
      const fallbackDuration = Number(node.data.duration) > 0 ? Number(node.data.duration) : 10;
      getVideoDuration(node.data.url).then(duration => {
        if (Math.abs(fallbackDuration - duration) > 0.05) {
          console.info('[时间轴] 以探测到的真实视频时长加入片段:', {
            nodeId,
            cachedDuration: fallbackDuration,
            actualDuration: duration,
          });
        }
        node.data.duration = duration;
        addClipToTimeline(nodeId, node, duration);
      }).catch(() => {
        addClipToTimeline(nodeId, node, fallbackDuration);
      });
    }
    
    // 添加片段到时间轴的辅助函数
    function addClipToTimeline(nodeId, node, duration) {
      // v2 多轨布局：落在播放头处第一个空闲轨道
      migrateTimelineToV2();
      migrateTimelinePillarLayoutV5();

      // 尝试获取节点对应的柱子
      let pillar = getPillarForNode(nodeId);

      // 如果找不到柱子，尝试自动迁移历史数据
      if (!pillar) {
        const migrated = autoMigratePillars();

        if (migrated) {
          // 迁移成功后重新查找柱子
          pillar = getPillarForNode(nodeId);
          if (pillar) {
            showToast(typeof window !== 'undefined' && window.t ? window.t('timeline_auto_migrated') : (typeof window !== 'undefined' && window.t ? window.t("legacy_9f02b2bc2112") : "已自动迁移历史数据到新时间轴结构"), 'success');
          }
        }
      }

      // 如果还是找不到柱子，使用自由柱子（独立片段）
      if (!pillar) {
        pillar = getOrCreateFreePillar();
      }

      // 计算该片段在柱子内的order（基于柱子内已有片段数量）
      const pillarClipCount = pillar.videoClipIds.length;

      // 优先落到所属分镜柱的时间槽；解析不到柱子时才回退播放头。
      const pillarStart = pillar ? computePillarLayout().starts.get(pillar.id) : undefined;
      const desiredStart = Number.isFinite(pillarStart)
        ? pillarStart
        : (state.timeline.playhead || 0);
      const placement = resolveClipPlacement(desiredStart, duration, 'video');

      const clip = {
        id: state.timeline.nextClipId++,
        nodeId: nodeId,
        url: node.data.url,
        name: node.data.name || '视频',
        duration: duration,
        startTime: 0,           // 剪切开始时间（秒）
        endTime: duration,      // 剪切结束时间（秒）
        order: pillarClipCount, // 在柱子内的顺序
        pillarId: pillar.id,    // 所属柱子ID
        start: placement.start, // v2 时间轴绝对位置（秒）
        track: placement.track, // v2 轨号
      };

      state.timeline.clips.push(clip);
      addClipToPillar(pillar, clip.id, 'video');
      // 柱宽已从 defaultDuration 切换为真实媒体时长，立即重排后续分镜，
      // 让蓝色起点与视频实际长度同步，而不是等下次刷新。
      reflowClipsToPillarLayout(computePillarLayout());

      renderTimeline();
      if (!state.timeline.visible) flashExpandButton();
      const isFree = pillar.id === '__free__';
      const toastMsg = isFree
        ? (typeof window !== 'undefined' && window.t ? window.t('timeline_added_free') : '已添加到时间轴 - 独立片段')
        : (typeof window !== 'undefined' && window.t ? window.t('timeline_added', { shot: pillar.shotNumber }) : `已添加到时间轴 - 镜头${pillar.shotNumber}`);
      showToast(toastMsg, 'success');
      safeAutoSave()
    }
    
    // 获取视频时长
    function getVideoDuration(url) {
      return new Promise((resolve, reject) => {
        const video = document.createElement('video');
        video.preload = 'metadata';
        video.muted = true;
        
        video.addEventListener('loadedmetadata', () => {
          if (video.duration && isFinite(video.duration)) {
            // 保留毫秒：Math.round 到整秒会把 2.4s/3.4s 等视频截短，
            // 短分镜密集时每个镜头的动作结尾都会被切掉。
            resolve(Math.round(video.duration * 1000) / 1000);
          } else {
            reject(new Error('Invalid duration'));
          }
          video.src = '';
        }, { once: true });
        
        video.addEventListener('error', () => {
          reject(new Error('Failed to load video'));
        }, { once: true });
        
        video.src = proxyDownloadUrl(url);
      });
    }

    // 终点仍等于旧 duration：视为“未手动剪短右端”，允许用真实媒体时长修正。
    function isClipEndUntrimmed(clip) {
      const sourceDuration = Number(clip.duration);
      if (!Number.isFinite(sourceDuration) || sourceDuration <= 0) return false;
      const end = Number(clip.endTime);
      if (!Number.isFinite(end) || end <= 0) return true;
      return end >= sourceDuration - 0.05;
    }

    function applyProbedMediaDuration(clip, realDuration) {
      const probed = Number(realDuration);
      if (!Number.isFinite(probed) || probed <= 0 || !isClipEndUntrimmed(clip)) return false;
      const oldEnd = Number(clip.endTime) || Number(clip.duration) || 0;
      if (probed <= oldEnd + 0.05) return false;
      const rounded = Math.round(probed * 1000) / 1000;
      clip.duration = rounded;
      clip.endTime = rounded;
      return true;
    }

    let untrimmedDurationRefreshPromise = null;

    /**
     * v4：旧画布的 clip.endTime 可能是整数秒/生成档位，导致完整视频被截短。
     * 后台探测未手动剪短的视频；只延长、不自动缩短，避免改变用户已有节奏。
     */
    function refreshUntrimmedVideoDurationsV6() {
      if (Number(state.timeline.version) >= 6) return Promise.resolve(0);
      if (untrimmedDurationRefreshPromise) return untrimmedDurationRefreshPromise;

      untrimmedDurationRefreshPromise = (async () => {
        const candidates = state.timeline.clips.filter(c =>
          c && c.url && isClipEndUntrimmed(c) && Number.isInteger(Number(c.duration))
        );
        let corrected = 0;
        const concurrency = 4;
        for (let i = 0; i < candidates.length; i += concurrency) {
          const batch = candidates.slice(i, i + concurrency);
          const results = await Promise.allSettled(batch.map(async clip => {
            const url = typeof resolveClipExportUrl === 'function'
              ? resolveClipExportUrl(clip)
              : clip.url;
            const realDuration = await getVideoDuration(url);
            const oldEnd = Number(clip.endTime) || Number(clip.duration) || 0;
            if (applyProbedMediaDuration(clip, realDuration)) {
              corrected += 1;
              console.info('[时间轴] 已按真实视频时长恢复片段尾部:', {
                clipId: clip.id,
                oldEnd,
                realDuration,
              });
            }
          }));
          results.forEach(result => {
            if (result.status === 'rejected') {
              console.warn('[时间轴] 旧片段时长探测失败，保留原值:', result.reason);
            }
          });
        }

        state.timeline.version = 6;
        if (corrected > 0) {
          // 延长片段后按分镜柱顺序重排一次，避免与后一镜头重叠。
          const layout = computePillarLayout();
          reflowClipsToPillarLayout(layout);
          renderTimeline();
        }
        if (typeof safeAutoSave === 'function') safeAutoSave();
        return corrected;
      })().catch(err => {
        console.warn('[时间轴] 批量校正旧片段时长失败:', err);
        state.timeline.version = 6;
        return 0;
      });

      return untrimmedDurationRefreshPromise;
    }

    // 从时间轴移除片段（仅删引用，不进垃圾桶——垃圾桶只存画布删除的节点；
    // 误删可用 Ctrl+Z / 时间轴撤销按钮回滚）
    function removeFromTimeline(clipId) {
      // 从柱子中移除
      removeClipFromPillar(clipId, 'video');

      state.timeline.clips = state.timeline.clips.filter(c => c.id !== clipId);
      state.timeline.clips.forEach((c, i) => c.order = i);
      cleanupFreePillarIfEmpty();
      renderTimeline();
      showToast(typeof window !== 'undefined' && window.t ? window.t('timeline_removed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_b2d24712bde4") : "已从时间轴移除"), 'success');
      safeAutoSave()
    }
    
    // 移动时间轴片段（拖拽排序）
    function moveTimelineClip(clipId, newOrder) {
      const clip = state.timeline.clips.find(c => c.id === clipId);
      if (!clip) return;
      
      const oldOrder = clip.order;
      if (oldOrder === newOrder) return;
      
      state.timeline.clips.forEach(c => {
        if (c.id === clipId) {
          c.order = newOrder;
        } else if (oldOrder < newOrder && c.order > oldOrder && c.order <= newOrder) {
          c.order--;
        } else if (oldOrder > newOrder && c.order >= newOrder && c.order < oldOrder) {
          c.order++;
        }
      });
      
      state.timeline.clips.sort((a, b) => a.order - b.order);
      renderTimeline();
      safeAutoSave()
    }
    
    // 时间轴展开按钮黄色闪烁提示
    function flashExpandButton() {
      const expandBtn = document.getElementById('timelineExpandBtn');
      if (!expandBtn) {
        console.warn('[时间轴] 展开按钮不存在');
        return;
      }
      if (expandBtn.style.display === 'none') return;
      expandBtn.classList.remove('flashing');
      void expandBtn.offsetWidth; // 强制 reflow，重启动画
      expandBtn.classList.add('flashing');
      expandBtn.addEventListener('animationend', () => {
        expandBtn.classList.remove('flashing');
      }, { once: true });
    }

    // 渲染时间轴
    function renderTimeline() {
      const container = document.getElementById('timelineContainer');
      const expandBtn = document.getElementById('timelineExpandBtn');

      // 安全检查：确保所有必要的 DOM 元素存在
      if (!container || !expandBtn || !canvasContainer) {
        console.warn('[时间轴] 某些 DOM 元素不存在，无法渲染时间轴');
        return;
      }

      if (!state.timeline.visible) {
        container.style.display = 'none';
        expandBtn.style.display = 'flex';
        canvasContainer.classList.remove('timeline-visible');
        return;
      }

      container.style.display = 'flex';
      expandBtn.style.display = 'none';
      canvasContainer.classList.add('timeline-visible');

      // v2 多轨渲染（timeline_tracks.js）：拖拽/裁剪/分割/播放头/多轨
      if (window.TimelineTracks && typeof window.TimelineTracks.render === 'function') {
        migrateTimelineToV2();
        migrateTimelinePillarLayoutV5();
        window.TimelineTracks.render();
        return;
      }

      // 旧单轨渲染兜底（v2 模块缺失时保持可用）
      const track = document.getElementById('videoTrack');
      const audioTrack = document.getElementById('audioTrack');
      const ruler = document.getElementById('timelineRuler');
      const totalDurationEl = document.getElementById('timelineTotalDuration');
      if (!track || !audioTrack || !ruler || !totalDurationEl) {
        console.warn('[时间轴] 旧渲染轨道元素不存在');
        return;
      }

      // 如果有柱子系统，即使没有片段也显示时间轴（显示空柱子）
      const hasPillars = state.timeline.pillars.length > 0;
      const hasClips = state.timeline.clips.length > 0 || state.timeline.audioClips.length > 0;

      if (!hasPillars && !hasClips) {
        track.innerHTML = '';
        audioTrack.innerHTML = '';
        ruler.innerHTML = '';
        totalDurationEl.textContent = window.t ? window.t('timeline_total_duration', { duration: '0:00' }) : '总时长: 0:00';
        totalDurationEl.setAttribute('data-i18n-params', JSON.stringify({ duration: '0:00' }));
        return;
      }

      // 如果有柱子系统，按柱子渲染；否则按原有方式渲染
      if (hasPillars) {
        renderTimelineWithPillars(container, track, audioTrack, ruler, totalDurationEl);
      } else {
        renderTimelineClassic(container, track, audioTrack, ruler, totalDurationEl);
      }

      bindTimelineClipEvents();
      bindAudioClipEvents();
      bindPillarClickEvents();
      bindPillarDropEvents();
    }
    
    // 经典渲染模式（向后兼容）
    function renderTimelineClassic(container, track, audioTrack, ruler, totalDurationEl) {
      // 计算视频总时长（考虑剪切后的实际播放时长）
      const videoTotalDuration = state.timeline.clips.reduce((sum, c) => {
        const actualDuration = (c.endTime || c.duration) - (c.startTime || 0);
        return sum + actualDuration;
      }, 0);
      
      // 计算音频总时长
      const audioTotalDuration = state.timeline.audioClips.reduce((sum, c) => {
        const actualDuration = (c.endTime || c.duration) - (c.startTime || 0);
        return sum + actualDuration;
      }, 0);
      
      // 使用较长的时长作为总时长
      const totalDuration = Math.max(videoTotalDuration, audioTotalDuration);
      const minutes = Math.floor(totalDuration / 60);
      const seconds = (totalDuration % 60).toFixed(2);
      const durationStr = `${minutes}:${seconds.padStart(5, '0')}`;
      totalDurationEl.textContent = window.t ? window.t('timeline_total_duration', { duration: durationStr }) : `总时长: ${durationStr}`;
      totalDurationEl.setAttribute('data-i18n-params', JSON.stringify({ duration: durationStr }));
      
      renderTimelineRuler(ruler, totalDuration);
      
      const sortedClips = [...state.timeline.clips].sort((a, b) => a.order - b.order);
      
      // 计算每个片段的累计起始时间
      let accumulatedTime = 0;
      track.innerHTML = sortedClips.map(clip => {
        const startTime = accumulatedTime;
        // 计算剪切后的实际播放时长
        const clipStartTime = clip.startTime || 0;
        const clipEndTime = clip.endTime || clip.duration;
        const actualDuration = clipEndTime - clipStartTime;
        const width = actualDuration * 10;
        accumulatedTime += actualDuration;
        
        // 显示剪切信息
        const isTrimmed = clipStartTime > 0 || clipEndTime < clip.duration;
        const durationText = isTrimmed ? `${actualDuration.toFixed(1)}s (已剪切)` : `${actualDuration}s`;
        
        return `
          <div class="timeline-clip ${state.timeline.selectedClipId === clip.id ? 'selected' : ''}" 
               data-clip-id="${clip.id}" 
               draggable="true"
               style="position: absolute; left: ${startTime * 10}px; width: ${width}px;">
            <video class="timeline-clip-thumb" src="${escapeHtml(proxyDownloadUrl(clip.url))}" muted preload="metadata"></video>
            <div class="timeline-clip-name" title="${escapeHtml(clip.name)}">${escapeHtml(clip.name)}</div>
            <div class="timeline-clip-duration">${durationText}</div>
            <div class="timeline-clip-actions">
              <button class="vp-btn clip-trim-btn" title="剪切">✂</button>
              <button class="vp-btn clip-remove-btn" title="移除">×</button>
            </div>
          </div>
        `;
      }).join('');

      // 设置轨道最小宽度以容纳所有片段
      track.style.minWidth = (totalDuration * 10 + 24) + 'px'; // 24px for padding
      
      // 渲染音频轨道（经典模式）
      renderAudioTrackClassic(audioTrack, totalDuration);
    }
    
    // 基于柱子的渲染模式
    function renderTimelineWithPillars(container, track, audioTrack, ruler, totalDurationEl) {
      // 按shotNumber排序柱子，自由柱子(__free__)排在最前
      const sortedPillars = [...state.timeline.pillars].sort((a, b) => {
        // 自由柱子排在最前
        if (a.id === '__free__') return -1;
        if (b.id === '__free__') return 1;
        if (a.scriptId !== b.scriptId) return a.scriptId - b.scriptId;
        return a.shotNumber - b.shotNumber;
      });

      // 计算每个柱子的位置和总时长
      let accumulatedTime = 0;
      const pillarPositions = new Map(); // pillarId -> {startTime, duration}

      sortedPillars.forEach(pillar => {
        const duration = getPillarActualDuration(pillar);
        pillarPositions.set(pillar.id, {
          startTime: accumulatedTime,
          duration: duration
        });
        accumulatedTime += duration;
      });

      const totalDuration = accumulatedTime;
      const minutes = Math.floor(totalDuration / 60);
      const seconds = (totalDuration % 60).toFixed(2);
      const durationStr = `${minutes}:${seconds.padStart(5, '0')}`;
      totalDurationEl.textContent = (typeof window !== 'undefined' && window.t ? window.t('timeline_total_duration', { duration: durationStr }) : `总时长: ${durationStr}`) + ` (${window.t ? window.t('timeline_pillar_mode') : '柱子模式'})`;
      totalDurationEl.setAttribute('data-i18n-params', JSON.stringify({ duration: durationStr }));

      renderTimelineRuler(ruler, totalDuration);

      // 渲染视频轨道（带柱子分隔）
      let videoTrackHTML = '';

      // 先渲染柱子背景
      sortedPillars.forEach((pillar, index) => {
        const pos = pillarPositions.get(pillar.id);
        const isFree = pillar.id === '__free__';
        const bgColor = isFree
          ? 'rgba(245, 158, 11, 0.08)'
          : (index % 2 === 0 ? 'rgba(59, 130, 246, 0.05)' : 'rgba(99, 102, 241, 0.05)');
        const borderColor = isFree
          ? 'rgba(245, 158, 11, 0.3)'
          : (index % 2 === 0 ? 'rgba(59, 130, 246, 0.2)' : 'rgba(99, 102, 241, 0.2)');
        const labelText = isFree
          ? (typeof window !== 'undefined' && window.t ? window.t('timeline_free_clips') : '独立片段')
          : `镜头${pillar.shotNumber}`;

        videoTrackHTML += `
          <div class="timeline-pillar-bg"
               data-pillar-id="${escapeHtml(pillar.id)}"
               data-script-id="${escapeHtml(pillar.scriptId || '')}"
               data-shot-number="${pillar.shotNumber || ''}"
               style="position: absolute;
                      left: ${pos.startTime * 10}px;
                      width: ${pos.duration * 10}px;
                      height: 100%;
                      background: ${bgColor};
                      border-left: 2px solid ${borderColor};
                      border-right: 2px solid ${borderColor};
                      cursor: pointer;
                      z-index: 0;">
            <div style="position: absolute; top: 2px; left: 4px; font-size: 10px; color: rgba(100,100,100,0.6); pointer-events: none;">
              ${labelText} (${pos.duration.toFixed(1)}s)
            </div>
          </div>
        `;
      });
      
      // 渲染视频片段
      sortedPillars.forEach(pillar => {
        const pillarPos = pillarPositions.get(pillar.id);
        let pillarClipTime = 0;
        
        // 获取该柱子内的片段并按order排序
        const pillarClips = pillar.videoClipIds
          .map(id => state.timeline.clips.find(c => c.id === id))
          .filter(c => c)
          .sort((a, b) => a.order - b.order);
        
        pillarClips.forEach(clip => {
          const clipStartTime = clip.startTime || 0;
          const clipEndTime = clip.endTime || clip.duration;
          const actualDuration = clipEndTime - clipStartTime;
          const width = actualDuration * 10;
          const absoluteLeft = (pillarPos.startTime + pillarClipTime) * 10;
          pillarClipTime += actualDuration;
          
          const isTrimmed = clipStartTime > 0 || clipEndTime < clip.duration;
          const durationText = isTrimmed ? `${actualDuration.toFixed(1)}s (已剪切)` : `${actualDuration}s`;
          
          videoTrackHTML += `
            <div class="timeline-clip ${state.timeline.selectedClipId === clip.id ? 'selected' : ''}" 
                 data-clip-id="${clip.id}"
                 data-pillar-id="${pillar.id}"
                 draggable="true"
                 style="position: absolute; left: ${absoluteLeft}px; width: ${width}px; z-index: 1;">
              <video class="timeline-clip-thumb" src="${escapeHtml(proxyDownloadUrl(clip.url))}" muted preload="metadata"></video>
              <div class="timeline-clip-name" title="${escapeHtml(clip.name)}">${escapeHtml(clip.name)}</div>
              <div class="timeline-clip-duration">${durationText}</div>
              <div class="timeline-clip-actions">
                <button class="vp-btn clip-trim-btn" title="剪切">✂</button>
                <button class="vp-btn clip-remove-btn" title="移除">×</button>
              </div>
            </div>
          `;
        });
      });

      track.innerHTML = videoTrackHTML;
      track.style.minWidth = (totalDuration * 10 + 24) + 'px';
      
      // 渲染音频轨道（带柱子分隔）
      renderAudioTrackWithPillars(audioTrack, sortedPillars, pillarPositions, totalDuration);
    }
    
    // 渲染音频轨道（经典模式）
    function renderAudioTrackClassic(audioTrack, totalDuration) {
      const sortedAudioClips = [...state.timeline.audioClips].sort((a, b) => a.order - b.order);
      let accumulatedAudioTime = 0;
      audioTrack.innerHTML = sortedAudioClips.map(clip => {
        const startTime = accumulatedAudioTime;
        const clipStartTime = clip.startTime || 0;
        const clipEndTime = clip.endTime || clip.duration;
        const actualDuration = clipEndTime - clipStartTime;
        const width = actualDuration * 10;
        accumulatedAudioTime += actualDuration;
        
        const durationText = `${actualDuration.toFixed(1)}s`;
        
        return `
          <div class="timeline-audio-clip ${state.timeline.selectedAudioClipId === clip.id ? 'selected' : ''}" 
               data-audio-clip-id="${clip.id}" 
               draggable="true"
               style="position: absolute; left: ${startTime * 10}px; width: ${width}px;">
            <div class="timeline-audio-clip-waveform">
              <svg viewBox="0 0 100 40" preserveAspectRatio="none">
                <path d="M0,20 ${Array.from({length: 20}, (_, i) => {
                  const x = i * 5;
                  const h = 5 + Math.random() * 15;
                  return `L${x},${20-h} L${x},${20+h}`;
                }).join(' ')} L100,20" fill="none" stroke="rgba(255,255,255,0.8)" stroke-width="1"/>
              </svg>
            </div>
            <div class="timeline-clip-name" title="${escapeHtml(clip.name)}">${escapeHtml(clip.name)}</div>
            <div class="timeline-clip-duration">${durationText}</div>
            <div class="timeline-clip-actions">
              <button class="vp-btn audio-clip-remove-btn" title="移除">×</button>
            </div>
          </div>
        `;
      }).join('');
      
      audioTrack.style.minWidth = (totalDuration * 10 + 24) + 'px';
    }
    
    // 渲染音频轨道（柱子模式）
    function renderAudioTrackWithPillars(audioTrack, sortedPillars, pillarPositions, totalDuration) {
      let audioTrackHTML = '';

      // 先渲染柱子背景
      sortedPillars.forEach((pillar, index) => {
        const pos = pillarPositions.get(pillar.id);
        const isFree = pillar.id === '__free__';
        const bgColor = isFree
          ? 'rgba(245, 158, 11, 0.08)'
          : (index % 2 === 0 ? 'rgba(59, 130, 246, 0.05)' : 'rgba(99, 102, 241, 0.05)');
        const borderColor = isFree
          ? 'rgba(245, 158, 11, 0.3)'
          : (index % 2 === 0 ? 'rgba(59, 130, 246, 0.2)' : 'rgba(99, 102, 241, 0.2)');

        audioTrackHTML += `
          <div class="timeline-pillar-bg"
               data-pillar-id="${escapeHtml(pillar.id)}"
               data-script-id="${escapeHtml(pillar.scriptId || '')}"
               data-shot-number="${pillar.shotNumber || ''}"
               style="position: absolute;
                      left: ${pos.startTime * 10}px;
                      width: ${pos.duration * 10}px;
                      height: 100%;
                      background: ${bgColor};
                      border-left: 2px solid ${borderColor};
                      border-right: 2px solid ${borderColor};
                      cursor: pointer;
                      z-index: 0;">
          </div>
        `;
      });
      
      // 渲染音频片段
      sortedPillars.forEach(pillar => {
        const pillarPos = pillarPositions.get(pillar.id);
        let pillarClipTime = 0;
        
        // 获取该柱子内的音频片段并按order排序
        const pillarClips = pillar.audioClipIds
          .map(id => state.timeline.audioClips.find(c => c.id === id))
          .filter(c => c)
          .sort((a, b) => a.order - b.order);
        
        pillarClips.forEach(clip => {
          const clipStartTime = clip.startTime || 0;
          const clipEndTime = clip.endTime || clip.duration;
          const actualDuration = clipEndTime - clipStartTime;
          const width = actualDuration * 10;
          const absoluteLeft = (pillarPos.startTime + pillarClipTime) * 10;
          pillarClipTime += actualDuration;
          
          const durationText = `${actualDuration.toFixed(1)}s`;
          
          audioTrackHTML += `
            <div class="timeline-audio-clip ${state.timeline.selectedAudioClipId === clip.id ? 'selected' : ''}" 
                 data-audio-clip-id="${clip.id}"
                 data-pillar-id="${pillar.id}"
                 draggable="true"
                 style="position: absolute; left: ${absoluteLeft}px; width: ${width}px; z-index: 1;">
              <div class="timeline-audio-clip-waveform">
                <svg viewBox="0 0 100 40" preserveAspectRatio="none">
                  <path d="M0,20 ${Array.from({length: 20}, (_, i) => {
                    const x = i * 5;
                    const h = 5 + Math.random() * 15;
                    return `L${x},${20-h} L${x},${20+h}`;
                  }).join(' ')} L100,20" fill="none" stroke="rgba(255,255,255,0.8)" stroke-width="1"/>
                </svg>
              </div>
              <div class="timeline-clip-name" title="${escapeHtml(clip.name)}">${escapeHtml(clip.name)}</div>
              <div class="timeline-clip-duration">${durationText}</div>
              <div class="timeline-clip-actions">
                <button class="vp-btn audio-clip-remove-btn" title="移除">×</button>
              </div>
            </div>
          `;
        });
      });
      
      audioTrack.innerHTML = audioTrackHTML;
      audioTrack.style.minWidth = (totalDuration * 10 + 24) + 'px';
    }
    
    // 渲染时间刻度
    function renderTimelineRuler(ruler, totalDuration) {
      // 添加左侧占位（60px，与轨道标签宽度一致）+ 刻度内容
      let html = '<div style="display: flex;">';
      html += '<div style="width: 60px; min-width: 60px; flex-shrink: 0;"></div>'; // 左侧占位
      html += '<div style="position: relative; flex: 1; min-width: max-content;">';
      
      const interval = totalDuration > 60 ? 10 : 5;
      
      // 渲染主刻度（带标签）
      for (let i = 0; i <= totalDuration; i += interval) {
        const minutes = Math.floor(i / 60);
        const seconds = i % 60;
        const label = `${minutes}:${seconds.toString().padStart(2, '0')}`;
        html += `
          <div class="ruler-mark" style="left:${i * 10}px;">
            <div class="ruler-tick ruler-tick-major"></div>
            <div class="ruler-label">${label}</div>
          </div>
        `;
      }
      
      // 渲染次刻度（小刻度线，无标签）
      const minorInterval = interval === 10 ? 2 : 1; // 主刻度10秒时，次刻度2秒；主刻度5秒时，次刻度1秒
      for (let i = minorInterval; i <= totalDuration; i += minorInterval) {
        // 跳过主刻度位置
        if (i % interval !== 0) {
          html += `
            <div class="ruler-mark-minor" style="left:${i * 10}px;">
              <div class="ruler-tick ruler-tick-minor"></div>
            </div>
          `;
        }
      }
      
      html += '</div></div>';
      ruler.innerHTML = html;
    }
    
    // 替换时间轴片段
    function replaceTimelineClip(targetClipId, draggedClipId) {
      const targetClip = state.timeline.clips.find(c => c.id === targetClipId);
      const draggedClip = state.timeline.clips.find(c => c.id === draggedClipId);
      
      if (!targetClip || !draggedClip) return;
      
      // 用拖拽的片段内容替换目标片段
      targetClip.url = draggedClip.url;
      targetClip.name = draggedClip.name;
      targetClip.duration = draggedClip.duration;
      targetClip.startTime = draggedClip.startTime || 0;
      targetClip.endTime = draggedClip.endTime || draggedClip.duration;
      targetClip.nodeId = draggedClip.nodeId;
      
      // 删除被拖拽的片段
      state.timeline.clips = state.timeline.clips.filter(c => c.id !== draggedClipId);
      
      // 重新规范化order
      state.timeline.clips.sort((a, b) => a.order - b.order);
      state.timeline.clips.forEach((c, index) => {
        c.order = index;
      });
      
      renderTimeline();
      showToast(typeof window !== 'undefined' && window.t ? window.t('timeline_replaced') : (typeof window !== 'undefined' && window.t ? window.t("legacy_5639ef9c6660") : "已替换视频片段"), 'success');
      safeAutoSave()
    }
    
    // 根据柱子信息查找对应的分镜节点。
    // scriptId 必须与 resolveShotGroupPillarScriptId 同口径：剧本节点 id、
    // shotGroup.data.scriptNodeId，或无剧本时的分镜组节点自身 id。
    function getShotFrameNodeForPillar(scriptId, shotNumber) {
      const expected = String(scriptId);
      const expectedShot = Number(shotNumber);
      return state.nodes.find(n => {
        if (n.type !== 'shot_frame') return false;
        const shotInfo = n.data.shotData || n.data.shotJson;
        if (!shotInfo || Number(shotInfo.shot_number) !== expectedShot) return false;
        const incoming = (state.connections || []).filter(c => c.to === n.id);
        return incoming.some(conn => {
          const shotGroupNode = state.nodes.find(x => x.id === conn.from && x.type === 'shot_group');
          if (!shotGroupNode) return false;
          return String(resolveShotGroupPillarScriptId(shotGroupNode)) === expected;
        });
      });
    }

    // 定位分镜节点并把图片/视频提示词区域滚动到可视区、短暂高亮。
    function focusShotPromptNode(shotFrameNode) {
      if (!shotFrameNode) return false;
      if (typeof focusOnNode === 'function') focusOnNode(shotFrameNode.id);
      const el = document.querySelector(`.node[data-node-id="${shotFrameNode.id}"]`);
      const promptEls = el
        ? el.querySelectorAll('.shot-frame-image-prompt-display, .shot-frame-video-prompt-display')
        : [];
      promptEls.forEach(promptEl => {
        promptEl.style.transition = 'box-shadow 0.3s, outline-color 0.3s';
        promptEl.style.boxShadow = '0 0 0 3px rgba(59, 130, 246, 0.65)';
        setTimeout(() => {
          promptEl.style.boxShadow = '';
          setTimeout(() => { promptEl.style.transition = ''; }, 300);
        }, 1600);
      });
      if (promptEls.length && typeof promptEls[0].scrollIntoView === 'function') {
        try {
          promptEls[0].scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'nearest' });
        } catch (_) {
          // 某些内嵌浏览器不支持 SmoothScrollOptions；节点居中本身已完成定位。
        }
      }
      return true;
    }

    function focusShotPromptForPillar(scriptId, shotNumber) {
      const shotFrameNode = getShotFrameNodeForPillar(scriptId, shotNumber);
      return focusShotPromptNode(shotFrameNode);
    }

    // 绑定柱子背景点击事件（点击空柱子跳转到分镜节点）
    function bindPillarClickEvents() {
      const track = document.getElementById('videoTrack');
      if (!track) return;
      track.querySelectorAll('.timeline-pillar-bg').forEach(pillarEl => {
        pillarEl.addEventListener('click', (e) => {
          const scriptId = Number(pillarEl.dataset.scriptId);
          const shotNumber = Number(pillarEl.dataset.shotNumber);
          if (!scriptId || !shotNumber) return;
          focusShotPromptForPillar(scriptId, shotNumber);
        });
      });
    }

    // 绑定柱子背景拖拽事件（允许将片段拖到空柱子）
    function bindPillarDropEvents() {
      // 视频轨道柱子背景拖拽
      const videoTrack = document.getElementById('videoTrack');
      if (videoTrack) {
        videoTrack.querySelectorAll('.timeline-pillar-bg').forEach(pillarEl => {
          pillarEl.addEventListener('dragover', (e) => {
            e.preventDefault();
            e.dataTransfer.dropEffect = 'move';
            pillarEl.classList.add('pillar-drop-target');
          });

          pillarEl.addEventListener('dragleave', () => {
            pillarEl.classList.remove('pillar-drop-target');
          });

          pillarEl.addEventListener('drop', (e) => {
            e.preventDefault();
            e.stopPropagation();
            pillarEl.classList.remove('pillar-drop-target');

            const clipId = Number(e.dataTransfer.getData('text/plain'));
            if (!clipId) return;

            const targetPillarId = pillarEl.dataset.pillarId;
            if (!targetPillarId) return;

            // 检查片段当前柱子是否与目标相同
            const clip = state.timeline.clips.find(c => c.id === clipId);
            if (!clip) return;

            if (clip.pillarId === targetPillarId) return; // 同柱子无需移动

            moveClipToPillar(clipId, targetPillarId, 'video');
          });
        });
      }

      // 音频轨道柱子背景拖拽
      const audioTrack = document.getElementById('audioTrack');
      if (audioTrack) {
        audioTrack.querySelectorAll('.timeline-pillar-bg').forEach(pillarEl => {
          pillarEl.addEventListener('dragover', (e) => {
            e.preventDefault();
            e.dataTransfer.dropEffect = 'move';
            pillarEl.classList.add('pillar-drop-target');
          });

          pillarEl.addEventListener('dragleave', () => {
            pillarEl.classList.remove('pillar-drop-target');
          });

          pillarEl.addEventListener('drop', (e) => {
            e.preventDefault();
            e.stopPropagation();
            pillarEl.classList.remove('pillar-drop-target');

            // 查找当前正在拖拽的音频片段
            const audioClipId = Number(e.dataTransfer.getData('text/plain'));
            if (!audioClipId) return;

            const targetPillarId = pillarEl.dataset.pillarId;
            if (!targetPillarId) return;

            const audioClip = state.timeline.audioClips.find(c => c.id === audioClipId);
            if (!audioClip) return;

            if (audioClip.pillarId === targetPillarId) return;

            moveClipToPillar(audioClipId, targetPillarId, 'audio');
          });
        });
      }
    }

    // 绑定时间轴片段事件
    function bindTimelineClipEvents() {
      const track = document.getElementById('videoTrack');
      if (!track) return; // v2 多轨模式下无此元素，由 timeline_tracks.js 自行绑定

      // 创建插入位置指示器
      let dropIndicator = track.querySelector('.timeline-drop-indicator');
      if (!dropIndicator) {
        dropIndicator = document.createElement('div');
        dropIndicator.className = 'timeline-drop-indicator';
        track.appendChild(dropIndicator);
      }
      
      let draggedClipId = null;
      let dropPosition = null; // { clipId, insertBefore: true/false }
      
      track.querySelectorAll('.timeline-clip').forEach(clipEl => {
        const clipId = Number(clipEl.dataset.clipId);
        
        clipEl.addEventListener('click', (e) => {
          if(e.target.classList.contains('clip-remove-btn')) return;
          if(e.target.classList.contains('clip-trim-btn')) return;
          state.timeline.selectedClipId = clipId;
          // 跳转到对应的画布节点
          const clip = state.timeline.clips.find(c => c.id === clipId);
          if(clip && clip.nodeId && typeof focusOnNode === 'function'){
            focusOnNode(clip.nodeId);
          }
          renderTimeline();
        });
        
        clipEl.addEventListener('dragstart', (e) => {
          draggedClipId = clipId;
          e.dataTransfer.setData('text/plain', clipId);
          e.dataTransfer.effectAllowed = 'move';
          clipEl.classList.add('dragging');
        });
        
        clipEl.addEventListener('dragend', () => {
          clipEl.classList.remove('dragging');
          dropIndicator.classList.remove('show');
          track.querySelectorAll('.timeline-clip').forEach(el => {
            el.classList.remove('drop-target');
          });
          draggedClipId = null;
          dropPosition = null;
        });
        
        clipEl.addEventListener('dragover', (e) => {
          e.preventDefault();
          if (!draggedClipId || draggedClipId === clipId) {
            dropIndicator.classList.remove('show');
            return;
          }
          
          // 柱子约束检查：只能在同一个柱子内移动
          if (!canMoveClipTo(draggedClipId, clipId, 'video')) {
            e.dataTransfer.dropEffect = 'none';
            clipEl.classList.remove('drop-target');
            dropIndicator.classList.remove('show');
            return;
          }
          
          e.dataTransfer.dropEffect = 'move';
          
          // 检测是否按住Shift键进行替换
          if (e.shiftKey) {
            // 替换模式：高亮整个片段
            clipEl.classList.add('drop-target');
            dropIndicator.classList.remove('show');
            dropPosition = { clipId, replace: true };
          } else {
            // 插入模式：显示插入位置指示器
            clipEl.classList.remove('drop-target');
            
            const rect = clipEl.getBoundingClientRect();
            const mouseX = e.clientX;
            const clipCenterX = rect.left + rect.width / 2;
            const insertBefore = mouseX < clipCenterX;
            
            // 计算指示器位置
            const trackRect = track.getBoundingClientRect();
            let indicatorLeft;
            if (insertBefore) {
              indicatorLeft = rect.left - trackRect.left - 2;
            } else {
              indicatorLeft = rect.right - trackRect.left - 2;
            }
            
            dropIndicator.style.left = indicatorLeft + 'px';
            dropIndicator.classList.add('show');
            dropPosition = { clipId, insertBefore };
          }
        });
        
        clipEl.addEventListener('dragleave', (e) => {
          if (!clipEl.contains(e.relatedTarget)) {
            clipEl.classList.remove('drop-target');
          }
        });
        
        clipEl.addEventListener('drop', (e) => {
          e.preventDefault();
          e.stopPropagation();
          clipEl.classList.remove('drop-target');
          dropIndicator.classList.remove('show');

          if (!draggedClipId || draggedClipId === clipId || !dropPosition) return;

          // 柱子约束检查
          if (!canMoveClipTo(draggedClipId, clipId, 'video')) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_ee4545bd20c4") : "无法移动到该位置"), 'warning');
            dropPosition = null;
            return;
          }

          const draggedClip = state.timeline.clips.find(c => c.id === draggedClipId);
          const targetClip = state.timeline.clips.find(c => c.id === clipId);

          if (dropPosition.replace) {
            // 替换模式：跨柱子替换也允许
            if (draggedClip.pillarId !== targetClip.pillarId) {
              // 跨柱子替换：将拖拽片段移到目标柱子并替换目标片段
              moveClipToPillar(draggedClipId, targetClip.pillarId, 'video', dropPosition.insertBefore ? 0 : 1);
              replaceTimelineClip(clipId, draggedClipId);
            } else {
              replaceTimelineClip(clipId, draggedClipId);
            }
          } else if (draggedClip && targetClip && draggedClip.pillarId !== targetClip.pillarId) {
            // 跨柱子移动
            const targetPillarClips = state.timeline.clips
              .filter(c => c.pillarId === targetClip.pillarId)
              .sort((a, b) => a.order - b.order);
            const targetOrderInPillar = targetPillarClips.findIndex(c => c.id === clipId);
            const insertOrder = dropPosition.insertBefore ? targetOrderInPillar : targetOrderInPillar + 1;
            moveClipToPillar(draggedClipId, targetClip.pillarId, 'video', insertOrder);
          } else {
            // 同柱子内排序
            const sortedClips = [...state.timeline.clips].sort((a, b) => a.order - b.order);
            const targetIndex = sortedClips.findIndex(c => c.id === clipId);
            const draggedIndex = sortedClips.findIndex(c => c.id === draggedClipId);

            if (targetIndex !== -1 && draggedIndex !== -1) {
              let finalPosition;
              if (dropPosition.insertBefore) {
                finalPosition = targetIndex;
              } else {
                finalPosition = targetIndex + 1;
              }
              if (draggedIndex < finalPosition) {
                finalPosition--;
              }
              moveTimelineClipToPosition(draggedClipId, finalPosition);
            }
          }

          dropPosition = null;
        });
        
        const removeBtn = clipEl.querySelector('.clip-remove-btn');
        if(removeBtn){
          removeBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            removeFromTimeline(clipId);
          });
        }
        
        const trimBtn = clipEl.querySelector('.clip-trim-btn');
        if(trimBtn){
          trimBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            console.log('Trim button clicked, clipId:', clipId);
            openTrimDialog(clipId);
          });
        } else {
          console.warn('Trim button not found for clip:', clipId);
        }
      });
    }
    
    // 打开剪切对话框（带预览功能）
    function openTrimDialog(clipId) {
      const clip = state.timeline.clips.find(c => c.id === clipId);
      if(!clip) return;
      
      const startTime = clip.startTime || 0;
      const endTime = clip.endTime || clip.duration;
      const origDialogStartTime = clip.startTime || 0; // v2：确认时按左端裁剪差值平移 clip.start
      
      // 创建模态框
      const dialog = document.createElement('div');
      dialog.className = 'modal show';
      dialog.id = 'trimDialog';
      dialog.innerHTML = `
        <div class="modal-card" style="max-width: 900px;">
          <div class="modal-header">
            <div class="modal-title">剪切视频片段 - ${escapeHtml(clip.name)}</div>
            <button class="modal-close" type="button" aria-label="关闭">×</button>
          </div>
          <div class="modal-body" style="padding: 20px;">
            <!-- 视频预览区域 -->
            <div style="margin-bottom: 20px; background: #000; border-radius: 8px; overflow: hidden; position: relative;">
              <video id="trimPreviewVideo" 
                     style="width: 100%; height: 450px; object-fit: contain;" 
                     preload="metadata"
                     muted></video>
              <!-- 加载提示 -->
              <div id="trimLoadingOverlay" style="position: absolute; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0,0,0,0.8); display: flex; flex-direction: column; align-items: center; justify-content: center; color: #fff;">
                <div style="font-size: 16px; margin-bottom: 12px;">正在加载视频...</div>
                <div style="width: 200px; height: 4px; background: rgba(255,255,255,0.2); border-radius: 2px; overflow: hidden;">
                  <div id="trimLoadingProgress" style="width: 0%; height: 100%; background: #3b82f6; transition: width 0.3s;"></div>
                </div>
                <div id="trimLoadingText" style="font-size: 12px; margin-top: 8px; color: var(--muted);">准备中...</div>
              </div>
            </div>
            
            <!-- 时间轴滑块区域 -->
            <div style="margin-bottom: 20px;">
              <div id="trimTrackContainer" style="position: relative; height: 100px; background: #1a1a1a; border-radius: 8px; overflow: hidden; cursor: pointer; opacity: 0.5; pointer-events: none;">
                <!-- 视频缩略图轨道 -->
                <canvas id="trimThumbnailTrack" 
                        style="position: absolute; top: 0; left: 0; width: 100%; height: 100%;"></canvas>
                
                <!-- 左侧遮罩 -->
                <div id="trimLeftMask" 
                     style="position: absolute; top: 0; left: 0; height: 100%; background: rgba(0, 0, 0, 0.7); pointer-events: none;"></div>
                
                <!-- 右侧遮罩 -->
                <div id="trimRightMask" 
                     style="position: absolute; top: 0; right: 0; height: 100%; background: rgba(0, 0, 0, 0.7); pointer-events: none;"></div>
                
                <!-- 选中区域边框 -->
                <div id="trimSelectedRange" 
                     style="position: absolute; top: 0; height: 100%; border: 3px solid #3b82f6; pointer-events: none; box-sizing: border-box;"></div>
                
                <!-- 开始时间滑块 -->
                <div id="trimStartHandle" 
                     style="position: absolute; top: 0; width: 16px; height: 100%; background: #3b82f6; cursor: ew-resize; z-index: 10; box-shadow: 0 0 8px rgba(59, 130, 246, 0.5);">
                  <div style="position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); width: 3px; height: 50px; background: #fff; border-radius: 2px;"></div>
                </div>
                
                <!-- 结束时间滑块 -->
                <div id="trimEndHandle" 
                     style="position: absolute; top: 0; width: 16px; height: 100%; background: #3b82f6; cursor: ew-resize; z-index: 10; box-shadow: 0 0 8px rgba(59, 130, 246, 0.5);">
                  <div style="position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); width: 3px; height: 50px; background: #fff; border-radius: 2px;"></div>
                </div>
              </div>
              
              <!-- 时间显示 -->
              <div style="display: flex; justify-content: space-between; margin-top: 12px; font-size: 13px; color: var(--text);">
                <span>开始: <strong id="trimStartTimeDisplay">0.0</strong>s</span>
                <span>剪辑时长: <strong id="trimDurationDisplay" style="color: #3b82f6;">0.0</strong>s</span>
                <span>结束: <strong id="trimEndTimeDisplay">0.0</strong>s</span>
              </div>
            </div>
            
            <!-- 播放控制和操作按钮 -->
            <div style="display: flex; gap: 12px; justify-content: space-between; align-items: center;">
              <div style="display: flex; gap: 12px;">
                <button class="btn btn-secondary" id="trimPlayBtn" type="button">▶ 预览剪辑效果</button>
                <button class="btn btn-secondary" id="trimResetBtn" type="button">重置</button>
              </div>
              <div style="display: flex; gap: 8px;">
                <button class="btn btn-secondary" id="trimCancelBtn" type="button">取消</button>
                <button class="btn btn-primary" id="confirmTrim" type="button">确定剪切</button>
              </div>
            </div>
          </div>
        </div>
      `;
      
      document.body.appendChild(dialog);
      
      // 获取DOM元素
      const video = dialog.querySelector('#trimPreviewVideo');
      const canvas = dialog.querySelector('#trimThumbnailTrack');
      const ctx = canvas.getContext('2d');
      const startHandle = dialog.querySelector('#trimStartHandle');
      const endHandle = dialog.querySelector('#trimEndHandle');
      const selectedRange = dialog.querySelector('#trimSelectedRange');
      const leftMask = dialog.querySelector('#trimLeftMask');
      const rightMask = dialog.querySelector('#trimRightMask');
      const startTimeDisplay = dialog.querySelector('#trimStartTimeDisplay');
      const endTimeDisplay = dialog.querySelector('#trimEndTimeDisplay');
      const durationDisplay = dialog.querySelector('#trimDurationDisplay');
      const playBtn = dialog.querySelector('#trimPlayBtn');
      const resetBtn = dialog.querySelector('#trimResetBtn');
      const trackContainer = dialog.querySelector('#trimTrackContainer');
      const loadingOverlay = dialog.querySelector('#trimLoadingOverlay');
      const loadingProgress = dialog.querySelector('#trimLoadingProgress');
      const loadingText = dialog.querySelector('#trimLoadingText');
      
      // 状态变量
      let currentStart = startTime;
      let currentEnd = endTime;
      // 源媒体真实时长：旧 clip.duration 可能是整数或生成档位，不能作为裁剪上限。
      let sourceDuration = Number(clip.duration) || Number(endTime) || 0;
      let isDraggingStart = false;
      let isDraggingEnd = false;
      let isPlaying = false;
      let thumbnailsGenerated = false;
      let videoReady = false;
      
      // Blob URL（用于清理）
      let blobUrl = null;
      
      // 预下载视频为Blob，这样seek就能正常工作
      const preloadVideoAsBlob = () => {
        return new Promise((resolve, reject) => {
          loadingText.textContent = '正在下载视频以支持精确剪辑...';
          loadingProgress.style.width = '5%';
          
          const xhr = new XMLHttpRequest();
          xhr.open('GET', proxyDownloadUrl(clip.url), true);
          xhr.responseType = 'blob';
          
          xhr.onprogress = (e) => {
            if(e.lengthComputable){
              const percent = Math.round((e.loaded / e.total) * 70);
              loadingProgress.style.width = `${5 + percent}%`;
              const mb = (e.loaded / 1024 / 1024).toFixed(1);
              const totalMb = (e.total / 1024 / 1024).toFixed(1);
              loadingText.textContent = `下载视频中... ${mb}MB / ${totalMb}MB`;
            }
          };
          
          xhr.onload = () => {
            if(xhr.status === 200){
              const blob = xhr.response;
              blobUrl = URL.createObjectURL(blob);
              video.src = blobUrl;
              console.log('视频已下载为Blob，seek功能已启用');
              resolve();
            } else {
              reject(new Error(`下载失败: ${xhr.status}`));
            }
          };
          
          xhr.onerror = () => reject(new Error('网络错误'));
          xhr.ontimeout = () => reject(new Error('下载超时'));
          xhr.timeout = 120000; // 2分钟超时
          
          xhr.send();
        });
      };
      
      // 等待视频加载完成
      const waitForVideoReady = () => {
        return new Promise((resolve, reject) => {
          if(video.readyState >= 2 && video.duration && isFinite(video.duration)){
            videoReady = true;
            resolve();
            return;
          }
          
          const timeout = setTimeout(() => {
            reject(new Error('视频加载超时'));
          }, 30000);
          
          const onCanPlay = () => {
            if(video.duration && isFinite(video.duration) && video.duration > 0){
              clearTimeout(timeout);
              video.removeEventListener('canplay', onCanPlay);
              loadingText.textContent = '视频已就绪，正在生成缩略图...';
              loadingProgress.style.width = '80%';
              videoReady = true;
              resolve();
            }
          };
          
          video.addEventListener('canplay', onCanPlay);
          video.addEventListener('error', () => {
            clearTimeout(timeout);
            reject(new Error('视频加载失败'));
          });
        });
      };
      
      // 生成视频缩略图（使用seek方式，Blob URL支持精确seek）
      const generateThumbnails = async () => {
        if(thumbnailsGenerated) return;
        if(!videoReady) return;
        
        const containerWidth = trackContainer.offsetWidth;
        const containerHeight = trackContainer.offsetHeight;
        canvas.width = containerWidth;
        canvas.height = containerHeight;
        
        const thumbnailCount = 10;
        const thumbnailWidth = containerWidth / thumbnailCount;
        const videoDuration = video.duration;
        
        console.log('=== 开始生成缩略图（Seek模式）===');
        console.log('Video duration:', videoDuration, 'seconds');
        
        // 绘制帧到canvas指定位置
        const drawFrameAt = (index) => {
          const aspectRatio = video.videoWidth / video.videoHeight || 16/9;
          const drawHeight = containerHeight;
          const drawWidth = drawHeight * aspectRatio;
          const offsetX = (thumbnailWidth - drawWidth) / 2;
          
          ctx.drawImage(video, 
            index * thumbnailWidth + Math.max(0, offsetX), 0, 
            drawWidth, drawHeight);
        };
        
        // 等待seek完成并绘制
        const seekAndDraw = (index, time) => {
          return new Promise((resolve) => {
            const onSeeked = () => {
              video.removeEventListener('seeked', onSeeked);
              drawFrameAt(index);
              console.log(`✓ 缩略图 ${index + 1}/${thumbnailCount}: seek到=${time.toFixed(2)}s, 实际=${video.currentTime.toFixed(2)}s`);
              resolve();
            };
            video.addEventListener('seeked', onSeeked);
            video.currentTime = time;
          });
        };
        
        video.pause();
        
        // 按顺序生成每一帧
        for(let i = 0; i < thumbnailCount; i++){
          const time = thumbnailCount > 1 ? (i / (thumbnailCount - 1)) * videoDuration : 0;
          
          const progress = 80 + (i / thumbnailCount) * 20;
          loadingProgress.style.width = `${progress}%`;
          loadingText.textContent = `生成缩略图 ${i + 1}/${thumbnailCount}...`;
          
          await seekAndDraw(i, time);
        }
        
        thumbnailsGenerated = true;
        video.currentTime = currentStart;
        
        // 隐藏加载提示，启用时间轴
        loadingOverlay.style.display = 'none';
        trackContainer.style.opacity = '1';
        trackContainer.style.pointerEvents = 'auto';
        
        console.log('=== 缩略图生成完成 ===');
      };
      
      // 更新UI显示
      const updateUI = (updateVideoTime = false) => {
        const trackWidth = trackContainer.offsetWidth;
        const durationBase = sourceDuration > 0 ? sourceDuration : (clip.duration || currentEnd);
        const startPercent = (currentStart / durationBase) * 100;
        const endPercent = (currentEnd / durationBase) * 100;
        
        startHandle.style.left = `calc(${startPercent}% - 8px)`;
        endHandle.style.left = `calc(${endPercent}% - 8px)`;
        selectedRange.style.left = `${startPercent}%`;
        selectedRange.style.width = `${endPercent - startPercent}%`;
        
        // 更新遮罩
        leftMask.style.width = `${startPercent}%`;
        rightMask.style.width = `${100 - endPercent}%`;
        
        startTimeDisplay.textContent = currentStart.toFixed(1);
        endTimeDisplay.textContent = currentEnd.toFixed(1);
        durationDisplay.textContent = (currentEnd - currentStart).toFixed(1);
        
        // 只在明确指定时才更新视频时间
        if(updateVideoTime && !isPlaying){
          video.currentTime = currentStart;
        }
      };
      
      // 初始化：预下载视频为Blob，然后生成缩略图
      (async () => {
        try {
          // 先下载视频为Blob，这样seek才能正常工作
          await preloadVideoAsBlob();
          await waitForVideoReady();
          if (Number.isFinite(video.duration) && video.duration > 0) {
            sourceDuration = Math.round(video.duration * 1000) / 1000;
            currentEnd = Math.min(currentEnd, sourceDuration);
          }
          updateUI();
          await generateThumbnails();
        } catch(error) {
          console.error('视频加载或缩略图生成失败:', error);
          loadingText.textContent = '加载失败: ' + error.message;
          loadingText.style.color = '#ef4444';
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_87e17ba54091") : "视频加载失败，请重试"), 'error');
        }
      })();
      
      // 拖动开始滑块
      startHandle.addEventListener('mousedown', (e) => {
        e.preventDefault();
        e.stopPropagation();
        isDraggingStart = true;
      });
      
      // 拖动结束滑块
      endHandle.addEventListener('mousedown', (e) => {
        e.preventDefault();
        e.stopPropagation();
        isDraggingEnd = true;
      });
      
      // 点击时间轴跳转并播放
      trackContainer.addEventListener('click', (e) => {
        if(isDraggingStart || isDraggingEnd) return;
        if(e.target === startHandle || e.target === endHandle) return;
        if(e.target.parentElement === startHandle || e.target.parentElement === endHandle) return;
        
        const rect = trackContainer.getBoundingClientRect();
        const x = e.clientX - rect.left;
        const percent = x / rect.width;
        const time = percent * sourceDuration;

        // 限制在剪辑范围内
        const targetTime = Math.max(currentStart, Math.min(time, currentEnd));
        video.currentTime = targetTime;
        
        // 自动播放
        if(!isPlaying){
          video.play();
          isPlaying = true;
          playBtn.textContent = '⏸ 暂停';
        }
      });
      
      // 鼠标移动事件
      const handleMouseMove = (e) => {
        if(!isDraggingStart && !isDraggingEnd) return;
        
        const rect = trackContainer.getBoundingClientRect();
        const x = Math.max(0, Math.min(e.clientX - rect.left, rect.width));
        const percent = x / rect.width;
        const time = percent * sourceDuration;

        if(isDraggingStart){
          currentStart = Math.max(0, Math.min(time, currentEnd - 0.1));
          // 拖动起点时更新视频画面到起点
          if(!isPlaying){
            video.currentTime = currentStart;
          }
        } else if(isDraggingEnd){
          currentEnd = Math.max(currentStart + 0.1, Math.min(time, sourceDuration));
          // 拖动终点时不更新视频画面
        }
        
        updateUI(false);
      };
      
      // 鼠标释放事件
      const handleMouseUp = () => {
        // 拖动结束，不自动播放，让用户手动点击播放按钮
        isDraggingStart = false;
        isDraggingEnd = false;
      };
      
      document.addEventListener('mousemove', handleMouseMove);
      document.addEventListener('mouseup', handleMouseUp);
      
      // 预览播放（Blob URL支持精确seek）
      playBtn.addEventListener('click', () => {
        if(isPlaying){
          video.pause();
          isPlaying = false;
          playBtn.textContent = '▶ 预览剪辑效果';
        } else {
          // 从起点开始播放
          video.currentTime = currentStart;
          video.play();
          isPlaying = true;
          playBtn.textContent = '⏸ 暂停';
          console.log(`开始播放: 起点=${currentStart.toFixed(2)}s, 终点=${currentEnd.toFixed(2)}s`);
        }
      });
      
      // 视频播放时检查是否到达终点
      video.addEventListener('timeupdate', () => {
        if(isPlaying && video.currentTime >= currentEnd){
          video.pause();
          // 保留在终点画面，不回到起点
          isPlaying = false;
          playBtn.textContent = '▶ 预览剪辑效果';
          console.log(`到达终点: ${video.currentTime.toFixed(2)}s >= ${currentEnd.toFixed(2)}s, 已暂停并保留在终点画面`);
        }
      });
      
      // 重置按钮
      resetBtn.addEventListener('click', () => {
        currentStart = 0;
        currentEnd = sourceDuration;
        updateUI();
      });
      
      // 关闭对话框
      const closeDialog = () => {
        document.removeEventListener('mousemove', handleMouseMove);
        document.removeEventListener('mouseup', handleMouseUp);
        video.pause();
        // 清理Blob URL，释放内存
        if(blobUrl){
          URL.revokeObjectURL(blobUrl);
          blobUrl = null;
        }
        dialog.classList.remove('show');
        setTimeout(() => dialog.remove(), 300);
      };
      
      // 取消按钮
      const cancelBtn = dialog.querySelector('#trimCancelBtn');
      if(cancelBtn){
        cancelBtn.addEventListener('click', closeDialog);
      }
      
      // 关闭按钮（右上角的×）
      dialog.querySelectorAll('.modal-close').forEach(btn => {
        btn.addEventListener('click', closeDialog);
      });
      
      // 确认剪切
      dialog.querySelector('#confirmTrim').addEventListener('click', () => {
        // 验证输入
        if(currentStart < 0 || currentStart >= sourceDuration){
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_1c198af4f559") : "开始时间无效"), 'error');
          return;
        }
        if(currentEnd <= currentStart || currentEnd > sourceDuration + 0.001){
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_00e6ddd789d0") : "结束时间必须大于开始时间且不超过视频时长"), 'error');
          return;
        }

        // 更新片段的剪切时间；sourceDuration 同时修正旧数据中被取整的源时长
        clip.duration = sourceDuration;
        clip.startTime = currentStart;
        clip.endTime = currentEnd;
        // v2 绝对定位：左端裁剪时整体位置右移（内容起点后移），右端裁剪位置不动
        if(typeof clip.start === 'number' && typeof origDialogStartTime === 'number'){
          clip.start = Math.max(0, clip.start + (currentStart - origDialogStartTime));
        }

        renderTimeline();
        showToast(typeof window !== 'undefined' && window.t ? window.t('timeline_trim_success') : (typeof window !== 'undefined' && window.t ? window.t("legacy_12366849caf8") : "剪切成功"), 'success');
        safeAutoSave()

        closeDialog();
      });
      
      // 点击背景关闭
      dialog.addEventListener('click', (e) => {
        if(e.target === dialog){
          closeDialog();
        }
      });
    }
    
    // 移动片段到指定位置（简化版本）
    function moveTimelineClipToPosition(clipId, targetOrder) {
      const clipIndex = state.timeline.clips.findIndex(c => c.id === clipId);
      if (clipIndex === -1) return;
      
      // 先按当前order排序
      state.timeline.clips.sort((a, b) => a.order - b.order);
      
      // 移除元素
      const [clip] = state.timeline.clips.splice(clipIndex, 1);
      
      // 确保targetOrder在有效范围内
      targetOrder = Math.max(0, Math.min(targetOrder, state.timeline.clips.length));
      
      // 插入到新位置
      state.timeline.clips.splice(targetOrder, 0, clip);
      
      // 重新分配order
      state.timeline.clips.forEach((c, index) => {
        c.order = index;
      });
      
      renderTimeline();
      safeAutoSave()
    }
    
    // Cookie工具函数
    function setCookie(name, value, days) {
      const expires = new Date();
      expires.setTime(expires.getTime() + days * 24 * 60 * 60 * 1000);
      document.cookie = `${name}=${encodeURIComponent(value)};expires=${expires.toUTCString()};path=/`;
    }
    
    function getCookie(name) {
      const nameEQ = name + "=";
      const ca = document.cookie.split(';');
      for(let i = 0; i < ca.length; i++) {
        let c = ca[i];
        while (c.charAt(0) === ' ') c = c.substring(1, c.length);
        if (c.indexOf(nameEQ) === 0) return decodeURIComponent(c.substring(nameEQ.length, c.length));
      }
      return null;
    }
    
    // 片段可能携带已失效的 blob: 临时地址（在上传完成前添加到时间轴所致），
    // blob: 地址只在浏览器会话内有效，服务端无法下载，导出时回退到所属节点的当前地址
    function isValidMediaUrl(u) {
      return typeof u === 'string'
        && (u.startsWith('http://') || u.startsWith('https://') || u.startsWith('/upload/'));
    }

    function resolveClipExportUrl(clip) {
      if (isValidMediaUrl(clip.url)) return clip.url;
      const node = (clip.nodeId !== undefined && clip.nodeId !== null)
        ? state.nodes.find(n => n.id === clip.nodeId)
        : null;
      if (node && isValidMediaUrl(node.data.url)) {
        console.warn('[时间轴导出] 片段地址已失效，回退节点当前地址:', clip.name, clip.url, '->', node.data.url);
        return node.data.url;
      }
      return clip.url;
    }

    // 收集时间轴导出用片段数据（草稿导出 / 素材包导出共用）。
    // v2：片段带 timeline_start（时间轴绝对位置）时，后端按"所见即所得"绝对布局生成草稿；
    // 兼容旧数据（无 start）仍按柱子+order 紧凑排布。
    function collectTimelineExportClips() {
      const sortByStartOrOrder = (a, b) => {
        const as = typeof a.start === 'number' ? a.start : (a.order || 0);
        const bs = typeof b.start === 'number' ? b.start : (b.order || 0);
        return as - bs;
      };
      const sortedClips = [...(state.timeline.clips || [])].sort(sortByStartOrOrder);
      const sortedAudioClips = [...(state.timeline.audioClips || [])].sort(sortByStartOrOrder);
      const toPayload = (clip) => {
        const payload = {
          url: resolveClipExportUrl(clip),
          name: clip.name,
          duration: clip.duration,
          startTime: clip.startTime || 0,
          endTime: clip.endTime || clip.duration,
          pillarId: clip.pillarId || null
        };
        if (typeof clip.start === 'number') payload.timeline_start = Math.max(0, clip.start);
        if (typeof clip.track === 'number') payload.track = clip.track;
        return payload;
      };
      return {
        videoClipsData: sortedClips.map(toPayload),
        audioClipsData: sortedAudioClips.map(toPayload)
      };
    }

    // 导出时间轴到剪影草稿
    function exportTimelineToDraft() {
      if (!state.timeline.clips || state.timeline.clips.length === 0) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_8ebdc53e684d") : "时间轴为空，无法导出"), 'error');
        return;
      }
      
      // 从cookie获取上次保存的路径
      const savedPath = getCookie('jianying_draft_path') || '';
      
      // 创建输入对话框
      const dialog = document.createElement('div');
      dialog.className = 'modal show';
      dialog.innerHTML = `
        <div class="modal-card" style="max-width: 700px; background: white;">
          <div class="modal-header" style="background: white; border-bottom: 1px solid #e5e7eb;">
            <div class="modal-title" style="color: #111827;">导出剪影草稿</div>
            <button class="modal-close" type="button" aria-label="关闭">×</button>
          </div>
          <div class="modal-body" style="padding: 20px; background: white;">
            <div style="margin-bottom: 20px;">
              <label style="display: block; margin-bottom: 8px; font-weight: 500; color: #111827;">剪影草稿路径前缀</label>
              <input type="text" id="draftPathInput" class="input" 
                     value="${escapeHtml(savedPath)}"
                     placeholder="例如: C:\\Users\\Administrator\\AppData\\Local\\JianyingPro\\User Data\\Projects\\com.lveditor.draft"
                     style="width: 100%; padding: 8px; border: 1px solid #d1d5db; border-radius: 4px; background: white; color: #111827;">
              <div style="margin-top: 8px; font-size: 12px; color: #6b7280;">
                提示: 请输入剪影草稿的完整路径前缀，草稿将以此作为路径。后续你只需要将草稿导入该路径后，就可以直接打开使用。
              </div>
            </div>
            
            <div style="display: flex; gap: 8px; justify-content: flex-end;">
              <button class="mini-btn btn-secondary" id="cancelExportBtn" type="button">取消</button>
              <button class="btn btn-primary" id="confirmExportBtn" type="button">开始导出</button>
            </div>
            <div style="margin-bottom: 20px;">
              <div style="font-weight: 500; margin-bottom: 12px; color: #111827;">如何获取剪影草稿路径：</div>
              <div style="margin-bottom: 12px;">
                <img src="http://ailive.perseids.cn/upload/assert/how_to_get_jianying_draft_path.jpg" 
                     alt="如何获取剪影草稿路径" 
                     style="width: 60%; border-radius: 8px; border: 1px solid #e5e7eb; cursor: pointer;"
                     onclick="window.open(this.src, '_blank')">
              </div>
              <div style="margin-bottom: 12px;">
                <img src="http://ailive.perseids.cn/upload/assert/where_is_jianying_draft_path.png" 
                     alt="剪影草稿路径位置" 
                     style="width: 60%; border-radius: 8px; border: 1px solid #e5e7eb; cursor: pointer;"
                     onclick="window.open(this.src, '_blank')">
              </div>
            </div>
            
          </div>
        </div>
      `;
      
      document.body.appendChild(dialog);
      
      const pathInput = dialog.querySelector('#draftPathInput');
      const confirmBtn = dialog.querySelector('#confirmExportBtn');
      const cancelBtn = dialog.querySelector('#cancelExportBtn');
      
      const closeDialog = () => {
        dialog.classList.remove('show');
        setTimeout(() => dialog.remove(), 300);
      };
      
      cancelBtn.addEventListener('click', closeDialog);
      dialog.querySelectorAll('.modal-close').forEach(btn => {
        btn.addEventListener('click', closeDialog);
      });
      
      confirmBtn.addEventListener('click', async () => {
        const draftPath = pathInput.value.trim();
        if (!draftPath) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_bb15dde2de71") : "请输入草稿路径"), 'error');
          return;
        }
        
        // 保存路径到cookie，有效期3个月（90天）
        setCookie('jianying_draft_path', draftPath, 90);
        
        closeDialog();
        
        // 片段地址解析与数据收集见 collectTimelineExportClips（草稿/素材包导出共用）
        const { videoClipsData, audioClipsData } = collectTimelineExportClips();
        
        // 准备柱子数据（用于处理不连续的视频）
        const pillarsData = state.timeline.pillars.map(pillar => ({
          id: pillar.id,
          scriptId: pillar.scriptId,
          shotNumber: pillar.shotNumber,
          defaultDuration: pillar.defaultDuration,
          videoClipIds: pillar.videoClipIds,
          audioClipIds: pillar.audioClipIds
        }));
        
        // 获取画布名称
        const workflowName = document.querySelector('.brand-title')?.textContent || '未命名画布';
        
        try {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_2fe98a7b9de8") : "正在导出草稿，请稍候..."), 'info');
          
          const response = await fetch('/api/export_timeline_draft', {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              'X-User-Id': localStorage.getItem('user_id') || '1'
            },
            body: JSON.stringify({
              draft_path: draftPath,
              video_clips: videoClipsData,
              audio_clips: audioClipsData,
              pillars: pillarsData,
              workflow_name: workflowName,
              ratio: state.ratio
            })
          });
          
          const result = await response.json();
          console.log('导出结果:', result);
          
          if (response.ok && result.success) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_491c635efe46") : "草稿导出成功，正在下载..."), 'success');
            
            // 自动触发下载
            if (result.download_url) {
              console.log('下载URL:', result.download_url);
              console.log('文件名:', result.zip_filename);

              // 验证下载URL协议，防止open redirect
              var downloadUrl = result.download_url;
              if (!/^https?:\/\//i.test(downloadUrl) && !downloadUrl.startsWith('/')) {
                console.error('Invalid download URL protocol:', downloadUrl);
                showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_51610b557d04") : "下载链接无效"), 'error');
                return;
              }
              // 使用window.location.href直接下载，更可靠
              window.location.href = downloadUrl;
              
              setTimeout(() => {
                showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_a7583c90c2ff") : "草稿已下载: ") + result.zip_filename, 'success');
              }, 1000);
            } else {
              console.warn('没有返回下载URL');
              showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_9466132470aa") : "草稿导出成功，但未返回下载链接"), 'warning');
            }
          } else {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_9e0304e479e9") : "导出失败: ") + (result.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误")), 'error');
          }
        } catch (error) {
          console.error('导出草稿失败:', error);
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_9e0304e479e9") : "导出失败: ") + error.message, 'error');
        }
      });
      
      dialog.addEventListener('click', (e) => {
        if (e.target === dialog) {
          closeDialog();
        }
      });
    }

    // 导出时间轴素材包 zip（对齐故事板「导出素材包」：原视频/音频素材 + manifest，
    // 服务端打包上传后返回 download_url）
    // 导出成品视频（服务端 ffmpeg 烧录）：异步 job + 轮询，见 /api/export_timeline_video
    function exportTimelineToVideo() {
      if (!state.timeline.clips || state.timeline.clips.length === 0) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_cded7e5c91e3") : "时间轴为空，无法导出视频"), 'error');
        return;
      }

      const workflowName = document.querySelector('.brand-title')?.textContent || '未命名画布';
      const total = getTimelineTotalDuration();
      const estMin = Math.max(1, Math.ceil(total / 60 * 2)); // 粗略估计：约 2 倍成片时长

      const dialog = document.createElement('div');
      dialog.className = 'modal show';
      dialog.innerHTML = `
        <div class="modal-card" style="max-width: 460px; background: white;">
          <div class="modal-header" style="background: white; border-bottom: 1px solid #e5e7eb;">
            <div class="modal-title" style="color: #111827;">导出成品视频</div>
          </div>
          <div class="modal-body" style="padding: 20px; background: white; color: #374151;">
            <div style="font-size: 13px; line-height: 1.7;">
              将按当前时间轴布局直接渲染出一个 mp4 成片（24fps）：<br>
              总时长约 <strong>${Math.floor(total / 60)}分${Math.round(total % 60)}秒</strong>，
              预计需要 <strong>${estMin} 分钟以内</strong>，可关闭本窗口稍后在时间轴继续查看进度。
            </div>
            <div id="ttExportVideoProgress" style="display:none; margin-top: 16px;">
              <div style="height: 8px; background: #e5e7eb; border-radius: 4px; overflow: hidden;">
                <div id="ttExportVideoBar" style="height: 100%; width: 0%; background: #3b82f6; transition: width .4s;"></div>
              </div>
              <div id="ttExportVideoStage" style="font-size: 12px; color: #6b7280; margin-top: 8px;">准备中...</div>
            </div>
            <div style="display: flex; gap: 8px; justify-content: flex-end; margin-top: 20px;">
              <button class="mini-btn btn-secondary" id="ttExportVideoCloseBtn" type="button">关闭</button>
              <button class="btn btn-primary" id="ttExportVideoStartBtn" type="button">开始导出</button>
            </div>
          </div>
        </div>
      `;
      document.body.appendChild(dialog);

      const closeDialog = () => { dialog.classList.remove('show'); setTimeout(() => dialog.remove(), 300); };

      const progressWrap = dialog.querySelector('#ttExportVideoProgress');
      const bar = dialog.querySelector('#ttExportVideoBar');
      const stageEl = dialog.querySelector('#ttExportVideoStage');
      const closeBtn = dialog.querySelector('#ttExportVideoCloseBtn');
      const startBtn = dialog.querySelector('#ttExportVideoStartBtn');
      closeBtn.addEventListener('click', closeDialog);

      const setProgress = (pct, stage) => {
        progressWrap.style.display = 'block';
        bar.style.width = pct + '%';
        stageEl.textContent = stage || '';
      };

      const pollJob = async (jobId) => {
        const timer = setInterval(async () => {
          let job = null;
          try {
            const res = await fetch(`/api/export_timeline_video/job/${jobId}`, {
              headers: { 'X-User-Id': localStorage.getItem('user_id') || '1' }
            });
            const data = await res.json();
            job = data.success ? data.job : null;
          } catch (e) { /* 网络抖动下一轮重试 */ }
          if (!job) return;

          const stageText = {
            pending: '排队中...', downloading: '下载素材中...', rendering: '视频渲染中（ffmpeg 烧录）...',
            uploading: '上传产物中...', completed: '完成', failed: '失败'
          }[job.status] || job.status;
          setProgress(job.progress || 0, stageText);

          if (job.status === 'completed') {
            clearInterval(timer);
            closeBtn.style.display = '';
            startBtn.style.display = 'none';
            setProgress(100, '完成');
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_3563639e13cd") : "视频导出成功，开始下载"), 'success');
            const url = job.download_url || '';
            if (/^https?:\/\//i.test(url) || url.startsWith('/')) {
              if (typeof window.downloadWithAuth === 'function') {
                window.downloadWithAuth(url, job.filename || 'timeline_video.mp4').catch(function (dlErr) {
                  console.error('成品视频下载失败:', dlErr);
                  showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_f91d64b1126c") : "成品视频下载失败: ") + (dlErr && dlErr.message ? dlErr.message : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误")), 'error');
                });
              } else {
                window.location.href = url;
              }
            } else {
              showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_51610b557d04") : "下载链接无效"), 'error');
            }
          } else if (job.status === 'failed') {
            clearInterval(timer);
            closeBtn.style.display = '';
            startBtn.style.display = '';
            startBtn.disabled = false;
            startBtn.textContent = '重试';
            setProgress(100, '失败：' + (job.error || '未知错误'));
          }
        }, 2000);
      };

      startBtn.addEventListener('click', async () => {
        startBtn.disabled = true;
        startBtn.textContent = '提交中...';
        const { videoClipsData, audioClipsData } = collectTimelineExportClips();
        try {
          const res = await fetch('/api/export_timeline_video', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-User-Id': localStorage.getItem('user_id') || '1' },
            body: JSON.stringify({
              video_clips: videoClipsData,
              audio_clips: audioClipsData,
              workflow_name: workflowName,
              ratio: state.ratio,
              request_origin: window.location.origin
            })
          });
          const data = await res.json();
          if (res.ok && data.success && data.job_id) {
            startBtn.style.display = 'none';
            closeBtn.style.display = '';
            setProgress(2, '已提交，等待处理...');
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_8ab98ec445dd") : "导出任务已提交"), 'success');
            pollJob(data.job_id);
          } else {
            throw new Error(data.error || '提交失败');
          }
        } catch (err) {
          console.error('[时间轴] 导出视频失败:', err);
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_86c2e5f98612") : "导出视频失败: ") + (err.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误")), 'error');
          startBtn.disabled = false;
          startBtn.textContent = '开始导出';
        }
      });
    }

    async function exportTimelineAssets() {
      if (!state.timeline.clips || state.timeline.clips.length === 0) {
        showToast(typeof window !== 'undefined' && window.t ? window.t('timeline_assets_empty') : (typeof window !== 'undefined' && window.t ? window.t("legacy_cc5ab8c13769") : "时间轴为空，无法导出素材包"), 'error');
        return;
      }

      const { videoClipsData, audioClipsData } = collectTimelineExportClips();
      const workflowName = document.querySelector('.brand-title')?.textContent || '未命名画布';

      try {
        showToast(typeof window !== 'undefined' && window.t ? window.t('timeline_assets_packing') : (typeof window !== 'undefined' && window.t ? window.t("legacy_4eb0ecb4a04c") : "正在打包素材，请稍候..."), 'info');

        const response = await fetch('/api/export_timeline_assets', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          },
          body: JSON.stringify({
            video_clips: videoClipsData,
            audio_clips: audioClipsData,
            workflow_name: workflowName,
            request_origin: window.location.origin
          })
        });

        const result = await response.json();

        if (response.ok && result.success) {
          if (!result.download_url) {
            showToast(typeof window !== 'undefined' && window.t ? window.t('timeline_assets_no_url') : (typeof window !== 'undefined' && window.t ? window.t("legacy_117b888f2323") : "素材包导出成功，但未返回下载链接"), 'warning');
            return;
          }

          // 验证下载URL协议，防止open redirect
          const downloadUrl = result.download_url;
          if (!/^https?:\/\//i.test(downloadUrl) && !downloadUrl.startsWith('/')) {
            console.error('Invalid download URL protocol:', downloadUrl);
            showToast(typeof window !== 'undefined' && window.t ? window.t('timeline_assets_invalid_url') : (typeof window !== 'undefined' && window.t ? window.t("legacy_51610b557d04") : "下载链接无效"), 'error');
            return;
          }

          showToast(typeof window !== 'undefined' && window.t ? window.t('timeline_assets_success') : (typeof window !== 'undefined' && window.t ? window.t("legacy_a2dc7e35d6de") : "素材包导出成功，已开始下载"), 'success');
          // downloadWithAuth 带 Authorization 走 /api/download 代理取附件，
          // 兼容本地 /upload 相对路径与 CDN 签名地址，且能指定下载文件名
          if (typeof window.downloadWithAuth === 'function') {
            window.downloadWithAuth(downloadUrl, result.filename || 'timeline_assets.zip').catch(function (dlErr) {
              console.error('素材包下载失败:', dlErr);
              showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_9484e84c8295") : "素材包下载失败: ") + (dlErr && dlErr.message ? dlErr.message : (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误")), 'error');
            });
          } else {
            window.location.href = downloadUrl;
          }
        } else {
          showToast((typeof window !== 'undefined' && window.t ? window.t('timeline_assets_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_bddea770c800") : "素材包导出失败")) + ': ' + (result.error || (typeof window !== 'undefined' && window.t ? window.t("legacy_13a46616e16f") : "未知错误")), 'error');
        }
      } catch (error) {
        console.error('导出素材包失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t('timeline_assets_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_bddea770c800") : "素材包导出失败")) + ': ' + error.message, 'error');
      }
    }
    
    // 绑定音频片段事件
    function bindAudioClipEvents() {
      const audioTrack = document.getElementById('audioTrack');
      if (!audioTrack) return;

      let draggedAudioClipId = null;

      audioTrack.querySelectorAll('.timeline-audio-clip').forEach(clipEl => {
        const clipId = Number(clipEl.dataset.audioClipId);

        clipEl.addEventListener('click', (e) => {
          if(e.target.classList.contains('audio-clip-remove-btn')) return;
          state.timeline.selectedAudioClipId = clipId;
          renderTimeline();
        });

        // 拖拽开始
        clipEl.addEventListener('dragstart', (e) => {
          draggedAudioClipId = clipId;
          e.dataTransfer.setData('text/plain', clipId);
          e.dataTransfer.effectAllowed = 'move';
          clipEl.classList.add('dragging');
        });

        // 拖拽结束
        clipEl.addEventListener('dragend', () => {
          clipEl.classList.remove('dragging');
          audioTrack.querySelectorAll('.timeline-audio-clip').forEach(el => {
            el.classList.remove('drop-target');
          });
          draggedAudioClipId = null;
        });

        // 拖拽悬停
        clipEl.addEventListener('dragover', (e) => {
          e.preventDefault();
          if (!draggedAudioClipId || draggedAudioClipId === clipId) return;

          if (!canMoveClipTo(draggedAudioClipId, clipId, 'audio')) {
            e.dataTransfer.dropEffect = 'none';
            clipEl.classList.remove('drop-target');
            return;
          }

          e.dataTransfer.dropEffect = 'move';

          if (e.shiftKey) {
            clipEl.classList.add('drop-target');
          } else {
            clipEl.classList.remove('drop-target');
          }
        });

        clipEl.addEventListener('dragleave', (e) => {
          if (!clipEl.contains(e.relatedTarget)) {
            clipEl.classList.remove('drop-target');
          }
        });

        // 拖拽放下（跨柱子移动音频片段）
        clipEl.addEventListener('drop', (e) => {
          e.preventDefault();
          e.stopPropagation();
          clipEl.classList.remove('drop-target');

          if (!draggedAudioClipId || draggedAudioClipId === clipId) return;

          if (!canMoveClipTo(draggedAudioClipId, clipId, 'audio')) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_ee4545bd20c4") : "无法移动到该位置"), 'warning');
            return;
          }

          const draggedClip = state.timeline.audioClips.find(c => c.id === draggedAudioClipId);
          const targetClip = state.timeline.audioClips.find(c => c.id === clipId);

          if (draggedClip && targetClip && draggedClip.pillarId !== targetClip.pillarId) {
            // 跨柱子移动
            const targetPillarClips = state.timeline.audioClips
              .filter(c => c.pillarId === targetClip.pillarId)
              .sort((a, b) => a.order - b.order);
            const targetOrderInPillar = targetPillarClips.findIndex(c => c.id === clipId);
            const insertBefore = e.clientX < (clipEl.getBoundingClientRect().left + clipEl.getBoundingClientRect().width / 2);
            const insertOrder = insertBefore ? targetOrderInPillar : targetOrderInPillar + 1;
            moveClipToPillar(draggedAudioClipId, targetClip.pillarId, 'audio', insertOrder);
          } else {
            // 同柱子内排序
            moveAudioClip(draggedAudioClipId, targetClip.order);
          }
        });

        const removeBtn = clipEl.querySelector('.audio-clip-remove-btn');
        if(removeBtn){
          removeBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            removeAudioFromTimeline(clipId);
          });
        }
      });
    }
    
    // ============ 音频时间轴功能 ============
    
    // 添加音频到时间轴
    function addAudioToTimeline(nodeId, dialogueIndex, audioUrl, audioName, duration) {
      if (!audioUrl) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_fe30016d00ab") : "音频URL无效"), 'error');
        return;
      }

      // v2 多轨布局：落在播放头处第一个空闲轨道
      migrateTimelineToV2();
      migrateTimelinePillarLayoutV5();

      // 尝试获取节点对应的柱子
      let pillar = getPillarForNode(nodeId);

      // 如果找不到柱子，尝试自动迁移历史数据
      if (!pillar) {
        const migrated = autoMigratePillars();

        if (migrated) {
          // 迁移成功后重新查找柱子
          pillar = getPillarForNode(nodeId);
          if (pillar) {
            showToast(typeof window !== 'undefined' && window.t ? window.t('timeline_auto_migrated') : (typeof window !== 'undefined' && window.t ? window.t("legacy_9f02b2bc2112") : "已自动迁移历史数据到新时间轴结构"), 'success');
          }
        }
      }

      // 如果还是找不到柱子，使用自由柱子（独立片段）
      if (!pillar) {
        pillar = getOrCreateFreePillar();
      }

      // 计算该片段在柱子内的order（基于柱子内已有片段数量）
      const pillarClipCount = pillar.audioClipIds.length;

      // v2：从播放头开始找空闲轨道位置
      const audioDur = duration || 5;
      const pillarStart = pillar ? computePillarLayout().starts.get(pillar.id) : undefined;
      const desiredStart = Number.isFinite(pillarStart)
        ? pillarStart
        : (state.timeline.playhead || 0);
      const placement = resolveClipPlacement(desiredStart, audioDur, 'audio');

      const clip = {
        id: state.timeline.nextAudioClipId++,
        nodeId: nodeId,
        dialogueIndex: dialogueIndex,
        url: audioUrl,
        name: audioName || '音频',
        duration: audioDur,
        startTime: 0,
        endTime: audioDur,
        order: pillarClipCount, // 在柱子内的顺序
        pillarId: pillar.id,    // 所属柱子ID
        start: placement.start, // v2 时间轴绝对位置（秒）
        track: placement.track, // v2 轨号
      };

      state.timeline.audioClips.push(clip);
      addClipToPillar(pillar, clip.id, 'audio');
      reflowClipsToPillarLayout(computePillarLayout());

      renderTimeline();
      if (!state.timeline.visible) flashExpandButton();
      const isFree = pillar.id === '__free__';
      const audioToastMsg = isFree
        ? (typeof window !== 'undefined' && window.t ? window.t('timeline_audio_added_free') : '已添加音频到时间轴 - 独立片段')
        : (typeof window !== 'undefined' && window.t ? window.t('timeline_audio_added', { shot: pillar.shotNumber }) : `已添加音频到时间轴 - 镜头${pillar.shotNumber}`);
      showToast(audioToastMsg, 'success');
      safeAutoSave()
    }
    
    // 从时间轴移除音频片段（仅删引用，不进垃圾桶——垃圾桶只存画布删除的节点）
    function removeAudioFromTimeline(clipId) {
      // 从柱子中移除
      removeClipFromPillar(clipId, 'audio');

      state.timeline.audioClips = state.timeline.audioClips.filter(c => c.id !== clipId);
      state.timeline.audioClips.forEach((c, i) => c.order = i);
      cleanupFreePillarIfEmpty();
      renderTimeline();
      showToast(typeof window !== 'undefined' && window.t ? window.t('timeline_audio_removed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_39079a526c66") : "已从时间轴移除音频"), 'success');
      safeAutoSave()
    }
    
    // 移动音频片段（拖拽排序）
    function moveAudioClip(clipId, newOrder) {
      const clip = state.timeline.audioClips.find(c => c.id === clipId);
      if (!clip) return;
      
      const oldOrder = clip.order;
      if (oldOrder === newOrder) return;
      
      state.timeline.audioClips.forEach(c => {
        if (c.id === clipId) {
          c.order = newOrder;
        } else if (oldOrder < newOrder && c.order > oldOrder && c.order <= newOrder) {
          c.order--;
        } else if (oldOrder > newOrder && c.order >= newOrder && c.order < oldOrder) {
          c.order++;
        }
      });
      
      state.timeline.audioClips.sort((a, b) => a.order - b.order);
      renderTimeline();
      safeAutoSave()
    }
    
    // 获取音频时长
    function getAudioDuration(url) {
      return new Promise((resolve, reject) => {
        const audio = document.createElement('audio');
        audio.preload = 'metadata';
        
        audio.addEventListener('loadedmetadata', () => {
          if (audio.duration && isFinite(audio.duration)) {
            resolve(Math.round(audio.duration * 1000) / 1000);
          } else {
            reject(new Error('Invalid duration'));
          }
          audio.src = '';
        }, { once: true });
        
        audio.addEventListener('error', () => {
          reject(new Error('Failed to load audio'));
        }, { once: true });
        
        audio.src = proxyDownloadUrl(url);
      });
    }
    
    // ============ 音频时间轴功能结束 ============
    
    // ============ 时间轴功能结束 ============
