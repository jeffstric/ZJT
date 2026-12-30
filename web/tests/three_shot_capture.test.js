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
    sceneToPromptPayload: vi.fn((scene) => ({ ...scene._fullPrompt })),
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

function makePreviews(sceneId, actorColorsHash = 'hash-c1', actorColors = null) {
    const previews = [{ scene_id: sceneId, three_scene: { kind: 'three_code' } }];
    Object.assign(previews, { actorColorsHash });
    if (actorColors) Object.assign(previews, { actorColors });
    return previews;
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
    it('CAPTURE_VER 升级为 5（后端颜色表染色 + actor_colors_hash 契约）', () => {
        expect(CAPTURE_VER).toBe(5);
    });

    it('把真实可见性、后端颜色表 hash 与截图同次写回，旧键写 null 且同步本地缓存', async () => {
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
        const actorColorsMap = new Map([
            ['李卫国', { hex: 0x2563eb, colorName: '蓝' }],
            ['王小胖', { hex: 0x38bdf8, colorName: '天蓝' }],
        ]);
        const previews = makePreviews(963, 'hash-c1', actorColorsMap);
        const legacyColors = { version: 1, actors: { 李卫国: { hex: 1, colorName: '旧' } } };
        const scene = {
            id: 963,
            _fullPrompt: {
                three_scene_code: 'setCamera(1.2, 1.6, 0.5, 0.1, 1.5, -2.0, 45);',
                three_shot_actor_colors: legacyColors,
                three_shot_ref_actor_color_hash: 'hash-old',
            },
            promptJson: { three_shot_actor_colors: legacyColors, scene_desc: '保留原字段' },
            raw: { prompt_json: JSON.stringify({ three_shot_actor_colors: legacyColors, keep: 1 }) },
        };
        mocks.loadThree.mockResolvedValue(fakeThree);
        mocks.ensureMannequinTemplate.mockResolvedValue(null);
        mocks.fetchSpatialPreviews.mockResolvedValue(previews);
        mocks.replayToIndex.mockReturnValue({ ctx });
        mocks.uploadReferenceImage.mockResolvedValue({ success: true, url: '/upload/three.png' });
        mocks.updateScenePrompt.mockResolvedValue({ success: true });

        await expect(ensureThreeShotRefImage(scene, { refresh: true })).resolves.toBe(true);

        // 重放显式带上本次 previews 的后端色表（不依赖跨故事板的全局色表）
        expect(mocks.replayToIndex).toHaveBeenCalledWith(fakeThree, previews, 0, actorColorsMap);
        expect(mocks.uploadReferenceImage).toHaveBeenCalledTimes(1);
        expect(mocks.updateScenePrompt).toHaveBeenCalledTimes(1);
        const payload = mocks.updateScenePrompt.mock.calls[0][1];
        expect(payload.three_shot_ref_image).toBe('/upload/three.png');
        expect(payload.three_shot_ref_code_hash)
            .toBe(hashThreeSceneCode(scene._fullPrompt.three_scene_code));
        expect(payload.three_shot_ref_capture_ver).toBe(CAPTURE_VER);
        expect(payload.three_shot_ref_actor_color_hash).toBe('hash-c1');
        expect(payload.three_shot_actor_visibility).toEqual({
            camera: ctx.cameraInfo,
            aspect: 9 / 16,
            actors: { 李卫国: false, 王小胖: true },
        });
        // 旧分支遗留 three_shot_actor_colors 写 null（严禁 delete，JSON_SET 才能覆盖 DB 旧值）
        expect('three_shot_actor_colors' in payload).toBe(true);
        expect(payload.three_shot_actor_colors).toBeNull();
        expect(scene._fullPrompt.three_shot_actor_visibility).toEqual(payload.three_shot_actor_visibility);
        expect(scene._fullPrompt.three_shot_ref_actor_color_hash).toBe('hash-c1');
        expect(scene._fullPrompt.three_shot_actor_colors).toBeNull();
        // scene.promptJson / scene.raw.prompt_json 同步更新截图键，其他字段不动
        expect(scene.promptJson.three_shot_actor_colors).toBeNull();
        expect(scene.promptJson.three_shot_ref_actor_color_hash).toBe('hash-c1');
        expect(scene.promptJson.scene_desc).toBe('保留原字段');
        const rawPrompt = typeof scene.raw.prompt_json === 'string'
            ? JSON.parse(scene.raw.prompt_json)
            : scene.raw.prompt_json;
        expect(rawPrompt.three_shot_actor_colors).toBeNull();
        expect(rawPrompt.three_shot_ref_actor_color_hash).toBe('hash-c1');
        expect(rawPrompt.keep).toBe(1);
    });

    it('three_scene_code 与 code_hash 始终同串写库（防 scene.promptJson 旧代码覆盖）', async () => {
        const { sceneToPromptPayload } = await import('../js/storyboard/adapters.js');
        vi.mocked(sceneToPromptPayload).mockImplementationOnce((scene) => ({
            ...scene._fullPrompt,
            ...scene.promptJson,
        }));
        const ctx = makeCtx();
        ctx.cameraInfo = {
            eye: { x: 0, y: 1.5, z: 4 },
            target: { x: 0, y: 1.5, z: 0 },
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
        const latestCode = 'moveActor(\'甲\', 1, 0); setCamera(0, 1.5, 4, 0, 1.5, 0, 45);';
        const staleCode = 'setCamera(0, 1.5, 9, 0, 1.5, 0, 45);';
        const scene = {
            id: 963,
            _fullPrompt: { three_scene_code: latestCode },
            promptJson: { three_scene_code: staleCode },
        };
        mocks.loadThree.mockResolvedValue({ ...THREE, WebGLRenderer: FakeRenderer });
        mocks.ensureMannequinTemplate.mockResolvedValue(null);
        mocks.fetchSpatialPreviews.mockResolvedValue(makePreviews(963, 'hash-c1'));
        mocks.replayToIndex.mockReturnValue({ ctx });
        mocks.uploadReferenceImage.mockResolvedValue({ success: true, url: '/upload/three_new.png' });
        mocks.updateScenePrompt.mockResolvedValue({ success: true });

        await expect(ensureThreeShotRefImage(scene, { refresh: true })).resolves.toBe(true);
        const payload = mocks.updateScenePrompt.mock.calls[0][1];
        expect(payload.three_scene_code).toBe(latestCode);
        expect(payload.three_shot_ref_code_hash).toBe(hashThreeSceneCode(latestCode));
        expect(scene.promptJson.three_scene_code).toBe(latestCode);
    });

    it('后端未下发非空 actorColorsHash 时不写截图，返回 false', async () => {
        const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
        const scene = { id: 963, _fullPrompt: { three_scene_code: 'setCamera(0, 1.5, 4, 0, 1, 0, 45);' } };
        for (const list of [
            [{ scene_id: 963, three_scene: { kind: 'three_code' } }],   // 无 actorColorsHash
            makePreviews(963, ''),                                       // 空字符串 hash
            makePreviews(963, null),                                     // null hash
        ]) {
            mocks.fetchSpatialPreviews.mockResolvedValueOnce(list);
            await expect(ensureThreeShotRefImage(scene, { refresh: true })).resolves.toBe(false);
        }
        expect(warnSpy).toHaveBeenCalledTimes(3);
        expect(mocks.loadThree).not.toHaveBeenCalled();
        expect(mocks.uploadReferenceImage).not.toHaveBeenCalled();
        expect(mocks.updateScenePrompt).not.toHaveBeenCalled();
        warnSpy.mockRestore();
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

const THREE_CODE = 'setCamera(1.2, 1.6, 0.5, 0.1, 1.5, -2.0, 45);';

function freshShotPrompt(extra = {}) {
    return {
        three_scene_code: THREE_CODE,
        three_shot_ref_image: '/upload/three.png',
        three_shot_ref_code_hash: hashThreeSceneCode(THREE_CODE),
        three_shot_ref_capture_ver: CAPTURE_VER,
        three_shot_ref_actor_color_hash: 'hash-c1',
        ...extra,
    };
}

describe('shouldRecaptureShotRef（重拍判定：缺图 / hash 过期 / ver 过期 / 配色 hash 不一致）', () => {
    it('无 3D 代码 → 不重拍（非空间镜不打扰）', () => {
        expect(shouldRecaptureShotRef({})).toBe(false);
        expect(shouldRecaptureShotRef(null)).toBe(false);
        expect(shouldRecaptureShotRef({ three_shot_ref_image: '/a.png' })).toBe(false);
    });

    it('图 + 代码 hash + ver + 配色 hash 全一致 → 不重拍（正常快路径）', () => {
        expect(shouldRecaptureShotRef(freshShotPrompt())).toBe(false);
        expect(shouldRecaptureShotRef(freshShotPrompt(), { actorColorsHash: 'hash-c1' })).toBe(false);
        // 入参 actorColorsHash 为空时只要求落库 hash 非空字符串
        expect(shouldRecaptureShotRef(freshShotPrompt(), { actorColorsHash: '' })).toBe(false);
    });

    it('缺截图 → 重拍', () => {
        expect(shouldRecaptureShotRef(freshShotPrompt({ three_shot_ref_image: '' }))).toBe(true);
    });

    it('代码 hash 过期 → 重拍（机位/姿态变化后重渲）', () => {
        expect(shouldRecaptureShotRef(freshShotPrompt({ three_shot_ref_code_hash: 'hstale' }))).toBe(true);
    });

    it('无 capture_ver / ver 过期或为 null → 重拍', () => {
        const legacy = freshShotPrompt();
        delete legacy.three_shot_ref_capture_ver;
        expect(shouldRecaptureShotRef(legacy)).toBe(true);
        expect(shouldRecaptureShotRef(freshShotPrompt({ three_shot_ref_capture_ver: CAPTURE_VER - 1 }))).toBe(true);
        expect(shouldRecaptureShotRef(freshShotPrompt({ three_shot_ref_capture_ver: null }))).toBe(true);
    });

    it('缺 three_shot_ref_actor_color_hash 或为空串/null → 重拍（旧 three_shot_actor_colors 不算数）', () => {
        const legacy = freshShotPrompt({ three_shot_actor_colors: { version: 1, actors: {} } });
        delete legacy.three_shot_ref_actor_color_hash;
        expect(shouldRecaptureShotRef(legacy)).toBe(true);
        expect(shouldRecaptureShotRef(freshShotPrompt({ three_shot_ref_actor_color_hash: '' }))).toBe(true);
        expect(shouldRecaptureShotRef(freshShotPrompt({ three_shot_ref_actor_color_hash: null }))).toBe(true);
    });

    it('入参 actorColorsHash 非空且与落库不一致 → 重拍；一致 → 复用', () => {
        expect(shouldRecaptureShotRef(freshShotPrompt(), { actorColorsHash: 'hash-c2' })).toBe(true);
        expect(shouldRecaptureShotRef(freshShotPrompt(), { actorColorsHash: 'hash-c1' })).toBe(false);
    });

    it('refresh: true → 无条件重拍（单镜手动重拍）', () => {
        expect(shouldRecaptureShotRef(freshShotPrompt(), { refresh: true })).toBe(true);
    });
});

describe('ensureThreeShotRefImage ver 契约（批量路径 refresh:false 自愈）', () => {
    /** 一镜一带机位的 3D 代码 + 离屏渲染/上传/写回全桩；返回 { scene, ctx, previews, payloadOf }。 */
    function setupCapture(uploadedUrl, { actorColorsHash = 'hash-c1', promptExtra = {} } = {}) {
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
        const scene = {
            id: 964,
            _fullPrompt: freshShotPrompt({
                three_shot_ref_image: '/upload/three_old.png',
                ...promptExtra,
            }),
        };
        const previews = makePreviews(964, actorColorsHash);
        mocks.loadThree.mockResolvedValue(fakeThree);
        mocks.ensureMannequinTemplate.mockResolvedValue(null);
        mocks.fetchSpatialPreviews.mockResolvedValue(previews);
        mocks.replayToIndex.mockReturnValue({ ctx });
        mocks.uploadReferenceImage.mockResolvedValue({ success: true, url: uploadedUrl });
        mocks.updateScenePrompt.mockResolvedValue({ success: true });
        return { scene, ctx, previews, payloadOf: () => mocks.updateScenePrompt.mock.calls[0][1] };
    }

    it('配色 hash 与后端一致且 ver/代码 hash 新鲜 → 复用不重拍', async () => {
        const { scene } = setupCapture('/upload/three_new.png');
        expect(await ensureThreeShotRefImage(scene, { refresh: false })).toBe(false);
        expect(mocks.uploadReferenceImage).not.toHaveBeenCalled();
        expect(mocks.updateScenePrompt).not.toHaveBeenCalled();
    });

    it('配色 hash 与后端不一致 → 重拍并写入后端当前 actorColorsHash', async () => {
        const { scene, payloadOf } = setupCapture('/upload/three_new.png', {
            promptExtra: { three_shot_ref_actor_color_hash: 'hash-old-palette' },
        });

        await expect(ensureThreeShotRefImage(scene, { refresh: false })).resolves.toBe(true);

        expect(mocks.uploadReferenceImage).toHaveBeenCalledTimes(1);
        const payload = payloadOf();
        expect(payload.three_shot_ref_image).toBe('/upload/three_new.png');
        expect(payload.three_shot_ref_capture_ver).toBe(CAPTURE_VER);
        expect(payload.three_shot_ref_actor_color_hash).toBe('hash-c1');
        expect(scene._fullPrompt.three_shot_ref_actor_color_hash).toBe('hash-c1');
        expect(shouldRecaptureShotRef(scene._fullPrompt, { actorColorsHash: 'hash-c1' })).toBe(false);
    });

    it('旧 three_shot_actor_colors 截图缺 actor_color_hash → 重拍写新契约并把旧键清成 null', async () => {
        const { scene, payloadOf } = setupCapture('/upload/three_new.png', {
            promptExtra: {
                three_shot_actor_colors: { version: 1, actors: { 甲: { hex: 1, colorName: '蓝' } } },
            },
        });
        delete scene._fullPrompt.three_shot_ref_actor_color_hash;

        await expect(ensureThreeShotRefImage(scene, { refresh: false })).resolves.toBe(true);
        const payload = payloadOf();
        expect(payload.three_shot_ref_actor_color_hash).toBe('hash-c1');
        expect(payload.three_shot_actor_colors).toBeNull();
        expect(scene._fullPrompt.three_shot_actor_colors).toBeNull();
    });

    it('等 GLB 环境超时拍出的帧缺房间 → capture_ver 写 null（覆盖 DB 旧值），仍判需要重拍（自愈）', async () => {
        const { scene, payloadOf } = setupCapture('/upload/three_timeout.png', {
            promptExtra: { three_shot_ref_capture_ver: CAPTURE_VER },
        });
        awaitEnvGroups.mockImplementationOnce(async (ctx) => {
            ctx.envAwaitTimedOut = true;
            return ctx;
        });

        await expect(ensureThreeShotRefImage(scene, { refresh: true })).resolves.toBe(true);

        const payload = payloadOf();
        expect(payload.three_shot_ref_image).toBe('/upload/three_timeout.png');
        expect('three_shot_ref_capture_ver' in payload).toBe(true);
        expect(payload.three_shot_ref_capture_ver).toBeNull();
        expect(scene._fullPrompt.three_shot_ref_capture_ver).toBeNull();
        expect(shouldRecaptureShotRef(payload, { actorColorsHash: 'hash-c1' })).toBe(true);
    });

    it('无可见角色时 three_shot_actor_visibility 写 null（覆盖旧值，不 delete）', async () => {
        const { scene, payloadOf } = setupCapture('/upload/three_empty.png', {
            promptExtra: {
                three_shot_actor_visibility: { camera: { fov: 50 }, aspect: 1, actors: { 旧角色: true } },
            },
        });

        await expect(ensureThreeShotRefImage(scene, { refresh: true })).resolves.toBe(true);

        const payload = payloadOf();
        expect('three_shot_actor_visibility' in payload).toBe(true);
        expect(payload.three_shot_actor_visibility).toBeNull();
        expect(scene._fullPrompt.three_shot_actor_visibility).toBeNull();
    });

    it('渲染前等待 GLB 环境任务（不等=缺房间空帧）', async () => {
        const { scene } = setupCapture('/upload/three_env.png');
        await ensureThreeShotRefImage(scene, { refresh: true });
        expect(awaitEnvGroups).toHaveBeenCalledTimes(1);
    });
});
