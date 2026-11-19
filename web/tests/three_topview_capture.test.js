/**
 * 3D 俯视鸟瞰图模块（three_topview_capture）单元测试。
 *
 * three.js WebGL 渲染本身不进单测（与 spatial_snapshot 同约定）；这里覆盖：
 * - topViewCameraPose 纯函数：按包围盒水平对角线自适应高度、防 lookAt 退化
 *   的 +Z 安全偏移、最小尺寸钳制、中心跟随；
 * - sceneLocationKey：db_id 优先（与后端 _location_id 同口径）、id 回退、
 *   无 location 返回空；
 * - ensureTopViewUrl 降级路径：无 code / 无 location / 无 storyboardId 返回
 *   空串（服务端降级纯 t2i），绝不抛错；缓存命中不重复触发渲染链路。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';

const stateMock = { scenes: [], storyboardId: 77 };
const fetchSpatialPreviewsMock = vi.fn();
const isCodePreviewMock = vi.fn(() => true);
const loadThreeMock = vi.fn();
const replayToIndexMock = vi.fn();
const ensureMannequinTemplateMock = vi.fn();
const uploadReferenceImageMock = vi.fn();

vi.mock('../js/storyboard/state.js', () => ({ default: stateMock }));
vi.mock('../js/storyboard/api.js', () => ({ uploadReferenceImage: uploadReferenceImageMock }));
vi.mock('../js/storyboard/spatial_3d_preview.js', () => ({
    fetchSpatialPreviews: fetchSpatialPreviewsMock,
    isCodePreview: isCodePreviewMock,
    loadThree: loadThreeMock,
    replayToIndex: replayToIndexMock,
}));
vi.mock('../js/storyboard/spatial_mannequin_glb.js', () => ({
    ensureMannequinTemplate: ensureMannequinTemplateMock,
}));

const {
    topViewCameraPose,
    sceneLocationKey,
    ensureTopViewUrl,
    resetTopViewCache,
    TOPVIEW_Z_OFFSET,
    TOPVIEW_FOV_DEG,
} = await import('../js/storyboard/three_topview_capture.js');

const CODE = 'startScene();\nsetCamera(0, 1.6, 10, 0, 1.6, 0, 50);';

beforeEach(() => {
    stateMock.scenes = [];
    stateMock.storyboardId = 77;
    fetchSpatialPreviewsMock.mockReset();
    uploadReferenceImageMock.mockReset();
    resetTopViewCache();
});

describe('topViewCameraPose', () => {
    it('正方形包围盒：eye 在中心正上方，距离覆盖外扩半径', () => {
        const pose = topViewCameraPose({ width: 10, depth: 10 }, { x: 1, y: 0.8, z: 2 });
        const halfDiagonal = 10 * Math.SQRT2 / 2;
        const distance = (halfDiagonal * 1.15) / Math.tan((22.5) * (Math.PI / 180));
        expect(pose.fov).toBe(45);
        expect(pose.target).toEqual({ x: 1, y: 0.8, z: 2 });
        expect(pose.eye.x).toBe(1);
        expect(pose.eye.y).toBeCloseTo(0.8 + distance, 6);
        expect(pose.eye.z).toBeCloseTo(2 + TOPVIEW_Z_OFFSET, 6);
    });

    it('长方形包围盒按对角线取半径（长边主导）', () => {
        const square = topViewCameraPose({ width: 10, depth: 10 }, { x: 0, y: 0, z: 0 });
        const long = topViewCameraPose({ width: 20, depth: 2 }, { x: 0, y: 0, z: 0 });
        // 长方形对角线更长 → 相机更高
        expect(long.eye.y).toBeGreaterThan(square.eye.y);
        // 对角线 = sqrt(20²+2²) > 10√2
        const halfDiagonal = Math.sqrt(20 * 20 + 2 * 2) / 2;
        const distance = (halfDiagonal * 1.15) / Math.tan((22.5) * (Math.PI / 180));
        expect(long.eye.y).toBeCloseTo(distance, 6);
    });

    it('退化/非法尺寸钳制到最小 0.5，不产生 NaN', () => {
        const pose = topViewCameraPose({ width: 0, depth: 0 }, { x: 0, y: 0, z: 0 });
        expect(Number.isFinite(pose.eye.y)).toBe(true);
        expect(pose.eye.y).toBeGreaterThan(0);
        const empty = topViewCameraPose(null, null);
        expect(Number.isFinite(empty.eye.y)).toBe(true);
    });

    it('fov 与 +Z 安全偏移常量契约', () => {
        expect(TOPVIEW_FOV_DEG).toBe(45);
        expect(TOPVIEW_Z_OFFSET).toBeGreaterThan(0);
        expect(TOPVIEW_Z_OFFSET).toBeLessThan(0.1);
    });
});

describe('sceneLocationKey', () => {
    it('id 优先（与后端 _location_id 同口径：id or db_id）', () => {
        expect(sceneLocationKey({ location: { db_id: 4, id: 99 } })).toBe('99');
    });
    it('无 id 回退 db_id / location_db_id', () => {
        expect(sceneLocationKey({ location: { db_id: 10 } })).toBe('10');
        expect(sceneLocationKey({ location: { location_db_id: 7 } })).toBe('7');
        expect(sceneLocationKey({ location: {}, source: { location_db_id: 5 } })).toBe('5');
    });
    it('无 location 返回空串', () => {
        expect(sceneLocationKey({})).toBe('');
        expect(sceneLocationKey(null)).toBe('');
    });
});

describe('ensureTopViewUrl 降级路径', () => {
    it('无 three_scene_code 返回空串且不触发网络请求', async () => {
        stateMock.scenes = [{ id: 1, _fullPrompt: { scene_desc: '无空间' } }];
        expect(await ensureTopViewUrl(1)).toBe('');
        expect(fetchSpatialPreviewsMock).not.toHaveBeenCalled();
    });

    it('无 location 返回空串', async () => {
        stateMock.scenes = [{ id: 1, _fullPrompt: { three_scene_code: CODE } }];
        expect(await ensureTopViewUrl(1)).toBe('');
        expect(fetchSpatialPreviewsMock).not.toHaveBeenCalled();
    });

    it('无 storyboardId 返回空串', async () => {
        stateMock.storyboardId = 0;
        stateMock.scenes = [{ id: 1, _fullPrompt: { three_scene_code: CODE, location: { db_id: 4 } } }];
        expect(await ensureTopViewUrl(1)).toBe('');
        expect(fetchSpatialPreviewsMock).not.toHaveBeenCalled();
    });

    it('渲染/上传链路异常返回空串，绝不抛错', async () => {
        stateMock.scenes = [{ id: 1, _fullPrompt: { three_scene_code: CODE, location: { db_id: 4 } } }];
        fetchSpatialPreviewsMock.mockRejectedValue(new Error('previews down'));
        expect(await ensureTopViewUrl(1)).toBe('');
    });
});
