/**
 * 场景 3D 编辑器纯逻辑测试（location_3d_space_design.md §5.2）：
 * setAnchor 行序列化与锚点改动写回（拖拽改位 → 代码真源同步）。
 */
import { describe, expect, it } from 'vitest';
// 副作用加载 IIFE：挂 window.__lweInternals 测试钩子
import '../js/storyboard/location_world_editor.js';

const { formatSetAnchorLine, rewriteAnchorLines } = window.__lweInternals;

describe('location world editor anchor serialization', () => {
    const anchor = {
        eye: { x: -2, y: 1.55, z: 1.5 },
        target: { x: 0, y: 1, z: 0 },
        fov: 45,
    };

    it('formats setAnchor line with fixed decimals', () => {
        const line = formatSetAnchorLine('default', anchor);
        expect(line).toBe("setAnchor('default', -2.000, 1.550, 1.500, 0.000, 1.000, 0.000, 45.0);");
    });

    it('rewrites anchor lines replacing old ones (拖拽改位写回代码真源)', () => {
        const worldCode = [
            "startScene('更衣室');",
            "makeStage('地板', 6, 4, 0, 0, {h: 0.1});",
            "setAnchor('default', 0, 1.55, 4, 0, 1, 0, 45);",
            "setAnchor('opposite', 0, 1.55, -4, 0, 1.55, 0, 45);",
        ].join('\n');
        const moved = {
            default: { eye: { x: -1.8, y: 1.55, z: 3.6 }, target: { x: 0, y: 1, z: 0 }, fov: 45 },
            opposite: { eye: { x: 1.8, y: 1.55, z: -3.6 }, target: { x: 0, y: 1.55, z: 0 }, fov: 45 },
        };
        const out = rewriteAnchorLines(worldCode, moved);
        // 旧 setAnchor 行被剥掉（拖改后不残留双份）
        expect(out.match(/setAnchor\(/g).length).toBe(2);
        expect(out).toContain("startScene('更衣室');");
        expect(out).toContain("setAnchor('default', -1.800, 1.550, 3.600, 0.000, 1.000, 0.000, 45.0);");
        // 布景行顺序保持
        expect(out.indexOf('makeStage')).toBeGreaterThan(out.indexOf('startScene'));
        expect(out.indexOf("setAnchor('default'")).toBeGreaterThan(out.indexOf('makeStage'));
    });

    it('keeps world unchanged when anchors missing (缺失锚点 fail-open)', () => {
        const worldCode = "startScene('空房');\nmakeStage('地板', 4, 4, 0, 0, {h: 0.1});";
        expect(rewriteAnchorLines(worldCode, { default: null, opposite: null })).toBe(worldCode);
    });
});
