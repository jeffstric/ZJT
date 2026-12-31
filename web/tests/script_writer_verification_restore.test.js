import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import '../../web/js/escape.js';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/script_writer.js'), 'utf8');

function extractFunction(name) {
    const functionStart = source.indexOf(`function ${name}(`);
    expect(functionStart, `${name} 定义存在`).toBeGreaterThan(-1);
    const start = source.slice(functionStart - 6, functionStart) === 'async '
        ? functionStart - 6
        : functionStart;
    const bodyStart = source.indexOf('{', functionStart);
    let depth = 0;
    for (let i = bodyStart; i < source.length; i++) {
        if (source[i] === '{') depth++;
        if (source[i] === '}') depth--;
        if (depth === 0) return source.slice(start, i + 1);
    }
    throw new Error(`无法提取 ${name}`);
}

function restoreHistory(history) {
    const factory = new Function(`
        let pendingVerificationId = 'stale-id';
        let pendingVerificationData = { stale: true };
        ${extractFunction('getHistoryVerificationId')}
        ${extractFunction('restorePendingVerificationFromHistory')}
        restorePendingVerificationFromHistory(${JSON.stringify(history)});
        return { pendingVerificationId, pendingVerificationData };
    `);
    return factory();
}

function verification(id, status = 'pending') {
    return {
        role: 'verification',
        message_type: 'verification_request',
        verification_status: status,
        content: {
            verification_id: id,
            title: `问题 ${id}`,
            description: '请选择',
            options: ['A', 'B'],
            status,
        },
    };
}

describe('script_writer 刷新后恢复待回答问题', () => {
    it('只恢复历史中最新一条 pending 问题及其完整选项', () => {
        const result = restoreHistory([
            verification('approved-old', 'approved'),
            verification('pending-old'),
            verification('pending-latest'),
        ]);

        expect(result.pendingVerificationId).toBe('pending-latest');
        expect(result.pendingVerificationData).toMatchObject({
            verification_id: 'pending-latest',
            title: '问题 pending-latest',
            options: ['A', 'B'],
        });
    });

    it('verification_answer 会清除对应问题，重复请求也不会重新激活', () => {
        const request = verification('answered-without-status', '');
        const answer = {
            role: 'user',
            message_type: 'verification_answer',
            verification_id: 'answered-without-status',
            content: { text: 'A' },
        };
        const result = restoreHistory([request, answer, request]);

        expect(result.pendingVerificationId).toBeNull();
        expect(result.pendingVerificationData).toBeNull();
    });

    it.each(['approved', 'rejected', 'cancelled', 'timeout'])('%s 状态保持只读', status => {
        const result = restoreHistory([verification(`status-${status}`, status)]);
        expect(result.pendingVerificationId).toBeNull();
    });

    it('没有待回答问题时清除旧状态', () => {
        const result = restoreHistory([]);
        expect(result.pendingVerificationId).toBeNull();
        expect(result.pendingVerificationData).toBeNull();
    });
});

describe('script_writer 刷新后恢复活跃任务流', () => {
    async function recover(task, responseOk = true) {
        const reconnectSSE = vi.fn();
        const restoreSendButtonIdle = vi.fn();
        const factory = new Function(
            'fetch', 'AUTH_TOKEN', 'checkTokenExpired', 'restoreSendButtonIdle', 'reconnectSSE',
            `
                let isProcessing = false;
                ${extractFunction('recoverActiveTaskStream')}
                return recoverActiveTaskStream('session-1').then(() => ({
                    isProcessing,
                    reconnectCalls: reconnectSSE.mock.calls,
                    restoreCalls: restoreSendButtonIdle.mock.calls,
                }));
            `
        );
        const fetchMock = vi.fn().mockResolvedValue({
            ok: responseOk,
            json: async () => responseOk
                ? { success: true, task }
                : { success: false, error: '没有任务' },
        });
        const result = await factory(
            fetchMock, 'token', () => false, restoreSendButtonIdle, reconnectSSE
        );
        return { ...result, fetchMock };
    }

    it('waiting_human 任务从 last_event_id 之后重连，不回放旧消息', async () => {
        const result = await recover({ task_id: 'task-1', status: 'waiting_human', last_event_id: 41 });

        expect(result.isProcessing).toBe(true);
        expect(result.restoreCalls).toHaveLength(1);
        expect(result.reconnectCalls).toHaveLength(1);
        expect(result.reconnectCalls[0].slice(0, 2)).toEqual(['task-1', null]);
        expect(result.reconnectCalls[0][4]).toBe(0);
        expect(result.reconnectCalls[0][5]).toBe(41);
    });

    it.each(['running', 'pending'])('%s 任务同样恢复', async status => {
        const result = await recover({ task_id: 'task-2', status, last_event_id: 9 });
        expect(result.reconnectCalls).toHaveLength(1);
        expect(result.reconnectCalls[0][5]).toBe(9);
    });

    it('已完成任务不挂流', async () => {
        const result = await recover({ task_id: 'task-3', status: 'completed', last_event_id: 50 });
        expect(result.isProcessing).toBe(false);
        expect(result.reconnectCalls).toHaveLength(0);
    });

    it('没有任务时保持输入状态可用', async () => {
        const result = await recover(null, false);
        expect(result.isProcessing).toBe(false);
        expect(result.reconnectCalls).toHaveLength(0);
    });

    it('重连函数把断点交给 SSEClient，且独立维护接收状态', async () => {
        let handlers;
        let options;
        const stream = { close: vi.fn(), getLastEventId: () => 42 };
        const SSEClient = {
            createEventStream: (url, streamHandlers, streamOptions) => {
                handlers = streamHandlers;
                options = streamOptions;
                return stream;
            },
        };
        const stubs = `
            const hideTypingIndicator = () => {};
            const updateStatus = () => {};
            const hideToolCalls = () => {};
            const showToolCalls = () => {};
            const markGeneratingOnImageTools = () => {};
            const addMessage = () => ({ querySelector: () => ({ innerHTML: '' }) });
            const isChatNearBottom = () => true;
            const renderMarkdown = value => value;
            const scrollToBottom = () => {};
            const resetProcessingState = () => {};
            const loadComputingPower = () => {};
            const refreshFiles = async () => {};
            const showError = () => {};
            const handleHumanVerification = () => {};
            const handleVerificationTimeout = () => {};
            const checkTaskStatus = async () => 'running';
        `;
        const result = new Function('SSEClient', 'window', `${stubs}
            let fullText = '';
            let needsNewMessageDiv = false;
            ${extractFunction('reconnectSSE')}
            return reconnectSSE('task-1', null, null, Date.now(), 0, 41);
        `)(SSEClient, { t: null });

        expect(result).toBe(stream);
        expect(options).toEqual({ lastId: 41 });
        await expect(handlers.onMessage({ type: 'message', content: '继续回复' })).resolves.toBeUndefined();
    });
});

describe('script_writer 刷新前后消息内容一致', () => {
    async function renderHistory(history) {
        const messages = [];
        const factory = new Function(
            'fetch', 'AUTH_TOKEN', 'window', 'checkTokenExpired', 'addMessage',
            'escapeHtml', 'normalizeAskOption', 'handleHumanVerification',
            'updateStatus', 'restoreInputControlsAfterHistory',
            `
                let pendingVerificationId = null;
                let pendingVerificationData = null;
                ${extractFunction('getHistoryVerificationId')}
                ${extractFunction('restorePendingVerificationFromHistory')}
                ${extractFunction('loadAndDisplayHistory')}
                return loadAndDisplayHistory('session-1');
            `
        );
        await factory(
            vi.fn().mockResolvedValue({
                ok: true,
                json: async () => ({ success: true, history }),
            }),
            'token',
            window,
            () => false,
            (role, content) => messages.push({ role, content }),
            window.escapeHtml,
            option => String(option),
            vi.fn(),
            vi.fn(),
            vi.fn(),
        );
        return messages;
    }

    it('隐藏工具摘要并合并重复的 ask_user 回答', async () => {
        const messages = await renderHistory([
            {
                role: 'user',
                message_type: 'normal',
                content: { text: '我想新建一个剧本\n\n[用户图片偏好] 生图模型: GPT Image 2 图片编辑' },
            },
            {
                role: 'assistant',
                message_type: 'tool_call',
                content: { tool_calls: [{ function: { name: 'list_script_jsons' } }] },
            },
            {
                role: 'assistant',
                message_type: 'tool_call',
                content: { tool_calls: [{ function: { name: 'ask_user' } }] },
            },
            verification('question-1', 'approved'),
            {
                role: 'user',
                message_type: 'verification_answer',
                verification_id: 'question-1',
                content: { text: '恐怖惊悚' },
            },
            {
                role: 'tool',
                message_type: 'tool_result',
                content: { name: 'ask_user', content: '{"user_input":"恐怖惊悚"}' },
            },
            { role: 'assistant', message_type: 'normal', content: '继续创作' },
        ]);

        expect(messages).toHaveLength(4);
        expect(messages[0].content).toContain('我想新建一个剧本');
        expect(messages.map(message => message.content).join('\n')).not.toContain('执行了');
        expect(messages.map(message => message.content).join('\n')).not.toContain('提出了一个问题');
        expect(messages.filter(message => message.role === 'user' && message.content.includes('恐怖惊悚'))).toEqual([
            { role: 'user', content: '我的回答：恐怖惊悚' },
        ]);
        expect(messages.at(-1)).toEqual({ role: 'assistant', content: '继续创作' });
    });

    it('已回答历史卡片整卡置灰并只标记实际选项', async () => {
        const messages = await renderHistory([
            verification('answered-question', 'approved'),
            {
                role: 'user',
                message_type: 'verification_answer',
                verification_id: 'answered-question',
                content: { text: 'A' },
            },
        ]);

        const container = document.createElement('div');
        container.innerHTML = messages[0].content;
        const card = container.querySelector('.verification-question');
        const options = card.querySelectorAll('.option-btn');
        expect(card.classList.contains('is-answered')).toBe(true);
        expect(options[0].classList.contains('is-selected')).toBe(true);
        expect(options[0].getAttribute('aria-disabled')).toBe('true');
        expect(options[1].classList.contains('is-selected')).toBe(false);
    });

    it('真实 addMessage 对实时和历史用户消息使用相同的偏好清理规则', () => {
        document.body.innerHTML = '<div id="chat-messages"></div>';
        const addMessage = new Function(
            'document', 'window', 'renderMarkdown', 'escapeHtml', 'escapeHtmlAttr',
            'stopCarouselAutoplay', 'isChatNearBottom', 'scrollToBottom',
            `${extractFunction('getUserMessageTextForDisplay')}\n${extractFunction('addMessage')}; return addMessage;`
        )(
            document,
            window,
            content => content,
            window.escapeHtml,
            window.escapeHtmlAttr,
            vi.fn(),
            () => true,
            vi.fn(),
        );

        addMessage('user', '我想新建一个剧本\n\n[用户图片偏好] 生图模型: GPT Image 2 图片编辑');

        const bubble = document.querySelector('.user-message .message-content');
        expect(bubble.textContent).toBe('我想新建一个剧本');
        expect(bubble.innerHTML).not.toContain('用户图片偏好');
    });
});
