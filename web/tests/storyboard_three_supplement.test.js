/**
 * 补全分镜图 · 3D 场景覆盖检测与补建（2026-12-01 优化）单元测试。
 *
 * 优化口径：生成分镜图前检测各分镜是否有对应 3D 场景（three_scene_code）——
 * 拆分「生成3D空间」漏写的镜先补建 3D 场景再生成；全部已覆盖则直接生成，
 * 不再做场景朝向参考图预热（LLM 生成，与拆分「生成3D空间」重复）。
 * 3D 机位截图（本地离屏渲染，无 LLM）保留：提交前对缺截图的 3D 镜补拍
 * （refresh:false），它是生图的最强空间参考、也是审查对照材料。
 *
 * 行为覆盖：
 * - 3D 故事板全部有代码 → 不补建，提交前补拍缺截图镜的 3D 机位截图；
 * - 3D 故事板部分缺代码 → 按 sortOrder 逐镜补建（写回 _fullPrompt）后提交批次，
 *   补建成功的镜一并截图，且预览缓存被失效（新代码可被截图查到）；
 * - 非 3D 故事板（全板无代码）→ 不补建不截图，直接提交批次；
 * - 单镜补建失败 → 不阻断批次（该镜按无 3D 降级），并 toast 汇总；
 * - 截图异常 → 不阻断批次提交。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';

const autoGenerateMissingImagesMock = vi.fn();
const supplementThreeSceneMock = vi.fn();
const getStoryboardImageBatchStatusMock = vi.fn();
const fetchComputingPowerMock = vi.fn();
const getSceneTaskStatusMock = vi.fn();
const showToastMock = vi.fn();
const pollImageBatchStatusMock = vi.fn();
const pollSceneTaskStatusMock = vi.fn();
const watchShotConformityMock = vi.fn();
const updateAutoCompleteHeaderMock = vi.fn();
const updateSceneThumbMock = vi.fn();
const updateCurrentSceneDetailMock = vi.fn();
const patchHeaderPowerMock = vi.fn();
const refreshMock = vi.fn();
const loadSceneCandidatesMock = vi.fn();
const refreshSceneFirstFrameSlotMock = vi.fn();
const ensureThreeShotRefImagesMock = vi.fn();
const invalidateSpatialPreviewCacheMock = vi.fn();

const stateMock = {
    scenes: [],
    storyboardId: 10,
    authToken: 'token',
    workflowRatio: '16:9',
    autoImageSequenceMode: 'quality',
    autoImageBatch: null,
    autoImageLocationGate: null,
    currentSceneId: null,
    chatMode: 'image',
    computingPower: 0,
};

vi.mock('../js/storyboard/state.js', () => ({
    default: stateMock,
    getSelectedImageTaskId: () => 7,
    refreshSceneFirstFrameSlot: refreshSceneFirstFrameSlotMock,
    isSpatialGenerationAvailable: () => true,
}));
vi.mock('../js/storyboard/api.js', () => ({
    autoGenerateMissingImages: autoGenerateMissingImagesMock,
    supplementThreeScene: supplementThreeSceneMock,
    getStoryboardImageBatchStatus: getStoryboardImageBatchStatusMock,
    fetchComputingPower: fetchComputingPowerMock,
    getSceneTaskStatus: getSceneTaskStatusMock,
}));
vi.mock('../js/storyboard/utils.js', () => ({
    showToast: showToastMock,
    t: (key, fallback) => fallback,
}));
vi.mock('../js/storyboard/render.js', () => ({
    patchHeaderPower: patchHeaderPowerMock,
    updateAutoCompleteHeader: updateAutoCompleteHeaderMock,
    updateCurrentSceneDetail: updateCurrentSceneDetailMock,
    updateSceneThumb: updateSceneThumbMock,
    refresh: refreshMock,
    Region: { AGENT_PANEL: 'agent-panel' },
}));
vi.mock('../js/storyboard/scene_candidates.js', () => ({
    loadSceneCandidates: loadSceneCandidatesMock,
}));
vi.mock('../js/storyboard/polling.js', () => ({
    pollImageBatchStatus: pollImageBatchStatusMock,
    pollSceneTaskStatus: pollSceneTaskStatusMock,
}));
// hasThreeSceneCode 用真实纯函数实现（读 scene._fullPrompt.three_scene_code）
vi.mock('../js/storyboard/spatial_3d_preview.js', () => ({
    hasThreeSceneCode: (scene) => {
        const prompt = scene && scene._fullPrompt;
        return !!(prompt && typeof prompt.three_scene_code === 'string' && prompt.three_scene_code.trim());
    },
    invalidateSpatialPreviewCache: invalidateSpatialPreviewCacheMock,
}));
vi.mock('../js/storyboard/three_shot_capture.js', () => ({
    ensureThreeShotRefImages: ensureThreeShotRefImagesMock,
}));
vi.mock('../js/storyboard/shot_conformity.js', () => ({
    watchShotConformity: watchShotConformityMock,
}));

const { autoCompleteMissingFirstFrames } = await import('../js/storyboard/auto_missing_images.js');
const { resetAutoImageBatchState } = await import('../js/storyboard/auto_missing_images_state.js');

const CODE = "startScene('房间');\nmakeActor('甲', 0, 0, {facing: 180});\nsetCamera(0, 1.6, 3, 0, 1.4, 0, 50);";

function makeScene(id, sortOrder, { code = '', firstFrameUrl = '' } = {}) {
    return {
        id,
        sortOrder,
        firstFrameUrl,
        _fullPrompt: code ? { three_scene_code: code } : {},
    };
}

beforeEach(() => {
    vi.clearAllMocks();
    stateMock.scenes = [];
    stateMock.storyboardId = 10;
    stateMock.authToken = 'token';
    resetAutoImageBatchState();
    autoGenerateMissingImagesMock.mockResolvedValue({
        batch_id: 88,
        status: 'pending',
        items: [],
        total: 0,
    });
    fetchComputingPowerMock.mockResolvedValue({ computing_power: 100 });
    supplementThreeSceneMock.mockImplementation(async (sceneId) => ({
        success: true,
        scene_id: sceneId,
        three_scene_code: CODE,
        prompt_json: { three_scene_code: CODE },
        reused: false,
    }));
    ensureThreeShotRefImagesMock.mockResolvedValue(0);
});

describe('补全分镜图 · 3D 场景覆盖检测与补建', () => {
    it('3D 故事板全部有代码：不补建，提交前对缺截图镜补拍 3D 机位截图', async () => {
        stateMock.scenes = [
            makeScene(1, 1, { code: CODE }),
            makeScene(2, 2, { code: CODE }),
        ];

        await autoCompleteMissingFirstFrames();

        expect(supplementThreeSceneMock).not.toHaveBeenCalled();
        // 缺截图的 3D 目标镜先补拍截图（refresh:false 复用已有截图），再提交批次
        expect(ensureThreeShotRefImagesMock).toHaveBeenCalledTimes(1);
        expect(ensureThreeShotRefImagesMock.mock.calls[0][0].map(s => s.id)).toEqual([1, 2]);
        expect(ensureThreeShotRefImagesMock.mock.calls[0][1]).toEqual({ refresh: false });
        expect(autoGenerateMissingImagesMock).toHaveBeenCalledTimes(1);
        // 截图先于批次提交
        expect(ensureThreeShotRefImagesMock.mock.invocationCallOrder[0])
            .toBeLessThan(autoGenerateMissingImagesMock.mock.invocationCallOrder[0]);
        // 无补建则不失效预览缓存
        expect(invalidateSpatialPreviewCacheMock).not.toHaveBeenCalled();
    });

    it('3D 故事板部分缺代码：按 sortOrder 逐镜补建并写回后再提交批次', async () => {
        stateMock.scenes = [
            makeScene(1, 1, { code: CODE }),
            makeScene(2, 2),               // 缺代码，待补
            makeScene(3, 3),               // 缺代码，待补
        ];

        await autoCompleteMissingFirstFrames();

        // 逐镜补建，按 sortOrder 顺序（2 先于 3）
        expect(supplementThreeSceneMock).toHaveBeenCalledTimes(2);
        expect(supplementThreeSceneMock.mock.calls[0][0]).toBe(2);
        expect(supplementThreeSceneMock.mock.calls[1][0]).toBe(3);
        // 补建结果写回 _fullPrompt
        expect(stateMock.scenes[1]._fullPrompt.three_scene_code).toBe(CODE);
        expect(stateMock.scenes[2]._fullPrompt.three_scene_code).toBe(CODE);
        // 补建后失效预览缓存（新代码可被截图步骤查到）
        expect(invalidateSpatialPreviewCacheMock).toHaveBeenCalledTimes(1);
        // 补建成功的镜一并补拍截图
        expect(ensureThreeShotRefImagesMock).toHaveBeenCalledTimes(1);
        expect(ensureThreeShotRefImagesMock.mock.calls[0][0].map(s => s.id)).toEqual([1, 2, 3]);
        // 补建完成后提交生图批次
        expect(autoGenerateMissingImagesMock).toHaveBeenCalledTimes(1);
    });

    it('非 3D 故事板（全板无代码）：不补建不截图，直接提交批次', async () => {
        stateMock.scenes = [
            makeScene(1, 1),
            makeScene(2, 2),
        ];

        await autoCompleteMissingFirstFrames();

        expect(supplementThreeSceneMock).not.toHaveBeenCalled();
        expect(ensureThreeShotRefImagesMock).not.toHaveBeenCalled();
        expect(autoGenerateMissingImagesMock).toHaveBeenCalledTimes(1);
    });

    it('单镜补建失败：不阻断批次，失败镜按无 3D 降级并 toast 汇总', async () => {
        stateMock.scenes = [
            makeScene(1, 1, { code: CODE }),
            makeScene(2, 2),
            makeScene(3, 3),
        ];
        supplementThreeSceneMock.mockImplementation(async (sceneId) => {
            if (sceneId === 2) throw new Error('LLM 超时');
            return { success: true, scene_id: sceneId, three_scene_code: CODE, prompt_json: { three_scene_code: CODE } };
        });

        await autoCompleteMissingFirstFrames();

        expect(supplementThreeSceneMock).toHaveBeenCalledTimes(2);
        // 失败镜不写回，成功镜写回
        expect(stateMock.scenes[1]._fullPrompt.three_scene_code).toBeUndefined();
        expect(stateMock.scenes[2]._fullPrompt.three_scene_code).toBe(CODE);
        expect(showToastMock).toHaveBeenCalledWith('部分分镜 3D 场景补建失败（已按无 3D 空间生成）', 'error');
        // 截图只覆盖有代码的镜（1 与补建成功的 3，失败镜 2 不参与）
        expect(ensureThreeShotRefImagesMock.mock.calls[0][0].map(s => s.id)).toEqual([1, 3]);
        // 批次仍提交
        expect(autoGenerateMissingImagesMock).toHaveBeenCalledTimes(1);
    });

    it('3D 截图批量生成异常：不阻断批次提交', async () => {
        stateMock.scenes = [
            makeScene(1, 1, { code: CODE }),
        ];
        ensureThreeShotRefImagesMock.mockRejectedValue(new Error('WebGL 不可用'));

        await autoCompleteMissingFirstFrames();

        expect(autoGenerateMissingImagesMock).toHaveBeenCalledTimes(1);
    });

    it('已有首帧的分镜不参与补建（只处理缺首帧目标镜）', async () => {
        stateMock.scenes = [
            makeScene(1, 1, { code: CODE, firstFrameUrl: '/upload/a.png' }),  // 已有首帧
            makeScene(2, 2, { code: CODE }),                                    // 缺首帧有代码
            makeScene(3, 3),                                                    // 缺首帧缺代码
        ];

        await autoCompleteMissingFirstFrames();

        // 只有缺首帧且缺代码的镜 3 需要补建
        expect(supplementThreeSceneMock).toHaveBeenCalledTimes(1);
        expect(supplementThreeSceneMock.mock.calls[0][0]).toBe(3);
        // 截图同样只覆盖缺首帧目标镜（1 已有首帧不在批次内）
        expect(ensureThreeShotRefImagesMock.mock.calls[0][0].map(s => s.id)).toEqual([2, 3]);
        expect(autoGenerateMissingImagesMock).toHaveBeenCalledTimes(1);
    });
});
