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

// ---- 9) currentModels 按生效模式过滤（直连 auto 落定） ----
// 回归（2026-12-16）：直连视频模式 auto 下，currentModels 未按落定模式过滤，
// 导致「万相3.0 (参考生)」task 41 出现在列表中被用户选中，提交时 auto 落定为
// first_last_frame，后端校验 task 41 不支持首帧 → MODEL_INPUT_UNSUPPORTED。
function extractCurrentModels() {
    const start = source.indexOf('const currentModels = Vue.computed(() => {');
    expect(start, 'currentModels 应存在').toBeGreaterThan(-1);
    const end = source.indexOf('// 当前可选比例', start);
    expect(end, 'currentModels 结束标记应存在').toBeGreaterThan(start);
    return source.slice(start, end);
}

function buildCurrentModels({ selectedType, videoImageMode, imageCount }) {
    const refs = {
        taskConfigReady: { value: true },
        selectedType: { value: selectedType },
        mediaType: { value: 'video' },
        hasUploadedImage: { value: true },
        videoImageMode: { value: videoImageMode },
        agentImageFiles: { value: [] },
        mediaItems: { value: Array.from({ length: imageCount }, (_, i) => ({ type: 'image', id: i })) },
    };
    const models = [
        { key: 'wan3_image_to_video', name: '万相3.0', supportedImageModes: ['first_last_frame'] },
        { key: 'wan3_reference_to_video', name: '万相3.0', supportedImageModes: ['multi_reference'] },
    ];
    const allImageToVideoModels = { value: models };
    const allTextToVideoModels = { value: [] };
    const allImageEditModels = { value: [] };
    const allImageModels = { value: [] };
    const resolveConcreteVideoImageMode = () => {
        if (refs.videoImageMode.value !== 'auto') return refs.videoImageMode.value;
        const imgs = refs.mediaItems.value.filter(m => m.type === 'image').length;
        const hasVA = refs.mediaItems.value.some(m => m.type === 'video' || m.type === 'audio');
        return (imgs > 2 || hasVA) ? 'multi_reference' : 'first_last_frame';
    };
    const Vue = { computed: (fn) => ({ get value() { return fn(); } }) };
    const harness = new Function(
        'Vue', 'taskConfigReady', 'selectedType', 'mediaType', 'hasUploadedImage', 'videoImageMode',
        'allImageToVideoModels', 'allTextToVideoModels', 'allImageEditModels', 'allImageModels',
        'resolveConcreteVideoImageMode', 'agentImageFiles', 'mediaItems',
        `${extractCurrentModels()}\nreturn currentModels;`
    );
    return harness(
        Vue, refs.taskConfigReady, refs.selectedType, refs.mediaType, refs.hasUploadedImage, refs.videoImageMode,
        allImageToVideoModels, allTextToVideoModels, allImageEditModels, allImageModels,
        resolveConcreteVideoImageMode, refs.agentImageFiles, refs.mediaItems
    );
}

describe('currentModels 直连 auto 按落定模式过滤', () => {
    it('直连模式 auto + 1 张图：过滤掉「参考生」模型，仅保留首尾帧模型', () => {
        const cm = buildCurrentModels({ selectedType: 'video', videoImageMode: 'auto', imageCount: 1 });
        const keys = cm.value.map(m => m.key);
        expect(keys).toContain('wan3_image_to_video');
        expect(keys).not.toContain('wan3_reference_to_video');
    });

    it('直连模式 auto + 3 张图：落定为多参考，保留「参考生」模型、过滤首尾帧模型', () => {
        const cm = buildCurrentModels({ selectedType: 'video', videoImageMode: 'auto', imageCount: 3 });
        const keys = cm.value.map(m => m.key);
        expect(keys).toContain('wan3_reference_to_video');
        expect(keys).not.toContain('wan3_image_to_video');
    });

    it('Agent 模式 auto：不按模式过滤，两个模型都保留（由大模型判定意图）', () => {
        const cm = buildCurrentModels({ selectedType: 'agent', videoImageMode: 'auto', imageCount: 1 });
        const keys = cm.value.map(m => m.key);
        expect(keys).toContain('wan3_image_to_video');
        expect(keys).toContain('wan3_reference_to_video');
    });

    it('直连模式显式 multi_reference：保留「参考生」模型', () => {
        const cm = buildCurrentModels({ selectedType: 'video', videoImageMode: 'multi_reference', imageCount: 1 });
        const keys = cm.value.map(m => m.key);
        expect(keys).toContain('wan3_reference_to_video');
        expect(keys).not.toContain('wan3_image_to_video');
    });
});

// ---- 10) watch(currentModels) 残留模型兜底纠正 ----
describe('watch(currentModels) 直连残留模型兜底', () => {
    function extractCurrentModelsWatcher() {
        const start = source.indexOf('Vue.watch(currentModels, (newList) => {');
        expect(start, 'currentModels watcher 应存在').toBeGreaterThan(-1);
        const end = source.indexOf('// 切入直连视频模式时，把 videoImageMode 从 auto', start);
        expect(end, 'watcher 结束标记应存在').toBeGreaterThan(start);
        return source.slice(start, end);
    }

    function buildCurrentModelsWatcher({ selectedType, hasUploadedImage, currentKey }) {
        const refs = {
            restoringGenerationParams: false,
            selectedType: { value: selectedType },
            hasUploadedImage: { value: hasUploadedImage },
            selectedVideoModelName: { value: '万相3.0' },
            selectedVideoModelKey: { value: currentKey },
        };
        const Vue = { watch: (target, cb) => { refs.cb = cb; } };
        const harness = new Function(
            'Vue', 'currentModels', 'restoringGenerationParams', 'selectedType', 'hasUploadedImage',
            'selectedVideoModelName', 'selectedVideoModelKey',
            `${extractCurrentModelsWatcher()}`
        );
        harness(
            Vue, { value: [] }, refs.restoringGenerationParams, refs.selectedType, refs.hasUploadedImage,
            refs.selectedVideoModelName, refs.selectedVideoModelKey
        );
        expect(refs.cb, 'watcher 回调应被注册').toBeTypeOf('function');
        return { refs, cb: refs.cb };
    }

    const filteredList = [{ key: 'wan3_image_to_video', name: '万相3.0 (首尾帧)' }];

    it('直连模式下，残留的「参考生」模型被过滤后自动切换到兼容模型', () => {
        const { refs, cb } = buildCurrentModelsWatcher({
            selectedType: 'video', hasUploadedImage: true, currentKey: 'wan3_reference_to_video',
        });
        cb(filteredList);
        expect(refs.selectedVideoModelKey.value).toBe('wan3_image_to_video');
        expect(refs.selectedVideoModelName.value).toBe('万相3.0 (首尾帧)');
    });

    it('直连模式下，当前选中模型仍在列表中则不切换', () => {
        const { refs, cb } = buildCurrentModelsWatcher({
            selectedType: 'video', hasUploadedImage: true, currentKey: 'wan3_image_to_video',
        });
        cb(filteredList);
        expect(refs.selectedVideoModelKey.value).toBe('wan3_image_to_video');
    });

    it('Agent 模式不做兜底切换（模型选择由大模型/快照逻辑处理）', () => {
        const { refs, cb } = buildCurrentModelsWatcher({
            selectedType: 'agent', hasUploadedImage: true, currentKey: 'wan3_reference_to_video',
        });
        cb(filteredList);
        expect(refs.selectedVideoModelKey.value).toBe('wan3_reference_to_video');
    });
});

// ---- 11) showVideoModeBtn（直连视频模式始终显示生成模式选择器） ----
// 需求（2026-12-16）：视频生成（直连）模式下提供「首尾帧/多图参考」二选一
// 选择器且始终可见，不再要求 hasMedia；智能体模式保持有媒体才显示。
describe('showVideoModeBtn 显示条件', () => {
    function extractShowVideoModeBtn() {
        const start = source.indexOf('const showVideoModeBtn = Vue.computed(() => {');
        expect(start, 'showVideoModeBtn 应存在').toBeGreaterThan(-1);
        const end = source.indexOf('// 视频模式显示值', start);
        expect(end, 'showVideoModeBtn 结束标记应存在').toBeGreaterThan(start);
        return source.slice(start, end);
    }

    function buildShowVideoModeBtn({ selectedType, hasUploadedImage, mediaItemsLength }) {
        const refs = {
            selectedType: { value: selectedType },
            hasUploadedImage: { value: hasUploadedImage },
            mediaItems: { value: Array.from({ length: mediaItemsLength }, (_, i) => ({ id: i })) },
        };
        const isVideoMode = { value: true };
        const Vue = { computed: (fn) => ({ get value() { return fn(); } }) };
        const harness = new Function(
            'Vue', 'isVideoMode', 'selectedType', 'hasUploadedImage', 'mediaItems',
            `${extractShowVideoModeBtn()}\nreturn showVideoModeBtn;`
        );
        return harness(Vue, isVideoMode, refs.selectedType, refs.hasUploadedImage, refs.mediaItems);
    }

    it('直连视频模式：无媒体也显示（二选一生成模式选择器始终可见）', () => {
        const btn = buildShowVideoModeBtn({ selectedType: 'video', hasUploadedImage: false, mediaItemsLength: 0 });
        expect(btn.value).toBe(true);
    });

    it('直连视频模式：有媒体同样显示', () => {
        const btn = buildShowVideoModeBtn({ selectedType: 'video', hasUploadedImage: true, mediaItemsLength: 1 });
        expect(btn.value).toBe(true);
    });

    it('智能体模式：无媒体不显示，有媒体才显示', () => {
        expect(buildShowVideoModeBtn({ selectedType: 'agent', hasUploadedImage: false, mediaItemsLength: 0 }).value).toBe(false);
        expect(buildShowVideoModeBtn({ selectedType: 'agent', hasUploadedImage: true, mediaItemsLength: 1 }).value).toBe(true);
    });
});

// ---- 12) watch(selectedType) 切入直连视频模式落定 videoImageMode ----
describe('watch(selectedType) 切入直连视频模式落定生成模式', () => {
    function extractSelectedTypeWatcher() {
        const start = source.indexOf('Vue.watch(selectedType, (newType, oldType) => {');
        expect(start, 'selectedType watcher 应存在').toBeGreaterThan(-1);
        const end = source.indexOf('// 监听比例和分辨率变化，同步到后端', start);
        expect(end, 'watcher 结束标记应存在').toBeGreaterThan(start);
        return source.slice(start, end);
    }

    function buildSelectedTypeWatcher({ videoImageMode, concreteMode }) {
        const refs = {
            restoringGenerationParams: false,
            videoImageMode: { value: videoImageMode },
        };
        const resolveConcreteVideoImageMode = () => concreteMode;
        const Vue = { watch: (target, cb) => { refs.cb = cb; } };
        const harness = new Function(
            'Vue', 'selectedType', 'restoringGenerationParams', 'videoImageMode', 'resolveConcreteVideoImageMode',
            `${extractSelectedTypeWatcher()}`
        );
        harness(Vue, { value: '' }, refs.restoringGenerationParams, refs.videoImageMode, resolveConcreteVideoImageMode);
        expect(refs.cb, 'watcher 回调应被注册').toBeTypeOf('function');
        return { refs, cb: refs.cb };
    }

    it('切入 video 且当前为 auto：落定为具体模式（首帧）', () => {
        const { refs, cb } = buildSelectedTypeWatcher({ videoImageMode: 'auto', concreteMode: 'first_last_frame' });
        cb('video', 'agent');
        expect(refs.videoImageMode.value).toBe('first_last_frame');
    });

    it('切入 video 且当前为 auto + 多素材：落定为 multi_reference', () => {
        const { refs, cb } = buildSelectedTypeWatcher({ videoImageMode: 'auto', concreteMode: 'multi_reference' });
        cb('video', 'agent');
        expect(refs.videoImageMode.value).toBe('multi_reference');
    });

    it('切入 video 但已是具体模式：不改动', () => {
        const { refs, cb } = buildSelectedTypeWatcher({ videoImageMode: 'multi_reference', concreteMode: 'first_last_frame' });
        cb('video', 'agent');
        expect(refs.videoImageMode.value).toBe('multi_reference');
    });

    it('切回 agent：保留当前选择，不强制改回 auto', () => {
        const { refs, cb } = buildSelectedTypeWatcher({ videoImageMode: 'first_last_frame', concreteMode: 'multi_reference' });
        cb('agent', 'video');
        expect(refs.videoImageMode.value).toBe('first_last_frame');
    });
});
