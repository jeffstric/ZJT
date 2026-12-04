/**
 * 营销智能体多图/多视频「已完成结果提前展示」（增量渲染）回归测试。
 *
 * 背景：批量生成图片/视频时，轮询气泡此前只显示「生成中... (x/y)」进度文案，
 * 必须等全部任务终态才一次性渲染所有结果。改为：每轮轮询把已完成（拿到结果
 * URL）的媒体先行渲染进气泡，末尾附进度文案；全部终态后仍由
 * buildGeneratedTaskContent 全量替换并持久化（增量内容不落库）。
 *
 * 契约：
 * - buildProgressiveTaskContent：无完成结果时只返回进度文案；有完成结果时返回
 *   媒体 HTML + 进度文案；
 * - getProgressiveContentKey：CDN 签名（?e=..&token=..）每次轮询都变，key 必须
 *   签名不敏感（归一化 URL 比对），完成集变化才变——否则气泡每 5s 重写、图片闪烁；
 * - hasGeneratedImageResult/hasGeneratedVideoResult 新增 excludeUid 参数：终态去重
 *   排除轮询气泡自身，否则增量内容会被误判为「重复结果」导致气泡被 splice 删除；
 * - 三条轮询路径（agent 图片/视频、直连 checkDirectGenerationStatus）均接入增量渲染。
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/marketing_agent.js'), 'utf8');

const tStub = (key, params) => (params ? `${key}(${params.done}/${params.total})` : key);
const escapeHtmlStub = (v) => String(v ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

// 抽取 normalizeGenerationStatus .. getProgressiveContentKey 连续代码块
// （含 collectGenerationUrls/Rows、buildGeneratedMediaRowsHtml、buildGeneratedTaskContent 等）
function extractProgressiveBlock() {
    const start = source.indexOf('function normalizeGenerationStatus(');
    expect(start, 'normalizeGenerationStatus 应存在于 marketing_agent.js').toBeGreaterThanOrEqual(0);
    const end = source.indexOf('// 生成失败文案', start);
    expect(end, 'describeFailedTasks 注释应存在').toBeGreaterThan(start);
    const block = source.slice(start, end);
    const factory = new Function(
        'window', 'proxyImageUrl', 'proxyDownloadUrl', 'inputText',
        `${block}\nreturn { buildProgressiveTaskContent, getProgressiveContentKey, buildGeneratedTaskContent, normalizeMediaUrlKey };`
    );
    return factory(
        { t: tStub, escapeHtml: escapeHtmlStub },
        (url) => url,
        (url) => url,
        { value: '' }
    );
}

function extractContentHasGeneratedTaskId() {
    const start = source.indexOf('function contentHasGeneratedTaskId(');
    expect(start).toBeGreaterThanOrEqual(0);
    const end = source.indexOf('function hasGeneratedImageResult(', start);
    expect(end).toBeGreaterThan(start);
    return new Function(`${source.slice(start, end)}\nreturn contentHasGeneratedTaskId;`)();
}

function extractHasGenerated(name, endMarker, deps) {
    const start = source.indexOf(`function ${name}(`);
    expect(start, `${name} 应存在`).toBeGreaterThanOrEqual(0);
    const end = source.indexOf(endMarker, start);
    expect(end).toBeGreaterThan(start);
    return new Function(
        'messages', 'contentIncludesMediaUrl', 'contentHasGeneratedTaskId',
        `${source.slice(start, end)}\nreturn ${name};`
    )(deps.messages, deps.contentIncludesMediaUrl, deps.contentHasGeneratedTaskId);
}

const block = extractProgressiveBlock();

const IMG_A = 'https://cdn.example.com/a.png';
const IMG_B = 'https://cdn.example.com/b.png';
const VID_A = 'https://cdn.example.com/v.mp4';

function runningTask(pid) {
    return { project_id: pid, status: 'RUNNING' };
}
function imageTask(pid, url) {
    return { project_id: pid, status: 'SUCCESS', file_url: url };
}
function videoTask(pid, url) {
    return { project_id: pid, status: 'SUCCESS', file_url: url };
}

describe('buildProgressiveTaskContent 增量内容', () => {
    it('无完成结果时只返回进度文案', () => {
        const content = block.buildProgressiveTaskContent('image', [runningTask('p1'), runningTask('p2')]);
        expect(content).toBe('image_generating_progress(0/2)');
    });

    it('部分完成时返回已完成图片 HTML + 进度文案', () => {
        const content = block.buildProgressiveTaskContent('image', [
            imageTask('p1', `${IMG_A}?e=1&token=x`),
            runningTask('p2'),
        ]);
        expect(content).toContain('generated-image-wrapper');
        expect(content).toContain(IMG_A);
        expect(content).toContain('image_generating_progress(1/2)');
    });

    it('视频类型部分完成时渲染 video 标签', () => {
        const content = block.buildProgressiveTaskContent('video', [
            videoTask('p1', `${VID_A}?e=1&token=x`),
            runningTask('p2'),
        ]);
        expect(content).toContain('<video');
        expect(content).toContain(VID_A);
        expect(content).toContain('video_generating_progress(1/2)');
    });

    it('失败任务不产生媒体行，只剩进度文案', () => {
        const content = block.buildProgressiveTaskContent('image', [
            { project_id: 'p1', status: 'FAILED', reason: 'boom' },
            runningTask('p2'),
        ]);
        expect(content).toBe('image_generating_progress(0/2)');
    });
});

describe('getProgressiveContentKey 变更检测', () => {
    it('CDN 签名变化时 key 不变（防每轮轮询重写气泡闪烁）', () => {
        const k1 = block.getProgressiveContentKey('image', [imageTask('p1', `${IMG_A}?e=1&token=x`), runningTask('p2')]);
        const k2 = block.getProgressiveContentKey('image', [imageTask('p1', `${IMG_A}?e=2&token=y`), runningTask('p2')]);
        expect(k1).toBe(k2);
    });

    it('新结果完成时 key 变化', () => {
        const k1 = block.getProgressiveContentKey('image', [imageTask('p1', IMG_A), runningTask('p2')]);
        const k2 = block.getProgressiveContentKey('image', [imageTask('p1', IMG_A), imageTask('p2', IMG_B)]);
        expect(k1).not.toBe(k2);
    });

    it('无结果时 key 仅反映进度计数', () => {
        expect(block.getProgressiveContentKey('image', [runningTask('p1'), runningTask('p2')])).toBe('0/2|');
    });
});

describe('hasGenerated*Result excludeUid 自排除', () => {
    const contentIncludesMediaUrl = (content, url) => {
        const base = String(url || '').split('#')[0].split('?')[0];
        return !!base && content.includes(base);
    };
    const contentHasGeneratedTaskId = extractContentHasGeneratedTaskId();

    function buildMessages() {
        return {
            value: [
                {
                    _uid: 'poll-bubble',
                    role: 'ai',
                    // 增量展示中的轮询气泡：已含部分结果
                    content: `<div class="generated-image-wrapper" data-tool-id="p1"><img src="${IMG_A}?e=2&token=y"></div>`,
                },
                {
                    _uid: 'other-bubble',
                    role: 'ai',
                    content: `<div class="generated-image-wrapper" data-tool-id="p9"><img src="${IMG_B}"></div>`,
                },
            ],
        };
    }

    it('不传 excludeUid 时命中自身气泡（旧行为保持）', () => {
        const messages = buildMessages();
        const has = extractHasGenerated('hasGeneratedImageResult', 'function maybeRecoverVideoTaskFromAssistantText(', {
            messages, contentIncludesMediaUrl, contentHasGeneratedTaskId,
        });
        expect(has(['p1'], [`${IMG_A}?e=9&token=z`])).toBe(true);
    });

    it('excludeUid 排除轮询气泡自身后不再误判重复', () => {
        const messages = buildMessages();
        const has = extractHasGenerated('hasGeneratedImageResult', 'function maybeRecoverVideoTaskFromAssistantText(', {
            messages, contentIncludesMediaUrl, contentHasGeneratedTaskId,
        });
        expect(has(['p1'], [`${IMG_A}?e=9&token=z`], 'poll-bubble')).toBe(false);
    });

    it('excludeUid 不影响匹配其他消息里的真实重复结果', () => {
        const messages = buildMessages();
        const has = extractHasGenerated('hasGeneratedImageResult', 'function maybeRecoverVideoTaskFromAssistantText(', {
            messages, contentIncludesMediaUrl, contentHasGeneratedTaskId,
        });
        expect(has(['p9'], [IMG_B], 'poll-bubble')).toBe(true);
    });

    it('视频侧同样支持 excludeUid', () => {
        const messages = {
            value: [
                { _uid: 'poll-bubble', role: 'ai', content: `<video src="${VID_A}?e=2&token=y" controls></video>` },
            ],
        };
        const has = extractHasGenerated('hasGeneratedVideoResult', 'function recoverVideoTasksFromAssistantMessages(', {
            messages, contentIncludesMediaUrl, contentHasGeneratedTaskId,
        });
        expect(has(['p1'], [VID_A])).toBe(true);
        expect(has(['p1'], [VID_A], 'poll-bubble')).toBe(false);
    });
});

describe('轮询路径接入静态契约', () => {
    it('agent 图片/视频轮询与直连轮询均接入增量渲染', () => {
        expect(source).toContain("buildProgressiveTaskContent('image', tasks)");
        expect(source).toContain("buildProgressiveTaskContent('video', tasks)");
        expect(source).toContain('buildProgressiveTaskContent(task.type, tasks)');
    });

    it('终态去重传入 msgUid 排除轮询气泡自身', () => {
        expect(source).toContain('hasGeneratedImageResult(projectIds, imageUrls, msgUid)');
        expect(source).toContain('hasGeneratedVideoResult(projectIds, videoUrls, msgUid)');
    });
});
