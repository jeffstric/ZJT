/**
 * 场景朝向分桶缓存（scene_plate_cache）单元测试。
 *
 * 行为覆盖：
 * - ensure 全链：ready 直接写 prompt_json.scene_plate；submitted 轮询终态
 *   （服务端完成落库后写分镜级缓存）；failed / not_needed 不写库。
 * - 幂等：同 url/ratio 重复 ensure 不重复写库。
 * - 静默降级：单镜失败不抛错、计入 failed 汇总并 toast。
 * - 防重入：同镜进行中的 ensure 不重复提交——并发触发共享同一个进行中
 *   Promise，拿到与创建者一致的结果（不再按 not_needed 抢跑默认照片）。
 * - 无 three_scene_code 的分镜不触发任何请求。
 */
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';

const ensureScenePlateMock = vi.fn();
const getScenePlateStatusMock = vi.fn();
const updateScenePromptMock = vi.fn();
const showToastMock = vi.fn();

const stateMock = {
    scenes: [],
    storyboardId: 77,
    workflowRatio: '9:16',
};

vi.mock('../js/storyboard/state.js', () => ({
    default: stateMock,
    isSpatialGenerationAvailable: () => true,
}));
vi.mock('../js/storyboard/api.js', () => ({
    ensureScenePlate: ensureScenePlateMock,
    getScenePlateStatus: getScenePlateStatusMock,
    updateScenePrompt: updateScenePromptMock,
}));
vi.mock('../js/storyboard/utils.js', () => ({
    showToast: showToastMock,
    t: (key, fallback) => fallback,
}));
const ensureTopViewUrlMock = vi.fn();
const ensureOppositeViewUrlMock = vi.fn();
// 2026-12-07 起全镜必传：默认返回空串（真实实现失败时也返回空串不阻断），
// 免得各用例的返回值断言撞上 undefined。
const ensureShotTopViewUrlMock = vi.fn(() => '');
vi.mock('../js/storyboard/three_topview_capture.js', () => ({
    ensureTopViewUrl: ensureTopViewUrlMock,
    ensureOppositeViewUrl: ensureOppositeViewUrlMock,
    ensureShotTopViewUrl: ensureShotTopViewUrlMock,
}));

const {
    ensureScenePlateForScene,
    ensureScenePlatesQuiet,
    saveScenePlateRecord,
    SCENE_PLATE_POLL_INTERVAL_MS,
} = await import('../js/storyboard/scene_plate_cache.js');

const CODE = 'startScene();\nmakeStage("门", 1, 0.2, 0, -5);\nsetCamera(0, 1.6, 10, 0, 1.6, 0, 50);';

function makeScene(id, prompt) {
    return { id, _fullPrompt: prompt };
}

beforeEach(() => {
    ensureScenePlateMock.mockReset();
    getScenePlateStatusMock.mockReset();
    updateScenePromptMock.mockReset();
    showToastMock.mockReset();
    ensureTopViewUrlMock.mockReset();
    ensureOppositeViewUrlMock.mockReset();
    ensureShotTopViewUrlMock.mockReset();
    // mockReset 会清掉默认实现，重装一次（真实实现失败时也返回空串不阻断）
    ensureShotTopViewUrlMock.mockReturnValue('');
    stateMock.scenes = [];
    vi.useFakeTimers();
});

afterEach(() => {
    vi.useRealTimers();
});

/** 推进轮询 sleep（fakeTimers 下逐 tick 刷新微任务）。 */
async function flushPolls(times) {
    for (let i = 0; i < times; i += 1) {
        await vi.advanceTimersByTimeAsync(SCENE_PLATE_POLL_INTERVAL_MS);
    }
}

describe('saveScenePlateRecord', () => {
    it('写回 prompt_json.scene_plate 并同步本地 state', async () => {
        const scene = makeScene(1, { three_scene_code: CODE });
        stateMock.scenes = [scene];
        updateScenePromptMock.mockResolvedValue({ success: true });

        const written = await saveScenePlateRecord(1, { url: '/upload/location/plate/a.png', ratio: '9:16' });

        expect(written).toBe(true);
        expect(updateScenePromptMock).toHaveBeenCalledTimes(1);
        const payload = updateScenePromptMock.mock.calls[0][1];
        expect(payload.scene_plate).toMatchObject({
            url: '/upload/location/plate/a.png',
            ratio: '9:16',
        });
        expect(payload.scene_plate).not.toHaveProperty('bucket');
        expect(payload.scene_plate.generated_at).toBeTruthy();
        expect(scene._fullPrompt.scene_plate.url).toBe('/upload/location/plate/a.png');
    });

    it('同 url/ratio 幂等不重复写库（旧缓存里的 bucket 不参与比较）', async () => {
        const scene = makeScene(1, {
            three_scene_code: CODE,
            scene_plate: { url: '/upload/location/plate/a.png', bucket: 3, ratio: '9:16', generated_at: 'x' },
        });
        stateMock.scenes = [scene];

        const written = await saveScenePlateRecord(1, { url: '/upload/location/plate/a.png', ratio: '9:16' });

        expect(written).toBe(false);
        expect(updateScenePromptMock).not.toHaveBeenCalled();
    });
});

describe('ensureScenePlateForScene', () => {
    it('无 three_scene_code 不触发任何请求', async () => {
        stateMock.scenes = [makeScene(1, { scene_desc: '无空间' })];
        const result = await ensureScenePlateForScene(1);
        expect(result).toEqual({ status: 'not_needed' });
        expect(ensureScenePlateMock).not.toHaveBeenCalled();
    });

    it('not_needed 也必须渲染本镜绿标鸟瞰（2026-12-07 起全镜必传）', async () => {
        stateMock.scenes = [makeScene(1, { three_scene_code: CODE })];
        ensureScenePlateMock.mockResolvedValue({ status: 'not_needed', delta: 0 });
        const result = await ensureScenePlateForScene(1);
        expect(result).toEqual({ status: 'not_needed', topviewUrl: '' });
        // 旧实现把 ensureShotTopViewUrl 放在 not_needed 的 else 分支里，同向机位
        // （|Δ|<90°）的分镜永远拿不到鸟瞰——真机：任务 14926 无鸟瞰、14925 有。
        expect(ensureShotTopViewUrlMock).toHaveBeenCalledWith(1);
        // 鸟瞰自身写 prompt_json.shot_top_view_image（mock 里不落库），scene_plate 不写
        expect(updateScenePromptMock).not.toHaveBeenCalled();
    });

    it('ready 复用命中：写分镜级缓存并带出 reused 标记', async () => {
        const scene = makeScene(1, { three_scene_code: CODE });
        stateMock.scenes = [scene];
        ensureScenePlateMock.mockResolvedValue({
            status: 'ready', url: '/upload/location/plate/b.png', ratio: '9:16', reused: true,
        });
        updateScenePromptMock.mockResolvedValue({ success: true });

        const result = await ensureScenePlateForScene(1);

        expect(result).toEqual({
            status: 'applied',
            url: '/upload/location/plate/b.png',
            reused: true,
            topviewUrl: '',
        });
        expect(scene._fullPrompt.scene_plate.url).toBe('/upload/location/plate/b.png');
        // 对面图画幅固定 16:9（场景库口径，2026-11-22 用户二次拍板）
        expect(ensureScenePlateMock.mock.calls[0][1]).toEqual({ ratio: '16:9' });
        // 命中对面图的镜同时 ensure 本镜绿标鸟瞰（路线A注入通道）
        expect(ensureShotTopViewUrlMock).toHaveBeenCalledWith(1);
    });

    it('submitted 轮询到 ready 后写缓存', async () => {
        const scene = makeScene(1, { three_scene_code: CODE });
        stateMock.scenes = [scene];
        ensureScenePlateMock.mockResolvedValue({
            status: 'submitted', project_id: 9001, ratio: '9:16',
        });
        getScenePlateStatusMock.mockResolvedValue({
            status: 'ready', url: '/upload/location/plate/c.png', ratio: '9:16',
        });
        updateScenePromptMock.mockResolvedValue({ success: true });

        const pending = ensureScenePlateForScene(1);
        const promise = pending instanceof Promise ? pending : Promise.resolve();
        const result = await flushPolls(1).then(() => promise);

        expect(result.status).toBe('applied');
        expect(result.url).toBe('/upload/location/plate/c.png');
        expect(getScenePlateStatusMock).toHaveBeenCalledWith(1, {
            projectId: 9001, ratio: '9:16',
        });
        expect(scene._fullPrompt.scene_plate.url).toBe('/upload/location/plate/c.png');
    });

    it('轮询到 failed 静默降级不写库', async () => {
        stateMock.scenes = [makeScene(1, { three_scene_code: CODE })];
        ensureScenePlateMock.mockResolvedValue({
            status: 'submitted', project_id: 9002, ratio: '9:16',
        });
        getScenePlateStatusMock.mockResolvedValue({ status: 'failed', error: '生成失败' });

        const promise = ensureScenePlateForScene(1);
        const result = await flushPolls(1).then(() => promise);

        expect(result).toEqual({ status: 'failed', topviewUrl: '' });
        expect(updateScenePromptMock).not.toHaveBeenCalled();
    });

    it('网络异常按 failed 处理，绝不抛错', async () => {
        stateMock.scenes = [makeScene(1, { three_scene_code: CODE })];
        ensureScenePlateMock.mockRejectedValue(new Error('network down'));
        const result = await ensureScenePlateForScene(1);
        expect(result).toEqual({ status: 'failed' });
    });

    it('opposite / 鸟瞰 URL 独立透传', async () => {
        stateMock.scenes = [makeScene(1, { three_scene_code: CODE })];
        ensureOppositeViewUrlMock.mockResolvedValue('/upload/location/opposite/o1.jpg');
        ensureTopViewUrlMock.mockResolvedValue('/upload/location/topview/t1.png');
        ensureScenePlateMock.mockResolvedValue({ status: 'not_needed', delta: 120 });

        await ensureScenePlateForScene(1);

        expect(ensureScenePlateMock).toHaveBeenCalledWith(1, {
            ratio: '16:9',
            opposite_view_url: '/upload/location/opposite/o1.jpg',
            top_view_url: '/upload/location/topview/t1.png',
        });
    });

    it('缺 opposite 仍透传鸟瞰；双空不带参考字段', async () => {
        stateMock.scenes = [makeScene(1, { three_scene_code: CODE })];
        ensureOppositeViewUrlMock.mockResolvedValue('');
        ensureTopViewUrlMock.mockResolvedValue('/upload/location/topview/t1.png');
        ensureScenePlateMock.mockResolvedValue({ status: 'not_needed', delta: 120 });
        await ensureScenePlateForScene(1);
        expect(ensureScenePlateMock).toHaveBeenCalledWith(1, {
            ratio: '16:9',
            top_view_url: '/upload/location/topview/t1.png',
        });

        ensureScenePlateMock.mockClear();
        ensureTopViewUrlMock.mockResolvedValue('');
        await ensureScenePlateForScene(1);
        expect(ensureScenePlateMock).toHaveBeenCalledWith(1, { ratio: '16:9' });
    });

    it('手性重试返回新 project_id 后继续轮询新任务，最终 ready 才写 scene plate', async () => {
        const scene = makeScene(1, { three_scene_code: CODE });
        stateMock.scenes = [scene];
        ensureScenePlateMock.mockResolvedValue({
            status: 'submitted', project_id: 9001, ratio: '16:9',
        });
        getScenePlateStatusMock
            .mockResolvedValueOnce({ status: 'submitted', project_id: 9200, chirality_retry: true })
            .mockResolvedValueOnce({ status: 'ready', url: '/upload/location/plate/ok.png', ratio: '16:9' });
        updateScenePromptMock.mockResolvedValue({ success: true });

        const promise = ensureScenePlateForScene(1);
        const result = await flushPolls(2).then(() => promise);

        expect(result.status).toBe('applied');
        expect(result.url).toBe('/upload/location/plate/ok.png');
        expect(getScenePlateStatusMock.mock.calls[0][1].projectId).toBe(9001);
        expect(getScenePlateStatusMock.mock.calls[1][1].projectId).toBe(9200);
        expect(scene._fullPrompt.scene_plate.url).toBe('/upload/location/plate/ok.png');
    });
});

describe('ensureScenePlatesQuiet', () => {
    it('逐镜串行汇总统计，单镜失败不阻断其余', async () => {
        stateMock.scenes = [
            makeScene(1, { three_scene_code: CODE }),
            makeScene(2, { three_scene_code: CODE }),
            makeScene(3, { scene_desc: '无空间' }),
        ];
        ensureScenePlateMock.mockImplementation((sceneId) => {
            if (sceneId === 1) {
                return Promise.resolve({ status: 'ready', url: '/u/1.png', ratio: '9:16', reused: true });
            }
            return Promise.resolve({ status: 'not_needed' });
        });
        updateScenePromptMock.mockResolvedValue({ success: true });

        const progress = [];
        const stats = await ensureScenePlatesQuiet([1, 2, 3], {
            onProgress: (done, total, sceneId) => progress.push([done, total, sceneId]),
        });

        expect(stats).toEqual({ applied: 1, reused: 1, skipped: 1, failed: 0, total: 2, topview: 0 });
        expect(progress).toEqual([[1, 2, 1], [2, 2, 2]]);
        expect(showToastMock).not.toHaveBeenCalled();
    });

    it('失败计数并 toast 汇总（已按默认场景图生成）', async () => {
        stateMock.scenes = [makeScene(1, { three_scene_code: CODE })];
        ensureScenePlateMock.mockRejectedValue(new Error('boom'));

        const stats = await ensureScenePlatesQuiet([1]);

        expect(stats.failed).toBe(1);
        expect(showToastMock).toHaveBeenCalledTimes(1);
        expect(showToastMock.mock.calls[0][0]).toContain('场景朝向参考图');
    });

    it('同镜并发触发防重入：并发调用共享同一个进行中 Promise，结果一致', async () => {
        stateMock.scenes = [makeScene(1, { three_scene_code: CODE })];
        let release;
        ensureScenePlateMock.mockReturnValue(new Promise((resolve) => { release = resolve; }));
        updateScenePromptMock.mockResolvedValue({ success: true });

        const first = ensureScenePlatesQuiet([1]);
        // 第二个并发 ensure 不重复发请求，也不再按 not_needed 抢跑——
        // 共享创建者的 Promise，等同一结果
        const secondPromise = ensureScenePlateForScene(1);
        release({ status: 'ready', url: '/u/x.png', ratio: '16:9', reused: false });
        const [firstStats, secondResult] = await Promise.all([first, secondPromise]);

        expect(ensureScenePlateMock).toHaveBeenCalledTimes(1);
        expect(firstStats.applied).toBe(1);
        expect(secondResult).toEqual({ status: 'applied', url: '/u/x.png', reused: false, topviewUrl: '' });
    });

    it('创建者完成后清理 inFlight：后续新调用重新执行 ensure', async () => {
        stateMock.scenes = [makeScene(1, { three_scene_code: CODE })];
        let release;
        ensureScenePlateMock.mockReturnValue(new Promise((resolve) => { release = resolve; }));
        updateScenePromptMock.mockResolvedValue({ success: true });

        const first = ensureScenePlateForScene(1);
        const second = ensureScenePlateForScene(1); // 共享进行中 Promise
        release({ status: 'ready', url: '/u/x.png', ratio: '16:9', reused: true });
        await Promise.all([first, second]);
        expect(ensureScenePlateMock).toHaveBeenCalledTimes(1);

        // 清理后新调用重新走 ensure（不被旧条目挡住，也不共享已完成的 Promise）
        ensureScenePlateMock.mockResolvedValue({ status: 'not_needed' });
        const third = await ensureScenePlateForScene(1);
        expect(third).toEqual({ status: 'not_needed', topviewUrl: '' });
        expect(ensureScenePlateMock).toHaveBeenCalledTimes(2);
    });
});
