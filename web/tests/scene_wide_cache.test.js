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

    it('generating 后轮询到 ready', async () => {
        ensureLocationSceneWideMock
            .mockResolvedValueOnce({ status: 'generating' })
            .mockResolvedValueOnce({ status: 'ready', url: '/upload/w2.jpg' });
        const pending = ensureSceneWideForScene(101);
        await vi.advanceTimersByTimeAsync(3100);
        const result = await pending;
        expect(result).toEqual({ status: 'ready', url: '/upload/w2.jpg' });
        expect(ensureLocationSceneWideMock).toHaveBeenCalledTimes(2);
    });

    it('超时放行：预算耗尽后返回 generating，不抛错', async () => {
        ensureLocationSceneWideMock.mockResolvedValue({ status: 'generating' });
        const pending = ensureSceneWideForScene(101);
        await vi.advanceTimersByTimeAsync(185000);
        const result = await pending;
        expect(result).toEqual({ status: 'generating' });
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
