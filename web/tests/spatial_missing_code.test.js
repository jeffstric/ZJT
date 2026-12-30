/**
 * 分镜「缺 3D 空间代码」标识测试。
 *
 * 背景（2026-11-24 故事板 18 分镜 6/7/8）：拆分时某段整段漏写 three_scene_code，
 * 被强制采用发布；前端对「只有布局数据、没有代码」的镜静默退回旧布局示意图，
 * 界面上没有任何提示。现在同一故事板另有分镜带代码时，在分镜卡与 3D 预览弹窗里
 * 明确标出；旧 JSON 方案时代的存量故事板、关闭 3D 导演台拆分的故事板（全板都没有
 * 代码）不属于缺失，不标。
 */
import fs from 'node:fs';
import path from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const getSpatialPreviewsMock = vi.fn();
vi.mock('../js/storyboard/api.js', async (importOriginal) => ({
    ...(await importOriginal()),
    getSpatialPreviews: getSpatialPreviewsMock,
}));

const {
    MISSING_THREE_CODE_DIAGNOSIS,
    diagnosticsHtml,
    fetchSpatialPreviews,
    hasSpatialLayout,
    hasThreeSceneCode,
    invalidateSpatialPreviewCache,
    isMissingThreeSceneCode,
    markMissingThreeCode,
} = await import('../js/storyboard/spatial_3d_preview.js');

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');

const CODE = [
    "makeActor('李卫国', 0, -3.6, {facing: 0, pose: 1});",
    'setCamera(0.1, 1.6, -3.8, 0.6, 1.3, 4, 45);',
].join('\n');

/** 分镜卡数据：_fullPrompt 即落库的 prompt_json。 */
function shot(id, prompt) {
    return { id, _fullPrompt: prompt };
}
const withCode = (id) => shot(id, { three_scene_code: CODE, spatial_layout: { containers: [] } });
const layoutOnly = (id) => shot(id, { spatial_layout: { containers: [] } });
const bare = (id) => shot(id, {});

/** 预览弹窗数据：/spatial-previews 的条目（接口只返回携带空间数据的镜）。 */
const codePreview = (scene_id) => ({
    scene_id,
    three_scene: { kind: 'three_code', code: CODE, diagnostics: [] },
    diagnostic_summary: { errors: 0, warnings: 0 },
});
const layoutPreview = (scene_id) => ({
    scene_id,
    three_scene: { kind: 'layout', entities: [] },
    diagnostic_summary: { errors: 0, warnings: 0 },
});

beforeEach(() => {
    getSpatialPreviewsMock.mockReset();
    invalidateSpatialPreviewCache();
});

describe('hasThreeSceneCode / hasSpatialLayout', () => {
    it('three_scene_code 非空才算有代码', () => {
        expect(hasThreeSceneCode(withCode(1))).toBe(true);
        expect(hasThreeSceneCode(shot(1, { three_scene_code: '   ' }))).toBe(false);
        expect(hasThreeSceneCode(shot(1, { three_scene_code: null }))).toBe(false);
        expect(hasThreeSceneCode(bare(1))).toBe(false);
        expect(hasThreeSceneCode(null)).toBe(false);
    });

    it('3D 入口条件不变：有代码或有布局数据都算携带空间数据', () => {
        expect(hasSpatialLayout(withCode(1))).toBe(true);
        expect(hasSpatialLayout(layoutOnly(1))).toBe(true);
        expect(hasSpatialLayout(bare(1))).toBe(false);
        expect(hasSpatialLayout(null)).toBe(false);
    });
});

describe('isMissingThreeSceneCode（分镜卡徽标的判定）', () => {
    it('同板有代码镜时，只有布局数据的镜判为缺失（故事板 18 分镜 6/7/8 形态）', () => {
        const scenes = [withCode(1), withCode(2), withCode(3), withCode(4), withCode(5), layoutOnly(6), layoutOnly(7), layoutOnly(8), withCode(9)];
        expect(scenes.map((scene) => isMissingThreeSceneCode(scene, scenes))).toEqual([
            false, false, false, false, false, true, true, true, false,
        ]);
    });

    it('自身带代码的镜不算缺失', () => {
        const scenes = [withCode(1), withCode(2)];
        expect(isMissingThreeSceneCode(scenes[0], scenes)).toBe(false);
    });

    it('全板都没有代码的（旧 JSON 方案 / 关闭 3D 导演台拆分）不算缺失', () => {
        const scenes = [layoutOnly(1), layoutOnly(2), bare(3)];
        expect(scenes.every((scene) => !isMissingThreeSceneCode(scene, scenes))).toBe(true);
    });

    it('没有空间数据的镜本就没有 3D 入口，不算缺失', () => {
        expect(isMissingThreeSceneCode(bare(6), [withCode(1)])).toBe(false);
    });

    it('拿不到同板分镜或分镜为空时返回 false', () => {
        expect(isMissingThreeSceneCode(layoutOnly(6))).toBe(false);
        expect(isMissingThreeSceneCode(layoutOnly(6), null)).toBe(false);
        expect(isMissingThreeSceneCode(null, [withCode(1)])).toBe(false);
    });
});

describe('markMissingThreeCode（预览弹窗的判定）', () => {
    it('与分镜卡判定同口径：自身不是代码方案且同板另有代码镜才标', () => {
        const previews = [codePreview(1), layoutPreview(6), layoutPreview(7), codePreview(9)];
        expect(markMissingThreeCode(previews)).toBe(previews);
        expect(previews.map((preview) => preview.missing_three_code)).toEqual([false, true, true, false]);
    });

    it('全板都没有代码时每一镜都显式为 false', () => {
        const previews = [layoutPreview(1), layoutPreview(2)];
        markMissingThreeCode(previews);
        expect(previews.map((preview) => preview.missing_three_code)).toEqual([false, false]);
    });

    it('入参不是数组时原样返回、不抛错', () => {
        expect(markMissingThreeCode(undefined)).toBeUndefined();
        expect(markMissingThreeCode(null)).toBeNull();
    });
});

describe('fetchSpatialPreviews', () => {
    it('接口返回后每一镜带 missing_three_code；缓存命中不再请求且标记保留', async () => {
        getSpatialPreviewsMock.mockResolvedValue({
            previews: [codePreview(1), layoutPreview(6), codePreview(9)],
        });

        const previews = await fetchSpatialPreviews(18);
        expect(previews.map((preview) => preview.missing_three_code)).toEqual([false, true, false]);

        const cached = await fetchSpatialPreviews(18);
        expect(getSpatialPreviewsMock).toHaveBeenCalledTimes(1);
        expect(cached.map((preview) => preview.missing_three_code)).toEqual([false, true, false]);
    });

    it('消费后端 actor_colors / actor_colors_hash：归一化为 Map 并以不可枚举属性挂在数组上', async () => {
        const rawPreviews = [codePreview(1), layoutPreview(6)];
        getSpatialPreviewsMock.mockResolvedValue({
            success: true,
            previews: rawPreviews,
            actor_colors: {
                张三: { index: 0, hex: 0x2563eb, colorName: '蓝' },
                李四: { hex: 0xf97316 },
                纯数值: 0x4d7c0f,
                非法负数: { hex: -1 },
                超界: { hex: 0x1000000 },
                非整数: { hex: 1.5 },
                空值: null,
            },
            actor_colors_hash: '0123456789abcdef',
            actor_color_warnings: ['后端配色告警示例'],
        });

        const previews = await fetchSpatialPreviews(18);
        // 返回类型仍是 previews 数组，不可枚举属性不破坏 toEqual / 展开 / JSON 序列化
        expect(Array.isArray(previews)).toBe(true);
        expect(previews).toHaveLength(2);
        expect(previews).toEqual([rawPreviews[0], rawPreviews[1]]);
        expect(Object.keys(previews)).toEqual(['0', '1']);
        expect(Object.prototype.propertyIsEnumerable.call(previews, 'actorColors')).toBe(false);
        expect(Object.prototype.propertyIsEnumerable.call(previews, 'actorColorsHash')).toBe(false);
        expect(JSON.parse(JSON.stringify(previews))).toEqual(JSON.parse(JSON.stringify(rawPreviews)));

        expect(previews.actorColors).toBeInstanceOf(Map);
        expect(previews.actorColors.size).toBe(3);
        expect(previews.actorColors.get('张三')).toEqual({ hex: 0x2563eb, colorName: '蓝' });
        expect(previews.actorColors.get('李四')).toEqual({ hex: 0xf97316, colorName: '橙' });
        expect(previews.actorColors.get('纯数值')).toEqual({ hex: 0x4d7c0f, colorName: '绿' });
        expect(previews.actorColorsHash).toBe('0123456789abcdef');

        // 缓存命中返回同一数组（自带 actorColors / actorColorsHash）
        const cached = await fetchSpatialPreviews(18);
        expect(cached).toBe(previews);
        expect(cached.actorColors.get('张三').hex).toBe(0x2563eb);
        expect(cached.actorColorsHash).toBe('0123456789abcdef');
    });

    it('后端明确下发空对象 actor_colors 时给空 Map；缺失 actor_colors / hash 时容错不抛错', async () => {
        getSpatialPreviewsMock.mockResolvedValueOnce({
            previews: [codePreview(1)],
            actor_colors: {},
        });
        const withEmpty = await fetchSpatialPreviews(18, { forceRefresh: true });
        expect(withEmpty.actorColors).toBeInstanceOf(Map);
        expect(withEmpty.actorColors.size).toBe(0);
        expect(withEmpty.actorColorsHash).toBe('');

        // 无 actor_colors / actor_colors_hash / actor_color_warnings 字段
        getSpatialPreviewsMock.mockResolvedValueOnce({
            previews: [codePreview(1), layoutPreview(6)],
        });
        const legacy = await fetchSpatialPreviews(18, { forceRefresh: true });
        expect(Array.isArray(legacy)).toBe(true);
        expect(legacy.actorColors == null || legacy.actorColors.size === 0).toBe(true);
        expect(legacy.actorColorsHash).toBe('');
    });
});

describe('diagnosticsHtml（一致性诊断面板）', () => {
    it('缺失的镜给出一条 error 级「缺失」条目，不再显示「未发现空间矛盾」', () => {
        const html = diagnosticsHtml({ ...layoutPreview(6), missing_three_code: true }, null, null);

        expect(html).toContain('severity-error');
        expect(html).toContain('<b>缺失</b>');
        expect(html).toContain(MISSING_THREE_CODE_DIAGNOSIS);
        expect(html).not.toContain('未发现空间矛盾');
    });

    it('不属于缺失的旧 JSON 镜维持原样', () => {
        const html = diagnosticsHtml({ ...layoutPreview(1), missing_three_code: false }, null, null);
        expect(html).toContain('未发现空间矛盾');
        expect(html).not.toContain('缺失');
    });

    it('其它 error 级诊断仍标「矛盾」', () => {
        const preview = {
            ...codePreview(1),
            three_scene: { kind: 'three_code', code: CODE, diagnostics: [{ severity: 'error', code: 'x', message: '机位出界' }] },
        };
        const html = diagnosticsHtml(preview, null, null);
        expect(html).toContain('<b>矛盾</b> 机位出界');
        expect(html).not.toContain('<b>缺失</b>');
    });
});

describe('界面挂点（源码约定）', () => {
    it('分镜卡状态行渲染缺代码徽标，徽标基于 isMissingThreeSceneCode 并用 failed 样式', () => {
        const renderSource = readSource('web/js/storyboard/render.js');
        expect((renderSource.match(/\$\{missingThreeCodeBadge\(scene\)\}/g) || []).length).toBe(1);
        expect(renderSource).toContain('if (!isMissingThreeSceneCode(scene, state.scenes)) return \'\';');
        expect(renderSource).toContain('i18nT(\'label_shot_missing_three_code\', \'缺 3D 代码\')');
    });

    it('3D 预览弹窗有常驻警示条，按 missing_three_code 显隐；样式已定义', () => {
        const previewSource = readSource('web/js/storyboard/spatial_3d_preview.js');
        expect(previewSource).toContain('data-spatial3d-missing-code hidden');
        expect(previewSource).toContain('this.el.missingCode.hidden = !preview.missing_three_code;');
        expect(previewSource).toContain('this.el.missingCode.textContent = MISSING_THREE_CODE_NOTICE;');
        expect(readSource('web/css/spatial_3d_preview.css')).toContain('.spatial3d-missing-code {');
    });

    it('中英文案 key 都已登记', () => {
        for (const locale of ['zh-CN', 'en']) {
            const messages = JSON.parse(readSource(`web/i18n/locales/${locale}/index.json`));
            expect(messages.label_shot_missing_three_code).toBeTruthy();
            expect(messages.title_shot_missing_three_code).toBeTruthy();
        }
    });
});
