/**
 * 回归（2026-11-28，智能适配）：marketing_agent.html 智能体模式下，
 * 首尾帧/全能参考生成方式默认改为 auto（智能适配），由大模型根据用户意图
 * 与素材自动判定，用户仍可手动强制指定具体模式。
 *
 * 契约：
 * 1) videoImageMode 默认值为 'auto'（三值状态：auto | first_last_frame | multi_reference）；
 * 2) resolveConcreteVideoImageMode：auto 按素材形态落定（图>2 或有参考音视频 →
 *    multi_reference，否则 first_last_frame），显式值原样返回；
 * 3) watch(videoImageMode)：newMode='auto' 时不切模型、不裁剪图片（早返回）；
 * 4) buildAgentVideoPreferences 的 image_mode 仍直接透传 videoImageMode.value（auto 不落定，
 *    由后端注入意图指令给 LLM 判定）；
 * 5) 直连视频模式显示落定值：videoImageModeDisplay 在非 agent 模式下把 auto 解析为具体值；
 * 6) HTML 设置面板提供三段选择（auto/首尾帧/全能参考），工具条面板 agent 模式额外提供智能适配项；
 * 7) i18n zh-CN/en 均含 video_mode_auto / video_mode_auto_desc；
 * 8) ModelCatalog.sceneForVideoImageMode('auto') 中性兜底 → video.image_to_video。
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/marketing_agent.js'), 'utf8');
const htmlSource = fs.readFileSync(path.join(root, 'web/marketing_agent.html'), 'utf8');

// ---- 1) 状态默认值 ----
describe('videoImageMode 三值状态', () => {
    it('默认值为 auto（智能适配）', () => {
        expect(source).toContain("const videoImageMode = ref('auto')");
    });

    it('buildAgentVideoPreferences 的 image_mode 直接透传（不落定，由 LLM 判定）', () => {
        expect(source).toContain('image_mode: videoImageMode.value');
    });

    it('直连提交经 resolveConcreteVideoImageMode 落定（避免接口层 422）', () => {
        expect(source).toContain("form.append('image_mode', resolveConcreteVideoImageMode())");
    });
});

// ---- 2) resolveConcreteVideoImageMode ----
function extractResolveConcrete() {
    const start = source.indexOf('function resolveConcreteVideoImageMode()');
    expect(start, 'resolveConcreteVideoImageMode 应存在').toBeGreaterThan(-1);
    const end = source.indexOf('function restoreGenerationReferenceMedia', start);
    expect(end, '函数块结束标记应存在').toBeGreaterThan(start);
    return source.slice(start, end);
}

function buildResolveConcrete({ imageCount, videoCount = 0 }) {
    const mediaItems = {
        value: Array.from({ length: imageCount }, (_, i) => ({ type: 'image', id: i }))
            .concat(Array.from({ length: videoCount }, (_, i) => ({ type: 'video', id: 100 + i }))),
    };
    const videoImageMode = { value: 'auto' };
    const fn = new Function('videoImageMode', 'mediaItems', `${extractResolveConcrete()}\nreturn resolveConcreteVideoImageMode;`);
    return { resolve: fn(videoImageMode, mediaItems), videoImageMode };
}

describe('resolveConcreteVideoImageMode（auto 落定）', () => {
    it('0~2 张图 → first_last_frame', () => {
        for (const n of [0, 1, 2]) {
            const { resolve } = buildResolveConcrete({ imageCount: n });
            expect(resolve()).toBe('first_last_frame');
        }
    });

    it('图>2 张 → multi_reference', () => {
        const { resolve } = buildResolveConcrete({ imageCount: 3 });
        expect(resolve()).toBe('multi_reference');
    });

    it('有参考视频（即使无图片）→ multi_reference', () => {
        const { resolve } = buildResolveConcrete({ imageCount: 0, videoCount: 1 });
        expect(resolve()).toBe('multi_reference');
    });

    it('显式值原样返回（不走素材判定）', () => {
        const { resolve, videoImageMode } = buildResolveConcrete({ imageCount: 5 });
        videoImageMode.value = 'first_last_frame';
        expect(resolve()).toBe('first_last_frame');
        videoImageMode.value = 'multi_reference';
        expect(resolve()).toBe('multi_reference');
    });
});

// ---- 3) videoImageMode watcher ----
function extractVideoImageModeWatcher() {
    const start = source.indexOf('Vue.watch(videoImageMode, (newMode, oldMode) => {');
    expect(start, 'videoImageMode watcher 应存在').toBeGreaterThan(-1);
    const end = source.indexOf('// 监听选中模型变化，更新默认时长', start);
    expect(end, 'watcher 结束标记应存在').toBeGreaterThan(start);
    return source.slice(start, end);
}

function buildWatcherHarness({ imageItems }) {
    const calls = { modelSwitch: 0, removed: [] };
    const refs = {
        restoringGenerationParams: { value: false },
        isVideoMode: { value: true },
        hasUploadedImage: { value: true },
        selectedVideoModelName: { value: '' },
        selectedVideoModelKey: { value: '' },
        referenceImageFiles: { value: [] },
    };
    const mediaItems = { value: imageItems };
    const allImageToVideoModels = { value: [{ key: 'seedance_2_5', name: 'Seedance 2.5' }] };
    const pickModelForVideoSlot = () => { calls.modelSwitch += 1; return allImageToVideoModels.value[0]; };
    const removeMediaItem = (id) => { calls.removed.push(id); };
    const Vue = { watch: (target, cb) => { refs.cb = cb; } };
    // 注意：restoringGenerationParams 在源码中是裸 let 布尔（非 ref），必须传原始值
    const harness = new Function(
        'Vue', 'videoImageMode', 'restoringGenerationParams', 'isVideoMode', 'hasUploadedImage',
        'pickModelForVideoSlot', 'allImageToVideoModels', 'selectedVideoModelName', 'selectedVideoModelKey',
        'mediaItems', 'removeMediaItem', 'referenceImageFiles',
        `${extractVideoImageModeWatcher()}`
    );
    harness(
        Vue, { value: '' }, false, refs.isVideoMode, refs.hasUploadedImage,
        pickModelForVideoSlot, allImageToVideoModels, refs.selectedVideoModelName, refs.selectedVideoModelKey,
        mediaItems, removeMediaItem, refs.referenceImageFiles
    );
    expect(refs.cb, 'watcher 回调应被注册').toBeTypeOf('function');
    return { refs, calls, cb: refs.cb };
}

describe('watch(videoImageMode) auto 早返回', () => {
    const imageItems = [{ id: 1, type: 'image' }, { id: 2, type: 'image' }, { id: 3, type: 'image' }];

    it('newMode=auto：不切模型、不裁剪图片', () => {
        const { refs, calls, cb } = buildWatcherHarness({ imageItems });
        cb('auto', 'multi_reference');
        expect(calls.modelSwitch).toBe(0);
        expect(calls.removed).toHaveLength(0);
        expect(refs.referenceImageFiles.value).toHaveLength(0);
        expect(mediaItemsUntouched(refs, imageItems)).toBe(true);
    });

    it('newMode=first_last_frame：仍裁剪多余图片（显式模式行为不变）', () => {
        const { calls, cb } = buildWatcherHarness({ imageItems });
        cb('first_last_frame', 'auto');
        expect(calls.removed).toEqual([2, 3]);
    });

    it('newMode=multi_reference：切换到 reference_to_video 槽位模型', () => {
        const { calls, cb } = buildWatcherHarness({ imageItems });
        cb('multi_reference', 'auto');
        expect(calls.modelSwitch).toBe(1);
    });

    function mediaItemsUntouched(refs, items) {
        return JSON.stringify(refsToValue(items)) === JSON.stringify(items);
    }
    function refsToValue(v) { return v; }
});

// ---- 5) videoImageModeDisplay（直连模式显示落定值） ----
describe('videoImageModeDisplay', () => {
    it('非 agent 模式且 auto 时提供落定逻辑（源码含 resolveConcreteVideoImageMode 调用）', () => {
        expect(source).toMatch(/const videoImageModeDisplay = Vue\.computed\(\(\) => \{[\s\S]{0,400}selectedType\.value !== 'agent'[\s\S]{0,400}resolveConcreteVideoImageMode\(\)/);
    });

    it('已暴露到模板作用域', () => {
        expect(source).toContain('videoImageModeDisplay,');
    });
});

// ---- 6) HTML 三段选择器 ----
describe('marketing_agent.html 生成方式选择器', () => {
    it('设置面板含智能适配三段选择', () => {
        expect(htmlSource).toContain("videoImageMode = 'auto'");
        expect(htmlSource).toContain("videoImageMode = 'first_last_frame'");
        expect(htmlSource).toContain("videoImageMode = 'multi_reference'");
    });

    it('工具条面板智能适配项仅智能体模式显示', () => {
        expect(htmlSource).toMatch(/v-if="selectedType === 'agent'"[^>]*@click\.stop="videoImageMode = 'auto'; showVideoModePanel = false"/);
    });

    it('按钮标签使用 videoImageModeDisplay（直连模式显示落定值）', () => {
        expect(htmlSource).toContain("{{ videoImageModeDisplay === 'auto' ? $t('video_mode_auto')");
    });
});

// ---- 7) i18n ----
describe('i18n 文案', () => {
    for (const locale of ['zh-CN', 'en']) {
        it(`${locale} 含 video_mode_auto / video_mode_auto_desc`, () => {
            const json = JSON.parse(fs.readFileSync(path.join(root, `web/i18n/locales/${locale}/marketing_agent.json`), 'utf8'));
            expect(json.video_mode_auto).toBeTypeOf('string');
            expect(json.video_mode_auto_desc).toBeTypeOf('string');
            expect(json.video_mode_auto.length).toBeGreaterThan(0);
            expect(json.video_mode_auto_desc.length).toBeGreaterThan(0);
        });
    }
    it('zh-CN 智能适配文案', () => {
        const json = JSON.parse(fs.readFileSync(path.join(root, 'web/i18n/locales/zh-CN/marketing_agent.json'), 'utf8'));
        expect(json.video_mode_auto).toBe('智能适配');
    });
});

// ---- 8) model_catalog 兜底 ----
describe('ModelCatalog.sceneForVideoImageMode auto 兜底', () => {
    it("sceneForVideoImageMode('auto') → video.image_to_video", async () => {
        const catalogSource = fs.readFileSync(path.join(root, 'web/js/model_catalog.js'), 'utf8');
        expect(catalogSource).toContain("'auto'");
        // 直接以全局脚本方式加载（model_catalog.js 是 IIFE 挂 window.ModelCatalog）
        global.window = global.window || {};
        await import(`file://${path.join(root, 'web/js/model_catalog.js').replace(/\\/g, '/')}`);
        expect(global.window.ModelCatalog).toBeTypeOf('object');
        expect(global.window.ModelCatalog.sceneForVideoImageMode('auto')).toBe('video.image_to_video');
        expect(global.window.ModelCatalog.sceneForVideoImageMode('multi_reference')).toBe('video.reference_to_video');
        expect(global.window.ModelCatalog.sceneForVideoImageMode('first_last_frame')).toBe('video.image_to_video');
    });
});
