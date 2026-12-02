/**
 * 营销智能体数字人结果卡「重新生成」路由（事故回归）。
 *
 * 背景（d66446d3 会话）：MiniMax H3 数字人结果卡点击「重新生成」，前端把
 * task_type=35（数字人类）当普通视频重提 /api/ai-app-run，被 400
 * 「task_id 35 不是文生视频任务」拒绝。
 *
 * 契约：
 * - 数字人任务（category=digital_human）→ /api/digital-human-minimax-h3，
 *   按 ai_tools 落库参数重提：prompt→text（H3 锁镜头提示词）、frame_images[0]→image_url、
 *   reference_audio→audio_url、duration/max_edge 原样回放（URL 直传无需重新上传）；
 * - H3 端点返回单数 project_id，需归一化为 projectIds 数组走直连轮询链路；
 * - 分段拼接（duration>15）不支持直连重提 → 提示 gen_regen_dh_segment_unsupported，不调接口；
 * - 素材元数据缺失（无角色图/驱动音频/prompt）→ gen_details_unavailable，不调接口。
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/marketing_agent.js'), 'utf8');

function extractIsReusableMediaUrl() {
    const start = source.indexOf('function isReusableMediaUrl(');
    expect(start, 'isReusableMediaUrl 应存在于 marketing_agent.js').toBeGreaterThanOrEqual(0);
    const end = source.indexOf('function collectUrlOnlyImageUrls(', start);
    expect(end).toBeGreaterThan(start);
    return new Function(`${source.slice(start, end)}\nreturn isReusableMediaUrl;`)();
}

function extractIsHttpUrl() {
    const start = source.indexOf('function isHttpUrl(');
    expect(start, 'isHttpUrl 应存在于 marketing_agent.js').toBeGreaterThanOrEqual(0);
    const end = source.indexOf('function getCurrentImageServerUrl(', start);
    expect(end).toBeGreaterThan(start);
    return new Function(`${source.slice(start, end)}\nreturn isHttpUrl;`)();
}

const DH_TASK = { id: 35, category: 'digital_human', categories: [] };
const DH_META = {
    task_type: 35,
    prompt: 'integrated_multimodal_description: [Shot 1] A static medium shot ...',
    duration: 10,
    max_edge: 720,
    frame_images: ['/upload/temp/20261202/person.png'],
    reference_images: [],
    reference_audio: '/upload/temp/20261202/voice.mp3',
    reference_video: null,
};

function buildHarness({ meta, task, axiosData }) {
    const resolvedTask = task || DH_TASK;
    const submittedUrls = [];
    const postedForms = [];
    const errors = [];
    const notices = [];
    const regenTasks = [];
    const window = {
        t: (key) => key,
        TaskConfig: { getTaskById: (id) => (id === resolvedTask.id ? resolvedTask : null) },
    };
    const deps = {
        window,
        isHttpUrl: extractIsHttpUrl(),
        isReusableMediaUrl: extractIsReusableMediaUrl(),
        currentSessionId: { value: 'sess-1' },
        userId: { value: 1 },
        authToken: { value: 'tok' },
        fetchGeneratedTaskMeta: async () => meta,
        uiResolutionToImageSize: (raw) => raw || '',
        imageResolutionLabels: () => [],
        FormData: class {
            constructor() { this.entries = {}; }
            append(key, value) { this.entries[key] = String(value); }
        },
        axios: {
            post: async (url, form) => {
                submittedUrls.push(url);
                postedForms.push(form);
                return { data: axiosData || { success: true, project_id: 88 } };
            },
        },
        submitRegeneratedTask: (type, projectIds) => regenTasks.push({ type, projectIds }),
        showError: (msg) => errors.push(msg),
        showNotice: (msg) => notices.push(msg),
    };
    const factory = new Function(
        ...Object.keys(deps),
        `${source.slice(
            source.indexOf('async function handleGeneratedResultRegenerate('),
            source.indexOf('function submitRegeneratedTask(')
        )};\nreturn handleGeneratedResultRegenerate;`
    );
    const btn = {
        getAttribute: (name) => (name === 'data-tool-id' ? '23' : 'video'),
        disabled: false,
    };
    const run = () => factory(...Object.values(deps))(btn);
    return { run, submittedUrls, postedForms, errors, notices, regenTasks };
}

describe('重新生成：数字人结果卡路由（d66446d3 事故回归）', () => {
    it('数字人任务 → /api/digital-human-minimax-h3，按落库参数 URL 直传', async () => {
        const h = buildHarness({ meta: { ...DH_META } });
        await h.run();
        expect(h.submittedUrls).toEqual(['/api/digital-human-minimax-h3']);
        const entries = h.postedForms[0].entries;
        expect(entries.text).toBe(DH_META.prompt);
        expect(entries.duration).toBe('10');
        expect(entries.max_edge).toBe('720');
        expect(entries.image_url).toBe('/upload/temp/20261202/person.png');
        expect(entries.audio_url).toBe('/upload/temp/20261202/voice.mp3');
        expect(entries.start_second).toBe('0');
        // 不得误带文生视频/图生视频参数
        expect(entries.duration_seconds).toBeUndefined();
        expect(entries.image_mode).toBeUndefined();
        expect(h.errors).toEqual([]);
        // 单数 project_id 归一化为数组，走直连轮询链路
        expect(h.regenTasks).toEqual([{ type: 'video', projectIds: ['88'] }]);
        expect(h.notices).toEqual(['gen_regen_submitted']);
    });

    it('分段拼接（duration>15）→ 提示不支持并引导对话内重发，不调接口', async () => {
        const h = buildHarness({ meta: { ...DH_META, duration: 20 } });
        await h.run();
        expect(h.submittedUrls).toEqual([]);
        expect(h.errors).toEqual(['gen_regen_dh_segment_unsupported']);
        expect(h.regenTasks).toEqual([]);
    });

    it('缺驱动音频元数据 → gen_details_unavailable，不调接口', async () => {
        const h = buildHarness({ meta: { ...DH_META, reference_audio: null } });
        await h.run();
        expect(h.submittedUrls).toEqual([]);
        expect(h.errors).toEqual(['gen_details_unavailable']);
    });

    it('缺角色图元数据 → gen_details_unavailable，不调接口', async () => {
        const h = buildHarness({ meta: { ...DH_META, frame_images: [] } });
        await h.run();
        expect(h.submittedUrls).toEqual([]);
        expect(h.errors).toEqual(['gen_details_unavailable']);
    });

    it('max_edge 缺失时回退默认 1280', async () => {
        const h = buildHarness({ meta: { ...DH_META, max_edge: null } });
        await h.run();
        expect(h.submittedUrls).toEqual(['/api/digital-human-minimax-h3']);
        expect(h.postedForms[0].entries.max_edge).toBe('1280');
    });
});
