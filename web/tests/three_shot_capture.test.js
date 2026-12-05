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

const {
    ensureThreeShotRefImage,
    hashThreeSceneCode,
    measureShotActorVisibility,
} = await import('../js/storyboard/three_shot_capture.js');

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
    it('把真实可见性与截图同次写回 prompt_json', async () => {
        const ctx = makeCtx();
        addActor(ctx, '李卫国', { x: 0.15, z: -0.45 }, 0.3);
        addActor(ctx, '王小胖', { x: 0.0, z: -2.0 }, 0.3);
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
        expect(payload.three_shot_actor_visibility).toEqual({
            camera: ctx.cameraInfo,
            aspect: 9 / 16,
            actors: { 李卫国: false, 王小胖: true },
        });
        expect(scene._fullPrompt.three_shot_actor_visibility).toEqual(payload.three_shot_actor_visibility);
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
