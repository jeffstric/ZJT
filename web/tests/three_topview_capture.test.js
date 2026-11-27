/**
 * 3D 俯视鸟瞰图模块（three_topview_capture）单元测试。
 *
 * three.js WebGL 渲染本身不进单测（与 spatial_snapshot 同约定）；这里覆盖：
 * - topViewCameraPose 纯函数：按内容包围盒最长边自适应高度、防 lookAt 退化
 *   的 +Z 安全偏移、最小尺寸钳制、中心跟随；
 * - collectContentObjects 纯函数：剔除地面网格（Line*）/名牌（Sprite）/
 *   机位辅助（isCameraGizmo）/已标记人偶，保留体块（真机留白修复）；
 * - sceneLocationKey：db_id 优先（与后端 _location_id 同口径）、id 回退、
 *   无 location 返回空；
 * - ensureTopViewUrl 降级路径：无 code / 无 location / 无 storyboardId 返回
 *   空串（服务端降级纯 t2i），绝不抛错；缓存命中不重复触发渲染链路；
 * - shot 绿标（路线A）：三机位标注、shotTopViewCacheKey 机位摘要防串图、
 *   shotTopViewFresh 保鲜契约、ensureShotTopViewUrl 降级与复原路径。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';

const stateMock = { scenes: [], storyboardId: 77 };
const fetchSpatialPreviewsMock = vi.fn();
const isCodePreviewMock = vi.fn(() => true);
const loadThreeMock = vi.fn();
const replayToIndexMock = vi.fn();
const replayWorldCodeMock = vi.fn();
const uploadReferenceImageMock = vi.fn();
const updateScenePromptMock = vi.fn();
const renderSpatialSnapshotImageMock = vi.fn(() => 'data:image/jpeg;base64,QQ');

vi.mock('../js/storyboard/state.js', () => ({ default: stateMock }));
vi.mock('../js/storyboard/api.js', () => ({
    uploadReferenceImage: uploadReferenceImageMock,
    updateScenePrompt: updateScenePromptMock,
}));
vi.mock('../js/storyboard/spatial_3d_preview.js', () => ({
    fetchSpatialPreviews: fetchSpatialPreviewsMock,
    isCodePreview: isCodePreviewMock,
    loadThree: loadThreeMock,
    replayToIndex: replayToIndexMock,
    replayWorldCode: replayWorldCodeMock,
}));
vi.mock('../js/storyboard/spatial_snapshot.js', () => ({
    renderSpatialSnapshotImage: renderSpatialSnapshotImageMock,
}));

const {
    topViewCameraPose,
    collectContentObjects,
    concealTopViewActors,
    sceneLocationKey,
    topViewWorldCode,
    ensureTopViewUrl,
    ensureOppositeViewUrl,
    oppositeViewCacheKey,
    resetTopViewCache,
    buildAnchorMarker,
    buildAnchorMarkers,
    ANCHOR_MARKER_COLOR_DEFAULT,
    ANCHOR_MARKER_COLOR_OPPOSITE,
    ANCHOR_MARKER_COLOR_SHOT,
    shotCameraFromPrompt,
    camerasClose,
    shotTopViewCacheKey,
    shotTopViewFresh,
    ensureShotTopViewUrl,
    SHOT_TOPVIEW_LEGEND_TEXT,
    SHOT_TOPVIEW_CAMERA_TOLERANCE,
    TOPVIEW_Z_OFFSET,
    TOPVIEW_FOV_DEG,
    TOPVIEW_PADDING_RATIO,
} = await import('../js/storyboard/three_topview_capture.js');

const CODE = 'startScene();\nsetCamera(0, 1.6, 10, 0, 1.6, 0, 50);';

beforeEach(() => {
    stateMock.scenes = [];
    stateMock.storyboardId = 77;
    fetchSpatialPreviewsMock.mockReset();
    uploadReferenceImageMock.mockReset();
    updateScenePromptMock.mockReset();
    renderSpatialSnapshotImageMock.mockReset();
    renderSpatialSnapshotImageMock.mockReturnValue('data:image/jpeg;base64,QQ');
    replayWorldCodeMock.mockReset();
    replayToIndexMock.mockReset();
    loadThreeMock.mockReset();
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
    it('剔除地面网格/名牌/机位辅助/人偶，保留体块与道具', () => {
        const stageMesh = { isMesh: true, children: [] };
        const actorMesh = { isMesh: true, isSkinnedMesh: true, children: [] };
        const actorGroup = {
            userData: { isTopViewActor: true },
            children: [
                actorMesh,
                { isSprite: true, children: [] },
            ],
        };
        const propMesh = { isMesh: true, children: [] };
        const propGroup = { children: [propMesh] };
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
        expect(collected).toContain(propMesh);
        expect(collected).not.toContain(actorMesh);
        expect(collected).toHaveLength(2);
    });

    it('concealTopViewActors 把人偶整组标出取景框', () => {
        const actorMesh = { isMesh: true, children: [], userData: {} };
        const group = { visible: true, userData: {}, children: [actorMesh] };
        const root = { children: [group] };
        concealTopViewActors({ actors: { 李卫国: group } });
        expect(group.visible).toBe(false);
        expect(collectContentObjects(root)).toEqual([]);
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

describe('topViewWorldCode', () => {
    it('有布景世界时用世界代码，空白则回退分镜链', () => {
        expect(topViewWorldCode({ three_scene: { world_code: ' startScene(); ' } })).toBe('startScene();');
        expect(topViewWorldCode({ three_scene: { world_code: '   ' } })).toBe('');
        expect(topViewWorldCode({ three_scene: {} })).toBe('');
        expect(topViewWorldCode(null)).toBe('');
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

describe('buildAnchorMarkers（鸟瞰双机位标注，§2.4 + 2026-11-20 双参考口径）', () => {
    function miniThree() {
        function mkNode() { return ({
            children: [], userData: {},
            position: { x: 0, y: 0, z: 0, set(x, y, z) { this.x = x; this.y = y; this.z = z; } },
            rotation: { x: 0, y: 0, z: 0 },
            add(c) { this.children.push(c); },
        }); }
        return {
            Group: mkNode,
            Mesh: function (_geometry, material) {
                const node = mkNode();
                if (material && material.params) node.params = material.params;
                return node;
            },
            CircleGeometry: function () {},
            BoxGeometry: function () {},
            MeshBasicMaterial: function (params) { this.params = params; },
            DoubleSide: 2,
        };
    }

    it('双锚点齐全：蓝=default 场景照片机位、红=opposite 对角机位', () => {
        const THREE = miniThree();
        const markers = buildAnchorMarkers(THREE,
            { eye: { x: -3, y: 1.55, z: 0 }, target: { x: 0, y: 1.55, z: 0 } },
            { eye: { x: 3, y: 1.55, z: 0 }, target: { x: 0, y: 1.55, z: 0 } },
        );
        expect(markers).toBeTruthy();
        expect(markers.children).toHaveLength(2);
        expect(markers.children[0].children[0].params.color).toBe(ANCHOR_MARKER_COLOR_DEFAULT);
        expect(markers.children[0].children[0].params.color).toBe(0x3b82f6);
        expect(markers.children[1].children[0].params.color).toBe(ANCHOR_MARKER_COLOR_OPPOSITE);
        expect(markers.children[1].children[0].params.color).toBe(0xe0342b);
    });

    it('default 缺失 fail-open：只画红标（存量世界无 setAnchor）', () => {
        const THREE = miniThree();
        const onlyOpp = buildAnchorMarkers(THREE, null,
            { eye: { x: 3, y: 1.55, z: 0 }, target: { x: 0, y: 1.55, z: 0 } });
        expect(onlyOpp).toBeTruthy();
        expect(onlyOpp.children).toHaveLength(1);
        expect(onlyOpp.children[0].children[0].params.color).toBe(0xe0342b);
    });

    it('两个锚点都缺返回 null（鸟瞰无标记）', () => {
        const THREE = miniThree();
        expect(buildAnchorMarkers(THREE, null, null)).toBe(null);
        expect(buildAnchorMarkers(THREE, {}, { eye: { x: 1, y: 1.5, z: 2 } })).toBe(null);
    });

    it('opposite 红标含地面圆片与朝向短线，朝向指向 target（原红标行为保留）', () => {
        const THREE = miniThree();
        const marker = buildAnchorMarker(THREE, {
            eye: { x: 2, y: 1.55, z: 3 },
            target: { x: 2, y: 1.55, z: 0 },   // 朝 -Z
        }, 0xe0342b);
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

    it('取景余量守护：边缘带内缩 0.5m 的锚点 + 标记半径不被裁出画幅', () => {
        // §2.4 双锚点约束在边缘带（距墙内缩 ≥0.5m）；标记圆片半径 0.5、朝向短线
        // 朝房间中心（向内）。顶视 fov 45° + 正方形画幅（aspect=1）：视锥与地面
        // 交为正方形，半宽 = 相机高度 × tan(halfFov) = 半长边 × padding，两个
        // 方向同宽。异形房间改 padding/fov 时必须同步复核本断言。
        const pose = topViewCameraPose({ width: 20, depth: 2 }, { x: 0, y: 0, z: 0 });
        const groundHalf = pose.eye.y * Math.tan((TOPVIEW_FOV_DEG / 2) * (Math.PI / 180));
        expect(groundHalf).toBeCloseTo(10 * TOPVIEW_PADDING_RATIO, 6);
        // 长轴：锚点 x=±9.5（边缘带内缩 0.5）+ 圆片半径 0.5 → 最远 ±10.0
        expect(10 - 0.5 + 0.5).toBeLessThan(groundHalf);
        // 短轴：锚点 z=±0.5 + 半径 0.5 → ±1.0，同一取景半宽下余量更大
        expect(0.5 + 0.5).toBeLessThan(groundHalf);
    });
});


describe('buildAnchorMarkers（shot 绿标，路线A三件套）', () => {
    function miniThree() {
        function mkNode() { return ({
            children: [], userData: {},
            position: { x: 0, y: 0, z: 0, set(x, y, z) { this.x = x; this.y = y; this.z = z; } },
            rotation: { x: 0, y: 0, z: 0 },
            add(c) { this.children.push(c); },
        }); }
        return {
            Group: mkNode,
            Mesh: function (_geometry, material) {
                const node = mkNode();
                if (material && material.params) node.params = material.params;
                return node;
            },
            CircleGeometry: function () {},
            BoxGeometry: function () {},
            MeshBasicMaterial: function (params) { this.params = params; },
            DoubleSide: 2,
        };
    }

    it('三机位齐全：蓝=default / 红=opposite / 绿=shot 本镜机位', () => {
        const THREE = miniThree();
        const markers = buildAnchorMarkers(THREE,
            { eye: { x: -3, y: 1.55, z: 0 }, target: { x: 0, y: 1.55, z: 0 } },
            { eye: { x: 3, y: 1.55, z: 0 }, target: { x: 0, y: 1.55, z: 0 } },
            { eye: { x: 1.87, y: 1.5, z: 1.5 }, target: { x: 0, y: 1.2, z: -3 } },
        );
        expect(markers).toBeTruthy();
        expect(markers.children).toHaveLength(3);
        expect(markers.children[0].children[0].params.color).toBe(ANCHOR_MARKER_COLOR_DEFAULT);
        expect(markers.children[1].children[0].params.color).toBe(ANCHOR_MARKER_COLOR_OPPOSITE);
        expect(markers.children[2].children[0].params.color).toBe(ANCHOR_MARKER_COLOR_SHOT);
        expect(markers.children[2].children[0].params.color).toBe(0x22c55e);
    });

    it('shot 缺省 fail-open：双锚点行为不变（存量 location 级鸟瞰路径）', () => {
        const THREE = miniThree();
        const two = buildAnchorMarkers(THREE,
            { eye: { x: -3, y: 1.55, z: 0 }, target: { x: 0, y: 1.55, z: 0 } },
            { eye: { x: 3, y: 1.55, z: 0 }, target: { x: 0, y: 1.55, z: 0 } },
        );
        expect(two.children).toHaveLength(2);
        const none = buildAnchorMarkers(THREE, null, null, null);
        expect(none).toBe(null);
    });

    it('绿标机位含地面圆片与朝向短线（与锚点同款样式）', () => {
        const THREE = miniThree();
        const marker = buildAnchorMarker(THREE, {
            eye: { x: 1.87, y: 1.5, z: 1.5 },
            target: { x: 1.87, y: 1.5, z: -1.5 },   // 朝 -Z
        }, ANCHOR_MARKER_COLOR_SHOT);
        expect(marker).toBeTruthy();
        const disc = marker.children[0];
        expect(disc.position.x).toBe(1.87);
        expect(disc.position.z).toBe(1.5);
        expect(marker.children[1]).toBeTruthy();
    });
});

describe('shotCameraFromPrompt / camerasClose（保鲜契约）', () => {
    it('从 three_scene_code 提取最后 setCamera 机位', () => {
        const camera = shotCameraFromPrompt({ three_scene_code: CODE });
        expect(camera.eye).toEqual({ x: 0, y: 1.6, z: 10 });
        expect(camera.target).toEqual({ x: 0, y: 1.6, z: 0 });
        expect(camera.fov).toBe(50);
        expect(shotCameraFromPrompt({})).toBe(null);
        expect(shotCameraFromPrompt({ three_scene_code: 'startScene();' })).toBe(null);
    });

    it('camerasClose：舍入误差容差内一致，真实变化判不一致', () => {
        const base = { eye: { x: 1.87, y: 1.5, z: 1.5 }, target: { x: 0, y: 1.2, z: -3 }, fov: 50 };
        expect(camerasClose(base, { ...base, target: { x: 0.004, y: 1.2, z: -3 }, fov: 50.004 })).toBe(true);
        expect(camerasClose(base, { ...base, eye: { x: 9.9, y: 1.5, z: 1.5 } })).toBe(false);
        expect(camerasClose(base, null)).toBe(false);
        expect(camerasClose(null, base)).toBe(false);
        expect(SHOT_TOPVIEW_CAMERA_TOLERANCE).toBe(0.02);
    });
});

describe('shotTopViewCacheKey（分镜级缓存防串图）', () => {
    const PROMPT = { three_scene_code: CODE, location: { db_id: 10 } };

    it('key 含 location + sceneId + 机位摘要', () => {
        const key = shotTopViewCacheKey(PROMPT, 805);
        expect(key).toBe('10|805|0.00,1.60,10.00,0.00,1.60,0.00');
    });

    it('机位变化 → key 变化（旧缓存自动失效，绝不串图）', () => {
        const moved = { ...PROMPT, three_scene_code: 'startScene();\nsetCamera(2, 1.6, 10, 0, 1.6, 0, 50);' };
        expect(shotTopViewCacheKey(moved, 805)).not.toBe(shotTopViewCacheKey(PROMPT, 805));
    });

    it('不同分镜 key 不同；无机位回退 nocam', () => {
        expect(shotTopViewCacheKey(PROMPT, 803)).not.toBe(shotTopViewCacheKey(PROMPT, 805));
        expect(shotTopViewCacheKey({ three_scene_code: 'startScene();', location: { db_id: 10 } }, 805))
            .toBe('10|805|nocam');
    });
});

describe('shotTopViewFresh（重载复原 + 机位过期判定）', () => {
    it('已有快照且机位一致 → 新鲜（直接复用不重渲染，工作流重载复原）', () => {
        const prompt = {
            three_scene_code: CODE,
            shot_top_view_image: {
                url: '/upload/storyboard/topview/a.png',
                camera: { eye: { x: 0, y: 1.6, z: 10 }, target: { x: 0, y: 1.6, z: 0 }, fov: 50 },
            },
        };
        expect(shotTopViewFresh(prompt)).toBe(true);
    });

    it('机位已改未重渲 → 过期', () => {
        const prompt = {
            three_scene_code: CODE,
            shot_top_view_image: {
                url: '/upload/storyboard/topview/a.png',
                camera: { eye: { x: 9, y: 1.6, z: 10 }, target: { x: 0, y: 1.6, z: 0 }, fov: 50 },
            },
        };
        expect(shotTopViewFresh(prompt)).toBe(false);
    });

    it('无快照/无 url → 不新鲜；代码无 setCamera → 有快照即新鲜', () => {
        expect(shotTopViewFresh({ three_scene_code: CODE })).toBe(false);
        expect(shotTopViewFresh({ three_scene_code: CODE, shot_top_view_image: { url: '' } })).toBe(false);
        expect(shotTopViewFresh({ three_scene_code: 'startScene();', shot_top_view_image: { url: '/a.png' } })).toBe(true);
    });
});

describe('ensureShotTopViewUrl 降级与复原路径', () => {
    it('无 three_scene_code / 无 storyboardId 返回空串且不触发渲染', async () => {
        stateMock.scenes = [{ id: 1, _fullPrompt: { scene_desc: '无空间' } }];
        expect(await ensureShotTopViewUrl(1)).toBe('');
        stateMock.storyboardId = 0;
        stateMock.scenes = [{ id: 1, _fullPrompt: { three_scene_code: CODE, location: { db_id: 4 } } }];
        expect(await ensureShotTopViewUrl(1)).toBe('');
        expect(fetchSpatialPreviewsMock).not.toHaveBeenCalled();
    });

    it('已有新鲜快照直接复用（不重渲染不重上传，重载复原）', async () => {
        stateMock.scenes = [{
            id: 1,
            _fullPrompt: {
                three_scene_code: CODE,
                location: { db_id: 4 },
                shot_top_view_image: {
                    url: '/upload/storyboard/topview/persisted.png',
                    camera: { eye: { x: 0, y: 1.6, z: 10 }, target: { x: 0, y: 1.6, z: 0 }, fov: 50 },
                },
            },
        }];
        expect(await ensureShotTopViewUrl(1)).toBe('/upload/storyboard/topview/persisted.png');
        expect(fetchSpatialPreviewsMock).not.toHaveBeenCalled();
        expect(uploadReferenceImageMock).not.toHaveBeenCalled();
    });

    it('渲染/上传链路异常返回空串，绝不抛错（后端降级无鸟瞰仍注入指令）', async () => {
        stateMock.scenes = [{ id: 1, _fullPrompt: { three_scene_code: CODE, location: { db_id: 4 } } }];
        fetchSpatialPreviewsMock.mockRejectedValue(new Error('previews down'));
        expect(await ensureShotTopViewUrl(1)).toBe('');
    });

    it('图例文案契约：绿=本镜机位、蓝/红=写实照片机位（仅材质）', () => {
        expect(SHOT_TOPVIEW_LEGEND_TEXT).toContain('绿=本镜机位');
        expect(SHOT_TOPVIEW_LEGEND_TEXT).toContain('蓝/红=写实照片机位（仅材质）');
    });
});

const OPPOSITE_CAM = {
    eye: { x: 0.6, y: 1.6, z: 2.6 },
    target: { x: 0.2, y: 1.6, z: -2.6 },
    fov: 45,
};

function mockOppositeReplay({ world = true, opposite = OPPOSITE_CAM } = {}) {
    loadThreeMock.mockResolvedValue({ THREE: true });
    fetchSpatialPreviewsMock.mockResolvedValue([{
        scene_id: 1,
        three_scene: { world_code: world ? 'startScene("更衣室");' : '' },
    }]);
    const actors = {
        李卫国: { visible: true, userData: {}, children: [] },
    };
    const ctx = { anchors: opposite ? { opposite } : {}, cameraInfo: opposite ? null : OPPOSITE_CAM, actors };
    if (world) replayWorldCodeMock.mockReturnValue({ ctx });
    else replayToIndexMock.mockReturnValue({ ctx });
    uploadReferenceImageMock.mockResolvedValue({ success: true, url: '/upload/location/opposite/o1.jpg' });
    return ctx;
}

describe('ensureOppositeViewUrl', () => {
    it('opposite 锚点渲染 16:9、藏人偶、上传成功不写 spatial_reference_image', async () => {
        const scene = { id: 1, _fullPrompt: { three_scene_code: CODE, location: { db_id: 4 } } };
        stateMock.scenes = [scene];
        const ctx = mockOppositeReplay();
        const url = await ensureOppositeViewUrl(1);
        expect(url).toBe('/upload/location/opposite/o1.jpg');
        expect(renderSpatialSnapshotImageMock).toHaveBeenCalledTimes(1);
        expect(renderSpatialSnapshotImageMock.mock.calls[0][3]).toBeCloseTo(16 / 9);
        expect(ctx.actors['李卫国'].visible).toBe(false);
        expect(updateScenePromptMock).not.toHaveBeenCalled();
        expect(scene._fullPrompt.spatial_reference_image).toBeUndefined();
        expect(uploadReferenceImageMock.mock.calls[0][0].name).toContain('scene_opposite_view_4.jpg');
    });

    it('无锚点回退本镜 cameraInfo', async () => {
        stateMock.scenes = [{ id: 1, _fullPrompt: { three_scene_code: CODE, location: { db_id: 4 } } }];
        mockOppositeReplay({ world: false, opposite: null });
        replayToIndexMock.mockReturnValue({
            ctx: { anchors: {}, cameraInfo: OPPOSITE_CAM, actors: {} },
        });
        const url = await ensureOppositeViewUrl(1);
        expect(url).toBe('/upload/location/opposite/o1.jpg');
        expect(replayToIndexMock).toHaveBeenCalled();
        expect(renderSpatialSnapshotImageMock).toHaveBeenCalled();
    });

    it('缓存命中不重渲；world/机位变化失效；reset 清空；失败不缓存', async () => {
        stateMock.scenes = [{ id: 1, _fullPrompt: { three_scene_code: CODE, location: { db_id: 4 } } }];
        mockOppositeReplay();
        expect(await ensureOppositeViewUrl(1)).toBe('/upload/location/opposite/o1.jpg');
        expect(renderSpatialSnapshotImageMock).toHaveBeenCalledTimes(1);
        expect(await ensureOppositeViewUrl(1)).toBe('/upload/location/opposite/o1.jpg');
        expect(renderSpatialSnapshotImageMock).toHaveBeenCalledTimes(1);

        replayWorldCodeMock.mockReturnValue({
            ctx: {
                anchors: { opposite: { ...OPPOSITE_CAM, eye: { ...OPPOSITE_CAM.eye, x: 9 } } },
                actors: {},
            },
        });
        uploadReferenceImageMock.mockResolvedValue({ success: true, url: '/upload/location/opposite/o2.jpg' });
        expect(await ensureOppositeViewUrl(1)).toBe('/upload/location/opposite/o2.jpg');
        expect(renderSpatialSnapshotImageMock).toHaveBeenCalledTimes(2);

        resetTopViewCache();
        uploadReferenceImageMock.mockResolvedValue({ success: true, url: '/upload/location/opposite/o3.jpg' });
        expect(await ensureOppositeViewUrl(1)).toBe('/upload/location/opposite/o3.jpg');

        resetTopViewCache();
        uploadReferenceImageMock.mockResolvedValue({ success: false, error: 'boom' });
        expect(await ensureOppositeViewUrl(1)).toBe('');
        uploadReferenceImageMock.mockResolvedValue({ success: true, url: '/upload/location/opposite/o4.jpg' });
        expect(await ensureOppositeViewUrl(1)).toBe('/upload/location/opposite/o4.jpg');
    });

    it('缓存键能识别 world 与机位变化', () => {
        const a = oppositeViewCacheKey('4', 'startScene();', OPPOSITE_CAM, 1);
        const b = oppositeViewCacheKey('4', 'startScene("x");', OPPOSITE_CAM, 1);
        const c = oppositeViewCacheKey('4', 'startScene();', { ...OPPOSITE_CAM, fov: 30 }, 1);
        expect(a).not.toBe(b);
        expect(a).not.toBe(c);
    });
});
