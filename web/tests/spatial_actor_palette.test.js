/**
 * 角色配色纯函数测试（spatial_actor_palette）。
 *
 * 覆盖：
 * - 12 色色板互不相同、色名一一对应；
 * - 同名角色跨镜头、跨空间序列、跨 location 段颜色恒定；
 * - 同镜角色数 > 5（原 5 色色板必然撞色的场景）时不再撞色；
 * - LLM 显式传的 color 不参与分配；
 * - 预扫描链语义与 replayToIndex 同口径（世界布景 ⊕ 段内增量链 / 完整序列）；
 * - 非法代码不抛错；单镜角色数超过色板容量时给出 warning；
 * - 3D 预览接线（颜色只来自映射、startScene 不再重置序号、图例动态生成）。
 */
import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import {
    ACTOR_PALETTE,
    ACTOR_COLOR_NAMES,
    actorColorCss,
    actorColorName,
    assignActorColors,
    pickFallbackColor,
    scanActorNames,
} from '../js/storyboard/spatial_actor_palette.js';

const root = path.resolve(import.meta.dirname, '..');
const readSource = (p) => fs.readFileSync(path.join(root, p), 'utf8');

const codePreview = (code, is_sequence_start = false) => ({
    title: '镜',
    three_scene: { kind: 'three_code', code, is_sequence_start },
});

/** 新拆分产物：世界布景代码 + 段内增量链。 */
const composedPreview = (code, { world_code = "startScene('客厅');", location_id = 1, is_segment_start = false } = {}) => ({
    title: '镜',
    three_scene: { kind: 'three_code', code, world_code, location_id, is_segment_start },
});

const jsonPreview = (entities) => ({
    title: '镜',
    three_scene: { kind: 'json', entities },
});

describe('色板', () => {
    it('12 色互不相同且与色名一一对应', () => {
        expect(ACTOR_PALETTE).toHaveLength(12);
        expect(new Set(ACTOR_PALETTE).size).toBe(12);
        expect(ACTOR_COLOR_NAMES).toHaveLength(ACTOR_PALETTE.length);
        expect(new Set(ACTOR_COLOR_NAMES).size).toBe(ACTOR_PALETTE.length);
    });

    it('前 5 色沿用历史色值（存量分镜观感不变）', () => {
        expect(ACTOR_PALETTE.slice(0, 5)).toEqual([0x4f8ef7, 0xe8915a, 0x34c38f, 0xb57de8, 0xe8b34d]);
    });

    it('actorColorCss / actorColorName', () => {
        expect(actorColorCss(0x4f8ef7)).toBe('#4f8ef7');
        expect(actorColorCss(0x0a0b0c)).toBe('#0a0b0c');
        expect(actorColorCss(NaN)).toBe('#94a3b8');
        expect(actorColorName(0x4f8ef7)).toBe('蓝');
        expect(actorColorName(0x123456)).toBe('');
    });
});

describe('assignActorColors', () => {
    it('同名角色跨镜头、跨空间序列颜色恒定', () => {
        const previews = [
            codePreview(`startScene('客厅');
                makeActor('甲', 0, 0, {facing: 0});
                makeActor('乙', 1, 0, {facing: 0});
                setCamera(0, 1.5, 4, 0, 1, 0, 50);`, true),
            // 增量镜：甲移动 + 新角色丙入场
            codePreview(`moveActor('甲', 0.5, 0.2, {facing: 30});
                makeActor('丙', -1, 0.5, {facing: 0});
                setCamera(1, 1.5, 4, 0, 1, 0, 50);`),
            // 新空间序列：甲乙再次同框（startScene 重建）
            codePreview(`startScene('车内');
                makeActor('乙', 0, 0, {facing: 0});
                makeActor('甲', 0.8, 0, {facing: 0});
                setCamera(0, 1.5, 4, 0, 1, 0, 50);`, true),
        ];
        const { colors, warnings } = assignActorColors(previews);
        expect(warnings).toEqual([]);
        expect(colors.size).toBe(3);
        const hexOf = (name) => colors.get(name).hex;
        // 第一镜同框的甲乙、第二镜同框的甲丙、第三镜同框的甲乙：两两不同
        expect(hexOf('甲')).not.toBe(hexOf('乙'));
        expect(hexOf('甲')).not.toBe(hexOf('丙'));
        expect(hexOf('乙')).not.toBe(hexOf('丙'));
        // 结果确定：重复计算一致
        expect(assignActorColors(previews).colors.get('甲').hex).toBe(hexOf('甲'));
    });

    it('世界布景 ⊕ 段内增量链：跨 location 段同名同色、段内同镜不撞色', () => {
        const worldA = "startScene('305室'); makeStage('桌', 1, 1, 0, 0);";
        const worldB = "startScene('走廊'); makeStage('墙', 2, 0.2, 0, 0);";
        const previews = [
            composedPreview("makeActor('甲', 0, 0); makeActor('乙', 1, 0); setCamera(0, 1.5, 4, 0, 1, 0, 50);",
                { world_code: worldA, location_id: 1, is_segment_start: true }),
            composedPreview("makeActor('丙', -1, 0); setCamera(0, 1.5, 4, 0, 1, 0, 50);",
                { world_code: worldA, location_id: 1 }),
            // 新 location 段：甲再次出现，与丁同框
            composedPreview("makeActor('甲', 0, 0); makeActor('丁', 1, 0); setCamera(0, 1.5, 4, 0, 1, 0, 50);",
                { world_code: worldB, location_id: 2, is_segment_start: true }),
        ];
        const { colors, warnings } = assignActorColors(previews);
        expect(warnings).toEqual([]);
        expect([...colors.keys()]).toEqual(['甲', '乙', '丙', '丁']);
        const hexOf = (name) => colors.get(name).hex;
        expect(hexOf('甲')).not.toBe(hexOf('乙'));
        expect(hexOf('甲')).not.toBe(hexOf('丙'));
        expect(hexOf('甲')).not.toBe(hexOf('丁'));
        expect(hexOf('乙')).not.toBe(hexOf('丙'));
    });

    it('世界布景代码里建的角色计入在场（保守起见同镜不撞色）', () => {
        const previews = [
            composedPreview("makeActor('乙', 1, 0); setCamera(0, 1.5, 4, 0, 1, 0, 50);",
                { world_code: "startScene('客厅'); makeActor('甲', 0, 0);", location_id: 1, is_segment_start: true }),
        ];
        const { colors } = assignActorColors(previews);
        expect(colors.get('甲').hex).not.toBe(colors.get('乙').hex);
    });

    it('同镜 8 个角色全部不同色（原 5 色色板会回绕撞色）', () => {
        const names = ['甲', '乙', '丙', '丁', '戊', '己', '庚', '辛'];
        const code = `startScene('会议室');
            ${names.map((n, i) => `makeActor('${n}', ${i}, 0, {facing: 0});`).join('\n')}
            setCamera(0, 1.5, 6, 0, 1, 0, 50);`;
        const { colors, warnings } = assignActorColors([codePreview(code, true)]);
        expect(warnings).toEqual([]);
        expect(colors.size).toBe(names.length);
        const hexes = names.map((n) => colors.get(n).hex);
        expect(new Set(hexes).size).toBe(names.length);
        // 每个角色都拿到色板内的合法颜色与色名
        for (const n of names) {
            expect(ACTOR_PALETTE).toContain(colors.get(n).hex);
            expect(ACTOR_COLOR_NAMES).toContain(colors.get(n).colorName);
        }
    });

    it('同镜 12 个角色正好用满色板且不重复', () => {
        const names = Array.from({ length: 12 }, (_, i) => `角色${i + 1}`);
        const code = `startScene('广场');
            ${names.map((n, i) => `makeActor('${n}', ${i}, 0);`).join('\n')}
            setCamera(0, 1.5, 8, 0, 1, 0, 50);`;
        const { colors, warnings } = assignActorColors([codePreview(code, true)]);
        expect(warnings).toEqual([]);
        expect(new Set(names.map((n) => colors.get(n).hex)).size).toBe(12);
    });

    it('单镜超过 12 个角色：仍有颜色但给出 warning', () => {
        const names = Array.from({ length: 14 }, (_, i) => `角色${i + 1}`);
        const code = `startScene('广场');
            ${names.map((n, i) => `makeActor('${n}', ${i}, 0);`).join('\n')}
            setCamera(0, 1.5, 8, 0, 1, 0, 50);`;
        const { colors, warnings } = assignActorColors([codePreview(code, true)]);
        expect(colors.size).toBe(14);
        expect(warnings.length).toBe(2);
        expect(warnings[0]).toContain('角色13');
    });

    it('LLM 显式传的 color 不影响分配', () => {
        const withColor = [codePreview(`startScene('客厅');
            makeActor('甲', 0, 0, {facing: 0, color: 0x4f8ef7});
            makeActor('乙', 1, 0, {facing: 0, color: 0x4f8ef7});
            setCamera(0, 1.5, 4, 0, 1, 0, 50);`, true)];
        const withoutColor = [codePreview(`startScene('客厅');
            makeActor('甲', 0, 0, {facing: 0});
            makeActor('乙', 1, 0, {facing: 0});
            setCamera(0, 1.5, 4, 0, 1, 0, 50);`, true)];
        const a = assignActorColors(withColor).colors;
        const b = assignActorColors(withoutColor).colors;
        expect(a.get('甲').hex).toBe(b.get('甲').hex);
        expect(a.get('乙').hex).toBe(b.get('乙').hex);
        // 两个都传了同一个蓝色，分配结果依然不同色
        expect(a.get('甲').hex).not.toBe(a.get('乙').hex);
    });

    it('非法代码 / 读对象表不抛错，且不漏掉后面的角色', () => {
        const previews = [
            codePreview(`startScene('客厅');
                makeActor('甲', 0, 0);
                actors.甲.position.set(1, 0, 2);
                moveActor('不存在的角色', 0, 0);
                makeActor('乙', 1, 0);
                setCamera(0, 1.5, 4, 0, 1, 0, 50);`, true),
            codePreview(`moveActor('甲', 1, 1); setCamera(0, 1.5, 4, 0, 1, 0, 50);`),
            codePreview('这不是合法 JS（'),
            codePreview(''),
        ];
        expect(() => assignActorColors(previews)).not.toThrow();
        const { colors } = assignActorColors(previews);
        expect(colors.has('甲')).toBe(true);
        expect(colors.has('乙')).toBe(true);
    });

    it('存量 JSON 镜头：角色按名字取色，道具不参与，非代码镜是链边界', () => {
        const previews = [
            jsonPreview([
                { kind: 'actor', id: 'a1', name: '甲', visibility: 'visible' },
                { kind: 'prop', id: 'p1', name: '桌' },
            ]),
            codePreview(`startScene('客厅');
                makeActor('甲', 0, 0);
                makeActor('乙', 1, 0);
                setCamera(0, 1.5, 4, 0, 1, 0, 50);`, true),
        ];
        const { order } = scanActorNames(previews);
        expect(order).toEqual(['甲', '乙']);
        const { colors } = assignActorColors(previews);
        expect(colors.has('桌')).toBe(false);
        expect(colors.get('甲').hex).not.toBe(colors.get('乙').hex);
    });

    it('空输入不抛错', () => {
        expect(assignActorColors([]).colors.size).toBe(0);
        expect(assignActorColors(undefined).colors.size).toBe(0);
        expect(assignActorColors([null, {}]).colors.size).toBe(0);
    });
});

describe('pickFallbackColor', () => {
    it('返回第一个未占用的色板色', () => {
        expect(pickFallbackColor([0x4f8ef7, 0xe8915a])).toBe(0x34c38f);
        expect(pickFallbackColor([])).toBe(ACTOR_PALETTE[0]);
    });

    it('全部占用时回退第一色（不抛错）', () => {
        expect(pickFallbackColor(ACTOR_PALETTE)).toBe(ACTOR_PALETTE[0]);
    });
});

describe('3D 预览接线', () => {
    const previewSrc = readSource('js/storyboard/spatial_3d_preview.js');

    it('颜色只来自预扫描映射：makeActor 不再读 options.color、不再有 actorColorIndex', () => {
        expect(previewSrc).toContain("from './spatial_actor_palette.js'");
        expect(previewSrc).toContain('assignActorColors(previews)');
        expect(previewSrc).not.toContain('actorColorIndex');
        // makeStage 的 options.color（场景体块颜色）不受影响，只约束 makeActor
        const makeActorBlock = previewSrc.slice(
            previewSrc.indexOf('makeActor(name'),
            previewSrc.indexOf('makeProp(name'),
        );
        expect(makeActorBlock).toContain('actorColors.get(String(name))');
        expect(makeActorBlock).not.toMatch(/options\.color/);
    });

    it('startScene 不再重置颜色序号（同名跨序列同色）', () => {
        const startSceneBlock = previewSrc.slice(
            previewSrc.indexOf('startScene(label'),
            previewSrc.indexOf('makeStage(name'),
        );
        expect(startSceneBlock).not.toContain('actorColorIndex');
    });

    it('图例按当前镜角色动态生成（不再写死「角色 = 蓝色」）', () => {
        expect(previewSrc).toContain('data-spatial3d-legend');
        expect(previewSrc).toContain('function legendHtml');
        expect(previewSrc).not.toContain('<span><i style="background:#4f8ef7"></i>角色</span>');
    });
});
