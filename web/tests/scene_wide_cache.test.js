/**
 * 场景宽幅环境参考图前端 ensure 缓存测试：
 * ready 直接返回、generating 短轮询到 ready、超时返回 generating 放行、
 * 网络异常返回 skipped 放行、disabled 透传、批量按 location 去重并行。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const ensureLocationSceneWideMock = vi.fn();

vi.mock('../js/storyboard/api.js', () => ({
    ensureLocationSceneWide: (...args) => ensureLocationSceneWideMock(...args),
}));
vi.mock('../js/storyboard/state.js', () => ({
    default: {
        scenes: [
            { id: 101, _fullPrompt: { location: { id: 6951 } } },
            { id: 102, _fullPrompt: { location: { id: 6951 } } },
            { id: 103, _fullPrompt: { location: { id: 6950 } } },
        ],
    },
}));

const {
    ensureSceneWideForScene,
    ensureSceneWidesQuiet,
} = await import('../js/storyboard/scene_wide_cache.js');

describe('场景宽幅环境图前端 ensure', () => {
    beforeEach(() => {
        vi.useFakeTimers();
        ensureLocationSceneWideMock.mockReset();
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    it('首次 ready 直接返回，不进入轮询', async () => {
        ensureLocationSceneWideMock.mockResolvedValue({ success: true, status: 'ready', url: '/upload/w.jpg' });
        const result = await ensureSceneWideForScene(101);
        expect(result).toEqual({ status: 'ready', url: '/upload/w.jpg' });
        expect(ensureLocationSceneWideMock).toHaveBeenCalledTimes(1);
    });

    it('generating 后轮询到 ready（首次触发、后续轮询全部 trigger:false 只读）', async () => {
        ensureLocationSceneWideMock
            .mockResolvedValueOnce({ status: 'generating' })
            .mockResolvedValueOnce({ status: 'ready', url: '/upload/w2.jpg' });
        const pending = ensureSceneWideForScene(101);
        await vi.advanceTimersByTimeAsync(3100);
        const result = await pending;
        expect(result).toEqual({ status: 'ready', url: '/upload/w2.jpg' });
        expect(ensureLocationSceneWideMock).toHaveBeenCalledTimes(2);
        expect(ensureLocationSceneWideMock.mock.calls[0]).toEqual(['6951']);
        expect(ensureLocationSceneWideMock.mock.calls[1]).toEqual(['6951', { trigger: false }]);
    });

    it('后台失败后只读轮询收到 missing：3s 即返回 skipped 停止轮询，不等满 180s', async () => {
        ensureLocationSceneWideMock
            .mockResolvedValueOnce({ status: 'generating' })   // 首次触发后台生成
            .mockResolvedValue({ status: 'missing' });          // 后台失败退出，inflight 清除
        const pending = ensureSceneWideForScene(101);
        await vi.advanceTimersByTimeAsync(3100);
        const result = await pending;
        expect(result).toEqual({ status: 'skipped' });
        expect(ensureLocationSceneWideMock).toHaveBeenCalledTimes(2);
        expect(ensureLocationSceneWideMock.mock.calls[1]).toEqual(['6951', { trigger: false }]);
        // 继续推进时间也不再发任何轮询请求（彻底停止，不是仅提前 resolve）
        await vi.advanceTimersByTimeAsync(200000);
        expect(ensureLocationSceneWideMock).toHaveBeenCalledTimes(2);
    });

    it('超时放行：持续 generating（确实在生成）时预算耗尽返回 generating，轮询全程只读', async () => {
        ensureLocationSceneWideMock.mockResolvedValue({ status: 'generating' });
        const pending = ensureSceneWideForScene(101);
        await vi.advanceTimersByTimeAsync(185000);
        const result = await pending;
        expect(result).toEqual({ status: 'generating' });
        expect(ensureLocationSceneWideMock.mock.calls.length).toBeGreaterThan(1);
        for (const call of ensureLocationSceneWideMock.mock.calls.slice(1)) {
            expect(call).toEqual(['6951', { trigger: false }]);
        }
    });

    it('网络异常返回 skipped 放行；disabled 原样返回', async () => {
        ensureLocationSceneWideMock.mockRejectedValueOnce(new Error('network down'));
        expect(await ensureSceneWideForScene(101)).toEqual({ status: 'skipped' });

        ensureLocationSceneWideMock.mockResolvedValueOnce({ status: 'disabled' });
        expect(await ensureSceneWideForScene(103)).toEqual({ status: 'disabled' });
    });

    it('批量按 location 去重并行 ensure', async () => {
        ensureLocationSceneWideMock.mockResolvedValue({ status: 'ready', url: '/upload/w.jpg' });
        const stats = await ensureSceneWidesQuiet([101, 102, 103]);
        expect(stats).toEqual({ ready: 2, generating: 0, skipped: 0, disabled: 0, total: 2 });
        // 每个 location 各调 1 次（同一 location 的 101/102 不重复请求）
        expect(ensureLocationSceneWideMock).toHaveBeenCalledTimes(2);
    });
});
