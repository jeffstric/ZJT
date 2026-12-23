/**
 * 导演台场景环境修复（2026-12-17「再次打开导演台没有场景建模」防复发）测试。
 *
 * 根因：GLB 绑定场景的房间环境唯一由序列首镜 three_scene_code 的 loadEnv 承载；
 * 拆分 LLM 漏写（段首写成纯增量）时导演台重放 environment=null。服务端已在
 * 转换/同步/补建边界确定性注入 loadEnv（ensure_glb_load_env），前端
 * repairLinkedDirectorStageEnvironment 负责修复存量画布：代码补来后重放补
 * environment（只补环境，保留用户在导演台的摆位/机位/时间轴编辑）。
 *
 * 行为部分：jsdom 加载 director_stage_from_storyboard.js +
 * storyboard_asset_sync.js，验证修复函数的判定口径（已有效不覆盖/无 GLB 环境
 * 不补/断链安全）、「转画布」同步链 applyPayload → syncFrame → 修复 → toast，
 * 以及「打开导演台」入口先修复再 open。
 * 接线部分：源码断言（打开入口的修复调用、同步包的聚合与 toast）。
 */

import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it, beforeAll, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (p) => fs.readFileSync(path.join(root, p), 'utf8');

const fromSbSrc = readSource('web/js/director_stage_from_storyboard.js');
const syncSrc = readSource('web/js/storyboard_asset_sync.js');

const GLB = 'http://localhost:13018/upload/scene/glb/scene_glb_609140b3b3f84d0d9b06d3549a11b12d.glb';
// 段首镜代码：修复后（服务端注入 loadEnv）与修复前（LLM 漏写）两种形态
const CODE_WITH_ENV =
  "startScene('403室');\n" +
  `loadEnv('${GLB}');\n` +
  "makeActor('苏敏', 0.85, 0.3, {facing: -90});\n" +
  'setCamera(0, 1.45, -1, 0.8, 0.8, 0.3, 40);';
const CODE_WITHOUT_ENV =
  "makeActor('苏敏', 0.85, 0.3, {facing: -90});\n" +
  'setCamera(0, 1.45, -1, 0.8, 0.8, 0.3, 40);';

function makeFrame(code, opts = {}) {
  return {
    id: 'f1', type: 'shot_frame', title: '分镜3', x: 0, y: 0,
    data: {
      directorStageNodeId: opts.linkedId === undefined ? 'd1' : opts.linkedId,
      shotJson: {
        shot_id: opts.shotId || 's003',
        shot_number: opts.shotNumber || 3,
        sb_scene_id: opts.sbSceneId,
        three_scene_code: code,
        three_scene_seq_start: opts.seqStart !== false,
      },
    },
  };
}

function makeDirector(environment, extra = {}) {
  return {
    id: 'd1', type: 'director_stage', x: 400, y: 0,
    data: {
      directorData: {
        version: 2,
        environment,
        puppets: extra.puppets || [{ name: '苏敏', x: 0.85, z: 0.3, facing: -90 }],
        cameras: [{ eye: [0, 1.45, -1], target: [0.8, 0.8, 0.3], fov: 40 }],
        timeline: extra.timeline || [],
      },
    },
  };
}

function resetCanvas(frame, director) {
  window.state = {
    ratio: '16:9',
    nodes: [frame, director],
    connections: [],
    firstFrameConnections: [],
    nextNodeId: 100,
    nextConnId: 100,
  };
  return window.state;
}

describe('repairLinkedDirectorStageEnvironment：存量导演台环境修复（行为）', () => {
  beforeAll(() => {
    window.eval(fromSbSrc);
  });

  it('代码已带 loadEnv 而环境快照为空 → 重放补 environment，摆位/机位保留', () => {
    const frame = makeFrame(CODE_WITH_ENV);
    const director = makeDirector(null);
    const puppetsBefore = director.data.directorData.puppets;
    const camerasBefore = director.data.directorData.cameras;
    resetCanvas(frame, director);

    expect(window.repairLinkedDirectorStageEnvironment('f1')).toBe(true);
    expect(director.data.directorData.environment).toEqual({ type: 'glb', name: GLB, yaw: 0 });
    // 只补环境：用户在导演台的摆位/机位编辑原样保留
    expect(director.data.directorData.puppets).toBe(puppetsBefore);
    expect(director.data.directorData.cameras).toBe(camerasBefore);
  });

  it('环境已有效（GLB name / 全景 url）→ 不覆盖返回 false', () => {
    const glbFrame = makeFrame(CODE_WITH_ENV);
    const glbDirector = makeDirector({ type: 'glb', name: '旧环境名', yaw: 30 });
    resetCanvas(glbFrame, glbDirector);
    expect(window.repairLinkedDirectorStageEnvironment('f1')).toBe(false);
    expect(glbDirector.data.directorData.environment).toEqual({ type: 'glb', name: '旧环境名', yaw: 30 });

    const panoFrame = makeFrame(CODE_WITH_ENV);
    const panoDirector = makeDirector({ url: '/assets/pano.jpg' });
    resetCanvas(panoFrame, panoDirector);
    expect(window.repairLinkedDirectorStageEnvironment('f1')).toBe(false);
    expect(panoDirector.data.directorData.environment).toEqual({ url: '/assets/pano.jpg' });
  });

  it('代码无 loadEnv（重放无环境记录）→ 不补返回 false', () => {
    const frame = makeFrame(CODE_WITHOUT_ENV);
    const director = makeDirector(null);
    resetCanvas(frame, director);
    expect(window.repairLinkedDirectorStageEnvironment('f1')).toBe(false);
    expect(director.data.directorData.environment).toBeNull();
  });

  it('断链安全：无关联/帧不存在/类型不符/无 directorData → false 不抛错', () => {
    // 无关联导演台
    resetCanvas(makeFrame(CODE_WITH_ENV, { linkedId: null }), makeDirector(null));
    expect(window.repairLinkedDirectorStageEnvironment('f1')).toBe(false);
    // 帧不存在
    resetCanvas(makeFrame(CODE_WITH_ENV), makeDirector(null));
    expect(window.repairLinkedDirectorStageEnvironment('nope')).toBe(false);
    // 关联节点类型不符
    const badType = makeDirector(null);
    badType.type = 'image';
    resetCanvas(makeFrame(CODE_WITH_ENV), badType);
    expect(window.repairLinkedDirectorStageEnvironment('f1')).toBe(false);
    // 导演台节点无 directorData
    const noData = makeDirector(null);
    noData.data.directorData = null;
    resetCanvas(makeFrame(CODE_WITH_ENV), noData);
    expect(window.repairLinkedDirectorStageEnvironment('f1')).toBe(false);
  });

  it('打开导演台入口：先修复环境再 open 关联节点', () => {
    const frame = makeFrame(CODE_WITH_ENV);
    const director = makeDirector(null);
    resetCanvas(frame, director);
    const opened = [];
    window.DirectorStageEditor = { open: (id) => opened.push(id) };

    window.openDirectorStageFromShotFrame('f1');

    expect(opened).toEqual(['d1']);
    expect(director.data.directorData.environment).toEqual({ type: 'glb', name: GLB, yaw: 0 });
    delete window.DirectorStageEditor;
  });
});

describe('「转画布」同步链：applyPayload 触发导演台环境修复（行为）', () => {
  beforeAll(() => {
    window.eval(fromSbSrc);
    window.eval(syncSrc);
  });

  function syncCtx() {
    return {
      state: null, // resetCanvas 后注入
      createImageNodeWithData: vi.fn(),
      createVideoNodeWithData: vi.fn(),
      renderAllConnections: vi.fn(),
      renderMinimap: vi.fn(),
      safeAutoSave: vi.fn(),
      showToast: vi.fn(),
    };
  }

  it('同步包带注入后的 loadEnv 代码 → shotJson 更新 + 导演台环境补上 + toast', () => {
    // 画布存量：修复前形态（无 loadEnv 代码 + 空环境快照）
    const frame = makeFrame(CODE_WITHOUT_ENV, { shotId: 's003', sbSceneId: 41 });
    const director = makeDirector(null);
    const st = resetCanvas(frame, director);
    const ctx = syncCtx();
    ctx.state = st;

    const { applyPayload } = window.StoryboardAssetSync._internals;
    const res = applyPayload({
      scenes: [{
        source_shot_key: 's003',
        sb_scene_id: 41,
        three_scene_code: CODE_WITH_ENV,
        three_scene_seq_start: true,
        match_texts: [],
      }],
    }, ctx);

    expect(res.spatialFrames).toBe(1);
    expect(res.spatialRepaired).toBe(1);
    expect(res.changed).toBe(true);
    // shotJson 写入服务端注入后的代码
    expect(frame.data.shotJson.three_scene_code).toBe(CODE_WITH_ENV);
    // 导演台环境补上（重放走更新后的 shotJson）
    expect(director.data.directorData.environment).toEqual({ type: 'glb', name: GLB, yaw: 0 });
    // 渲染 + 保存 + toast 提示修复数量
    expect(ctx.renderAllConnections).toHaveBeenCalled();
    expect(ctx.safeAutoSave).toHaveBeenCalled();
    const toastMsgs = ctx.showToast.mock.calls.map((c) => String(c[0]));
    expect(toastMsgs.some((m) => m.includes('1 个导演台已补场景环境'))).toBe(true);
  });

  it('同步的代码仍无 loadEnv → 不修复（environment 保持 null）', () => {
    const frame = makeFrame('moveActor("苏敏", 0.5, 0.5);\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);',
      { shotId: 's003', sbSceneId: 41 });
    const director = makeDirector(null);
    const st = resetCanvas(frame, director);
    const ctx = syncCtx();
    ctx.state = st;

    const { applyPayload } = window.StoryboardAssetSync._internals;
    const res = applyPayload({
      scenes: [{
        source_shot_key: 's003',
        sb_scene_id: 41,
        three_scene_code: "moveActor('苏敏', 0.6, 0.4);\nsetCamera(0, 1.5, 3, 0, 1, 0, 45);",
        three_scene_seq_start: true,
        match_texts: [],
      }],
    }, ctx);

    expect(res.spatialFrames).toBe(1);
    expect(res.spatialRepaired).toBe(0);
    expect(director.data.directorData.environment).toBeNull();
  });

  it('不同源分镜帧（sb_scene_id 失配）→ 3D 与修复都跳过', () => {
    const frame = makeFrame(CODE_WITHOUT_ENV, { shotId: 's003', sbSceneId: 41 });
    const director = makeDirector(null);
    const st = resetCanvas(frame, director);
    const ctx = syncCtx();
    ctx.state = st;

    const { applyPayload } = window.StoryboardAssetSync._internals;
    const res = applyPayload({
      scenes: [{
        source_shot_key: 's003',
        sb_scene_id: 999, // 另一套拆分产物
        three_scene_code: CODE_WITH_ENV,
        three_scene_seq_start: true,
        match_texts: [],
      }],
    }, ctx);

    expect(res.spatialFrames).toBe(0);
    expect(res.spatialSkipped).toBe(1);
    expect(res.spatialRepaired).toBe(0);
    expect(frame.data.shotJson.three_scene_code).toBe(CODE_WITHOUT_ENV);
    expect(director.data.directorData.environment).toBeNull();
  });
});

describe('接线：源码断言', () => {
  it('打开导演台入口先修复再 open（存量空环境画布）', () => {
    const idx = fromSbSrc.indexOf('window.openDirectorStageFromShotFrame = function');
    expect(idx).toBeGreaterThan(-1);
    const block = fromSbSrc.slice(idx, idx + 900);
    const repairAt = block.indexOf('window.repairLinkedDirectorStageEnvironment(frameNodeId);');
    const openAt = block.indexOf('window.DirectorStageEditor.open(linkedId);');
    expect(repairAt).toBeGreaterThan(-1);
    expect(openAt).toBeGreaterThan(repairAt);
  });

  it('同步包：syncFrame 调修复、applyPayload 聚合并 toast', () => {
    expect(syncSrc).toContain('window.repairLinkedDirectorStageEnvironment(frame.id)');
    expect(syncSrc).toContain('spatialRepaired: spatialRepaired');
    expect(syncSrc).toContain('if (res.spatialRepaired) envRepaired++;');
    expect(syncSrc).toContain("parts.push(envRepaired + ' 个导演台已补场景环境');");
    expect(syncSrc).toContain('spatialRepaired: envRepaired');
  });

  it('修复函数只补 environment，不动 puppets/cameras/timeline', () => {
    const idx = fromSbSrc.indexOf('window.repairLinkedDirectorStageEnvironment = function');
    expect(idx).toBeGreaterThan(-1);
    const block = fromSbSrc.slice(idx, idx + 1400);
    expect(block).toContain('dd.environment = buildGlbEnvironment(rec.ctx.env);');
    // 只写 environment 一个键：块内不出现对 puppets/cameras/timeline 的赋值
    expect(block).not.toMatch(/dd\.(puppets|cameras|timeline)\s*=/);
  });
});