/**
 * 批量补图「场景顶视图」前置 ensure 的回归测试（真机 2026-12-11 故事板 155）。
 *
 * 事故：`auto_missing_images.js` 把**分镜对象数组**传给
 * `ensurePhotoTopViewsQuiet(sceneIds)`，而它内部用
 * `state.scenes.find(item => item.id === sceneId)` 匹配——对象永远匹配不上 →
 * 全部 skip（就绪 0/0）→ 批量路径从未真正等过/触发过场景顶视图，
 * 整批静默回退默认场景照片（再被门状态剪枝摘掉）。
 *
 * 覆盖：
 * - ensure 收到的是分镜 id 数组（不是分镜对象）；
 * - 未就绪时给出可见提示（不再静默降级）。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';

const ensurePhotoTopViewsQuietMock = vi.fn();
const ensureSceneWidesQuietMock = vi.fn();
const autoGenerateMissingImagesMock = vi.fn();
const showToastMock = vi.fn();

const stateMock = {
    storyboardId: 155,
    authToken: 'token',
    workflowRatio: '16:9',
    autoImageSequenceMode: 'quality',
    scenes: [],
    autoImageBatch: {},
};

vi.mock('../js/storyboard/state.js', () => ({
    default: stateMock,
    getSelectedImageTaskId: () => 26,
    refreshSceneFirstFrameSlot: vi.fn(),
    isSpatialGenerationAvailable: () => true,
}));
vi.mock('../js/storyboard/api.js', () => ({
    autoGenerateMissingImages: autoGenerateMissingImagesMock,
    supplementThreeScene: vi.fn(),
    retryStoryboardImageBatch: vi.fn(),
}));
vi.mock('../js/storyboard/utils.js', () => ({
    showToast: showToastMock,
    t: (key, fallback) => fallback,
}));
vi.mock('../js/storyboard/render.js', () => ({
    patchHeaderPower: vi.fn(),
    updateAutoCompleteHeader: vi.fn(),
    updateCurrentSceneDetail: vi.fn(),
    updateSceneThumb: vi.fn(),
    refresh: vi.fn(),
    Region: {},
}));
vi.mock('../js/storyboard/scene_candidates.js', () => ({
    loadSceneCandidates: vi.fn(),
}));
vi.mock('../js/storyboard/polling.js', () => ({
    pollImageBatchStatus: vi.fn(),
    pollSceneTaskStatus: vi.fn(),
}));
vi.mock('../js/storyboard/spatial_3d_preview.js', () => ({
    hasThreeSceneCode: (scene) => Boolean(scene && scene._fullPrompt && scene._fullPrompt.three_scene_code),
    invalidateSpatialPreviewCache: vi.fn(),
}));
vi.mock('../js/storyboard/three_shot_capture.js', () => ({
    ensureThreeShotRefImages: vi.fn(async () => 0),
}));
vi.mock('../js/storyboard/three_topview_capture.js', () => ({
    ensureShotTopViewUrls: vi.fn(async () => 0),
}));
// sceneLocationId 用真实实现（它读 state.scenes，按 id 匹配），只替换批量 ensure。
vi.mock('../js/storyboard/photo_topview_cache.js', async (importOriginal) => ({
    ...(await importOriginal()),
    ensurePhotoTopViewsQuiet: ensurePhotoTopViewsQuietMock,
}));
vi.mock('../js/storyboard/scene_wide_cache.js', () => ({
    ensureSceneWidesQuiet: ensureSceneWidesQuietMock,
}));
vi.mock('../js/storyboard/shot_conformity.js', () => ({
    watchShotConformity: vi.fn(),
    mountShotConformityBadge: vi.fn(),
}));
vi.mock('../js/storyboard/auto_missing_images_state.js', () => ({
    applyImageBatchStatus: vi.fn(),
    applyLocationReferencePreflight: vi.fn(),
    clearAutoImageBatchSession: vi.fn(),
    clearLocationReferencePreflight: vi.fn(),
    getMissingFirstFrameScenes: () => stateMock.scenes,
    isAutoImageBatchActive: () => false,
    isAutoImageBatchTerminal: () => false,
    persistAutoImageBatchSession: vi.fn(),
    pickNewlyCompletedSceneIds: () => [],
    readAutoImageBatchSession: () => null,
    resetAutoImageBatchState: vi.fn(),
    setAutoImageBatchSubmitting: vi.fn(),
}));

const { autoCompleteMissingFirstFrames } = await import('../js/storyboard/auto_missing_images.js');

function makeScene(id, locationId) {
    return {
        id,
        sortOrder: id,
        _fullPrompt: {
            three_scene_code: 'startScene();setCamera(0,1.6,3,0,1,0,50);',
            location: { id: locationId, name: `场景${locationId}` },
        },
    };
}

describe('批量补图 · 场景顶视图前置 ensure', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        stateMock.scenes = [makeScene(101, 6951), makeScene(102, 6951), makeScene(103, 6950)];
        // 提交阶段直接抛错：前置链已经跑完，断言只看 ensure 的入参与提示。
        autoGenerateMissingImagesMock.mockRejectedValue(new Error('stop-after-preflight'));
        ensurePhotoTopViewsQuietMock.mockResolvedValue({
            ready: 2, generating: 0, skipped: 0, disabled: 0, total: 2,
        });
        ensureSceneWidesQuietMock.mockResolvedValue({
            ready: 2, generating: 0, skipped: 0, disabled: 0, total: 2,
        });
    });

    it('把分镜 id 数组（不是分镜对象）传给 ensurePhotoTopViewsQuiet', async () => {
        await expect(autoCompleteMissingFirstFrames(['101', '102', '103']))
            .rejects.toThrow('stop-after-preflight');

        expect(ensurePhotoTopViewsQuietMock).toHaveBeenCalledTimes(1);
        const [sceneIds] = ensurePhotoTopViewsQuietMock.mock.calls[0];
        expect(sceneIds).toEqual([101, 102, 103]);
        expect(sceneIds.every((value) => typeof value === 'number')).toBe(true);
    });

    it('全部就绪时不弹提示', async () => {
        await expect(autoCompleteMissingFirstFrames(['101', '102', '103']))
            .rejects.toThrow('stop-after-preflight');
        expect(showToastMock).not.toHaveBeenCalled();
    });

    it('有场景未就绪时给出可见提示', async () => {
        ensurePhotoTopViewsQuietMock.mockResolvedValue({
            ready: 1, generating: 1, skipped: 0, disabled: 0, total: 2,
        });

        await expect(autoCompleteMissingFirstFrames(['101', '102', '103']))
            .rejects.toThrow('stop-after-preflight');

        expect(showToastMock).toHaveBeenCalledTimes(1);
        const [message, level] = showToastMock.mock.calls[0];
        expect(message).toContain('顶视图尚未就绪');
        expect(message).toContain('1');
        expect(level).toBe('info');
    });
});
