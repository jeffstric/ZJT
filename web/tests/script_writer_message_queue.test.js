import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/script_writer.js'), 'utf8');

function extract(startMarker, endMarker) {
    const start = source.indexOf(startMarker);
    const end = source.indexOf(endMarker, start);
    expect(start, startMarker + ' 存在').toBeGreaterThan(-1);
    expect(end, endMarker + ' 存在').toBeGreaterThan(start);
    return source.slice(start, end);
}

const dequeueFunction = extract('function dequeueUserMessage(', 'function discardPendingQueuedUserBubble(');
const discardBubbleFunction = extract('function discardPendingQueuedUserBubble(', 'function retryPendingUserMessage(');
const retryFunction = extract('function retryPendingUserMessage(', 'function schedulePendingDrain(');
const scheduleFunction = extract('function schedulePendingDrain(', 'async function sendMessage(');
const sendFunction = extract('async function sendMessage(', 'async function checkTaskStatus(');
const submitFunction = extract('async function submitVerificationAnswer(', 'function openFeedbackModal(');

const NL = String.fromCharCode(10);

function createQueueHarness(sendImplementation) {
    let context;
    const sendMessage = vi.fn(async message => sendImplementation(message, context));
    const renderPendingQueue = vi.fn();
    const updateStatus = vi.fn();
    const body = [
        'const pendingUserMessages = [];',
        'let pendingDrainScheduled = false;',
        'let pendingDrainInFlight = false;',
        'let pendingQueueSendFailed = false;',
        'let pendingQueuedUserBubble = null;',
        'let isProcessing = false;',
        'let pendingVerificationId = null;',
        dequeueFunction,
        discardBubbleFunction,
        retryFunction,
        scheduleFunction,
        'return {',
        '    pendingUserMessages,',
        '    schedulePendingDrain,',
        '    retryPendingUserMessage,',
        '    setProcessing(value) { isProcessing = value; },',
        '    setVerification(value) { pendingVerificationId = value; },',
        '    setQueuedUserBubble(value) { pendingQueuedUserBubble = value; },',
        '    get sendFailed() { return pendingQueueSendFailed; },',
        '    get drainInFlight() { return pendingDrainInFlight; },',
        '    get drainScheduled() { return pendingDrainScheduled; },',
        '};'
    ].join(NL);
    const factory = new Function('sendMessage', 'renderPendingQueue', 'updateStatus', 'window', body);
    context = factory(sendMessage, renderPendingQueue, updateStatus, { t: null });
    return { context, sendMessage, renderPendingQueue, updateStatus };
}

function acceptMessage(message, context) {
    context.setProcessing(true);
    return { accepted: true, taskId: 'task-' + message };
}

async function flushMicrotasks() {
    for (let i = 0; i < 10; i++) {
        await Promise.resolve();
    }
}

describe('剧本智能体排队消息发送', () => {
    beforeEach(() => {
        vi.useFakeTimers();
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    it('任务结束后按顺序发送队首并出队', async () => {
        const { context, sendMessage } = createQueueHarness(acceptMessage);
        context.pendingUserMessages.push('第一条', '第二条');

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).toHaveBeenCalledTimes(1);
        expect(sendMessage).toHaveBeenLastCalledWith('第一条');
        expect(context.pendingUserMessages).toEqual(['第二条']);

        // 模拟首条任务结束：继续发第二条
        context.setProcessing(false);
        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).toHaveBeenCalledTimes(2);
        expect(sendMessage).toHaveBeenLastCalledWith('第二条');
        expect(context.pendingUserMessages).toEqual([]);
    });

    it('重复调度幂等：多次触发只发送一次', async () => {
        const { context, sendMessage } = createQueueHarness(acceptMessage);
        context.pendingUserMessages.push('第一条');

        context.schedulePendingDrain();
        context.schedulePendingDrain();
        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).toHaveBeenCalledTimes(1);
    });

    it('任务进行中不排空', async () => {
        const { context, sendMessage } = createQueueHarness(acceptMessage);
        context.pendingUserMessages.push('第一条');
        context.setProcessing(true);

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).not.toHaveBeenCalled();
        expect(context.pendingUserMessages).toEqual(['第一条']);
    });

    it('提问挂起期间不排空', async () => {
        const { context, sendMessage } = createQueueHarness(acceptMessage);
        context.pendingUserMessages.push('第一条');
        context.setVerification('verification-1');

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).not.toHaveBeenCalled();

        context.setVerification(null);
        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).toHaveBeenCalledTimes(1);
    });

    it('发送失败时保留队列并标记失败，不丢消息', async () => {
        const { context, sendMessage, renderPendingQueue, updateStatus } = createQueueHarness(() => undefined);
        context.pendingUserMessages.push('第一条', '第二条');

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);

        expect(sendMessage).toHaveBeenCalledTimes(1);
        expect(context.pendingUserMessages).toEqual(['第一条', '第二条']);
        expect(context.sendFailed).toBe(true);
        expect(renderPendingQueue).toHaveBeenCalled();
        expect(updateStatus).toHaveBeenCalledWith('排队消息发送失败，点击排队内容重试');
    });

    it('失败后不自动重试，等待用户点击队首', async () => {
        const { context, sendMessage } = createQueueHarness(() => undefined);
        context.pendingUserMessages.push('第一条');

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).toHaveBeenCalledTimes(1);

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).toHaveBeenCalledTimes(1);
        expect(context.pendingUserMessages).toEqual(['第一条']);
    });

    it('点击队首可重试，成功后出队', async () => {
        let shouldAccept = false;
        const { context, sendMessage } = createQueueHarness((message, ctx) => {
            if (!shouldAccept) return undefined;
            return acceptMessage(message, ctx);
        });
        context.pendingUserMessages.push('第一条');

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(context.sendFailed).toBe(true);

        shouldAccept = true;
        context.retryPendingUserMessage('第一条');
        await vi.advanceTimersByTimeAsync(400);

        expect(sendMessage).toHaveBeenCalledTimes(2);
        expect(context.pendingUserMessages).toEqual([]);
        expect(context.sendFailed).toBe(false);
    });

    it('非队首不可重试', async () => {
        const { context, sendMessage } = createQueueHarness(() => undefined);
        context.pendingUserMessages.push('第一条', '第二条');

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).toHaveBeenCalledTimes(1);

        context.retryPendingUserMessage('第二条');
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).toHaveBeenCalledTimes(1);
        expect(context.pendingUserMessages).toEqual(['第一条', '第二条']);
    });

    it('发送抛异常时同样保留队列', async () => {
        const { context, sendMessage } = createQueueHarness(() => {
            throw new Error('network down');
        });
        context.pendingUserMessages.push('第一条');

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);

        expect(sendMessage).toHaveBeenCalledTimes(1);
        expect(context.pendingUserMessages).toEqual(['第一条']);
        expect(context.sendFailed).toBe(true);
    });

    it('发送失败时撤掉未送达的用户气泡', async () => {
        const removeSpy = vi.fn();
        const { context } = createQueueHarness(() => undefined);
        context.pendingUserMessages.push('第一条');
        context.setQueuedUserBubble({ remove: removeSpy });

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(removeSpy).toHaveBeenCalled();
    });

    it('排空进行中不并发发送', async () => {
        let release;
        const inFlight = new Promise(resolve => { release = resolve; });
        const { context, sendMessage } = createQueueHarness(() => inFlight);
        context.pendingUserMessages.push('第一条', '第二条');

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).toHaveBeenCalledTimes(1);
        expect(context.drainInFlight).toBe(true);

        context.schedulePendingDrain();
        await vi.advanceTimersByTimeAsync(400);
        expect(sendMessage).toHaveBeenCalledTimes(1);

        release({ accepted: true, taskId: 'task-1' });
        await flushMicrotasks();
        expect(context.pendingUserMessages).toEqual(['第二条']);
        expect(context.drainInFlight).toBe(false);
    });
});

describe('sendMessage 与排队排空的契约', () => {
    it('任务创建成功后返回 accepted，供排空出队', () => {
        expect(sendFunction).toContain('return { accepted: true, taskId };');
    });

    it('会话自愈重发的结果向上透传', () => {
        expect(sendFunction).toContain('return await recoverBrokenSession(message, isSystemMessage);');
    });

    it('终态统一走 resetProcessingState，排空不再挂在文件刷新之后', () => {
        expect(sendFunction).toContain('resetProcessingState();');
        expect(sendFunction).not.toContain('.finally(() => {');
    });

    it('队列非空时新输入继续入队，不插队', () => {
        expect(sendFunction).toContain('if (isProcessing || (pendingUserMessages.length > 0 && !pendingDrainInFlight)) {');
    });

    it('提问失效（404/410）后主动排空，避免队列卡死', () => {
        expect(submitFunction).toContain('schedulePendingDrain();');
    });

    it('失败提示与重试文案已补齐中英 i18n', () => {
        const zh = JSON.parse(fs.readFileSync(path.join(root, 'web/i18n/locales/zh-CN/index.json'), 'utf8'));
        const en = JSON.parse(fs.readFileSync(path.join(root, 'web/i18n/locales/en/index.json'), 'utf8'));
        for (const key of ['status_queued_message_send_failed', 'retry_queued_message']) {
            expect(zh[key], 'zh ' + key).toBeTruthy();
            expect(en[key], 'en ' + key).toBeTruthy();
        }
    });
});
