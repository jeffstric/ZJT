/**
 * 3D 俯视鸟瞰图模块（three_topview_capture）单元测试。
 *
 * three.js WebGL 渲染本身不进单测（与 spatial_snapshot 同约定）；这里覆盖：
 * - topViewCameraPose 纯函数：按内容包围盒最长边自适应高度、防 lookAt 退化
 *   的 +Z 安全偏移、最小尺寸钳制、中心跟随；
 * - collectContentObjects 纯函数：剔除地面网格（Line*）/名牌（Sprite）/
 *   机位辅助（isCameraGizmo），保留体块与角色网格（真机留白修复）；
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
    collectContentObjects,
    sceneLocationKey,
    ensureTopViewUrl,
    resetTopViewCache,
    buildOppositeAnchorMarker,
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
    it('正方形包围盒：eye 在中心正上方，距离按最长边外扩覆盖', () => {
        const pose = topViewCameraPose({ width: 10, depth: 10 }, { x: 1, y: 0.8, z: 2 });
        const halfSpan = 10 / 2;
        const distance = (halfSpan * 1.12) / Math.tan((22.5) * (Math.PI / 180));
        expect(pose.fov).toBe(45);
        expect(pose.target).toEqual({ x: 1, y: 0.8, z: 2 });
        expect(pose.eye.x).toBe(1);
        expect(pose.eye.y).toBeCloseTo(0.8 + distance, 6);
        expect(pose.eye.z).toBeCloseTo(2 + TOPVIEW_Z_OFFSET, 6);
    });

    it('长方形包围盒按最长边取半径（长轴铺满，不再按对角线）', () => {
        const square = topViewCameraPose({ width: 10, depth: 10 }, { x: 0, y: 0, z: 0 });
        const long = topViewCameraPose({ width: 20, depth: 2 }, { x: 0, y: 0, z: 0 });
        // 最长边 20 > 10 → 相机更高
        expect(long.eye.y).toBeGreaterThan(square.eye.y);
        const halfSpan = 20 / 2;
        const distance = (halfSpan * 1.12) / Math.tan((22.5) * (Math.PI / 180));
        expect(long.eye.y).toBeCloseTo(distance, 6);
    });

    it('长轴铺满语义：20×2 场景高度低于对角线取景（留白显著收窄）', () => {
        const long = topViewCameraPose({ width: 20, depth: 2 }, { x: 0, y: 0, z: 0 });
        const halfDiagonal = Math.sqrt(20 * 20 + 2 * 2) / 2;
        const diagonalDistance = (halfDiagonal * 1.15) / Math.tan((22.5) * (Math.PI / 180));
        expect(long.eye.y).toBeLessThan(diagonalDistance);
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

describe('collectContentObjects（取景内容过滤）', () => {
    it('剔除地面网格/名牌/机位辅助，保留体块与角色网格', () => {
        const stageMesh = { isMesh: true, children: [] };
        const actorMesh = { isMesh: true, isSkinnedMesh: true, children: [] };
        const actorGroup = {
            children: [
                actorMesh,
                { isSprite: true, children: [] },   // 头顶名牌不进取景框
            ],
        };
        const propGroup = { children: [{ isMesh: true, children: [] }] };
        const root = {
            children: [
                { isLineSegments: true, children: [] },  // startScene 地面网格
                { isLine: true, children: [] },
                { userData: { isCameraGizmo: true }, children: [] },
                stageMesh,
                actorGroup,
                propGroup,
            ],
        };
        const collected = collectContentObjects(root);
        expect(collected).toContain(stageMesh);
        expect(collected).toContain(actorMesh);
        expect(collected).toHaveLength(3);  // 体块 + 角色网格 + 道具网格
    });

    it('空 root / 无 children 返回空数组，不抛错', () => {
        expect(collectContentObjects(null)).toEqual([]);
        expect(collectContentObjects({ children: [] })).toEqual([]);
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

describe('buildOppositeAnchorMarker（鸟瞰红标，§2.4 方案 A）', () => {
    function miniThree() {
        function mkNode() { return ({
            children: [], userData: {},
            position: { x: 0, y: 0, z: 0, set(x, y, z) { this.x = x; this.y = y; this.z = z; } },
            rotation: { x: 0, y: 0, z: 0 },
            add(c) { this.children.push(c); },
        }); }
        return {
            Group: mkNode,
            Mesh: mkNode,
            CircleGeometry: function () {},
            BoxGeometry: function () {},
            MeshBasicMaterial: function (params) { this.params = params; },
            DoubleSide: 2,
        };
    }

    it('opposite 锚点缺失返回 null（fail-open：鸟瞰无红标）', async () => {
        const THREE = miniThree();
        expect(buildOppositeAnchorMarker(THREE, null)).toBe(null);
        expect(buildOppositeAnchorMarker(THREE, {})).toBe(null);
        expect(buildOppositeAnchorMarker(THREE, { eye: { x: 1, y: 1.5, z: 2 } })).toBe(null);
    });

    it('红标含地面圆片与朝向短线，朝向指向 target', async () => {
        const THREE = miniThree();
        const marker = buildOppositeAnchorMarker(THREE, {
            eye: { x: 2, y: 1.55, z: 3 },
            target: { x: 2, y: 1.55, z: 0 },   // 朝 -Z
        });
        expect(marker).toBeTruthy();
        const disc = marker.children[0];
        expect(disc.position).toEqual({ x: 2, y: 0.02, z: 3, set: expect.any(Function) });
        expect(disc.rotation.x).toBeCloseTo(-Math.PI / 2, 6);
        const line = marker.children[1];
        // 短线沿朝向中点摆放、rotation.y 对准 atan2(dx, dz)
        expect(line.position.x).toBe(2);
        expect(line.position.z).toBeCloseTo(3 - 0.6, 6);  // 短线长 1.2m，中点在 eye 与朝向之间
        expect(line.rotation.y).toBeCloseTo(Math.atan2(0, -3), 6);
    });
});
