/**
 * GLB 场景环境（spatial_env_glb）单元测试。
 *
 * 环境层替换契约（Blender 建模真实房间 → three_scene_code 沙箱 loadEnv）：
 * - resolveEnvUrl：注册表场景名解析 / http(s) 与 / 开头 URL 直通 / 未注册返回 null；
 * - loadEnvGLB：URL 级模板缓存（同一 GLB 只 fetch+解析一次）、每镜独立 clone、
 *   整棵子树打 isEnvGlb 标记（dispose 跳过共享资源的契约基础）、
 *   失败不保留缓存条目（下次调用可重试自愈）；
 * - ensureEnvGlbLoader：THREE.GLTFLoader 已就绪时立即 resolve；
 * - 接线（源码断言）：预览沙箱注入 loadEnv、dispose 双路径跳过 isEnvGlb、
 *   show() 等 envPending settle 后重定取景并刷新诊断。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

import {
  resolveEnvUrl,
  loadEnvGLB,
  ensureEnvGlbLoader,
  awaitEnvGroups,
  ENV_GLB_REGISTRY,
  clearEnvTemplateCache,
  compassFromWallCenters,
} from '../js/storyboard/spatial_env_glb.js';

const root = path.resolve(import.meta.dirname, '..');
const readSource = (p) => fs.readFileSync(path.join(root, p), 'utf8');

// ============ 记录型 fake THREE（仅覆盖 loadEnvGLB 用面） ============

function makeFakeGroup(name = 'group') {
  return {
    name,
    userData: {},
    children: [],
    traverse(cb) { cb(this); this.children.forEach((c) => c.traverse(cb)); },
    clone() { return makeFakeGroup(`${name}:clone`); },
  };
}

function makeFakeThree({ fail = false } = {}) {
  const load = vi.fn((url, onLoad, _onProgress, onError) => {
    if (fail) { onError(new Error(`fetch failed: ${url}`)); return; }
    setTimeout(() => onLoad({ scene: makeFakeGroup('room') }), 0);
  });
  return {
    GLTFLoader: class FakeGLTFLoader {
      load(...args) { return load(...args); }
    },
    __load: load,
  };
}

beforeEach(() => {
  clearEnvTemplateCache();
});

// ============ resolveEnvUrl ============

describe('resolveEnvUrl', () => {
  it('注册表场景名解析为 GLB 路径', () => {
    for (const [name, url] of Object.entries(ENV_GLB_REGISTRY)) {
      expect(resolveEnvUrl(name)).toBe(url);
      expect(url.startsWith('/assets/scenes/')).toBe(true);
      expect(url.endsWith('.glb')).toBe(true);
    }
  });

  it('http(s) 与根相对 URL 直通', () => {
    expect(resolveEnvUrl('https://cdn.example.com/a.glb')).toBe('https://cdn.example.com/a.glb');
    expect(resolveEnvUrl('http://localhost:8766/a.glb')).toBe('http://localhost:8766/a.glb');
    expect(resolveEnvUrl('/assets/scenes/custom.glb')).toBe('/assets/scenes/custom.glb');
  });

  it('未注册名称/空值返回 null', () => {
    expect(resolveEnvUrl('不存在的场景')).toBeNull();
    expect(resolveEnvUrl('')).toBeNull();
    expect(resolveEnvUrl(null)).toBeNull();
    expect(resolveEnvUrl(undefined)).toBeNull();
  });
});

// ============ ensureEnvGlbLoader ============

describe('ensureEnvGlbLoader', () => {
  it('THREE.GLTFLoader 已就绪时立即 resolve（不注入脚本）', async () => {
    const three = makeFakeThree();
    await expect(ensureEnvGlbLoader(three)).resolves.toBeUndefined();
  });
});

// ============ loadEnvGLB ============

describe('loadEnvGLB', () => {
  it('同一 URL 只解析一次（模板缓存），每镜拿到独立 clone', async () => {
    const three = makeFakeThree();
    const url = '/assets/scenes/xiapengjie_hall.glb';
    const [g1, g2] = await Promise.all([loadEnvGLB(three, url), loadEnvGLB(three, url)]);
    expect(three.__load).toHaveBeenCalledTimes(1);
    expect(g1).not.toBe(g2);
    expect(g1.name).toContain(':clone');
  });

  it('clone 整棵子树打 isEnvGlb 标记（dispose 契约）', async () => {
    const three = makeFakeThree();
    const group = await loadEnvGLB(three, '/assets/scenes/victorian_room.glb');
    expect(group.userData.isEnvGlb).toBe(true);
  });

  it('加载失败 reject 且不保留缓存（下次可重试自愈）', async () => {
    const bad = makeFakeThree({ fail: true });
    const url = '/assets/scenes/missing.glb';
    await expect(loadEnvGLB(bad, url)).rejects.toThrow('fetch failed');
    // 失败条目已清除：换可用的 loader 重试应真正发起加载
    const good = makeFakeThree();
    const group = await loadEnvGLB(good, url);
    expect(good.__load).toHaveBeenCalledTimes(1);
    expect(group.userData.isEnvGlb).toBe(true);
  });
});

// ============ compassFromWallCenters（世界朝向元数据） ============

describe('compassFromWallCenters', () => {
  // 编辑器/GLB 约定实测布局：墙_北 在 -Z、墙_东 在 +X（scene_glb_6710a2b0…）
  const EDITOR_LAYOUT = {
    north: [0, -3], south: [0, 3], east: [2.5, 0], west: [-2.5, 0],
  };

  it('编辑器布局 → 北=[0,-1]、东=[1,0]', () => {
    const compass = compassFromWallCenters(EDITOR_LAYOUT);
    expect(compass.north[0]).toBeCloseTo(0);
    expect(compass.north[1]).toBeCloseTo(-1);
    expect(compass.east[0]).toBeCloseTo(1);
    expect(compass.east[1]).toBeCloseTo(0);
  });

  it('旋转布局按墙心相对房间中心归一（北=+X、东=+Z）', () => {
    const compass = compassFromWallCenters({
      north: [3, 0], south: [-3, 0], east: [0, 3], west: [0, -3],
    });
    expect(compass.north[0]).toBeCloseTo(1);
    expect(compass.north[1]).toBeCloseTo(0);
    expect(compass.east[0]).toBeCloseTo(0);
    expect(compass.east[1]).toBeCloseTo(1);
  });

  it('墙不足 2 面 / 缺北或东 → null（调用方回退默认轴）', () => {
    expect(compassFromWallCenters({ north: [0, -3] })).toBeNull();
    expect(compassFromWallCenters({ south: [0, 3], west: [-2.5, 0] })).toBeNull();
    expect(compassFromWallCenters({ north: [0, -3], south: [0, 3], west: [-2.5, 0] })).toBeNull();
    expect(compassFromWallCenters(null)).toBeNull();
    expect(compassFromWallCenters({})).toBeNull();
  });

  it('退化墙心（重合/脏数据）→ null，不产出零向量', () => {
    expect(compassFromWallCenters({
      north: [1, 1], south: [1, 1], east: [1, 1], west: [1, 1],
    })).toBeNull();
    expect(compassFromWallCenters({
      north: [Number.NaN, -3], south: [0, 3], east: [2.5, 0], west: [-2.5, 0],
    })).toBeNull();
  });
});

// ============ 预览模块接线（源码断言） ============

describe('spatial_3d_preview.js 环境层接线', () => {
  const src = readSource('js/storyboard/spatial_3d_preview.js');

  it('沙箱注入 loadEnv（runThreeCode 参数与实参一一对应）', () => {
    // 与上游 setAnchor 注入并存：参数序 …setCamera, setAnchor, loadEnv
    expect(src).toContain("'setCamera', 'setAnchor', 'loadEnv'");
    expect(src).toContain('helpers.setCamera, helpers.setAnchor, helpers.loadEnv');
    expect(src).toContain("loadEnv(nameOrUrl = '', options = {})");
  });

  it('导入环境模块并挂异步等待', () => {
    expect(src).toContain("from './spatial_env_glb.js'");
    expect(src).toContain('envPending: []');
    expect(src).toContain('Promise.allSettled(replayCtx.envPending)');
    expect(src).toContain('_awaitEnvGroups(replayCtx)');
  });

  it('两条 dispose 路径都跳过 isEnvGlb 共享资源', () => {
    // disposeChildren（startScene 重建）与 _disposeObject（切镜/关闭）
    const hits = src.match(/isEnvGlb/g) || [];
    expect(hits.length).toBeGreaterThanOrEqual(4);
    // disposeChildren（startScene 重建）：共享 geometry 判定
    expect(src).toContain('const sharedGeometry = flags.isGlbMannequin || flags.isEnvGlb;');
    // _disposeObject（切镜/关闭）：环境节点整体跳过（geometry+材质均模板共享）
    expect(src).toContain('if (isEnvGlb) return;');
  });

  it('未注册环境名记入诊断（replayErrors）而非抛断言', () => {
    expect(src).toContain('场景环境未注册');
    expect(src).toContain('场景环境加载失败');
  });
});

// ============ awaitEnvGroups（截图渲染链等环境组） ============

describe('awaitEnvGroups', () => {
  it('envPending 全部 settle 后返回同一 ctx（截图链等 GLB 房间到位）', async () => {
    const ctx = { envPending: [] };
    let settled = 0;
    ctx.envPending.push(
      new Promise((resolve) => setTimeout(() => { settled += 1; resolve(); }, 5)),
      new Promise((resolve) => setTimeout(() => { settled += 1; resolve(); }, 5)),
    );
    const out = await awaitEnvGroups(ctx);
    expect(settled).toBe(2);
    expect(out).toBe(ctx);
  });

  it('envPending 内含 reject 不阻断等待（allSettled fail-open）', async () => {
    const ctx = { envPending: [Promise.reject(new Error('env boom')), Promise.resolve()] };
    await expect(awaitEnvGroups(ctx)).resolves.toBe(ctx);
  });

  it('fail-open：null ctx / 无 envPending / 空数组立即返回', async () => {
    expect(await awaitEnvGroups(null)).toBe(null);
    const empty = {};
    expect(await awaitEnvGroups(empty)).toBe(empty);
    const ctx = { envPending: [] };
    expect(await awaitEnvGroups(ctx)).toBe(ctx);
  });

  it('超时 fail-open：环境一直不 settle 时到点放行并标记 envAwaitTimedOut（截图链不挂起）', async () => {
    const ctx = { envPending: [new Promise(() => {})] };
    const out = await awaitEnvGroups(ctx, 20);
    expect(out).toBe(ctx);
    expect(ctx.envAwaitTimedOut).toBe(true);
  });

  it('按时 settle 不标记超时；再次调用先清上一轮的超时标记', async () => {
    const ctx = { envPending: [new Promise((resolve) => setTimeout(resolve, 5))] };
    ctx.envAwaitTimedOut = true;
    await awaitEnvGroups(ctx, 1000);
    expect(ctx.envAwaitTimedOut).toBe(false);
  });
});