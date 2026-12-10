/**
 * 3D 空间预览「打开防重入」回归测试（2026-12-09 审查 H3）。
 *
 * 背景：openSpatial3dPreview 的 activePreview 要等 取预览（网络）→（未命中时
 * 强刷）→ loadThree → 预载人偶模板 多个 await 之后才赋值；防重入此前只靠
 * `if (activePreview) return` 这一句同步检查——双击必然两次穿透，后开会话
 * 顶掉 activePreview、先开会话变孤儿（destroy 比对式守卫使其永不清理，
 * 冻结全屏遮罩锁死页面）。修复：模块级 openingPreview 标志在首个 await 前
 * 置位、finally 复位。
 *
 * 本文件只验证入口防重入时序；destroy 幂等（_destroyed 标志）由源码断言
 * 兜底（构造真实 Spatial3dSession 需 WebGL 环境，jsdom 不具备）。
 */
import fs from 'node:fs';
import path from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const getSpatialPreviewsMock = vi.fn();

vi.mock('../js/storyboard/api.js', async (importOriginal) => ({
    ...(await importOriginal()),
    getSpatialPreviews: getSpatialPreviewsMock,
}));

// state 是模块内单例对象：导入后直接写字段即可，无需 vi.mock 工厂
const { fetchSpatialPreviews, invalidateSpatialPreviewCache, openSpatial3dPreview } =
    await import('../js/storyboard/spatial_3d_preview.js');
const state = (await import('../js/storyboard/state.js')).default;

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');
const previewSource = 'web/js/storyboard/spatial_3d_preview.js';

/** 可手动 resolve 的 fetch 桩：模拟「取预览」网络窗口（双击穿透点）。 */
function deferredFetch() {
    let resolve;
    const promise = new Promise((res) => { resolve = res; });
    return { promise, resolve };
}

const codePreview = (scene_id) => ({
    scene_id,
    three_scene: {
        kind: 'three_code',
        code: "makeActor('甲', 0, -3, {facing: 0});\nsetCamera(0, 1.6, -4, 0, 1.3, 0, 45);",
        diagnostics: [],
    },
    diagnostic_summary: { errors: 0, warnings: 0 },
});

beforeEach(() => {
    getSpatialPreviewsMock.mockReset();
    invalidateSpatialPreviewCache();
    state.storyboardId = 77;
    state.scenes = [{ id: 1, _fullPrompt: {} }];
    // rebase 合入 origin/develop 的社区版能力位兜底后，入口先查
    // isSpatialGenerationAvailable()；被测物是防重入时序，能力门放行。
    state.editionInfo = { storyboard_spatial_generation: true };
});

describe('openSpatial3dPreview 防重入', () => {
    it('取预览 await 窗口内的第二次调用直接返回，不再发起第二次请求', async () => {
        const fetch1 = deferredFetch();
        getSpatialPreviewsMock.mockReturnValueOnce(fetch1.promise);

        const first = openSpatial3dPreview(1);   // 穿过同步守卫，卡在取预览 await
        await Promise.resolve();                  // 让执行推进到 getSpatialPreviews 调用点

        const second = openSpatial3dPreview(1);   // 双击的第二次：必须被 openingPreview 拦住
        await second;

        expect(getSpatialPreviewsMock).toHaveBeenCalledTimes(1);

        // 第一次调用收尾（无预览 → toast 提示后返回），标志复位
        fetch1.resolve({ previews: [] });
        await first;
        expect(getSpatialPreviewsMock).toHaveBeenCalledTimes(1);
    });

    it('入口失败收尾后标志复位，可再次打开（不被 openingPreview 永久锁死）', async () => {
        getSpatialPreviewsMock.mockRejectedValueOnce(new Error('network down'));
        await openSpatial3dPreview(1);            // 取预览失败：toast 后返回，openingPreview 复位（错误路径不写缓存）

        // 第二次打开：预览里没有本镜 → 强刷后仍没有 → toast 返回；
        // 全程不进 loadThree/WebGL（jsdom 不具备，会挂起）
        getSpatialPreviewsMock.mockResolvedValue({ previews: [codePreview(999)] });
        await openSpatial3dPreview(1);
        expect(getSpatialPreviewsMock.mock.calls.length).toBeGreaterThanOrEqual(2);
    });
});

describe('源码断言：防重入与 destroy 幂等的实现形态', () => {
    it('入口守卫用 openingPreview 标志，且在 finally 中复位', () => {
        const source = readSource(previewSource);
        expect(source).toMatch(
            /if \(activePreview \|\| openingPreview\) return;\s*openingPreview = true;/);
        expect(source).toMatch(/finally \{\s*openingPreview = false;\s*\}/);
    });

    it('destroy 按自身 _destroyed 标志幂等，不再用 activePreview 比对拦截孤儿会话', () => {
        const source = readSource(previewSource);
        const destroyBody = source.match(/destroy\(\) \{[\s\S]*?\n    \}/);
        expect(destroyBody).toBeTruthy();
        expect(destroyBody[0]).toContain('if (this._destroyed) return;');
        expect(destroyBody[0]).toContain('this._destroyed = true;');
        expect(destroyBody[0]).toContain('if (activePreview === this) activePreview = null;');
        // 旧守卫形态不得回归：比对式拦截会让孤儿会话的 destroy 永远 no-op
        expect(destroyBody[0]).not.toContain('if (activePreview !== this) return;');
    });

    it('构造函数初始化 _destroyed 标志', () => {
        const source = readSource(previewSource);
        expect(source).toMatch(/this\._destroyed = false;/);
    });
});
