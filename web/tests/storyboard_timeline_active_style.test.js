/**
 * 时间轴缩略图选中态样式回归。
 *
 * 背景：web/css/storyboard.css 里曾有两条 `.scene-timeline-thumb.active`——前面一条是
 * 醒目的 3px 主色描边，后面一条（另一批改动里加的）把它覆盖成了 2px 近白细边，
 * 9+ 镜的 filmstrip 里几乎分不出选中项，唯一的线索只剩播放头那条 2px 蓝竖线。
 * 本文件断言「**最后一条**（实际生效的那条）规则必须保持醒目」，防止同类回归。
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');

/** 取出 CSS 里所有 `.scene-timeline-thumb.active { ... }` 规则块（按源码顺序）。 */
function activeRules(css) {
    return css.match(/\.scene-timeline-thumb\.active\s*\{[^}]*\}/g) || [];
}

describe('时间轴缩略图选中态', () => {
    it('实际生效的那条规则用主色描边 + 光晕（不是近白细边）', () => {
        const css = readSource('web/css/storyboard.css');
        const rules = activeRules(css);
        expect(rules.length).toBeGreaterThan(0);
        const effective = rules[rules.length - 1];
        expect(effective).toMatch(/border:\s*3px solid var\(--primary\)/);
        expect(effective).toMatch(/box-shadow:[^;]*rgba\(47,\s*109,\s*246/);
        expect(effective).not.toContain('#f8fafc');
    });

    it('与网格视图的卡片选中态同一套视觉语言（3px 主色描边）', () => {
        const css = readSource('web/css/storyboard.css');
        expect(css).toContain('.storyboard-card.active { outline: 3px solid var(--primary);');
    });

    it('选中态额外给标题牌换主色底，作为第二重视觉线索', () => {
        const css = readSource('web/css/storyboard.css');
        expect(css).toContain('.scene-timeline-thumb.active .scene-timeline-id-badge');
    });

    it('窄画幅（9:16 / 3:4）下标题牌缩字号，给右上角审查角标让位', () => {
        const css = readSource('web/css/storyboard.css');
        expect(css).toContain('.scene-timeline-list[data-ratio="9:16"] .scene-timeline-id-badge');
        expect(css).toContain('.scene-timeline-list[data-ratio="3:4"] .scene-timeline-id-badge');
        // 标题牌整体也要限宽，否则长标题会压到右上角的审查角标上
        expect(css).toMatch(/\.scene-timeline-id-badge\s*\{[^}]*max-width:\s*calc\(100% - 34px\)/);
    });

    it('窄画幅下审查角标同步缩小（72px 宽缩略图放不下 18px 角标 + 标题）', () => {
        const css = readSource('web/css/shot_conformity.css');
        expect(css).toContain('.scene-timeline-list[data-ratio="9:16"] .scf-tl-badge');
        expect(css).toContain('.scene-timeline-list[data-ratio="3:4"] .scf-tl-badge');
    });
});
