/**
 * 「直填生图」sendDirectImage 防重复提交锁测试：
 * running 锁（startSceneAgentRun，按 sceneId）必须在第一个 await 之前同步
 * 占用——mention 解析 / 3D 截图 / 快照 / 场景朝向图 ensure 都是异步前置，
 * 旧实现等前置完成才加锁，双击会在前置期间再次通过 running 检查重复提交。
 *
 * 覆盖：
 * - 前置（场景朝向图 ensure）挂起期间双击：不重复提交，重复点击直接返回
 *   且不解锁；乐观卡/清输入时机保持原语义（前置就绪后才插卡清输入）；
 * - mention 解析挂起期间双击：同样只提交一次；
 * - 锁按 sceneId：A 镜前置挂起不影响 B 镜提交；
 * - 模型缺失 / 前置异常 / 提交失败 / 内容违规均在 finally 解锁。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import state, { isSceneAgentRunning } from '../js/storyboard/state.js';

const apiMock = vi.hoisted(() => ({
    generateSceneImage: vi.fn(),
    fetchComputingPower: vi.fn(() => Promise.resolve({ computing_power: 0 })),
    // 其它真实模块（download/spatial_3d_preview/three_topview_capture 等）
    // 对 api.js 的命名导入，mock 必须一并提供
    authHeaders: vi.fn(() => ({})),
    handleAuthError: vi.fn(),
    getSpatialPreviews: vi.fn(),
    regenerateThreeScene: vi.fn(),
    threeSceneChat: vi.fn(),
    updateScenePrompt: vi.fn(),
    uploadReferenceImage: vi.fn(),
}));
vi.mock('../js/storyboard/api.js', () => apiMock);

const pollingMock = vi.hoisted(() => ({
    pollSceneTaskStatus: vi.fn(),
    pollScriptSplitTask: vi.fn(),
    stopScriptSplitTaskPolling: vi.fn(),
    pollVoiceReplace: vi.fn(),
    hydrateVoiceReplace: vi.fn(),
    pollImageBatchStatus: vi.fn(),
    resumePollingTasks: vi.fn(),
}));
vi.mock('../js/storyboard/polling.js', () => pollingMock);

const candidatesMock = vi.hoisted(() => ({
    loadSceneCandidates: vi.fn(() => Promise.resolve()),
    isRenderableCandidateUrl: vi.fn(
        (url) => typeof url === 'string' && url.trim() !== '' && !url.includes(','),
    ),
}));
vi.mock('../js/storyboard/scene_candidates.js', () => candidatesMock);

const threeShotMock = vi.hoisted(() => ({
    ensureThreeShotRefImage: vi.fn(() => Promise.resolve('')),
    ensureThreeShotRefImages: vi.fn(() => Promise.resolve()),
}));
vi.mock('../js/storyboard/three_shot_capture.js', () => threeShotMock);

const snapshotMock = vi.hoisted(() => ({
    ensureSpatialSnapshotsQuiet: vi.fn(() => Promise.resolve()),
    renderSpatialSnapshotImage: vi.fn(),
}));
vi.mock('../js/storyboard/spatial_snapshot.js', () => snapshotMock);

const plateMock = vi.hoisted(() => ({
    ensureScenePlatesQuiet: vi.fn(),
}));
vi.mock('../js/storyboard/scene_plate_cache.js', () => plateMock);

const { sendDirectImage } = await import('../js/storyboard/events.js');

const SCENE_ID = 7;

function deferred() {
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
    return { promise, resolve, reject };
}

let alertSpy = null;

beforeEach(() => {
    for (const mock of Object.values(apiMock)) mock.mockClear();
    for (const mock of Object.values(pollingMock)) mock.mockClear();
    for (const mock of Object.values(candidatesMock)) mock.mockClear();
    for (const mock of Object.values(threeShotMock)) mock.mockClear();
    for (const mock of Object.values(snapshotMock)) mock.mockClear();
    plateMock.ensureScenePlatesQuiet.mockReset();
    plateMock.ensureScenePlatesQuiet.mockResolvedValue({ applied: 0, reused: 0, skipped: 0, failed: 0, total: 1 });
    apiMock.generateSceneImage.mockResolvedValue({ success: true, asset_ids: [555] });
    alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {});
    document.body.innerHTML = ''; // 无 #app：render.refresh 早退，渲染不参与断言
    state.error = '';
    state.ratioGateActive = false;
    state.scenes = [{ id: SCENE_ID, promptJson: {} }];
    state.currentSceneId = SCENE_ID;
    state.inputMessage = '画一只猫';
    state.chatMode = 'image';
    state.selectedImageEditTaskId = 321;
    state.agentRunsBySceneId = {};
    state.agentMessagesBySceneId = {};
    state.sceneCandidates = {};
    state.workflowRatio = '9:16';
    state.showModelConfigModal = false;
    state.currentConfigTab = '';
    state.lastPowerSpend = null;
});

afterEach(() => {
    delete window.AssetLibrary;
    delete window.ContentViolation;
    vi.restoreAllMocks();
});

describe('sendDirectImage 防重复提交锁', () => {
    it('前置挂起期间双击：不重复提交，重复点击直接返回且不解锁', async () => {
        const plates = deferred();
        plateMock.ensureScenePlatesQuiet.mockReturnValue(plates.promise);
        const current = state.scenes[0];

        const first = sendDirectImage(current);
        // 锁在第一个 await 之前同步占用
        expect(isSceneAgentRunning(SCENE_ID)).toBe(true);
        // 前置未完成：输入未清、乐观卡未插（时机保持原语义）
        expect(state.inputMessage).toBe('画一只猫');
        expect(state.sceneCandidates[SCENE_ID]).toBeUndefined();

        // 双击：第二次直接返回，不提交也不误解锁
        await sendDirectImage(current);
        expect(apiMock.generateSceneImage).not.toHaveBeenCalled();
        expect(isSceneAgentRunning(SCENE_ID)).toBe(true);

        plates.resolve({ applied: 0, reused: 0, skipped: 0, failed: 0, total: 1 });
        await first;

        expect(apiMock.generateSceneImage).toHaveBeenCalledTimes(1);
        expect(apiMock.generateSceneImage.mock.calls[0][0]).toBe(SCENE_ID);
        expect(apiMock.generateSceneImage.mock.calls[0][1]).toMatchObject({
            asset_type: 'first_frame', prompt: '画一只猫', task_type: 321, mode: 'auto',
        });
        // 提交后：输入清空、乐观卡被真实资产 id 接管、锁释放
        expect(state.inputMessage).toBe('');
        const images = state.sceneCandidates[SCENE_ID].images;
        expect(images).toHaveLength(1);
        expect(images[0].id).toBe('555');
        expect(candidatesMock.loadSceneCandidates).toHaveBeenCalledWith(SCENE_ID);
        expect(pollingMock.pollSceneTaskStatus).toHaveBeenCalledWith(SCENE_ID);
        expect(isSceneAgentRunning(SCENE_ID)).toBe(false);
    });

    it('mention 解析挂起期间双击：同样只提交一次', async () => {
        const mention = deferred();
        window.AssetLibrary = {
            MENTION_PREFIX: '@资产:',
            resolveMentionTokens: vi.fn(() => mention.promise),
        };
        state.inputMessage = '@资产:12 的猫';
        const current = state.scenes[0];

        const first = sendDirectImage(current);
        expect(isSceneAgentRunning(SCENE_ID)).toBe(true);

        await sendDirectImage(current);
        expect(window.AssetLibrary.resolveMentionTokens).toHaveBeenCalledTimes(1);
        expect(apiMock.generateSceneImage).not.toHaveBeenCalled();
        expect(isSceneAgentRunning(SCENE_ID)).toBe(true);

        mention.resolve('一只猫');
        await first;
        expect(apiMock.generateSceneImage).toHaveBeenCalledTimes(1);
        // 提交用的是 mention 解析后的提示词
        expect(apiMock.generateSceneImage.mock.calls[0][1].prompt).toBe('一只猫');
        expect(isSceneAgentRunning(SCENE_ID)).toBe(false);
    });

    it('锁按 sceneId：A 镜前置挂起不影响 B 镜提交', async () => {
        const platesA = deferred();
        plateMock.ensureScenePlatesQuiet.mockImplementation(
            (sceneIds) => (sceneIds[0] === SCENE_ID
                ? platesA.promise
                : Promise.resolve({ applied: 0, reused: 0, skipped: 0, failed: 0, total: 1 })),
        );
        state.scenes = [{ id: SCENE_ID, promptJson: {} }, { id: 8, promptJson: {} }];

        const firstA = sendDirectImage(state.scenes[0]);
        expect(isSceneAgentRunning(SCENE_ID)).toBe(true);

        state.inputMessage = 'B 镜的猫';
        await sendDirectImage(state.scenes[1]);
        expect(apiMock.generateSceneImage).toHaveBeenCalledTimes(1);
        expect(apiMock.generateSceneImage.mock.calls[0][0]).toBe(8);
        expect(isSceneAgentRunning(8)).toBe(false);
        expect(isSceneAgentRunning(SCENE_ID)).toBe(true); // A 镜锁不受影响

        platesA.resolve({ applied: 0, reused: 0, skipped: 0, failed: 0, total: 1 });
        await firstA;
        expect(apiMock.generateSceneImage).toHaveBeenCalledTimes(2);
        expect(isSceneAgentRunning(SCENE_ID)).toBe(false);
    });

    it('模型缺失：提示并打开模型配置，finally 解锁', async () => {
        state.selectedImageEditTaskId = null;
        await sendDirectImage(state.scenes[0]);
        expect(isSceneAgentRunning(SCENE_ID)).toBe(false);
        expect(state.showModelConfigModal).toBe(true);
        expect(state.currentConfigTab).toBe('image');
        expect(apiMock.generateSceneImage).not.toHaveBeenCalled();
        expect(alertSpy).toHaveBeenCalledWith(expect.stringContaining('生图模型'));
    });

    it('前置异常：解锁且不提交', async () => {
        plateMock.ensureScenePlatesQuiet.mockRejectedValue(new Error('plate boom'));
        await sendDirectImage(state.scenes[0]);
        expect(isSceneAgentRunning(SCENE_ID)).toBe(false);
        expect(apiMock.generateSceneImage).not.toHaveBeenCalled();
        expect(alertSpy).toHaveBeenCalledWith(expect.stringContaining('生图失败'));
    });

    it('提交失败：解锁并移除乐观占位卡', async () => {
        apiMock.generateSceneImage.mockResolvedValue({ success: false, error: '算力不足' });
        await sendDirectImage(state.scenes[0]);
        expect(isSceneAgentRunning(SCENE_ID)).toBe(false);
        expect((state.sceneCandidates[SCENE_ID] && state.sceneCandidates[SCENE_ID].images) || [])
            .toHaveLength(0);
        expect(alertSpy).toHaveBeenCalledWith(expect.stringContaining('算力不足'));
    });

    it('内容违规：走 ContentViolation 提醒并解锁', async () => {
        window.ContentViolation = { notify: vi.fn() };
        apiMock.generateSceneImage.mockRejectedValue(new Error('内容违规：涉政'));
        await sendDirectImage(state.scenes[0]);
        expect(window.ContentViolation.notify)
            .toHaveBeenCalledWith(`sb:${SCENE_ID}:image-submit`, '内容违规：涉政');
        expect(isSceneAgentRunning(SCENE_ID)).toBe(false);
    });
});
