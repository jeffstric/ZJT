import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const require_ = createRequire(import.meta.url);
const AgentMessageDedupe = require_('../js/agent_message_dedupe.js');

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/marketing_agent.js'), 'utf8');

// 回归背景（2026-12-02 会话 b4a14e1e）：PM 在一次任务里推送两个完整的 SSE message 事件
// （透传专家工作总结 + PM 续写一句收尾）。handleStream 曾把二者累加进同一条气泡，气泡
// 内容 = 两条落库记录的拼接体，与会话对账（_historyMessageOnScreen 全等比对）的任何一条
// 都不相等 → watcher 把专家总结与续写各补渲染一遍 → 界面出现双份工作总结。
// 修复：每个 message 事件独立成气泡（后端 push_message 只推整段内容、无流式分片）。

function extractSlice(startMarker, endMarker) {
    const start = source.indexOf(startMarker);
    expect(start, `未找到切片起点 ${startMarker}`).toBeGreaterThan(-1);
    const end = source.indexOf(endMarker, start);
    expect(end, `未找到切片终点 ${endMarker}`).toBeGreaterThan(start);
    return source.slice(start, end);
}

const fnHandleStream = extractSlice('async function handleStream(taskId)', '// 处理 AI 向用户提问（ask_user 工具）');
const fnOnScreen = extractSlice('function _historyMessageOnScreen', 'function startSessionMessageWatcher');
const fnWatch = extractSlice('function startSessionMessageWatcher', 'function stopTaskAfterRepeatedErrors');

// 形态取自事故会话 agent_task_messages 25230 / 25234（内容已缩短）
const EXPERT_SUMMARY = '## 工作总结\n- 执行状态：成功，数字人视频生成任务已提交\n- project_ids：["14615"]\n- 生成进度：后台正在自动处理生成，完成后可直接获取视频结果，无需额外操作。';
const PM_FOLLOWUP = '前端会自动轮询生成进度并展示最终视频，请稍候片刻即可查看结果。';

// history 接口（to_frontend_dict）对 normal 行返回 {text: ...} 对象
const historyRow = (messageId, text) => ({
    message_id: messageId, role: 'assistant', message_type: 'normal',
    content: { text }, timestamp: '2026-12-02T19:28:09',
});

const aiBubbles = (messages) => messages.filter(m => m.role === 'ai');
const settle = () => new Promise(r => setTimeout(r, 0));

// 同一沙箱承载真实的 handleStream 与 watcher 对账：屏幕状态在 SSE 阶段与对账阶段间自然延续。
// historyQueue 由用例注入，仅在 watcher 拉取时被读取。
async function createHarness({ historyQueue = [], screenMessages = [] } = {}) {
    const calls = { scrolls: 0, historyFetches: 0, intervals: [], sseClosed: 0, videoSubmitted: 0 };
    const sse = { handlers: null, opts: null };
    const messages = { value: screenMessages.map(m => ({ ...m })) };
    // AsyncFunction 内定义的函数无法直接引用：由脚本段挂到 this.api 导出
    const scope = `
        const window = { AgentMessageDedupe: this.agentMessageDedupe, t: (k) => k };
        const calls = this.calls;
        const sse = this.sse;
        const messages = this.messages;
        const currentSessionId = { value: 'sess-1' };
        let currentEventSource = null;
        const isLoading = { value: false };
        const pendingVerificationId = { value: null };
        const showContinue = { value: false };
        const activeTaskStreams = new Map();
        const processedSseMessageIds = new Set();
        const sessionActiveTaskId = {};
        const sessionMessageWatchers = new Map();
        const SESSION_WATCH_DURATION_MS = 90000;
        const SESSION_WATCH_INTERVAL_MS = 10000;
        const MAX_CONSECUTIVE_TASK_ERRORS = 3;
        let uidSeq = 0;
        const generateMsgUid = () => 'uid-' + (++uidSeq);
        const getTaskErrorKey = () => 'err-key';
        const recordTaskError = () => 0;
        const resetTaskErrorCount = () => {};
        const clearAllTaskIntervals = () => {};
        const clearPendingVerificationState = () => {};
        const handleHumanVerification = () => {};
        const handleImageTaskSubmitted = () => {};
        const handleVideoTaskSubmitted = () => { calls.videoSubmitted += 1; };
        const maybeRecoverVideoTaskFromAssistantText = () => {};
        const maybeRecoverImageTaskFromAssistantText = () => {};
        const loadComputingPower = () => {};
        const scrollToBottom = () => { calls.scrolls += 1; };
        const trackedSetInterval = (fn, delay) => { calls.intervals.push({ fn, delay }); return calls.intervals.length; };
        const trackedClearInterval = () => {};
        // 捕获 SSE 回调供用例手动回放事件；close 计数用于验证 done 后连接关闭
        const SSEClient = {
            createEventStream: (url, handlers, opts) => {
                sse.handlers = handlers;
                sse.opts = opts;
                return { close: () => { calls.sseClosed += 1; } };
            }
        };
        const loadSessionHistory = async () => {
            calls.historyFetches += 1;
            const q = this.historyQueue;
            return q.length > 1 ? q.shift() : q[0];
        };
        const filterHistoryMessage = (h) => h.role !== 'system' && h.role !== 'tool' && h.message_type !== 'context_summary';
        const unwrapHistoryText = (content) => {
            if (content == null) return '';
            if (typeof content === 'object') return typeof content.text === 'string' ? content.text : '';
            return String(content);
        };
        const parseHistoryMessage = (h) => ({
            _dbMessageId: h.message_id || null,
            role: (h.role === 'assistant' || h.role === 'verification') ? 'ai' : h.role,
            content: h.content,
        });
    `;
    const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
    const fn = new AsyncFunction(
        `${scope}\n${fnHandleStream}\n${fnOnScreen}\n${fnWatch}\n` +
        'this.api = { handleStream, startSessionMessageWatcher, _historyMessageOnScreen };'
    );
    const ctx = { calls, sse, messages, historyQueue, agentMessageDedupe: AgentMessageDedupe };
    await fn.call(ctx);
    return {
        calls, sse, messages,
        api: ctx.api,
        push: (event) => sse.handlers.onMessage(event),
    };
}

// 回放事故会话原任务 cc7da0e7 的事件序列（id 取自 agent_task_messages 真实记录）
async function replayIncident(h) {
    const done = h.api.handleStream('task-1');
    await h.push({ id: 25229, type: 'video_task_submitted', project_ids: ['14615'] });
    await h.push({ id: 25230, type: 'message', role: 'assistant', content: EXPERT_SUMMARY });
    await h.push({ id: 25231, type: 'progress', progress: 0.06 });
    // 提交后 6 秒任务失败（前端轮询在此时启动 watcher），续写在 3 秒后到达
    await h.push({ id: 25234, type: 'message', role: 'assistant', content: PM_FOLLOWUP });
    await h.push({ id: 25235, type: 'done', status: 'completed' });
    await done;
}

beforeEach(() => {
    vi.spyOn(console, 'log').mockImplementation(() => {});
});

afterEach(() => {
    vi.restoreAllMocks();
});

describe('marketing_agent handleStream —— SSE message 事件按条独立成气泡', () => {
    it('同一任务的两个 message 事件渲染为两条气泡，而非累加进同一条', async () => {
        const h = await createHarness();
        await replayIncident(h);

        expect(aiBubbles(h.messages.value).map(b => b.content)).toEqual([EXPERT_SUMMARY, PM_FOLLOWUP]);
        // done 收尾（按 msgUid 回写 fullContent / 移除空气泡）不得误删最后一条
        expect(aiBubbles(h.messages.value).length).toBe(2);
        expect(h.calls.sseClosed).toBeGreaterThan(0);
        expect(h.calls.videoSubmitted).toBe(1);
    });

    it('事故端到端：SSE 渲染后 watcher 对账不重复追加（双份工作总结回归）', async () => {
        // history 可见行：专家总结（expert / visibility=both）与 PM 续写（pm / visibility=both）；
        // PM 透传副本 visibility=llm 不在返回集合内
        const rows = [historyRow('m-summary', EXPERT_SUMMARY), historyRow('m-followup', PM_FOLLOWUP)];
        const h = await createHarness({ historyQueue: [rows] });
        await replayIncident(h);
        expect(aiBubbles(h.messages.value).length).toBe(2);

        // 修复前：气泡是拼接体，两行均无法全等命中 → 对账追加 2 条 → 屏幕共 3 条 AI 气泡
        h.api.startSessionMessageWatcher('sess-1');
        await settle(); await settle();

        expect(h.calls.historyFetches).toBe(1);
        expect(aiBubbles(h.messages.value).map(b => b.content)).toEqual([EXPERT_SUMMARY, PM_FOLLOWUP]);
    });

    it('PM 续写与透传的专家输出完全相同 → 仍被内容去重拦下，只保留一条气泡', async () => {
        // pm_agent 透传处注释承诺的行为：后续 PM 回复复述同一段内容时不重复成泡
        const h = await createHarness();
        const done = h.api.handleStream('task-1');
        await h.push({ id: 1, type: 'message', role: 'assistant', content: EXPERT_SUMMARY });
        await h.push({ id: 2, type: 'message', role: 'assistant', content: EXPERT_SUMMARY });
        await h.push({ id: 3, type: 'done', status: 'completed' });
        await done;

        expect(aiBubbles(h.messages.value).map(b => b.content)).toEqual([EXPERT_SUMMARY]);
    });

    it('空内容 message 事件留下的占位气泡在 done 时被移除，不影响前一条', async () => {
        const h = await createHarness();
        const done = h.api.handleStream('task-1');
        await h.push({ id: 1, type: 'message', role: 'assistant', content: PM_FOLLOWUP });
        await h.push({ id: 2, type: 'message', role: 'assistant', content: '' });
        await h.push({ id: 3, type: 'done', status: 'completed' });
        await done;

        expect(aiBubbles(h.messages.value).map(b => b.content)).toEqual([PM_FOLLOWUP]);
    });
});
