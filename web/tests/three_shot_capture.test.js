/**
 * 3D 机位截图的真实角色视锥可见性测试。
 *
 * 覆盖：
 * - 普通网格按真实顶点投影：板 24 分镜 5 同类几何下，中心出画且网格未入画的角色不可见；
 * - 中心出画但真实网格伸入画缘的角色可见（不再用固定人宽猜）；
 * - 蒙皮人偶走 r128 boneTransform；
 * - ensure 把 {camera, aspect, actors} 与 three_shot_ref_image 同次写回 prompt_json。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createRequire } from 'node:module';

const THREE = createRequire(import.meta.url)('../assets/vendor/three.min.js');

const mocks = vi.hoisted(() => ({
    loadThree: vi.fn(),
    fetchSpatialPreviews: vi.fn(),
    replayToIndex: vi.fn(),
    ensureMannequinTemplate: vi.fn(),
    uploadReferenceImage: vi.fn(),
    updateScenePrompt: vi.fn(),
}));

vi.mock('../js/storyboard/spatial_3d_preview.js', () => ({
    loadThree: mocks.loadThree,
    fetchSpatialPreviews: mocks.fetchSpatialPreviews,
    replayToIndex: mocks.replayToIndex,
    isCodePreview: (preview) => Boolean(preview?.three_scene),
    previewAspect: () => 9 / 16,
}));
vi.mock('../js/storyboard/spatial_mannequin_glb.js', () => ({
    ensureMannequinTemplate: mocks.ensureMannequinTemplate,
}));
vi.mock('../js/storyboard/api.js', () => ({
    uploadReferenceImage: mocks.uploadReferenceImage,
    updateScenePrompt: mocks.updateScenePrompt,
}));
vi.mock('../js/storyboard/spatial_camera_edit.js', () => ({
    normalizeCamera: (camera) => ({
        eye: { ...camera.eye },
        target: { ...camera.target },
        fov: Number(camera.fov),
    }),
}));
vi.mock('../js/storyboard/adapters.js', () => ({
    sceneToPromptPayload: (scene) => ({ ...scene._fullPrompt }),
}));
vi.mock('../js/storyboard/state.js', () => ({
    default: { storyboardId: 24, workflowRatio: '9:16' },
    isSpatialGenerationAvailable: () => true,
}));
// 等环境：默认走真实实现（ctx 无 envPending 立即返回），超时用例按次替换
vi.mock('../js/storyboard/spatial_env_glb.js', async (importOriginal) => {
    const actual = await importOriginal();
    return { ...actual, awaitEnvGroups: vi.fn(actual.awaitEnvGroups) };
});

const {
    ensureThreeShotRefImage,
    hashThreeSceneCode,
    measureShotActorVisibility,
    shouldRecaptureShotRef,
    CAPTURE_VER,
    ACTOR_COLORS_VER,
} = await import('../js/storyboard/three_shot_capture.js');
const { awaitEnvGroups } = await import('../js/storyboard/spatial_env_glb.js');

function makeShotCamera() {
    const camera = new THREE.PerspectiveCamera(45, 9 / 16, 0.05, 200);
    camera.position.set(1.2, 1.6, 0.5);
    camera.lookAt(0.1, 1.5, -2.0);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld(true);
    return camera;
}

function addActor(ctx, name, position, width = 0.3) {
    const group = new THREE.Group();
    const mesh = new THREE.Mesh(
        new THREE.BoxGeometry(width, 1.7, 0.3),
        new THREE.MeshBasicMaterial(),
    );
    mesh.position.y = 0.85;
    group.add(mesh);
    group.position.set(position.x, 0, position.z);
    ctx.root.add(group);
    ctx.actors[name] = group;
    return group;
}

function makeCtx() {
    const root = new THREE.Group();
    const ctx = { root, actors: {}, shotCamera: makeShotCamera() };
    return ctx;
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('measureShotActorVisibility', () => {
    it('板24分镜5同类竖屏几何：李卫国真实出画、王小胖在画面内', () => {
        const ctx = makeCtx();
        addActor(ctx, '李卫国', { x: 0.15, z: -0.45 }, 0.3);
        addActor(ctx, '王小胖', { x: 0.0, z: -2.0 }, 0.3);

        expect(measureShotActorVisibility(THREE, ctx)).toEqual({
            李卫国: false,
            王小胖: true,
        });
    });

    it('中心出画但真实网格伸入画缘时判可见', () => {
        const ctx = makeCtx();
        addActor(ctx, '边缘角色', { x: -1.5, z: 0 }, 1.4);
        ctx.shotCamera = new THREE.PerspectiveCamera(45, 9 / 16, 0.05, 200);
        ctx.shotCamera.position.set(0, 1.6, -4);
        ctx.shotCamera.lookAt(0, 1.1, 0);
        ctx.shotCamera.updateProjectionMatrix();
        ctx.shotCamera.updateMatrixWorld(true);

        expect(measureShotActorVisibility(THREE, ctx)).toEqual({ 边缘角色: true });
    });

    it('蒙皮人偶用 boneTransform 后的当前姿态顶点', () => {
        const ctx = makeCtx();
        const group = addActor(ctx, '蒙皮角色', { x: 0.0, z: -2.0 }, 0.3);
        const mesh = group.children[0];
        mesh.isSkinnedMesh = true;
        mesh.boneTransform = vi.fn((index, vertex) => vertex);

        expect(measureShotActorVisibility(THREE, ctx)).toEqual({ 蒙皮角色: true });
        expect(mesh.boneTransform).toHaveBeenCalled();
    });
});

describe('ensureThreeShotRefImage', () => {
    it('把真实可见性、实际人偶颜色与截图同次写回 prompt_json', async () => {
        const ctx = makeCtx();
        addActor(ctx, '李卫国', { x: 0.15, z: -0.45 }, 0.3);
        addActor(ctx, '王小胖', { x: 0.0, z: -2.0 }, 0.3);
        ctx.actors['李卫国'].userData.actorColor = 0x2563eb;
        ctx.actors['王小胖'].userData.actorColor = 0x38bdf8;
        ctx.cameraInfo = {
            eye: { x: 1.2, y: 1.6, z: 0.5 },
            target: { x: 0.1, y: 1.5, z: -2.0 },
            fov: 45,
        };

        class FakeRenderer {
            domElement = { toDataURL: () => 'data:image/png;base64,AAA' };
            setSize() {}
            setClearColor() {}
            render() {}
            dispose() {}
            forceContextLoss() {}
        }
        const fakeThree = { ...THREE, WebGLRenderer: FakeRenderer };
        const scene = {
            id: 963,
            _fullPrompt: { three_scene_code: 'setCamera(1.2, 1.6, 0.5, 0.1, 1.5, -2.0, 45);' },
        };
        mocks.loadThree.mockResolvedValue(fakeThree);
        mocks.ensureMannequinTemplate.mockResolvedValue(null);
        mocks.fetchSpatialPreviews.mockResolvedValue([
            { scene_id: 963, three_scene: { kind: 'three_code' } },
        ]);
        mocks.replayToIndex.mockReturnValue({ ctx });
        mocks.uploadReferenceImage.mockResolvedValue({ success: true, url: '/upload/three.png' });
        mocks.updateScenePrompt.mockResolvedValue({ success: true });

        await expect(ensureThreeShotRefImage(scene, { refresh: true })).resolves.toBe(true);

        expect(mocks.uploadReferenceImage).toHaveBeenCalledTimes(1);
        expect(mocks.updateScenePrompt).toHaveBeenCalledTimes(1);
        const payload = mocks.updateScenePrompt.mock.calls[0][1];
        expect(payload.three_shot_ref_image).toBe('/upload/three.png');
        expect(payload.three_shot_ref_capture_ver).toBe(CAPTURE_VER);
        expect(payload.three_shot_actor_visibility).toEqual({
            camera: ctx.cameraInfo,
            aspect: 9 / 16,
            actors: { 李卫国: false, 王小胖: true },
        });
        expect(scene._fullPrompt.three_shot_actor_visibility).toEqual(payload.three_shot_actor_visibility);
        expect(payload.three_shot_actor_colors).toEqual({
            version: ACTOR_COLORS_VER,
            actors: {
                李卫国: { hex: 0x2563eb, colorName: '蓝' },
                王小胖: { hex: 0x38bdf8, colorName: '天蓝' },
            },
        });
        expect(scene._fullPrompt.three_shot_actor_colors).toEqual(payload.three_shot_actor_colors);
    });
});

describe('three scene code hash (截图保鲜)', () => {
    it('same code is stable and any camera/pose change yields a different hash', () => {
        const base = "moveActor('程婉', 1.2, 2.0, {facing: 24});\nsetCamera(2.88, 1.55, 1.67, 1.2, 1.12, 2, 45);";
        expect(hashThreeSceneCode(base)).toBe(hashThreeSceneCode(base));
        expect(hashThreeSceneCode(base)).toMatch(/^h[0-9a-z]+$/);
        expect(hashThreeSceneCode(base.replace('1.12', '0.62'))).not.toBe(hashThreeSceneCode(base));
        expect(hashThreeSceneCode(base.replace('{facing: 24}', '{facing: 24, pose: 1}')))
            .not.toBe(hashThreeSceneCode(base));
        expect(hashThreeSceneCode('')).toBe(hashThreeSceneCode(''));
    });
});

describe('shouldRecaptureShotRef（重拍判定：缺图 / hash 过期 / ver 过期）', () => {
    const CODE = 'setCamera(1.2, 1.6, 0.5, 0.1, 1.5, -2.0, 45);';
    const BASE = {
        three_scene_code: CODE,
        three_shot_ref_image: '/upload/three.png',
        three_shot_ref_code_hash: hashThreeSceneCode(CODE),
        three_shot_ref_capture_ver: CAPTURE_VER,
        three_shot_actor_colors: { version: ACTOR_COLORS_VER, actors: {} },
    };

    it('无 3D 代码 → 不重拍（非空间镜不打扰）', () => {
        expect(shouldRecaptureShotRef({})).toBe(false);
        expect(shouldRecaptureShotRef(null)).toBe(false);
        expect(shouldRecaptureShotRef({ three_shot_ref_image: '/a.png' })).toBe(false);
    });

    it('图 + hash + ver 全一致 → 不重拍（正常快路径）', () => {
        expect(shouldRecaptureShotRef({ ...BASE })).toBe(false);
    });

    it('缺截图 → 重拍', () => {
        expect(shouldRecaptureShotRef({ ...BASE, three_shot_ref_image: '' })).toBe(true);
    });

    it('代码 hash 过期 → 重拍（机位/姿态变化后重渲）', () => {
        expect(shouldRecaptureShotRef({ ...BASE, three_shot_ref_code_hash: 'hstale' })).toBe(true);
    });

    it('无 capture_ver（修复前旧截图）→ 重拍（缺房间空帧自愈）', () => {
        const legacy = { ...BASE };
        delete legacy.three_shot_ref_capture_ver;
        expect(shouldRecaptureShotRef(legacy)).toBe(true);
    });

    it('同 capture_ver 但缺颜色映射 → 重拍补齐（空角色镜也写空映射）', () => {
        const legacy = { ...BASE };
        delete legacy.three_shot_actor_colors;
        expect(shouldRecaptureShotRef(legacy)).toBe(true);
        expect(shouldRecaptureShotRef({
            ...BASE,
            three_shot_actor_colors: { version: ACTOR_COLORS_VER, actors: null },
        })).toBe(true);
    });

    it('refresh: true → 无条件重拍（单镜手动重拍）', () => {
        expect(shouldRecaptureShotRef({ ...BASE }, { refresh: true })).toBe(true);
    });
});

describe('ensureThreeShotRefImage ver 契约（批量路径 refresh:false 自愈）', () => {
    /** 一镜一带机位的 3D 代码 + 离屏渲染/上传/写回全桩；返回 { scene, ctx, payloadOf }。 */
    function setupCapture(uploadedUrl) {
        const ctx = makeCtx();
        ctx.cameraInfo = {
            eye: { x: 1.2, y: 1.6, z: 0.5 },
            target: { x: 0.1, y: 1.5, z: -2.0 },
            fov: 45,
        };

        class FakeRenderer {
            domElement = { toDataURL: () => 'data:image/png;base64,AAA' };
            setSize() {}
            setClearColor() {}
            render() {}
            dispose() {}
            forceContextLoss() {}
        }
        const fakeThree = { ...THREE, WebGLRenderer: FakeRenderer };
        const code = 'setCamera(1.2, 1.6, 0.5, 0.1, 1.5, -2.0, 45);';
        const scene = {
            id: 964,
            _fullPrompt: {
                three_scene_code: code,
                three_shot_ref_image: '/upload/three_old.png',
                three_shot_ref_code_hash: hashThreeSceneCode(code),
                // 无 three_shot_ref_capture_ver：修复前同步渲染的旧截图（缺房间）
            },
        };
        mocks.loadThree.mockResolvedValue(fakeThree);
        mocks.ensureMannequinTemplate.mockResolvedValue(null);
        mocks.fetchSpatialPreviews.mockResolvedValue([
            { scene_id: 964, three_scene: { kind: 'three_code' } },
        ]);
        mocks.replayToIndex.mockReturnValue({ ctx });
        mocks.uploadReferenceImage.mockResolvedValue({ success: true, url: uploadedUrl });
        mocks.updateScenePrompt.mockResolvedValue({ success: true });
        return { scene, ctx, payloadOf: () => mocks.updateScenePrompt.mock.calls[0][1] };
    }

    it('无 capture_ver 的旧截图 → 仍重拍并写回新 ver', async () => {
        const { scene, payloadOf } = setupCapture('/upload/three_new.png');

        await expect(ensureThreeShotRefImage(scene, { refresh: false })).resolves.toBe(true);

        expect(mocks.uploadReferenceImage).toHaveBeenCalledTimes(1);
        const payload = payloadOf();
        expect(payload.three_shot_ref_image).toBe('/upload/three_new.png');
        expect(payload.three_shot_ref_capture_ver).toBe(CAPTURE_VER);
        // scene._fullPrompt 原位更新：下次批量判定直接新鲜
        expect(scene._fullPrompt.three_shot_ref_capture_ver).toBe(CAPTURE_VER);
        expect(shouldRecaptureShotRef(scene._fullPrompt)).toBe(false);
    });

    it('等 GLB 环境超时拍出的帧缺房间 → 不落 ver，仍判需要重拍（自愈）', async () => {
        const { scene, payloadOf } = setupCapture('/upload/three_timeout.png');
        awaitEnvGroups.mockImplementationOnce(async (ctx) => {
            ctx.envAwaitTimedOut = true;
            return ctx;
        });

        await expect(ensureThreeShotRefImage(scene, { refresh: true })).resolves.toBe(true);

        const payload = payloadOf();
        expect(payload.three_shot_ref_image).toBe('/upload/three_timeout.png');
        expect('three_shot_ref_capture_ver' in payload).toBe(false);
        expect(shouldRecaptureShotRef(payload)).toBe(true);
    });

    it('渲染前等待 GLB 环境任务（不等=缺房间空帧）', async () => {
        const { scene } = setupCapture('/upload/three_env.png');
        await ensureThreeShotRefImage(scene, { refresh: true });
        expect(awaitEnvGroups).toHaveBeenCalledTimes(1);
    });
});
