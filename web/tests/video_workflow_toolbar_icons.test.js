/**
 * 画布页图标按钮去重守卫。
 *
 * 背景：顶栏「转故事板」与左下角「自动排列节点」曾共用同一个 Lucide layout-grid
 * 田字格图标，同屏出现时无法区分。田字格是「故事板」的身份图标，自动排列改用
 * Lucide network（层级节点图）。
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const html = fs.readFileSync(path.resolve(import.meta.dirname, '../video_workflow.html'), 'utf8');

// 取 id 对应元素内第一个内联 SVG 的图形内容并归一化空白。不含 <svg> 自身的尺寸
// 等属性（两个按钮图标尺寸本就不同，连标签一起比会把同一图形判成不同）；标签间
// 空白全部去掉（同一图形可能一行写完，也可能每个元素独占一行）
function iconOf(id) {
    const open = html.indexOf(`id="${id}"`);
    expect(open, `video_workflow.html 中找不到 #${id}`).toBeGreaterThan(-1);
    const start = html.indexOf('<svg', open);
    const bodyStart = html.indexOf('>', start) + 1;
    const end = html.indexOf('</svg>', bodyStart);
    return html.slice(bodyStart, end).replace(/>\s+</g, '><').trim();
}

describe('画布页图标按钮去重', () => {
    it('「自动排列节点」与「转故事板」图标不同（田字格属于故事板）', () => {
        const arrange = iconOf('autoArrangeBtn');
        const storyboard = iconOf('toStoryboardBtn');

        expect(arrange).not.toBe(storyboard);
        // 自动排列不得回退成田字格（4 个等大的 7×7 方块）
        expect(arrange.match(/width="7" height="7"/g) || []).toHaveLength(0);
    });
});
