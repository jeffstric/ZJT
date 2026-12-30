import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

let timeline;

beforeAll(() => {
    require('../js/ai_tool_timeline.js');
    timeline = window.AiToolTimeline;
});

beforeEach(() => {
    document.body.innerHTML = '';
    global.fetch = vi.fn();
});

afterEach(() => {
    timeline.close();
    delete global.fetch;
});

async function openWithEvent(createAt) {
    global.fetch.mockResolvedValue({
        json: async () => ({
            success: true,
            data: {
                status: 2,
                timeline: [{ event_type: 'record_created', message: 'ai_tools 记录创建', create_at: createAt }],
            },
        }),
    });
    timeline.open(123);
    await vi.waitFor(() => {
        expect(document.querySelector('.ai-timeline-item-time')).not.toBeNull();
    });
    return document.querySelector('.ai-timeline-item-time').textContent;
}

describe('任务时间轴事件时间格式', () => {
    it('带月日并保留毫秒', async () => {
        // 本地时间构造 → toISOString 后由组件按本地时区还原，避免时区歧义
        const when = new Date(2026, 11, 30, 10, 25, 29, 354);
        expect(await openWithEvent(when.toISOString())).toBe('12-30 10:25:29.354');
    });

    it('月/日/时分秒补零', async () => {
        const when = new Date(2026, 0, 5, 1, 2, 3, 4);
        expect(await openWithEvent(when.toISOString())).toBe('01-05 01:02:03.004');
    });

    it('缺失时间仍显示占位符', async () => {
        expect(await openWithEvent(null)).toBe('-');
    });
});
