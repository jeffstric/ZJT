/**
 * 角色配色纯函数测试（spatial_actor_palette）。
 *
 * 覆盖：
 * - 12 色色板互不相同、色名一一对应、两两感知色差达标；
 * - 同镜 2～5 人感知色差达标（蓝/天蓝等近色不再同镜），超过 5 人时最远化并合并告警；
 * - loadEnv 后创建的角色（李健明/张兆辉真机案）不漏扫；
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
    ACTOR_SHOT_MIN_COLOR_DISTANCE,
    actorColorCss,
    actorColorDistance,
    actorColorLab,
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

    it('12 色两两感知色差 >= 25，且深色背景下保持可见明度', () => {
        const labs = ACTOR_PALETTE.map(actorColorLab);
        for (let i = 0; i < labs.length; i++) {
            expect(labs[i][0], ACTOR_COLOR_NAMES[i]).toBeGreaterThanOrEqual(45);
            for (let j = i + 1; j < labs.length; j++) {
                const pair = `${ACTOR_COLOR_NAMES[i]}/${ACTOR_COLOR_NAMES[j]}`;
                expect(actorColorDistance(ACTOR_PALETTE[i], ACTOR_PALETTE[j]), pair)
                    .toBeGreaterThanOrEqual(25);
            }
        }
    });

    it('actorColorCss / actorColorName', () => {
        expect(actorColorCss(ACTOR_PALETTE[0])).toBe('#2563eb');
        expect(actorColorCss(0x0a0b0c)).toBe('#0a0b0c');
        expect(actorColorCss(NaN)).toBe('#94a3b8');
        expect(actorColorName(ACTOR_PALETTE[0])).toBe('蓝');
        expect(actorColorName(0x123456)).toBe('');
    });
});

describe('assignActorColors', () => {
    it('loadEnv 后的李健明/张兆辉不漏扫，且同镜感知色差达标', () => {
        const previews = [codePreview(`startScene('会议室');
            loadEnv('会议室');
            makeActor('李健明', 1.1, 1.1);
            makeActor('张兆辉', -2.0, 2.1);
            setCamera(0, 1.5, 4, 0, 1, 0, 50);`, true)];
        const { order, shots } = scanActorNames(previews);
        expect(order).toEqual(['李健明', '张兆辉']);
        expect([...shots[0]]).toEqual(['李健明', '张兆辉']);
        const { colors, warnings } = assignActorColors(previews);
        const li = colors.get('李健明');
        const zhang = colors.get('张兆辉');
        expect(li.hex).not.toBe(zhang.hex);
        expect(actorColorDistance(li.hex, zhang.hex))
            .toBeGreaterThanOrEqual(ACTOR_SHOT_MIN_COLOR_DISTANCE);
        expect(warnings).toEqual([]);
    });

    it('同镜候选过滤蓝/天蓝等近色，而不只过滤相同色号', () => {
        const blue = ACTOR_PALETTE[ACTOR_COLOR_NAMES.indexOf('蓝')];
        const sky = ACTOR_PALETTE[ACTOR_COLOR_NAMES.indexOf('天蓝')];
        expect(actorColorDistance(blue, sky)).toBeLessThan(ACTOR_SHOT_MIN_COLOR_DISTANCE);
        // 已有蓝色人偶时，回退色不得是天蓝（色号不同但肉眼接近）
        const warnings = [];
        const fallback = pickFallbackColor([blue], { actorName: '张兆辉', warnings });
        expect(fallback).not.toBe(sky);
        expect(actorColorDistance(fallback, blue)).toBeGreaterThanOrEqual(ACTOR_SHOT_MIN_COLOR_DISTANCE);
        expect(warnings).toEqual([]);
    });

    it('前五色（常见 2～5 人同镜）两两感知色差达标，且五人镜无告警', () => {
        for (let i = 0; i < 5; i++) {
            for (let j = i + 1; j < 5; j++) {
                expect(
                    actorColorDistance(ACTOR_PALETTE[i], ACTOR_PALETTE[j]),
                    `${ACTOR_COLOR_NAMES[i]}/${ACTOR_COLOR_NAMES[j]}`,
                ).toBeGreaterThanOrEqual(ACTOR_SHOT_MIN_COLOR_DISTANCE);
            }
        }
        const names = ['甲', '乙', '丙', '丁', '戊'];
        const code = `startScene('会议室');\n${names.map((n, i) => `makeActor('${n}', ${i}, 0);`).join('\n')}`;
        const { colors, warnings } = assignActorColors([codePreview(code, true)]);
        expect(warnings).toEqual([]);
        for (let i = 0; i < names.length; i++) {
            for (let j = i + 1; j < names.length; j++) {
                expect(actorColorDistance(colors.get(names[i]).hex, colors.get(names[j]).hex))
                    .toBeGreaterThanOrEqual(ACTOR_SHOT_MIN_COLOR_DISTANCE);
            }
        }
    });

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

    it('moveActor 隐式创建的角色进入全局映射，startScene 不换色', () => {
        const previews = [
            codePreview(`startScene('客厅');
                makeActor('甲', 0, 0);
                moveActor('乙', 1, 0);`, true),
            codePreview(`startScene('车内');
                moveActor('乙', 0, 0);
                makeActor('甲', 1, 0);`, true),
        ];
        const { order, shots } = scanActorNames(previews);
        expect(order).toEqual(['甲', '乙']);
        expect([...shots[0]]).toEqual(['甲', '乙']);
        const { colors } = assignActorColors(previews);
        expect(colors.get('甲').hex).toBe(ACTOR_PALETTE[0]);
        expect(colors.get('乙').hex).toBe(ACTOR_PALETTE[1]);
    });

    it('存量完整序列也按 is_segment_start 与 location 切断链', () => {
        const first = codePreview("makeActor('甲', 0, 0);");
        first.three_scene.location_id = 1;
        first.three_scene.is_segment_start = true;
        const second = codePreview("makeActor('乙', 1, 0);");
        second.three_scene.location_id = 2;
        second.three_scene.is_segment_start = true;
        const { shots } = scanActorNames([first, second]);
        expect([...shots[0]]).toEqual(['甲']);
        expect([...shots[1]]).toEqual(['乙']);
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

    /** 8/12 人：色号仍全部不同；受色板容量限制只会有一条合并的「区分度不足」告警，绝不出现「重复」。 */
    function expectUniqueButCapacityLimited(names) {
        const code = `startScene('广场');
            ${names.map((n, i) => `makeActor('${n}', ${i}, 0);`).join('\n')}
            setCamera(0, 1.5, 8, 0, 1, 0, 50);`;
        const { colors, warnings } = assignActorColors([codePreview(code, true)]);
        expect(colors.size).toBe(names.length);
        const hexes = names.map((n) => colors.get(n).hex);
        expect(new Set(hexes).size).toBe(names.length);
        for (const n of names) {
            expect(ACTOR_PALETTE).toContain(colors.get(n).hex);
            expect(ACTOR_COLOR_NAMES).toContain(colors.get(n).colorName);
        }
        expect(warnings.length).toBeLessThanOrEqual(1);
        expect(warnings.join('\n')).not.toContain('颜色重复');
        if (warnings.length) expect(warnings[0]).toContain('区分度不足');
        return { colors, warnings };
    }

    it('同镜 8 个角色全部不同色（原 5 色色板会回绕撞色）', () => {
        expectUniqueButCapacityLimited(['甲', '乙', '丙', '丁', '戊', '己', '庚', '辛']);
    });

    it('同镜 12 个角色正好用满色板且不重复', () => {
        expectUniqueButCapacityLimited(Array.from({ length: 12 }, (_, i) => `角色${i + 1}`));
    });

    it('单镜超过 12 个角色：仍选最远色，重复与过近各合并为一条告警', () => {
        const names = Array.from({ length: 14 }, (_, i) => `角色${i + 1}`);
        const code = `startScene('广场');
            ${names.map((n, i) => `makeActor('${n}', ${i}, 0);`).join('\n')}
            setCamera(0, 1.5, 8, 0, 1, 0, 50);`;
        const { colors, warnings } = assignActorColors([codePreview(code, true)]);
        expect(colors.size).toBe(14);
        expect(warnings).toHaveLength(2);
        expect(warnings[0]).toContain('颜色重复');
        expect(warnings[0]).toContain('角色13');
        expect(warnings[0]).toContain('角色14');
        expect(warnings[1]).toContain('区分度不足');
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
        expect(pickFallbackColor([ACTOR_PALETTE[0], ACTOR_PALETTE[1]])).toBe(ACTOR_PALETTE[2]);
        expect(pickFallbackColor([])).toBe(ACTOR_PALETTE[0]);
    });

    it('全部占用时复用同镜使用次数最少的颜色，并如实告警', () => {
        const blue = ACTOR_PALETTE[0];
        const gray = ACTOR_PALETTE[ACTOR_COLOR_NAMES.indexOf('灰')];
        // 蓝色已用 5 次、其余各 1 次：不得再选蓝
        const warnings = [];
        const picked = pickFallbackColor([...ACTOR_PALETTE, blue, blue, blue, blue], {
            actorName: '测试角色', warnings,
        });
        expect(picked).not.toBe(blue);
        expect(warnings).toHaveLength(1);
        expect(warnings[0]).toContain('使用次数最少');
        expect(warnings[0]).toContain(ACTOR_COLOR_NAMES[ACTOR_PALETTE.indexOf(picked)]);
        // 灰色已用 5 次、其余各 1 次：不得再选灰
        const picked2 = pickFallbackColor([...ACTOR_PALETTE, gray, gray, gray, gray], {
            actorName: '测试角色', warnings: [],
        });
        expect(picked2).not.toBe(gray);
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
