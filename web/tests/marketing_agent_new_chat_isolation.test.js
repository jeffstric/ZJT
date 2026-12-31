import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/marketing_agent.js'), 'utf8');
const functionStart = source.indexOf('async function newChat()');
const functionEnd = source.indexOf('async function loadDefaultChat', functionStart);
const newChatSource = source.slice(functionStart, functionEnd);

function startNewChat() {
    const currentSessionId = { value: 'old-session' };
    const activeTaskStreams = {
        'task-image': { close: vi.fn() },
        'task-video': { close: vi.fn() },
    };
    const sessionActiveTaskId = { 'old-session': 'task-image' };
    const messages = { value: [{ role: 'ai', content: '旧任务消息' }] };
    let releaseCreate;
    const createSession = vi.fn(() => new Promise(resolve => {
        releaseCreate = () => {
            currentSessionId.value = 'new-session';
            resolve('new-session');
        };
    }));
    const scope = {
        currentSessionId,
        activeTaskStreams,
        sessionActiveTaskId,
        messages,
        createSession,
        currentEventSource: null,
        clearAllTaskIntervals: vi.fn(),
        clearPendingVerificationState: vi.fn(),
        isLoading: { value: true },
        showContinue: { value: true },
        inputText: { value: '' },
        autoResize: vi.fn(),
        scrollToBottom: vi.fn(),
        clearAllMedia: vi.fn(),
        fileInputRef: { value: null },
        referenceInputRef: { value: null },
    };
    const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
    const invoke = new AsyncFunction(...Object.keys(scope), `${newChatSource}\nreturn newChat();`);
    const streams = Object.values(activeTaskStreams);
    const pending = invoke(...Object.values(scope));
    return {
        pending,
        streams,
        releaseCreate: () => releaseCreate(),
        currentSessionId,
        activeTaskStreams,
        sessionActiveTaskId,
        messages,
        createSession,
    };
}

describe('营销智能体新建对话隔离', () => {
    it('创建等待期间立即使旧会话守卫失效，并保留历史任务恢复注册表', async () => {
        const run = startNewChat();

        expect(run.currentSessionId.value).toBeNull();
        expect(run.currentSessionId.value === 'old-session').toBe(false);
        expect(run.messages.value).toEqual([]);
        expect(run.createSession).toHaveBeenCalledOnce();
        expect(run.sessionActiveTaskId).toEqual({ 'old-session': 'task-image' });

        run.releaseCreate();
        await run.pending;
        expect(run.currentSessionId.value).toBe('new-session');
        expect(run.messages.value).toEqual([]);
    });

    it('关闭并移除全部旧任务流', async () => {
        const run = startNewChat();

        expect(run.streams).toHaveLength(2);
        run.streams.forEach(stream => expect(stream.close).toHaveBeenCalledOnce());
        expect(run.activeTaskStreams).toEqual({});
        run.releaseCreate();
        await run.pending;
    });
});
