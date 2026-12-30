/**
 * 角色配色色板与兜底取色测试（spatial_actor_palette）。
 *
 * 角色配色唯一真源是后端 services/storyboard_spatial/actor_palette.py
 * （配色算法单测在后端 tests/services/test_actor_palette.py），前端只消费
 * /spatial-previews 下发的 actor_colors。本文件覆盖：
 * - 12 色色板互不相同、色名一一对应、两两感知色差达标；
 * - actorColorCss / actorColorName 查询；
 * - pickFallbackColor：后端颜色表未覆盖的运行时动态角色名本地兜底
 *   （空闲达标色、空闲色过近选最远并告警、色板用尽复用最少使用色、次数并列取靠前色）；
 * - 3D 预览接线（消费后端颜色表映射、不读 options.color、图例动态生成）
 *   与 replayToIndex 按传入颜色表染色、同名替换不污染兜底已用色。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import {
    ACTOR_PALETTE,
    ACTOR_COLOR_NAMES,
    ACTOR_SHOT_MIN_COLOR_DISTANCE,
    actorColorCss,
    actorColorDistance,
    actorColorLab,
    actorColorName,
    pickFallbackColor,
} from '../js/storyboard/spatial_actor_palette.js';
import { replayToIndex } from '../js/storyboard/spatial_3d_preview.js';

const THREE = createRequire(import.meta.url)('../assets/vendor/three.min.js');
const root = path.resolve(import.meta.dirname, '..');
const readSource = (p) => fs.readFileSync(path.join(root, p), 'utf8');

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

describe('pickFallbackColor（后端颜色表未覆盖动态角色的本地兜底）', () => {
    it('有空闲且色差达标的颜色时，返回第一个未占用达标色', () => {
        expect(pickFallbackColor([])).toBe(ACTOR_PALETTE[0]);
        expect(pickFallbackColor([ACTOR_PALETTE[0], ACTOR_PALETTE[1]])).toBe(ACTOR_PALETTE[2]);
    });

    it('过滤蓝/天蓝等近色：色号不同但感知色差不足也不选', () => {
        const blue = ACTOR_PALETTE[ACTOR_COLOR_NAMES.indexOf('蓝')];
        const sky = ACTOR_PALETTE[ACTOR_COLOR_NAMES.indexOf('天蓝')];
        expect(actorColorDistance(blue, sky)).toBeLessThan(ACTOR_SHOT_MIN_COLOR_DISTANCE);
        const warnings = [];
        const fallback = pickFallbackColor([blue], { actorName: '张兆辉', warnings });
        expect(fallback).not.toBe(sky);
        expect(actorColorDistance(fallback, blue)).toBeGreaterThanOrEqual(ACTOR_SHOT_MIN_COLOR_DISTANCE);
        expect(warnings).toEqual([]);
    });

    it('仍有空闲色但色差都不够时，选最小感知距离最大的颜色并告警', () => {
        // 这组中间色把全部色板色的最近距离都压到 35 以下（最大为银白 ≈33.4）
        const used = [0x3b82f6, 0xf97316, 0xec4899, 0x10b981];
        const free = ACTOR_PALETTE.filter((hex) => !used.includes(hex));
        const minDistances = free.map((hex) => Math.min(...used.map((u) => actorColorDistance(hex, u))));
        expect(Math.max(...minDistances)).toBeLessThan(ACTOR_SHOT_MIN_COLOR_DISTANCE);

        const warnings = [];
        const picked = pickFallbackColor(used, { actorName: '过近角色', warnings });
        expect(picked).toBe(free[minDistances.indexOf(Math.max(...minDistances))]);
        expect(picked).toBe(ACTOR_PALETTE[ACTOR_COLOR_NAMES.indexOf('银白')]);
        expect(warnings).toHaveLength(1);
        expect(warnings[0]).toContain('过近角色');
        expect(warnings[0]).toContain('颜色过近');
        expect(warnings[0]).toContain('最远色');
    });

    it('色板用尽时复用同镜使用次数最少的颜色，并如实告警', () => {
        const blue = ACTOR_PALETTE[0];
        const gray = ACTOR_PALETTE[ACTOR_COLOR_NAMES.indexOf('灰')];
        const warnings = [];
        const picked = pickFallbackColor([...ACTOR_PALETTE, blue, blue, blue, blue], {
            actorName: '测试角色', warnings,
        });
        expect(picked).not.toBe(blue);
        expect(warnings).toHaveLength(1);
        expect(warnings[0]).toContain('使用次数最少');
        expect(warnings[0]).toContain(ACTOR_COLOR_NAMES[ACTOR_PALETTE.indexOf(picked)]);

        const picked2 = pickFallbackColor([...ACTOR_PALETTE, gray, gray, gray, gray], {
            actorName: '测试角色', warnings: [],
        });
        expect(picked2).not.toBe(gray);
    });

    it('使用次数并列时取色板顺序靠前的颜色', () => {
        // 12 色各用 1 次全并列 → 取色板第 0 色「蓝」
        expect(pickFallbackColor([...ACTOR_PALETTE])).toBe(ACTOR_PALETTE[0]);
        // 蓝多一次后其余 11 色并列 1 次 → 取色板第 1 色「橙」
        expect(pickFallbackColor([...ACTOR_PALETTE, ACTOR_PALETTE[0]])).toBe(ACTOR_PALETTE[1]);
    });
});

describe('replayToIndex 按后端颜色表染色', () => {
    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('按传入 actorColors（Map 或普通对象）染色、忽略 options.color；同名替换不把旧实例算入兜底已用色', () => {
        vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
            measureText: () => ({ width: 40 }),
            beginPath() {}, roundRect() {}, rect() {}, fill() {}, fillText() {},
        });
        const previews = [{
            scene_id: 1,
            title: '镜1',
            three_scene: {
                kind: 'three_code',
                code: [
                    "startScene('客厅');",
                    "makeActor('张三', 0, 0, {color: 0x123456});",
                    "makeActor('动态角色', 1, 0);",
                    "makeActor('动态角色', 2, 0);",
                    'setCamera(0, 1.5, 4, 0, 1, 0, 50);',
                ].join('\n'),
                is_sequence_start: true,
                is_segment_start: true,
            },
        }];

        // 普通对象形式（后端 actor_colors 原样传入也可）
        const { ctx } = replayToIndex(THREE, previews, 0, {
            张三: { hex: ACTOR_PALETTE[0], colorName: '蓝' },
        });
        expect(ctx.actors['张三'].userData.actorColor).toBe(ACTOR_PALETTE[0]);
        // 动态角色首次取未被张三占用的色板第 2 色；同名替换排除旧实例后仍取同色
        expect(ctx.actors['动态角色'].userData.actorColor).toBe(ACTOR_PALETTE[1]);
        expect(Object.keys(ctx.actors).sort()).toEqual(['动态角色', '张三'].sort());

        // Map 形式同样可用
        const mapResult = replayToIndex(THREE, previews, 0, new Map([
            ['张三', { hex: ACTOR_PALETTE[3], colorName: '粉' }],
        ]));
        expect(mapResult.ctx.actors['张三'].userData.actorColor).toBe(ACTOR_PALETTE[3]);
    });
});

describe('3D 预览接线', () => {
    const previewSrc = readSource('js/storyboard/spatial_3d_preview.js');

    it('颜色只来自后端下发映射：不再前端分配，makeActor 不读 options.color', () => {
        expect(previewSrc).toContain("from './spatial_actor_palette.js'");
        expect(previewSrc).not.toContain('assignActorColors(previews)');
        expect(previewSrc).not.toContain('assignActorColors');
        expect(previewSrc).not.toContain('scanActorNames');
        expect(previewSrc).not.toContain('actorColorIndex');
        // makeStage 的 options.color（场景体块颜色）不受影响，只约束 makeActor
        const makeActorBlock = previewSrc.slice(
            previewSrc.indexOf('makeActor(name'),
            previewSrc.indexOf('makeProp(name'),
        );
        expect(makeActorBlock).toContain('actorColors.get(String(name))');
        expect(makeActorBlock).not.toMatch(/options\.color/);
    });

    it('applyActorColors 消费后端 result.actor_colors，并把映射与 hash 不可枚举挂到 previews', () => {
        const applyBlock = previewSrc.slice(
            previewSrc.indexOf('function applyActorColors'),
            previewSrc.indexOf('function fillPreviewSceneDesc'),
        );
        expect(applyBlock).toContain('result?.actor_colors');
        expect(applyBlock).toContain('result?.actor_colors_hash');
        expect(applyBlock).toContain('result?.actor_color_warnings');
        expect(applyBlock).toContain("Object.defineProperty(previews, 'actorColors'");
        expect(applyBlock).toContain("Object.defineProperty(previews, 'actorColorsHash'");
        expect(previewSrc).toContain('export function replayToIndex(THREE, previews, index, actorColors = actorColorMap)');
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
