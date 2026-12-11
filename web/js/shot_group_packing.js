/**
 * 视频工作流：按宫格容量整理幕（shot_group）。
 *
 * LLM 原本优先按场景/幕边界分组，容易出现一幕只有一两个镜头。画布在物化
 * 幕节点之前调用本模块，按镜头原顺序重新分块，让每幕尽量接近所选宫格的
 * 最大格数。仅用于视频工作流画布，不影响故事板发布链路。
 */
(function (global) {
  'use strict';

  const DEFAULT_MAX_GROUP_DURATION = 15;
  const DURATION_EPSILON = 1e-6;

  function normalizeCapacity(value) {
    const capacity = Math.floor(Number(value));
    return Number.isFinite(capacity) && capacity > 0 ? capacity : null;
  }

  function normalizeDurationLimit(value) {
    if (value === null || value === undefined || value === '') return DEFAULT_MAX_GROUP_DURATION;
    const seconds = Number(value);
    return Number.isFinite(seconds) && seconds > 0 ? seconds : DEFAULT_MAX_GROUP_DURATION;
  }

  function shotDuration(shot) {
    const seconds = Number(shot && shot.duration);
    return Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
  }

  function groupName(group, fallback) {
    return group.group_name || group.groupName || group.group_id || fallback;
  }

  /**
   * 将幕中的镜头按顺序重新分块，每幕最多 capacity 个镜头。
   * 返回原数组表示无需调整；发生合并/拆分时返回新数组，不修改原对象。
   */
  function packShotGroupsByGrid(shotGroups, capacityValue, maxDurationValue) {
    const capacity = normalizeCapacity(capacityValue);
    const maxDuration = normalizeDurationLimit(maxDurationValue);
    if (!Array.isArray(shotGroups) || !capacity) return shotGroups;

    const entries = [];
    shotGroups.forEach((group, groupIndex) => {
      const shots = group && Array.isArray(group.shots) ? group.shots : [];
      shots.forEach((shot) => {
        entries.push({ group, groupIndex, shot });
      });
    });
    if (entries.length === 0) return shotGroups;

    const chunks = [];
    let currentChunk = [];
    let currentDuration = 0;
    entries.forEach((entry) => {
      const duration = shotDuration(entry.shot);
      const exceedsDuration = currentDuration + duration > maxDuration + DURATION_EPSILON;
      if (currentChunk.length > 0 && (
        currentChunk.length >= capacity || exceedsDuration
      )) {
        chunks.push(currentChunk);
        currentChunk = [];
        currentDuration = 0;
      }
      // 空组遇到单个超长镜头仍保留它：无法通过拆幕拆分一个镜头。
      currentChunk.push(entry);
      currentDuration += duration;
    });
    if (currentChunk.length > 0) chunks.push(currentChunk);

    // 原分组已经是目标分块时保留对象与 group_id，避免无意义的重编号。
    const alreadyPacked = chunks.length === shotGroups.length && chunks.every((chunk, index) => {
      const originalGroup = shotGroups[index];
      const originalShots = originalGroup && Array.isArray(originalGroup.shots)
        ? originalGroup.shots
        : [];
      return chunk.length === originalShots.length && chunk.every((entry, shotIndex) => (
        entry.group === originalGroup && entry.shot === originalShots[shotIndex]
      ));
    });
    if (alreadyPacked) return shotGroups;

    const sourcePartIndexes = new Map();
    chunks.forEach((chunk, chunkIndex) => {
      const seen = new Set();
      chunk.forEach((entry) => {
        if (seen.has(entry.groupIndex)) return;
        seen.add(entry.groupIndex);
        if (!sourcePartIndexes.has(entry.groupIndex)) {
          sourcePartIndexes.set(entry.groupIndex, []);
        }
        sourcePartIndexes.get(entry.groupIndex).push(chunkIndex + 1);
      });
    });

    return chunks.map((chunk, index) => {
      const firstEntry = chunk[0];
      const baseGroup = firstEntry.group;
      const sourceIndexes = [];
      const seenSources = new Set();
      chunk.forEach((entry) => {
        if (seenSources.has(entry.groupIndex)) return;
        seenSources.add(entry.groupIndex);
        sourceIndexes.push(entry.groupIndex);
      });

      const fallbackName = `分镜组${index + 1}`;
      let name = groupName(baseGroup, fallbackName);
      if (sourceIndexes.length > 1) {
        name = `${name} 等${sourceIndexes.length}段`;
      } else {
        const sourceIndex = firstEntry.groupIndex;
        const partIndexes = sourcePartIndexes.get(sourceIndex) || [];
        const partTotal = partIndexes.length;
        if (partTotal > 1) {
          const partIndex = partIndexes.indexOf(index + 1) + 1;
          name = `${name} - 片段${partIndex}/${partTotal}`;
        }
      }

      const groupId = `grp_${String(index + 1).padStart(3, '0')}`;
      return {
        ...baseGroup,
        group_id: groupId,
        groupId,
        group_name: name,
        groupName: name,
        shots: chunk.map((entry) => entry.shot),
      };
    });
  }

  /** 同步更新 metadata 中的幕数；其他剧本解析字段保持不变。 */
  function packParsedDataByGrid(parsedData, capacity, maxGroupDuration) {
    if (!parsedData || typeof parsedData !== 'object') return parsedData;
    const shotGroups = Array.isArray(parsedData.shot_groups) ? parsedData.shot_groups : [];
    const packedGroups = packShotGroupsByGrid(shotGroups, capacity, maxGroupDuration);
    if (packedGroups === shotGroups) return parsedData;

    const oldMetadata = parsedData.metadata && typeof parsedData.metadata === 'object'
      ? parsedData.metadata
      : {};
    return {
      ...parsedData,
      shot_groups: packedGroups,
      metadata: {
        ...oldMetadata,
        total_shot_groups: packedGroups.length,
      },
    };
  }

  const api = { packShotGroupsByGrid, packParsedDataByGrid, normalizeCapacity };
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
  global.ShotGroupPacking = api;
})(typeof globalThis !== 'undefined' ? globalThis : window);
