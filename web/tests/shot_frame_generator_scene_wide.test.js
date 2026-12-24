/**
 * 画布分镜「生成分镜图」场景宽幅环境参考图注入测试（跑真实 shot_frame_generator.js 代码）。
 *
 * 覆盖：
 * - 纯函数 applySceneWideToShotRefs：插在场景图之后、图号重排、超上限先丢宽幅、尾截后图号仍对齐、不改入参；
 * - generateShotFrameImage 端到端（模拟 /api/characters、ensure、authPostForm）：
 *   ready 时 ref_image_urls 与 prompt 图例/使用说明一致；generating 本次不加且不等待；
 *   disabled 不加；ensure 非 200（400/401/403/404/500）与网络异常均不走本地兜底、完全回退原行为；
 *   视频侧共用的 collectShotFrameRefImages 本身不含宽幅逻辑。
 */
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { describe, expect, it } from 'vitest';

const code = fs.readFileSync(path.resolve(import.meta.dirname, '../js/shot_frame_generator.js'), 'utf8');

function loadHelpers() {
    const sandbox = { console, window: { ShotFrameRefs: { sameId: (a, b) => String(a) === String(b) } }, state: { worldLocations: [] } };
    vm.runInNewContext(code, sandbox);
    return sandbox;
}

function runGenerateShotFrameImage({ ensureResponder, extraLocRefs = [] }) {
    const submitted = [];
    const toasts = [];
    const ensureCalls = [];
    const fakeBtn = { disabled: false, textContent: '', value: '' };
    const charUrl = '/upload/character/zh.png';
    const scenePhoto = '/upload/location/pic/main.png';
    const propUrl = '/upload/prop/desk.png';

    const node = {
        id: 77, x: 100, y: 200,
        data: {
            imagePrompt: '【【郑虎】】拍案，【【惊堂木】】在公案上',
            refScene: { id: 13, name: '余杭县衙大堂' },
            refProps: [{ id: 5, name: '公案' }],
            model: 'gemini-3.1-flash-image-edit',
        },
    };
    const state = {
        defaultWorldId: 316, ratio: '16:9', style: { name: '写实古装' },
        worldLocations: [{
            id: 13, name: '余杭县衙大堂', reference_image: scenePhoto,
            reference_images: JSON.stringify(extraLocRefs),
        }],
        worldProps: [{ id: 5, name: '公案', reference_image: propUrl }],
        nodes: [{ id: 901, data: {} }],
        connections: [], nextConnId: 1,
    };

    const sandbox = {
        console: { log: () => {}, warn: () => {}, info: () => {}, error: () => {} },
        window: { ShotFrameRefs: { sameId: (a, b) => String(a) === String(b) } },
        state,
        document: { querySelector: () => fakeBtn, getElementById: () => null },
        localStorage: { getItem: (k) => (k === 'auth_token' ? 'tok-test' : (k === 'user_id' ? '7' : '')) },
        FormData,
        showToast: (msg, level) => toasts.push({ msg, level }),
        mergeShotCharacterNames: () => ['郑虎'],
        createImageNode: () => 901,
        renderAllConnections: () => {},
        renderMinimap: () => {},
        pollVideoStatus: () => {},
        safeAutoSave: () => {},
        extractApiErrorMessage: (d) => (d && d.error) || 'error',
        normalizeVideoUrl: (u) => u,
        extractResultsArray: () => [],
        TaskConfig: {
            getTaskIdByKey: (_m, kind) => (kind === 'image_edit' ? 99 : 100),
        },
        fetch: async (url, opts) => {
            const text = String(url);
            if (text.startsWith('/api/characters')) {
                return { ok: true, json: async () => ({ code: 0, data: { data: [{ name: '郑虎', reference_image: charUrl }] } }) };
            }
            if (text.includes('/scene-wide/ensure')) {
                ensureCalls.push({ url: text, opts });
                return ensureResponder(text, opts);
            }
            throw new Error(`unexpected fetch: ${text}`);
        },
        authPostForm: async (apiUrl, form) => {
            submitted.push({
                apiUrl,
                urls: String(form.get('ref_image_urls') || '').split(',').filter(Boolean),
                prompt: form.get('prompt'),
            });
            return { ok: true, json: async () => ({ project_ids: [501] }) };
        },
    };
    vm.runInNewContext(code, sandbox);
    return {
        run: async () => {
            await sandbox.generateShotFrameImage(node.id, node);
            return { submitted, toasts, ensureCalls };
        },
        charUrl, scenePhoto, propUrl,
    };
}

describe('画布分镜宽幅环境图：纯函数', () => {
    it('插在场景默认照片之后、道具之前，图号重排且不改原数组', () => {
        const s = loadHelpers();
        const urls = ['/upload/c1.png', '/upload/scene.png', '/upload/p1.png'];
        const suffix = ['图1是郑虎', '图2是县衙所在地点', '图3是公案'];
        const info = { url: '/upload/location/wide/w.jpg', name: '县衙大堂', sceneUrl: '/upload/scene.png' };
        const out = s.applySceneWideToShotRefs(urls, suffix, info, 10);

        expect(out.wideIncluded).toBe(true);
        expect(out.referenceImageUrls).toEqual(['/upload/c1.png', '/upload/scene.png', '/upload/location/wide/w.jpg', '/upload/p1.png']);
        expect(out.promptSuffix).toEqual([
            '图1是郑虎',
            '图2是县衙所在地点',
            '图3是场景宽幅环境参考图（县衙大堂）',
            '图4是公案',
        ]);
        expect(urls).toHaveLength(3);
        expect(suffix).toHaveLength(3);
    });

    it('超上限先丢宽幅图，再截原有尾项，图号始终与 URL 对齐', () => {
        const s = loadHelpers();
        const info = { url: '/upload/wide.jpg', name: '县衙', sceneUrl: '/upload/s.png' };

        // 5 张原有图 + 1 张宽幅 = 6 > cap 5 → 丢宽幅，原有 5 张全保住
        const fiveUrls = ['/upload/c1.png', '/upload/c2.png', '/upload/c3.png', '/upload/s.png', '/upload/p1.png'];
        const fiveSuffix = ['图1是c1', '图2是c2', '图3是c3', '图4是s所在地点', '图5是p1'];
        const overWide = s.applySceneWideToShotRefs(fiveUrls, fiveSuffix, info, 5);
        expect(overWide.wideIncluded).toBe(false);
        expect(overWide.referenceImageUrls).toEqual(fiveUrls);
        expect(overWide.promptSuffix).toEqual(fiveSuffix);

        // 原有 12 张 + 宽幅 = 13 > cap 10 → 先丢宽幅再截到 10 张
        const manyUrls = Array.from({ length: 12 }, (_, i) => `/upload/u${i}.png`);
        const manySuffix = manyUrls.map((_, i) => `图${i + 1}是素材${i + 1}`);
        const overBoth = s.applySceneWideToShotRefs(manyUrls, manySuffix, info, 10);
        expect(overBoth.wideIncluded).toBe(false);
        expect(overBoth.referenceImageUrls).toEqual(manyUrls.slice(0, 10));
        expect(overBoth.promptSuffix[9]).toBe('图10是素材10');
    });

    it('不再暴露本地兜底选择器（只认后端 ready，本地不自选条目）', () => {
        const s = loadHelpers();
        expect(s.findLocalSceneWideEntry).toBeUndefined();
    });
});

describe('画布分镜生成分镜图：完整提交链路', () => {
    it('ensure ready：注入宽幅图、图例位置正确、追加后端下发的使用说明', async () => {
        const env = runGenerateShotFrameImage({
            ensureResponder: async () => ({
                ok: true,
                json: async () => ({ success: true, status: 'ready', url: '/upload/location/wide/w1.jpg', usage_note: 'BACKEND_WIDE_USAGE_NOTE' }),
            }),
        });
        const { submitted, ensureCalls } = await env.run();

        expect(ensureCalls).toHaveLength(1);
        expect(ensureCalls[0].opts.headers.Authorization).toBe('tok-test');
        expect(submitted).toHaveLength(1);
        expect(submitted[0].apiUrl).toBe('/api/image-edit');
        expect(submitted[0].urls).toEqual([
            env.charUrl, env.scenePhoto, '/upload/location/wide/w1.jpg', env.propUrl,
        ]);
        expect(submitted[0].prompt).toContain('图2是余杭县衙大堂所在地点，图3是场景宽幅环境参考图（余杭县衙大堂），图4是公案。');
        expect(submitted[0].prompt).toContain('BACKEND_WIDE_USAGE_NOTE');
    });

    it('ensure generating：本次不加宽幅图、不轮询等待，照常打 image-edit', async () => {
        const env = runGenerateShotFrameImage({
            ensureResponder: async () => ({ ok: true, json: async () => ({ success: true, status: 'generating' }) }),
        });
        const { submitted, ensureCalls, toasts } = await env.run();

        expect(ensureCalls).toHaveLength(1);
        expect(submitted[0].urls).toEqual([env.charUrl, env.scenePhoto, env.propUrl]);
        expect(submitted[0].prompt).not.toContain('宽幅');
        expect(toasts.some(t => t.msg.includes('宽幅环境图生成中'))).toBe(true);
    });

    it('ensure disabled：不加宽幅图，即使本地有同版本条目也不注入', async () => {
        const localWide = {
            source: 'scene_photo_wide', url: '/upload/local-wide.jpg',
            source_photo_url: '/upload/location/pic/main.png', style_version: 'equirect_no_people_v1',
        };
        const env = runGenerateShotFrameImage({
            ensureResponder: async () => ({ ok: true, json: async () => ({ success: true, status: 'disabled' }) }),
            extraLocRefs: [localWide],
        });
        const { submitted } = await env.run();
        expect(submitted[0].urls).not.toContain('/upload/local-wide.jpg');
        expect(submitted[0].prompt).not.toContain('宽幅');
    });

    // 非 200 一律不走本地兜底：即使本地有源照片相同的新版（或旧版）条目，也不绕过
    // 后端 style_version 与开关判定。
    for (const statusCode of [400, 401, 403, 404, 500]) {
        it(`ensure HTTP ${statusCode}：本地即使有 wide 条目也不注入，照常生图`, async () => {
            const localWide = {
                source: 'scene_photo_wide', url: '/upload/local-wide.jpg',
                source_photo_url: '/upload/location/pic/main.png', style_version: 'equirect_no_people_v1',
            };
            const legacyWide = {
                source: 'scene_photo_wide', url: '/upload/legacy-wide.jpg',
                source_photo_url: '/upload/location/pic/main.png',
            };
            const env = runGenerateShotFrameImage({
                ensureResponder: async () => ({ ok: false, status: statusCode, json: async () => ({ error: 'error' }) }),
                extraLocRefs: [localWide, legacyWide],
            });
            const { submitted } = await env.run();
            expect(submitted).toHaveLength(1);
            expect(submitted[0].apiUrl).toBe('/api/image-edit');
            expect(submitted[0].urls).toEqual([env.charUrl, env.scenePhoto, env.propUrl]);
            expect(submitted[0].urls).not.toContain('/upload/local-wide.jpg');
            expect(submitted[0].urls).not.toContain('/upload/legacy-wide.jpg');
            expect(submitted[0].prompt).not.toContain('宽幅');
        });
    }

    it('ensure 网络异常（即使本地有 wide 条目）：回退原参考图与原提示词形态', async () => {
        const localWide = {
            source: 'scene_photo_wide', url: '/upload/local-wide.jpg',
            source_photo_url: '/upload/location/pic/main.png', style_version: 'equirect_no_people_v1',
        };
        const env = runGenerateShotFrameImage({
            ensureResponder: async () => { throw new Error('network down'); },
            extraLocRefs: [localWide],
        });
        const { submitted } = await env.run();
        expect(submitted).toHaveLength(1);
        expect(submitted[0].urls).toEqual([env.charUrl, env.scenePhoto, env.propUrl]);
        expect(submitted[0].prompt).not.toContain('宽幅');
    });

    it('视频模型截断不超 5 张的原行为保持不变，超出时优先丢宽幅', async () => {
        // 模型 nano-banana 上限 5：造 5 张基础图（角色+场景+道具+再加角色）超过 5 先保基础图
        const s = loadHelpers();
        const urls = Array.from({ length: 5 }, (_, i) => `/upload/b${i}.png`);
        const suffix = urls.map((_, i) => `图${i + 1}是b${i}`);
        const out = s.applySceneWideToShotRefs(urls, suffix, { url: '/upload/w.jpg', name: '县衙', sceneUrl: '' }, 5);
        expect(out.wideIncluded).toBe(false);
        expect(out.referenceImageUrls).toEqual(urls);
    });
});
