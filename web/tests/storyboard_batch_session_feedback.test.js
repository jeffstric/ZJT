/**
 * 分镜图批量任务的排队 / 会话反馈。
 *
 * 背景（2026-12-06 批次 2903）：批次在调度队列里排了 23 分钟，界面只显示
 * 「补全中 0/7」；再点「一键生成分镜图」得到 409 active_batch_exists，前端静默接管、
 * 没有任何提示；最终整批失败也只看到进度条消失。
 *
 * 验证点：
 * 1. 按钮文案区分「排队中（前面还有 N 个）/ 等待重新登录 / 补全中」，兼容不带
 *    queue_state 的旧后端；
 * 2. 409 接管已有批次时返回结构化结果（含排队态），由界面给出提示；
 * 3. 批次失败 / 部分失败时给出原因，级联失败码让位于根因，成功不提示；
 * 4. 批量操作结果文案随排队态变化，视频路径不受影响；
 * 5. events.js 接线与中英文文案齐备。
 */
import fs from 'node:fs';
import path from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../js/storyboard/api.js', () => ({
    autoGenerateMissingImages: vi.fn(),
    getStoryboardImageBatchStatus: vi.fn(),
    fetchComputingPower: vi.fn(),
    batchGenerateMissingVoiceovers: vi.fn(),
    batchDeleteScenes: vi.fn(),
}));
vi.mock('../js/storyboard/render.js', () => ({
    patchHeaderPower: vi.fn(),
    updateAutoCompleteHeader: vi.fn(),
    updateCurrentSceneDetail: vi.fn(),
    updateSceneThumb: vi.fn(),
    refresh: vi.fn(),
    Region: { AGENT_PANEL: 'agent-panel' },
}));
vi.mock('../js/storyboard/scene_candidates.js', () => ({ loadSceneCandidates: vi.fn() }));
vi.mock('../js/storyboard/polling.js', () => ({
    pollImageBatchStatus: vi.fn(),
    pollSceneTaskStatus: vi.fn(),
}));
vi.mock('../js/storyboard/auto_missing_videos.js', () => ({ autoCompleteMissingVideos: vi.fn() }));
// 只替换提示函数：t() 用真实实现（无 window.ZJTi18n 时落到代码里的兜底文案）
vi.mock('../js/storyboard/utils.js', async (importOriginal) => ({
    ...(await importOriginal()),
    showToast: vi.fn(),
}));

import state from '../js/storyboard/state.js';
import * as api from '../js/storyboard/api.js';
import * as polling from '../js/storyboard/polling.js';
import { showToast } from '../js/storyboard/utils.js';
import {
    applyImageBatchStatus,
    getAutoCompleteButtonViewModel,
    getFirstFrameDisplayStatus,
    getFirstFrameStatusLabel,
    resetAutoImageBatchState,
} from '../js/storyboard/auto_missing_images_state.js';
import {
    autoCompleteMissingFirstFrames,
    autoImageBatchTakenOverMessage,
} from '../js/storyboard/auto_missing_images.js';
import { generationResultMessage } from '../js/storyboard/batch_operations.js';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');

function seedScenes(count = 7) {
    state.scenes = Array.from({ length: count }, (_, index) => ({
        id: index + 1,
        firstFrameUrl: '',
        taskStatus: {},
    }));
}

function pendingItems(count = 7) {
    return Array.from({ length: count }, (_, index) => ({ scene_id: index + 1, status: 'pending' }));
}

function conflictError(payload) {
    return Object.assign(new Error('conflict'), {
        status: 409,
        code: 'active_batch_exists',
        payload,
    });
}

/** 走真实的 409 接管链路，返回 (结构化结果, 轮询回调)，便于随后触发终态。 */
async function takeOverBatch(conflictPayload = {}, batchStatus = {}) {
    const status = {
        batch_id: 2903,
        status: 'running',
        queue_state: 'queued',
        queue_ahead: 27,
        items: pendingItems(7),
        ...batchStatus,
    };
    api.autoGenerateMissingImages.mockRejectedValue(conflictError({
        active_batch_id: 2903,
        active_queue_state: 'queued',
        active_queue_ahead: 27,
        ...conflictPayload,
    }));
    api.getStoryboardImageBatchStatus.mockResolvedValue(status);

    const result = await autoCompleteMissingFirstFrames();
    const callbacks = polling.pollImageBatchStatus.mock.calls.at(-1)[1];
    return { result, callbacks, status };
}

beforeEach(() => {
    vi.clearAllMocks();
    resetAutoImageBatchState();
    state.storyboardId = 1186;
    state.authToken = 'token';
    seedScenes(7);
});

// -----------
// 1. 排队态展示
// -----------

describe('auto complete button distinguishes queued / waiting / running', () => {
    it('shows queue position while the batch has not been scheduled yet', () => {
        applyImageBatchStatus({
            batch_id: 2903, status: 'running', queue_state: 'queued', queue_ahead: 27, items: pendingItems(7),
        });

        const vm = getAutoCompleteButtonViewModel();

        expect(vm.label).toBe('排队中（前面还有 27 个任务）');
        expect(vm.locked).toBe(true);
        expect(vm.busy).toBe(true);
    });

    it.each([0, null])('does not say "ahead 0" when queue_ahead is %s', (queueAhead) => {
        applyImageBatchStatus({
            batch_id: 2903, status: 'running', queue_state: 'queued', queue_ahead: queueAhead, items: pendingItems(7),
        });

        expect(getAutoCompleteButtonViewModel().label).toBe('排队中，等待调度');
    });

    it('keeps waiting-for-session distinct from generating', () => {
        applyImageBatchStatus({
            batch_id: 2903,
            status: 'running',
            queue_state: 'waiting_session',
            items: [{ scene_id: 1, status: 'pending', waiting: 'user_session' }],
        });

        expect(getAutoCompleteButtonViewModel().label).toBe('登录已失效，重新登录后自动继续');
        expect(getFirstFrameDisplayStatus(state.scenes[0])).toBe('waiting_session');
        expect(getFirstFrameStatusLabel('waiting_session')).toBe('等待重新登录');
    });

    it('falls back to the progress label once the scheduler picked the batch up', () => {
        applyImageBatchStatus({
            batch_id: 2903, status: 'running', queue_state: 'running', items: pendingItems(7),
        });

        expect(getAutoCompleteButtonViewModel().label).toBe('补全中 0/7');
    });

    it('is backward compatible with backends that do not return queue_state', () => {
        applyImageBatchStatus({ batch_id: 2903, status: 'running', items: pendingItems(7) });

        expect(getAutoCompleteButtonViewModel().label).toBe('补全中 0/7');
        expect(state.autoImageBatch.queueState).toBe('');
        expect(state.autoImageBatch.queueAhead).toBeNull();
    });

    it('normalizes queue_ahead without turning null into 0', () => {
        applyImageBatchStatus({ batch_id: 2903, status: 'running', queue_ahead: null, items: [] });
        expect(state.autoImageBatch.queueAhead).toBeNull();

        applyImageBatchStatus({ batch_id: 2903, status: 'running', queue_ahead: '12', items: [] });
        expect(state.autoImageBatch.queueAhead).toBe(12);

        applyImageBatchStatus({ batch_id: 2903, status: 'running', queue_ahead: 'abc', items: [] });
        expect(state.autoImageBatch.queueAhead).toBeNull();
    });
});

// -----------
// 2. 409 接管不再静默
// -----------

describe('taking over an existing batch returns structured feedback', () => {
    it('returns the taken-over batch with its queue state and resumes polling', async () => {
        const { result, status } = await takeOverBatch();

        expect(result).toEqual({
            success: false,
            code: 'active_batch_exists',
            active_batch_id: 2903,
            taken_over: true,
            queue_state: 'queued',
            queue_ahead: 27,
        });
        expect(api.getStoryboardImageBatchStatus).toHaveBeenCalledWith(2903);
        expect(polling.pollImageBatchStatus).toHaveBeenCalledWith(
            2903,
            expect.objectContaining({ onTerminal: expect.any(Function) }),
        );
        // 接管后界面立即反映真实排队态，而不是「补全中 0/7」
        expect(getAutoCompleteButtonViewModel().label).toBe('排队中（前面还有 27 个任务）');
        expect(state.autoImageBatch.status).toBe(status.status);
    });

    it('surfaces waiting-for-session batches instead of a generic conflict', async () => {
        const { result } = await takeOverBatch(
            { active_queue_state: 'waiting_session', active_queue_ahead: null },
            { queue_state: 'waiting_session', queue_ahead: null },
        );

        expect(result.queue_state).toBe('waiting_session');
        expect(result.queue_ahead).toBeNull();
        expect(autoImageBatchTakenOverMessage(result))
            .toBe('当前故事板有一个分镜图任务在等待重新登录，已为你接续显示进度');
        expect(getAutoCompleteButtonViewModel().label).toBe('登录已失效，重新登录后自动继续');
    });

    it('leaves the notice to the caller so the manual batch path does not notify twice', async () => {
        await takeOverBatch();

        expect(showToast).not.toHaveBeenCalled();
    });
});

// -----------
// 3. 终态提示
// -----------

describe('batch terminal notice explains why it failed', () => {
    it('tells the user when the batch failed because the session never came back', async () => {
        const { callbacks } = await takeOverBatch();

        callbacks.onTerminal({
            batch_id: 2903, status: 'failed', completed: 0, total: 7, failed: 7,
            items: [
                {
                    scene_id: 1, status: 'failed', error_code: 'session_wait_timeout',
                    error_message: '登录状态失效超过 24 小时，批量生成任务已取消',
                },
                {
                    scene_id: 2, status: 'failed', error_code: 'previous_group_failed',
                    error_message: 'previous storyboard act generation failed',
                },
            ],
        });

        expect(showToast).toHaveBeenCalledWith(
            '分镜图批量生成失败：登录状态失效超过 24 小时，批量生成任务已取消',
            'error',
            6000,
        );
        expect(state.autoImageBatch.status).toBe('failed');
    });

    it('prefers the root cause over cascade failures and strips wrapper prefixes', async () => {
        const { callbacks } = await takeOverBatch();

        callbacks.onTerminal({
            batch_id: 2903, status: 'failed', completed: 0, total: 7, failed: 7,
            items: [
                { scene_id: 1, status: 'failed', error_code: 'previous_group_failed', error_message: 'previous storyboard act generation failed' },
                {
                    scene_id: 2, status: 'failed', error_code: 'grid_fallback_submit_failed',
                    error_message: 'grid fallback submit failed: 您的算力不足，无法生成图片',
                },
            ],
        });

        expect(showToast).toHaveBeenCalledWith('分镜图批量生成失败：您的算力不足，无法生成图片', 'error', 6000);
    });

    it('uses a short label for known technical failure codes', async () => {
        const { callbacks } = await takeOverBatch();

        callbacks.onTerminal({
            batch_id: 2903, status: 'failed', completed: 0, total: 1, failed: 1,
            items: [{
                scene_id: 1, status: 'failed', error_code: 'batch_item_running_timeout',
                error_message: 'batch item stayed running for more than 7200 seconds',
            }],
        });

        expect(showToast).toHaveBeenCalledWith('分镜图批量生成失败：生成超时', 'error', 6000);
    });

    it('reports how many finished when the batch is partial', async () => {
        const { callbacks } = await takeOverBatch();

        callbacks.onTerminal({
            batch_id: 2903, status: 'partial', completed: 5, total: 7, failed: 2,
            items: [{
                scene_id: 1, status: 'failed', error_code: 'user_unavailable',
                error_message: '账号不存在或已被禁用，批量生成任务已取消',
            }],
        });

        expect(showToast).toHaveBeenCalledWith(
            '分镜图批量生成 5/7，2 个失败：账号不存在或已被禁用，批量生成任务已取消',
            'info',
            6000,
        );
    });

    it('truncates very long upstream messages', async () => {
        const { callbacks } = await takeOverBatch();
        const longMessage = `grid fallback submit failed: ${'上游超时'.repeat(60)}`;

        callbacks.onTerminal({
            batch_id: 2903, status: 'failed', completed: 0, total: 1, failed: 1,
            items: [{ scene_id: 1, status: 'failed', error_code: 'grid_fallback_submit_failed', error_message: longMessage }],
        });

        const [notice] = showToast.mock.calls.at(-1);
        expect(notice.startsWith('分镜图批量生成失败：上游超时')).toBe(true);
        expect(notice.endsWith('…')).toBe(true);
        expect(notice.length).toBeLessThan('分镜图批量生成失败：'.length + 82);
    });

    it('stays quiet when the batch completes', async () => {
        const { callbacks } = await takeOverBatch();

        callbacks.onTerminal({
            batch_id: 2903, status: 'completed', completed: 7, total: 7, failed: 0,
            items: [],
        });

        expect(showToast).not.toHaveBeenCalled();
    });

    it('does not leak markup from server messages into the DOM', async () => {
        const { callbacks } = await takeOverBatch();

        callbacks.onTerminal({
            batch_id: 2903, status: 'failed', completed: 0, total: 1, failed: 1,
            items: [{
                scene_id: 1, status: 'failed', error_code: 'submit_error',
                error_message: '<img src=x onerror=alert(1)>',
            }],
        });

        // 提示只经由 showToast(textContent) 输出，不拼 innerHTML
        const source = readSource('web/js/storyboard/auto_missing_images.js');
        expect(source).toContain('showToast(notice');
        expect(source).not.toMatch(/innerHTML\s*=/);
    });
});

// -----------
// 4. 提示文案
// -----------

describe('taken-over message', () => {
    it('describes queued batches with their position', () => {
        expect(autoImageBatchTakenOverMessage({ code: 'active_batch_exists', queue_state: 'queued', queue_ahead: 3 }))
            .toBe('当前故事板已有分镜图任务在排队（前面还有 3 个），已为你接续显示进度');
        expect(autoImageBatchTakenOverMessage({ code: 'active_batch_exists', queue_state: 'queued', queue_ahead: 0 }))
            .toBe('当前故事板已有分镜图任务在排队，已为你接续显示进度');
    });

    it('falls back to the generic wording when the backend omits queue state', () => {
        expect(autoImageBatchTakenOverMessage({ error_code: 'active_batch_exists' }))
            .toBe('当前故事板已有分镜图任务在进行，已为你接续显示进度');
    });

    it('recognizes an idempotently reused batch', () => {
        expect(autoImageBatchTakenOverMessage({ success: true, batch_id: 2903, idempotent_reuse: true }))
            .toBe('已接续当前故事板的分镜图任务进度');
    });

    it('returns empty for fresh submissions and empty results', () => {
        expect(autoImageBatchTakenOverMessage(null)).toBe('');
        expect(autoImageBatchTakenOverMessage({ success: true, batch_id: 2903, submitted_count: 7 })).toBe('');
    });
});

describe('batch generation result message', () => {
    it('explains the queued state of a taken-over image batch', () => {
        expect(generationResultMessage('分镜图', {
            success: false, code: 'active_batch_exists', taken_over: true, queue_state: 'queued', queue_ahead: 5,
        })).toBe('当前故事板已有分镜图任务在排队（前面还有 5 个），已为你接续显示进度');
    });

    it('reports an idempotently reused image batch as resumed', () => {
        expect(generationResultMessage('分镜图', { success: true, batch_id: 2903, idempotent_reuse: true, submitted_count: 7 }))
            .toBe('已接续当前故事板的分镜图任务进度');
    });

    it('keeps existing wording for other kinds of results', () => {
        expect(generationResultMessage('视频', null)).toBe('视频任务未提交');
        expect(generationResultMessage('分镜图', { success: true, submitted_count: 3 })).toBe('分镜图已提交 3 项');
    });
});

// -----------
// 5. 接线与文案
// -----------

describe('wiring and i18n', () => {
    it('notifies from the one-click path and names the queue position in the locked notice', () => {
        const eventsSource = readSource('web/js/storyboard/events.js');
        const branch = eventsSource.match(/action === 'auto-complete-missing-frames'([\s\S]*?)\r?\n    \}/);
        expect(branch).not.toBeNull();

        // 一键生成路径：接管已有批次后给出提示，不再丢弃返回值
        expect(branch[1]).toContain('autoImageBatchTakenOverMessage(result)');
        expect(branch[1]).toContain('showToast(takenOverMessage');
        // 按钮锁定时点按：排队中要说清排在第几位 / 在等待重新登录
        expect(branch[1]).toContain('batch.queueAhead');
        expect(branch[1]).toContain("batch.queueState === 'waiting_session'");
    });

    it('ships zh-CN and en copy for every new key', () => {
        const zh = JSON.parse(readSource('web/i18n/locales/zh-CN/storyboard.json'));
        const en = JSON.parse(readSource('web/i18n/locales/en/storyboard.json'));
        const required = [
            'msg_batch_failed_with_reason', 'msg_batch_partial_with_reason', 'msg_batch_queued_ahead',
            'msg_batch_rejoined', 'msg_batch_taken_over', 'msg_batch_taken_over_queued',
            'msg_batch_taken_over_queued_first', 'msg_batch_taken_over_waiting_session', 'msg_batch_waiting_session',
            'reason_batch_item_running_timeout', 'reason_grid_first_frame_failed',
            'reason_location_reference_generation_failed', 'reason_quality_parent_reference_missing',
            'status_batch_queued', 'status_batch_queued_ahead', 'status_batch_waiting_session',
            'status_scene_waiting_session',
        ];

        for (const key of required) {
            expect(zh[key], key).toBeTruthy();
            expect(en[key], key).toBeTruthy();
        }
        expect(Object.keys(zh).sort()).toEqual(Object.keys(en).sort());
    });
});
