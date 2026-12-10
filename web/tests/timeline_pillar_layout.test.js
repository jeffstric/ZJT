/**
 * 分镜柱布局：空柱占位、按镜号计算时间槽、历史乱序片段归位，
 * 以及点击色带时的节点查找兼容性。
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const timelineSource = fs.readFileSync(path.join(root, 'web/js/timeline.js'), 'utf8');
const tracksSource = fs.readFileSync(path.join(root, 'web/js/timeline_tracks.js'), 'utf8');

const slice = (source, startMark, endMark) => {
  const start = source.indexOf(startMark);
  const end = source.indexOf(endMark, start);
  if (start < 0 || end < 0) throw new Error(`slice not found: ${startMark}`);
  return source.slice(start, end);
};

const visualDurationSrc = slice(
  timelineSource,
  'function clipVisualDuration',
  '// 全时间轴总时长',
);
const layoutSrc = slice(
  timelineSource,
  '// 柱子排序：自由柱最前',
  'function getPillarForNode(nodeId)',
);
const resolverSrc = slice(
  timelineSource,
  'function resolveShotGroupPillarScriptId',
  'function autoMigratePillars()',
);
const shotLookupSrc = slice(
  timelineSource,
  '// 根据柱子信息查找对应的分镜节点。',
  'function focusShotPromptNode',
);
const rippleSrc = slice(
  timelineSource,
  'function placeDraggedClipWithRipple',
  '// 在 [startSec, startSec+dur) 区间寻找第一个空闲轨道',
);
const durationHelperSrc = slice(
  timelineSource,
  'function isClipEndUntrimmed',
  'let untrimmedDurationRefreshPromise',
);

const makeTimelineFns = (state) => {
  const factory = new Function(
    'state',
    `${visualDurationSrc}\n${layoutSrc}\n
     return { computePillarLayout, reflowClipsToPillarLayout, migrateTimelinePillarLayoutV5 };`,
  );
  return factory(state);
};

const makeLookupFns = (state) => {
  const factory = new Function(
    'state',
    `${resolverSrc}\n${shotLookupSrc}\n
     return { getShotFrameNodeForPillar };`,
  );
  return factory(state);
};

const makeRippleFns = (state) => {
  const factory = new Function(
    'state',
    `${visualDurationSrc}\n${rippleSrc}\n
     return { placeDraggedClipWithRipple };`,
  );
  return factory(state);
};

const makeDurationFns = () => {
  const factory = new Function(
    `${durationHelperSrc}\n
     return { isClipEndUntrimmed, applyProbedMediaDuration };`,
  );
  return factory();
};

const makePillars = (count) => Array.from({ length: count }, (_, i) => {
  const shotNumber = i + 1;
  return {
    id: `1_${shotNumber}`,
    scriptId: 1,
    shotNumber,
    defaultDuration: 5,
    videoClipIds: [],
    audioClipIds: [],
  };
});

const makeState = (pillars) => ({
  nodes: [],
  connections: [],
  timeline: {
    version: 2,
    pillars,
    clips: [],
    audioClips: [],
  },
});

describe('computePillarLayout：空分镜保留时间槽', () => {
  it('每个空柱按 defaultDuration 连续累加', () => {
    const state = makeState(makePillars(4));
    const { computePillarLayout } = makeTimelineFns(state);
    const layout = computePillarLayout();
    expect(layout.entries.map(e => e.shotNumber)).toEqual([1, 2, 3, 4]);
    expect(layout.entries.map(e => e.start)).toEqual([0, 5, 10, 15]);
    expect(layout.total).toBe(20);
  });

  it('后生成的第 8 镜先加入，v3 迁移仍回到第 8 镜槽位', () => {
    const pillars = makePillars(8);
    const state = makeState(pillars);
    state.timeline.clips = [
      { id: 80, pillarId: '1_8', order: 0, track: 0, start: 0, duration: 4, startTime: 0, endTime: 4 },
      { id: 30, pillarId: '1_3', order: 0, track: 0, start: 4, duration: 4, startTime: 0, endTime: 4 },
    ];
    pillars[7].videoClipIds = [80];
    pillars[2].videoClipIds = [30];

    const fns = makeTimelineFns(state);
    const before = fns.computePillarLayout();
    expect(before.starts.get('1_3')).toBe(10);
    expect(before.starts.get('1_8')).toBe(34);

    expect(fns.migrateTimelinePillarLayoutV5()).toBe(true);
    const byId = new Map(state.timeline.clips.map(c => [c.id, c]));
    expect(byId.get(30).start).toBe(10);
    expect(byId.get(80).start).toBe(34);
    expect(state.timeline.version).toBe(5);
    expect(fns.migrateTimelinePillarLayoutV5()).toBe(false);
  });

  it('有视频后柱宽按真实时长收紧，后续分镜起点同步前移', () => {
    const pillars = makePillars(2);
    const state = makeState(pillars);
    state.timeline.clips = [{
      id: 10, pillarId: '1_1', order: 0, track: 0,
      start: 0, duration: 4.5, startTime: 0, endTime: 4.5,
    }];
    pillars[0].videoClipIds = [10];
    const { computePillarLayout } = makeTimelineFns(state);
    const layout = computePillarLayout();
    expect(layout.entries[0].duration).toBe(4.5);
    expect(layout.starts.get('1_2')).toBe(4.5);
  });
});

describe('ttComputePillarBands：空柱也渲染', () => {
  it('无任何片段时仍返回全部分镜色带', () => {
    const state = makeState(makePillars(3));
    const { computePillarLayout } = makeTimelineFns(state);
    const bandSrc = slice(tracksSource, 'function ttComputePillarBands', 'function ttRenderClip');
    const factory = new Function(
      'state', 'computePillarLayout', 'ttT',
      `${bandSrc}\nreturn { ttComputePillarBands };`,
    );
    const { ttComputePillarBands } = factory(
      state,
      computePillarLayout,
      (_key, fallback) => fallback,
    );
    const bands = ttComputePillarBands();
    expect(bands).toHaveLength(3);
    expect(bands.map(b => [b.shotNumber, b.start, b.end])).toEqual([
      [1, 0, 5],
      [2, 5, 10],
      [3, 10, 15],
    ]);
  });
});

describe('getShotFrameNodeForPillar：兼容无剧本与 scriptNodeId', () => {
  const canvas = (scriptNodeId) => ({
    nodes: [
      ...(scriptNodeId ? [{ id: scriptNodeId, type: 'script', data: {} }] : []),
      {
        id: 10,
        type: 'shot_group',
        data: scriptNodeId ? { scriptNodeId } : { shots: [] },
      },
      {
        id: 11,
        type: 'shot_frame',
        data: { shotJson: { shot_number: 2 } },
      },
    ],
    connections: [{ from: 10, to: 11 }],
  });

  it('无剧本节点时使用分镜组 id 作为 scriptId', () => {
    const state = canvas(null);
    const { getShotFrameNodeForPillar } = makeLookupFns(state);
    expect(getShotFrameNodeForPillar(10, 2)?.id).toBe(11);
    expect(getShotFrameNodeForPillar(99, 2)).toBeUndefined();
  });

  it('优先使用 shotGroup.data.scriptNodeId 定位剧本 id', () => {
    const state = canvas(1);
    const { getShotFrameNodeForPillar } = makeLookupFns(state);
    expect(getShotFrameNodeForPillar(1, 2)?.id).toBe(11);
  });
});

describe('placeDraggedClipWithRipple：允许向左插入', () => {
  const packedState = () => {
    const clips = [
      { id: 1, pillarId: '1_1', track: 0, start: 0, duration: 5, startTime: 0, endTime: 5, order: 0 },
      { id: 2, pillarId: '1_2', track: 0, start: 5, duration: 5, startTime: 0, endTime: 5, order: 0 },
      { id: 3, pillarId: '1_3', track: 0, start: 10, duration: 5, startTime: 0, endTime: 5, order: 0 },
    ];
    return { timeline: { clips, audioClips: [] } };
  };

  it('把第 3 镜拖到第 1 镜左侧：允许越过并整体顺延', () => {
    const state = packedState();
    const { placeDraggedClipWithRipple } = makeRippleFns(state);
    const dragged = state.timeline.clips.find(c => c.id === 3);
    const start = placeDraggedClipWithRipple(dragged, 1, 'video', 0);
    expect(start).toBe(1);
    expect(dragged.start).toBe(1);
    expect(state.timeline.clips.find(c => c.id === 1).start).toBe(6);
    expect(state.timeline.clips.find(c => c.id === 2).start).toBe(11);
  });

  it('落在无重叠空隙时保持原落点，不顺延其它片段', () => {
    const state = packedState();
    const { placeDraggedClipWithRipple } = makeRippleFns(state);
    const dragged = state.timeline.clips.find(c => c.id === 3);
    dragged.start = 20;
    const start = placeDraggedClipWithRipple(dragged, 20, 'video', 0);
    expect(start).toBe(20);
    expect(state.timeline.clips.find(c => c.id === 1).start).toBe(0);
    expect(state.timeline.clips.find(c => c.id === 2).start).toBe(5);
  });
});

describe('applyProbedMediaDuration：只恢复未手动剪短的右端', () => {
  it('旧整数 endTime 小于真实时长时延长', () => {
    const { applyProbedMediaDuration } = makeDurationFns();
    const clip = { duration: 5, endTime: 5, startTime: 0 };
    expect(applyProbedMediaDuration(clip, 7.42)).toBe(true);
    expect(clip.duration).toBe(7.42);
    expect(clip.endTime).toBe(7.42);
  });

  it('用户手动剪短过的片段保持不变', () => {
    const { applyProbedMediaDuration } = makeDurationFns();
    const clip = { duration: 8, endTime: 3.2, startTime: 0 };
    expect(applyProbedMediaDuration(clip, 8)).toBe(false);
    expect(clip.endTime).toBe(3.2);
  });

  it('探测时长更短时不自动缩短，避免改变既有节奏', () => {
    const { applyProbedMediaDuration } = makeDurationFns();
    const clip = { duration: 8, endTime: 8, startTime: 0 };
    expect(applyProbedMediaDuration(clip, 4.5)).toBe(false);
    expect(clip.endTime).toBe(8);
  });
});
