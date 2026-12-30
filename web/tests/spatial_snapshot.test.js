/**
 * 3D 空间参考图（spatial_snapshot）单元测试。
 *
 * 行为覆盖：
 * - 保鲜纯函数：camerasMatch / codeCameraFromPrompt / snapshotFresh
 *   （rewriteSetCamera 2 位小数舍入往返必须判新鲜）。
 * - 生成链路：mock 重放上下文与 fake THREE 引擎验证
 *   generateSpatialSnapshotForScene 全链（渲染→上传→写回 prompt_json）。
 * - ensure 批量：无 3D 空间/已新鲜分镜不触发拉取；单镜失败不阻断其余。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';

const fetchSpatialPreviewsMock = vi.fn();
const loadThreeMock = vi.fn();
const replayToIndexMock = vi.fn();
const uploadReferenceImageMock = vi.fn();
const updateScenePromptMock = vi.fn();
const showToastMock = vi.fn();

const stateMock = {
    scenes: [],
    storyboardId: 77,
    workflowRatio: '16:9',
};

vi.mock('../js/storyboard/state.js', () => ({ default: stateMock }));
vi.mock('../js/storyboard/api.js', () => ({
    updateScenePrompt: updateScenePromptMock,
    uploadReferenceImage: uploadReferenceImageMock,
}));
vi.mock('../js/storyboard/utils.js', () => ({
    showToast: showToastMock,
    t: (key, fallback) => fallback,
}));
vi.mock('../js/storyboard/spatial_3d_preview.js', () => ({
    fetchSpatialPreviews: fetchSpatialPreviewsMock,
    isCodePreview: (preview) => !!(preview && preview.three_scene && preview.three_scene.kind === 'three_code'),
    loadThree: loadThreeMock,
    previewAspect: () => 16 / 9,
    replayToIndex: replayToIndexMock,
}));

const {
    camerasMatch,
    codeCameraFromPrompt,
    ensureSpatialSnapshots,
    generateSpatialSnapshotForScene,
    saveSpatialSnapshot,
    snapshotFresh,
} = await import('../js/storyboard/spatial_snapshot.js');

const CODE = [
    "startScene('巷口');",
    "makeActor('奶酪', -0.55, 0.3);",
    'setCamera(-1.8, 1.2, 0.5, 0, 0.9, 0, 55);',
].join('\n');

function camera(overrides = {}) {
    return {
        eye: { x: -1.8, y: 1.2, z: 0.5 },
        target: { x: 0, y: 0.9, z: 0 },
        fov: 55,
        ...overrides,
    };
}

function makeScene(id, prompt) {
    return { id, _fullPrompt: prompt };
}

/** fake THREE：no-op 场景图 + toDataURL 恒定返回合法 dataURL。 */
function makeFakeThree() {
    class FakeObj {
        constructor() {
            this.children = [];
            this.parent = null;
            this.position = { set() {} };
        }
        add(child) {
            if (child.parent) {
                const siblings = child.parent.children;
                const at = siblings.indexOf(child);
                if (at >= 0) siblings.splice(at, 1);
            }
            child.parent = this;
            this.children.push(child);
            return this;
        }
        remove(child) {
            const at = this.children.indexOf(child);
            if (at >= 0) this.children.splice(at, 1);
            child.parent = null;
        }
        lookAt() {}
    }
    return {
        Object3D: FakeObj,
        Group: class extends FakeObj {},
        Scene: class extends FakeObj {
            background = null;
        },
        Color: class {},
        HemisphereLight: class extends FakeObj {},
        DirectionalLight: class extends FakeObj {},
        WebGLRenderer: class {
            domElement = { toDataURL: () => 'data:image/jpeg;base64,AAA' };
            setPixelRatio() {}
            setSize() {}
            render() {}
            dispose() {}
            forceContextLoss() {}
        },
    };
}

function makeReplayCtx(cam = camera()) {
    return {
        root: { parent: null },
        shotCamera: {
            aspect: 1,
            fov: cam.fov,
            position: { set() {} },
            lookAt() {},
            updateProjectionMatrix() {},
        },
        cameraInfo: cam,
        actors: {},
        props: {},
        stage: {},
    };
}

function resetMocks() {
    fetchSpatialPreviewsMock.mockReset();
    loadThreeMock.mockReset();
    replayToIndexMock.mockReset();
    uploadReferenceImageMock.mockReset();
    updateScenePromptMock.mockReset();
    showToastMock.mockReset();
}

beforeEach(() => {
    resetMocks();
    stateMock.scenes = [];
});

describe('保鲜纯函数', () => {
    it('camerasMatch 容差内一致 / 超容差不一致', () => {
        expect(camerasMatch(camera(), camera())).toBe(true);
        const rounded = camera({ target: { x: 0.004, y: 0.9, z: 0 }, fov: 55.01 });
        expect(camerasMatch(camera(), rounded)).toBe(true);
        expect(camerasMatch(camera(), camera({ eye: { x: -1.8, y: 3.0, z: 0.5 } }))).toBe(false);
        expect(camerasMatch(camera(), null)).toBe(false);
        expect(camerasMatch(null, camera())).toBe(false);
    });

    it('codeCameraFromPrompt 解析最后 setCamera，缺省 fov=50', () => {
        const parsed = codeCameraFromPrompt({ three_scene_code: CODE });
        expect(parsed).toEqual(camera());
        const noFov = codeCameraFromPrompt({ three_scene_code: 'setCamera(1, 2, 3, 0, 1, 0);' });
        expect(noFov.fov).toBe(50);
        expect(codeCameraFromPrompt({ three_scene_code: '' })).toBeNull();
        expect(codeCameraFromPrompt({})).toBeNull();
        expect(codeCameraFromPrompt({ three_scene_code: 'camera.position.set(1,2,3);' })).toBeNull();
    });

    it('rewriteSetCamera 舍入往返后快照仍判新鲜（核心保鲜闭环）', async () => {
        const { rewriteSetCamera } = await import('../js/storyboard/spatial_camera_edit.js');
        // 用户改机位（任意精度）→ 写回代码（2 位小数）→ 快照存原始机位
        const edited = camera({ eye: { x: -2.3456, y: 1.6789, z: 0.5 } });
        const rewrittenCode = rewriteSetCamera(CODE, edited);
        const prompt = {
            three_scene_code: rewrittenCode,
            spatial_reference_image: { url: 'https://cdn.test/s.jpg', camera: edited },
        };
        expect(snapshotFresh(prompt)).toBe(true);
    });

    it('snapshotFresh：无快照 false / 新鲜 true / 过期 false / 代码不可比对 true', () => {
        expect(snapshotFresh({ three_scene_code: CODE })).toBe(false);
        expect(snapshotFresh({})).toBe(false);
        expect(snapshotFresh({
            three_scene_code: CODE,
            spatial_reference_image: { url: 'https://cdn.test/s.jpg', camera: camera() },
        })).toBe(true);
        expect(snapshotFresh({
            three_scene_code: CODE,
            spatial_reference_image: {
                url: 'https://cdn.test/s.jpg',
                camera: camera({ eye: { x: 9, y: 1.2, z: 0.5 } }),
            },
        })).toBe(false);
        // 代码无 setCamera（无法比对）：有快照即视为新鲜（与后端口径一致）
        expect(snapshotFresh({
            three_scene_code: 'camera.position.set(1,2,3);',
            spatial_reference_image: { url: 'https://cdn.test/s.jpg', camera: camera() },
        })).toBe(true);
    });
});

describe('生成链路', () => {
    it('generateSpatialSnapshotForScene：渲染→上传→写回 prompt_json', async () => {
        const scene = makeScene(1, { three_scene_code: CODE, scene_desc: '巷口对峙' });
        stateMock.scenes = [scene];
        const previews = [
            { scene_id: 1, three_scene: { kind: 'three_code', code: CODE } },
        ];
        const actorColors = new Map([['奶酪', { hex: 0x2563eb, colorName: '蓝' }]]);
        Object.assign(previews, { actorColors });
        fetchSpatialPreviewsMock.mockResolvedValue(previews);
        loadThreeMock.mockResolvedValue(makeFakeThree());
        replayToIndexMock.mockReturnValue({ ctx: makeReplayCtx(), chainStart: 0, chainLength: 1 });
        uploadReferenceImageMock.mockResolvedValue({ success: true, url: 'https://cdn.test/up.jpg' });
        updateScenePromptMock.mockResolvedValue({ success: true });

        const result = await generateSpatialSnapshotForScene(1);

        expect(result.status).toBe('generated');
        expect(replayToIndexMock).toHaveBeenCalledWith(expect.anything(), previews, 0, actorColors);
        expect(result.url).toBe('https://cdn.test/up.jpg');
        expect(uploadReferenceImageMock).toHaveBeenCalledTimes(1);
        const payload = updateScenePromptMock.mock.calls[0][1];
        expect(payload.three_scene_code).toBe(CODE);
        expect(payload.spatial_reference_image.url).toBe('https://cdn.test/up.jpg');
        expect(payload.spatial_reference_image.camera).toEqual(camera());
        expect(payload.spatial_reference_image.generated_at).toBeTruthy();
        // 本地 state 同步更新（后续 ensure 复用，避免重复上传）
        expect(scene._fullPrompt.spatial_reference_image.url).toBe('https://cdn.test/up.jpg');
    });

    it('已新鲜分镜默认跳过，force=true 强制重渲', async () => {
        const freshPrompt = {
            three_scene_code: CODE,
            spatial_reference_image: { url: 'https://cdn.test/s.jpg', camera: camera() },
        };
        const scene = makeScene(1, freshPrompt);
        stateMock.scenes = [scene];

        const skipped = await generateSpatialSnapshotForScene(1);
        expect(skipped).toEqual({ status: 'skipped', reason: 'fresh' });
        expect(fetchSpatialPreviewsMock).not.toHaveBeenCalled();

        fetchSpatialPreviewsMock.mockResolvedValue([
            { scene_id: 1, three_scene: { kind: 'three_code', code: CODE } },
        ]);
        loadThreeMock.mockResolvedValue(makeFakeThree());
        replayToIndexMock.mockReturnValue({ ctx: makeReplayCtx(), chainStart: 0, chainLength: 1 });
        uploadReferenceImageMock.mockResolvedValue({ success: true, url: 'https://cdn.test/up2.jpg' });
        updateScenePromptMock.mockResolvedValue({ success: true });

        const forced = await generateSpatialSnapshotForScene(1, { force: true });
        expect(forced.status).toBe('generated');
        expect(forced.url).toBe('https://cdn.test/up2.jpg');
    });

    it('saveSpatialSnapshot：缺分镜数据抛错，不误写其他分镜', async () => {
        stateMock.scenes = [];
        await expect(saveSpatialSnapshot(999, 'data:image/jpeg;base64,AAA', camera()))
            .rejects.toThrow(/分镜数据缺失/);
        expect(updateScenePromptMock).not.toHaveBeenCalled();
    });

    it('上传失败抛出后端错误信息', async () => {
        const scene = makeScene(1, { three_scene_code: CODE });
        stateMock.scenes = [scene];
        uploadReferenceImageMock.mockResolvedValue({ success: false, error: '图片大小超限' });
        await expect(saveSpatialSnapshot(1, 'data:image/jpeg;base64,AAA', camera()))
            .rejects.toThrow('图片大小超限');
    });
});

describe('ensure 批量保鲜', () => {
    it('无 3D 空间 / 已新鲜分镜不触发预览拉取', async () => {
        stateMock.scenes = [
            makeScene(1, { scene_desc: '无空间分镜' }),
            makeScene(2, {
                three_scene_code: CODE,
                spatial_reference_image: { url: 'https://cdn.test/s.jpg', camera: camera() },
            }),
        ];

        const stats = await ensureSpatialSnapshots([1, 2]);
        expect(stats).toEqual({ generated: 0, skipped: 1, failed: 0, total: 0 });
        expect(fetchSpatialPreviewsMock).not.toHaveBeenCalled();
        expect(loadThreeMock).not.toHaveBeenCalled();
    });

    it('单镜失败计入 failed 且不抛错（不阻断批量生图）', async () => {
        stateMock.scenes = [makeScene(1, { three_scene_code: CODE })];
        fetchSpatialPreviewsMock.mockRejectedValue(new Error('获取空间预览失败'));

        const stats = await ensureSpatialSnapshots([1]);
        expect(stats).toEqual({ generated: 0, skipped: 0, failed: 1, total: 1 });
    });

    it('过期快照逐镜补渲并回调进度', async () => {
        stateMock.scenes = [
            makeScene(1, {
                three_scene_code: CODE,
                spatial_reference_image: {
                    url: 'https://cdn.test/old.jpg',
                    camera: camera({ eye: { x: 5, y: 1.2, z: 0.5 } }),
                },
            }),
        ];
        fetchSpatialPreviewsMock.mockResolvedValue([
            { scene_id: 1, three_scene: { kind: 'three_code', code: CODE } },
        ]);
        loadThreeMock.mockResolvedValue(makeFakeThree());
        replayToIndexMock.mockReturnValue({ ctx: makeReplayCtx(), chainStart: 0, chainLength: 1 });
        uploadReferenceImageMock.mockResolvedValue({ success: true, url: 'https://cdn.test/new.jpg' });
        updateScenePromptMock.mockResolvedValue({ success: true });

        const progress = [];
        const stats = await ensureSpatialSnapshots([1], {
            onProgress: (done, total) => progress.push([done, total]),
        });

        expect(stats).toEqual({ generated: 1, skipped: 0, failed: 0, total: 1 });
        expect(progress).toEqual([[1, 1]]);
        expect(stateMock.scenes[0]._fullPrompt.spatial_reference_image.url)
            .toBe('https://cdn.test/new.jpg');
    });
});
