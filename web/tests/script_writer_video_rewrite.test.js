import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const videoSource = fs.readFileSync(path.join(root, 'web/js/script_writer_video.js'), 'utf8');
const writerSource = fs.readFileSync(path.join(root, 'web/js/script_writer.js'), 'utf8');
const html = fs.readFileSync(path.join(root, 'web/script_writer.html'), 'utf8');

function createVideoHarness({
    extractError = '',
    transientFailures = 0,
    statusAlwaysFail = false,
    statusMissing = false,
    statusHangs = false,
    statusUnauthorized = false,
    statusForbidden = false,
    runningPolls = 0,
} = {}) {
    const calls = [];
    let remainingTransientFailures = transientFailures;
    let remainingRunningPolls = runningPolls;
    const updateStatus = vi.fn();
    const fetchMock = vi.fn((url, options = {}) => {
        calls.push({ url, options });
        if (url === '/api/upload-agent-video') {
            return Promise.resolve({
                ok: true,
                json: async () => ({ success: true, url: 'https://cdn.example.com/marketing/session/video/sample.mp4' }),
            });
        }
        if (String(url).includes('/video-script-extract/status/')) {
            if (statusHangs) {
                // 请求挂起不返回：只有被 abort 时才失败，用于验证单次查询超时
                return new Promise((_, reject) => {
                    options.signal.addEventListener('abort', () => {
                        const abortError = new Error('The user aborted a request.');
                        abortError.name = 'AbortError';
                        reject(abortError);
                    });
                });
            }
            if (statusUnauthorized) {
                return Promise.resolve({
                    ok: false,
                    status: 401,
                    json: async () => ({ token_expired: true, error: '登录已过期' }),
                });
            }
            if (statusForbidden) {
                return Promise.resolve({
                    ok: false,
                    status: 403,
                    json: async () => ({ error: '无权访问' }),
                });
            }
            if (statusMissing) {
                return Promise.resolve({
                    ok: false,
                    status: 404,
                    json: async () => ({ success: false, error: '任务不存在或已过期，请重新提取' }),
                });
            }
            if (statusAlwaysFail || remainingTransientFailures > 0) {
                if (remainingTransientFailures > 0) remainingTransientFailures -= 1;
                // 瞬时 5xx 通常无 JSON body，模拟成空对象以覆盖通用兜底文案
                return Promise.resolve({ ok: false, status: 502, json: async () => ({}) });
            }
            if (remainingRunningPolls > 0) {
                remainingRunningPolls -= 1;
                return Promise.resolve({
                    ok: true,
                    json: async () => ({ success: true, task: { status: 'running', stage: 'llm', progress: {} } }),
                });
            }
            return Promise.resolve({
                ok: true,
                json: async () => extractError
                    ? { success: true, task: { status: 'failed', error: extractError } }
                    : { success: true, task: { status: 'success', result: { script: '# 视频提取稿\n旁白：原视频台词' } } },
            });
        }
        return Promise.resolve({
            ok: true,
            json: async () => ({ success: true, task_id: 'extract-task-1' }),
        });
    });
    const formData = [];
    class FakeFormData {
        constructor() {
            this.fields = {};
            formData.push(this.fields);
        }
        append(key, value) {
            this.fields[key] = value;
        }
    }
    const documentMock = {
        addEventListener: vi.fn(),
        getElementById: vi.fn(() => null),
    };
    const windowMock = { t: null };
    const context = {
        window: windowMock,
        document: documentMock,
        fetch: fetchMock,
        FormData: FakeFormData,
        AbortController,
        URL: {
            createObjectURL: vi.fn(() => 'blob:video-preview'),
            revokeObjectURL: vi.fn(),
        },
        sessionId: '11111111-1111-4111-8111-111111111111',
        AUTH_TOKEN: 'token-1',
        showError: vi.fn(),
        updateStatus,
        setTimeout,
        clearTimeout,
        // 已等待时长依赖 Date.now()：传入主域的 Date，假定时器推进时才会同步前进
        Date,
        console,
    };
    vm.runInNewContext(videoSource, context);
    return {
        api: windowMock.ScriptWriterVideo,
        calls,
        formData,
        fetchMock,
        context,
    };
}

describe('剧本智能体视频上传与改写', () => {
    it('页面提供视频入口、附件预览和两种改写需求', () => {
        expect(html).toContain('id="script-video-upload-btn"');
        expect(html).toContain('id="script-video-file"');
        expect(html).toContain('id="script-video-attachment"');
        expect(html).toContain('/js/script_writer_video.js');
        expect(html).toContain('css/script_writer_video.css');
        expect(html).toContain('data-i18n="video_rewrite_script"');
        expect(html).toContain('data-i18n="rewrite_script"');
        expect(html).toContain('title="上传视频并改写剧本：支持 MP4、MOV 等格式，最长 15 分钟；自动提取画面与对白后，按你的要求改写"');
        expect(html).not.toContain('data-i18n="video_rewrite_script:title"');
    });

    it('悬浮提示在翻译缺失时回退中文，并可切换英文', () => {
        const { api, context } = createVideoHarness();
        const button = { title: '', setAttribute: vi.fn() };
        context.document.getElementById.mockImplementation(id => (
            id === 'script-video-upload-btn' ? button : null
        ));
        context.window.t = vi.fn(() => 'video_rewrite_script_tooltip');

        api.refreshTranslations();
        expect(button.title).toBe('上传视频并改写剧本：支持 MP4、MOV 等格式，最长 15 分钟；自动提取画面与对白后，按你的要求改写');
        expect(button.setAttribute).toHaveBeenCalledWith('aria-label', '上传视频并改写剧本：支持 MP4、MOV 等格式，最长 15 分钟；自动提取画面与对白后，按你的要求改写');

        context.window.t = vi.fn(() => 'Rewrite Script from Video');
        api.refreshTranslations();
        expect(button.title).toBe('Rewrite Script from Video');
    });

    it('依次执行上传、创建提取任务、读取结果并构造改写消息', async () => {
        const { api, calls, formData } = createVideoHarness();
        const file = { name: 'sample.mp4', size: 1024 };

        await api.handleFile(file);
        expect(api.hasVideo()).toBe(true);
        expect(formData[0].purpose).toBe('script_extract');
        expect(formData[0].session_id).toBe('11111111-1111-4111-8111-111111111111');

        const message = await api.prepareMessage('改成悬疑风格，保留原台词');

        expect(calls).toHaveLength(3);
        expect(calls[1].url).toContain('/api/session/11111111-1111-4111-8111-111111111111/video-script-extract');
        expect(JSON.parse(calls[1].options.body).video_url).toContain('sample.mp4');
        expect(calls[2].url).toContain('/api/video-script-extract/status/extract-task-1');
        expect(message).toContain('改成悬疑风格，保留原台词');
        expect(message).toContain('[视频剧本提取结果]');
        expect(message).toContain('旁白：原视频台词');
        expect(message).toContain('默认另存为改写版本');

        api.completeSent();
        expect(api.hasVideo()).toBe(false);
    });

    it('无文字时使用默认视频改写要求', () => {
        const { api } = createVideoHarness();
        const message = api.buildRewriteMessage('', '# 提取稿');
        expect(message).toContain('请分析这个视频并改写为剧本');
        expect(message).toContain('# 提取稿');
    });

    it('任务创建失败后重试复用提取稿，不重复执行视频提取', async () => {
        const { api, calls } = createVideoHarness();
        await api.handleFile({ name: 'sample.mp4' });

        const first = await api.prepareMessage('改成悬疑风格');
        const second = await api.prepareMessage('保留原台词，压缩到一分钟');

        expect(calls).toHaveLength(3);
        expect(first).toContain('改成悬疑风格');
        expect(second).toContain('保留原台词，压缩到一分钟');
        expect(second).toContain('旁白：原视频台词');
    });

    it('提取失败时保留附件并透出失败原因', async () => {
        const { api } = createVideoHarness({ extractError: '视觉模型不可用' });
        await api.handleFile({ name: 'sample.mp4' });

        await expect(api.prepareMessage('改写')).rejects.toThrow('视觉模型不可用');
        expect(api.hasVideo()).toBe(true);
    });

    it('completeSent 后 prepareMessage 仍能通过参数完成视频提取', async () => {
        const { api, calls } = createVideoHarness();
        await api.handleFile({ name: 'sample.mp4' });

        const url = api.getVideoUrl();
        const script = api.getExtractedScript();
        api.completeSent();
        expect(api.hasVideo()).toBe(false);

        const message = await api.prepareMessage('改成悬疑风格', url, script);

        expect(calls).toHaveLength(3);
        expect(calls[1].url).toContain('/video-script-extract');
        expect(message).toContain('改成悬疑风格');
        expect(message).toContain('[视频剧本提取结果]');
        expect(message).toContain('旁白：原视频台词');
    });

    it('状态查询瞬时失败不放弃等待，恢复后仍拿到提取稿', async () => {
        vi.useFakeTimers();
        try {
            const { api, calls } = createVideoHarness({ transientFailures: 2 });
            await api.handleFile({ name: 'sample.mp4' });

            const pending = api.prepareMessage('改成悬疑风格');
            await vi.advanceTimersByTimeAsync(6000);
            const message = await pending;

            const statusCalls = calls.filter(call => call.url.includes('/video-script-extract/status/'));
            expect(statusCalls).toHaveLength(3);
            expect(message).toContain('旁白：原视频台词');
        } finally {
            vi.useRealTimers();
        }
    });

    it('连续多次状态查询失败才报错，附件保留便于后端跑完后重试', async () => {
        vi.useFakeTimers();
        try {
            const { api, calls } = createVideoHarness({ statusAlwaysFail: true });
            await api.handleFile({ name: 'sample.mp4' });

            const pending = api.prepareMessage('改写').catch(error => error);
            await vi.advanceTimersByTimeAsync(3000 * 5);
            const error = await pending;

            expect(error.message).toBe('视频理解进度查询失败');
            const statusCalls = calls.filter(call => call.url.includes('/video-script-extract/status/'));
            expect(statusCalls).toHaveLength(5);
            expect(api.hasVideo()).toBe(true);
        } finally {
            vi.useRealTimers();
        }
    });

    it('任务记录已消失（404）立即失败，不空等重试', async () => {
        const { api, calls } = createVideoHarness({ statusMissing: true });
        await api.handleFile({ name: 'sample.mp4' });

        await expect(api.prepareMessage('改写')).rejects.toThrow('任务不存在或已过期');
        const statusCalls = calls.filter(call => call.url.includes('/video-script-extract/status/'));
        expect(statusCalls).toHaveLength(1);
    });

    it('单次状态查询挂起按瞬时失败处理：约 2 分钟内报错，不会无限期卡住', async () => {
        vi.useFakeTimers();
        try {
            const { api, calls } = createVideoHarness({ statusHangs: true });
            await api.handleFile({ name: 'sample.mp4' });

            let outcome = null;
            const pending = api.prepareMessage('改写').then(
                () => { outcome = 'resolved'; },
                error => { outcome = error; },
            );
            // 前 4 次「20s 超时 + 3s 间隔」仍在容忍重试，未报错
            await vi.advanceTimersByTimeAsync(90000);
            expect(outcome).toBeNull();

            // 第 5 次挂起超时后放弃：5 × 20s + 4 × 3s = 112s
            await vi.advanceTimersByTimeAsync(30000);
            await pending;
            expect(outcome.message).toBe('视频理解进度查询失败');
            const statusCalls = calls.filter(call => call.url.includes('/video-script-extract/status/'));
            expect(statusCalls).toHaveLength(5);
            expect(api.hasVideo()).toBe(true);
        } finally {
            vi.useRealTimers();
        }
    });

    it('登录过期（401）立即终止等待并交给页面统一处理，不按瞬时失败重试', async () => {
        const { api, calls, context } = createVideoHarness({ statusUnauthorized: true });
        context.checkTokenExpired = vi.fn(() => true);
        await api.handleFile({ name: 'sample.mp4' });

        const error = await api.prepareMessage('改写').catch(err => err);

        expect(error.authExpired).toBe(true);
        const statusCalls = calls.filter(call => call.url.includes('/video-script-extract/status/'));
        expect(statusCalls).toHaveLength(1);
        expect(context.checkTokenExpired).toHaveBeenCalledTimes(1);
        const [payload, response] = context.checkTokenExpired.mock.calls[0];
        expect(payload.token_expired).toBe(true);
        expect(response.status).toBe(401);
    });

    it('其余鉴权失败（403）重试无益，立即透出服务端原因', async () => {
        const { api, calls } = createVideoHarness({ statusForbidden: true });
        await api.handleFile({ name: 'sample.mp4' });

        await expect(api.prepareMessage('改写')).rejects.toThrow('无权访问');
        const statusCalls = calls.filter(call => call.url.includes('/video-script-extract/status/'));
        expect(statusCalls).toHaveLength(1);
    });

    it('等待中移除视频立即停止轮询，并通知发送链路按取消收尾', async () => {
        vi.useFakeTimers();
        try {
            const { api, calls } = createVideoHarness({ runningPolls: 99 });
            await api.handleFile({ name: 'sample.mp4' });

            let outcome = null;
            const pending = api.prepareMessage('改成悬疑风格').then(
                () => { outcome = 'resolved'; },
                error => { outcome = error; },
            );
            await vi.advanceTimersByTimeAsync(1000);
            api.clear();
            await vi.advanceTimersByTimeAsync(3000);
            await pending;

            expect(outcome.cancelled).toBe(true);
            const statusCalls = calls.filter(call => call.url.includes('/video-script-extract/status/'));
            expect(statusCalls).toHaveLength(1);
            expect(api.hasAttachment()).toBe(false);
        } finally {
            vi.useRealTimers();
        }
    });

    it('等待期间状态栏显示已等待时长，翻译缺失时回退中文', async () => {
        vi.useFakeTimers();
        try {
            const { api, context } = createVideoHarness({ runningPolls: 3 });
            await api.handleFile({ name: 'sample.mp4' });

            const pending = api.prepareMessage('改成悬疑风格');
            await vi.advanceTimersByTimeAsync(9000);
            const message = await pending;

            expect(message).toContain('旁白：原视频台词');
            const statuses = context.updateStatus.mock.calls.map(call => call[0]);
            expect(statuses[statuses.length - 1]).toContain('正在撰写视频提取稿');
            expect(statuses[statuses.length - 1]).toContain('（已等待 00:06）');
        } finally {
            vi.useRealTimers();
        }
    });

    it('已等待时长跟随语言包文案', async () => {
        vi.useFakeTimers();
        try {
            const { api, context } = createVideoHarness({ runningPolls: 1 });
            context.window.t = (key, params) => (
                key === 'script_video_elapsed' ? `(waited ${params.elapsed})` : key
            );
            await api.handleFile({ name: 'sample.mp4' });

            const pending = api.prepareMessage('改成悬疑风格');
            await vi.advanceTimersByTimeAsync(3000);
            await pending;

            const statuses = context.updateStatus.mock.calls.map(call => call[0]);
            expect(statuses[statuses.length - 1]).toContain('(waited 00:00)');
        } finally {
            vi.useRealTimers();
        }
    });

    // 提取 sendMessage 的 catch 收尾段单独执行：验证取消 / 登录过期静默收尾，
    // 以及普通失败路径（报错 + 撤回气泡 + 恢复草稿）未被改动影响
    function runSendCatch(error) {
        const bodyStart = writerSource.indexOf('} catch (error) {', writerSource.indexOf('async function sendMessage('))
            + '} catch (error) {'.length;
        const bodyEnd = writerSource.indexOf('async function checkTaskStatus', bodyStart);
        const body = writerSource.slice(bodyStart, bodyEnd)
            .replace(/(?:\s*\/\/[^\n]*)+\s*$/, '')   // 去掉其后函数的注释行
            .replace(/\}\s*\}\s*$/, '');              // 去掉 catch 与 sendMessage 的收尾花括号
        const sendBtn = { disabled: true, classList: { remove: vi.fn() } };
        const input = { value: '', style: {} };
        const state = {
            timeoutId: undefined,
            hasVideoAttachment: true,
            taskCreated: false,
            customMessage: null,
            isSystemMessage: false,
            displayMessage: '改成悬疑风格',
            isProcessing: true,
            hideTypingIndicator: vi.fn(),
            clearTimeout: vi.fn(),
            showError: vi.fn(),
            updateStatus: vi.fn(),
            removeLastUserBubble: vi.fn(),
            syncSendBtnLayout: vi.fn(),
            schedulePendingDrain: vi.fn(),
            tOr: (key, fallback, params) => (
                params ? fallback.replace(/\{(\w+)\}/g, (_, name) => params[name]) : fallback
            ),
            document: {
                getElementById: id => (id === 'send-btn' ? sendBtn : input),
            },
        };
        vm.runInNewContext(`(function (error) {${body}})`, state)(error);
        return { state, sendBtn, input };
    }

    it('发送链路：取消移除视频时静默收尾，不弹错误', () => {
        const { state, sendBtn, input } = runSendCatch(
            Object.assign(new Error('已取消视频理解'), { cancelled: true }),
        );

        expect(state.showError).not.toHaveBeenCalled();
        expect(state.removeLastUserBubble).toHaveBeenCalledTimes(1);
        expect(input.value).toBe('改成悬疑风格');
        expect(state.isProcessing).toBe(false);
        expect(sendBtn.disabled).toBe(false);
        expect(state.updateStatus).toHaveBeenLastCalledWith('就绪');
    });

    it('发送链路：登录过期只复位状态，不再叠加报错', () => {
        const { state, sendBtn } = runSendCatch(
            Object.assign(new Error('token_expired'), { authExpired: true }),
        );

        expect(state.showError).not.toHaveBeenCalled();
        expect(state.removeLastUserBubble).not.toHaveBeenCalled();
        expect(state.isProcessing).toBe(false);
        expect(sendBtn.disabled).toBe(false);
    });

    it('发送链路：普通失败路径保持原样（报错原因 + 撤回气泡 + 恢复草稿）', () => {
        const failed = runSendCatch(new Error('视觉模型不可用'));
        expect(failed.state.showError).toHaveBeenCalledWith('发送消息失败: 视觉模型不可用');
        expect(failed.state.removeLastUserBubble).toHaveBeenCalledTimes(1);
        expect(failed.input.value).toBe('改成悬疑风格');
        expect(failed.state.isProcessing).toBe(false);
        expect(failed.sendBtn.disabled).toBe(false);

        const aborted = runSendCatch(Object.assign(new Error('aborted'), { name: 'AbortError' }));
        expect(aborted.state.showError).toHaveBeenCalledWith('请求超时。剧本编排系统需要较长时间处理，请稍后重试。');
        expect(aborted.state.isProcessing).toBe(false);
    });

    it('提取等待不放宽既有上限：5 分钟守卫与 30 分钟轮询上限保持原值', () => {
        expect(writerSource.match(/\}, 300000\);/g)).toHaveLength(1);
        expect(videoSource).toContain('const POLL_INTERVAL_MS = 3000;');
        expect(videoSource).toContain('const POLL_MAX_ATTEMPTS = 600;');
    });

    it('5 分钟任务创建守卫在视频提取完成后才启动，不在提取阶段误报超时', () => {
        const prepareIdx = writerSource.indexOf('message = await window.ScriptWriterVideo.prepareMessage(message, videoUrlForTask, extractedScriptForTask)');
        const guardIdx = writerSource.indexOf('timeoutId = setTimeout(');
        expect(prepareIdx).toBeGreaterThan(-1);
        expect(guardIdx).toBeGreaterThan(prepareIdx);
    });

    it('新建会话后重新上传使用最新 sessionId，不沿用旧工作流', async () => {
        const { api, formData, context } = createVideoHarness();
        await api.handleFile({ name: 'old-session.mp4' });

        const freshSessionId = '22222222-2222-4222-8222-222222222222';
        context.sessionId = freshSessionId;
        await api.handleFile({ name: 'fresh-session.mp4' });

        expect(formData).toHaveLength(2);
        expect(formData[1].session_id).toBe(freshSessionId);
        expect(formData[1].purpose).toBe('script_extract');
        expect(api.hasVideo()).toBe(true);
    });

    it('发送链路携带 video_urls，发送后立即移除附件并展示视频消息', () => {
        expect(writerSource).toContain('window.ScriptWriterVideo.prepareMessage(message, videoUrlForTask, extractedScriptForTask)');
        expect(writerSource).toContain('{ video_urls: [videoUrlForTask] }');
        expect(writerSource).toContain('window.ScriptWriterVideo.completeSent()');
        expect(writerSource).toContain('addMessage(\'user\', displayMessage, videoUrlForDisplay)');
        expect(writerSource.indexOf('addMessage(\'user\', displayMessage, videoUrlForDisplay)')).toBeLessThan(
            writerSource.indexOf('window.ScriptWriterVideo.completeSent()'),
        );
        expect(writerSource.indexOf('window.ScriptWriterVideo.completeSent()')).toBeLessThan(
            writerSource.indexOf('const taskId = taskData.task_id'),
        );
    });

    it('翻译未加载时使用中文默认要求，失败提示保留具体原因', () => {
        const start = writerSource.indexOf('function tOr(key, fallback, params)');
        const end = writerSource.indexOf('function appendCustomModelSelectOption', start);
        const context = { window: { t: key => key } };
        vm.runInNewContext(writerSource.slice(start, end), context);

        expect(context.tOr('prompt_video_rewrite', '请分析这个视频并改写为剧本')).toBe('请分析这个视频并改写为剧本');
        expect(context.tOr('error_send_message_failed', '发送消息失败: {error}', { error: '模型连接失败' }))
            .toBe('发送消息失败: 模型连接失败');
        expect(writerSource).toContain("message = tOr('prompt_video_rewrite'");
        expect(writerSource).toContain("showError(tOr('error_send_message_failed'");
    });

    it('视频发送失败时撤回未发送气泡并恢复草稿，任务创建后不误撤回', () => {
        expect(writerSource).toContain('taskCreated = true');
        expect(writerSource).toContain('if (hasVideoAttachment && !taskCreated)');
        expect(writerSource).toContain('removeLastUserBubble();');
        expect(writerSource).toContain('input.value = displayMessage;');
        expect(writerSource.indexOf('taskCreated = true')).toBeLessThan(
            writerSource.indexOf('if (hasVideoAttachment && !taskCreated)'),
        );
    });

    it('改写 SOP 已注册且默认保护原稿', () => {
        const config = JSON.parse(fs.readFileSync(
            path.join(root, 'script_writer_core/skills/script-orchestrator/sops/sops_config.json'),
            'utf8',
        ));
        const sop = fs.readFileSync(
            path.join(root, 'script_writer_core/skills/script-orchestrator/sops/sop-rewrite-script.md'),
            'utf8',
        );
        expect(config['sop-rewrite-script']).toEqual({ allowed_tools: [] });
        expect(sop).toContain('默认另存为新剧本');
        expect(sop).toContain('不得覆盖原稿');
        expect(sop).toContain('[视频剧本提取结果]');
    });
});
