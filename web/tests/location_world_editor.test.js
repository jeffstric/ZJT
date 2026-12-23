/**
 * 场景 3D 空间面板（编辑器宿主，§30 彻底替换：GLB 唯一权威）纯逻辑测试：
 * 鉴权头构造（"Bearer undefined" 回归）、接口错误信息提取、编辑器 iframe
 * 地址（location_id='0' 哨兵守卫）、锚点集合归一化、场景 3D 资产概览。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
// 副作用加载 IIFE：挂 window.__lweInternals 测试钩子
import '../js/storyboard/location_world_editor.js';

const {
    anchorPollDecision,
    buildAuthHeaders,
    buildEditorFrameSrc,
    cleanText,
    normalizeAnchorSet,
    normalizePhotoAspect,
    pickPhotoUrl,
    responseErrorMessage,
    saveWaitOutcome,
    summarizeSceneAsset,
    unsavedPromptDecision,
} = window.__lweInternals;

afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

const anchor = (x = 0.5) => ({
    eye: { x, y: 1.6, z: -2.5 },
    target: { x: 0, y: 1.4, z: 0 },
    fov: 45,
});

describe('cleanText（null / undefined / 空串 / 哨兵文本一律视为没有）', () => {
    it('过滤哨兵文本', () => {
        expect(cleanText(null)).toBe('');
        expect(cleanText(undefined)).toBe('');
        expect(cleanText('  ')).toBe('');
        expect(cleanText('undefined')).toBe('');
        expect(cleanText('null')).toBe('');
        expect(cleanText(7)).toBe('7');
        expect(cleanText(' 门厅 ')).toBe('门厅');
    });
});

describe('buildAuthHeaders（接口鉴权头）', () => {
    it('透传显式 token 与 user id', () => {
        expect(buildAuthHeaders({ token: 'tok-123', userId: 7 })).toEqual({
            Authorization: 'Bearer tok-123',
            'X-User-Id': '7',
        });
    });

    it('已带 Bearer 前缀不重复拼接', () => {
        expect(buildAuthHeaders({ token: 'Bearer abc' }).Authorization).toBe('Bearer abc');
    });

    it('没有 token 就不发 "Bearer undefined"（入口失效回归）', () => {
        // script_writer.js 的 AUTH_TOKEN 是顶层 const 不挂 window——读
        // window.AUTH_TOKEN 得 undefined，旧实现拼出 "Bearer undefined" → 422
        const headers = buildAuthHeaders({ token: window.AUTH_TOKEN, userId: window.USER_ID });
        expect(headers.Authorization).toBeUndefined();
        expect(headers['X-User-Id']).toBeUndefined();
    });

    it('缺省入参安全', () => {
        expect(buildAuthHeaders()).toEqual({});
        expect(buildAuthHeaders(null)).toEqual({});
    });
});

describe('responseErrorMessage（接口错误体取可读信息）', () => {
    it('message / error / detail 字符串按优先级', () => {
        expect(responseErrorMessage({ message: 'a', error: 'b' }, 400)).toBe('a');
        expect(responseErrorMessage({ error: 'b', detail: 'c' }, 400)).toBe('b');
        expect(responseErrorMessage({ detail: '  c  ' }, 400)).toBe('c');
    });

    it('FastAPI 422 的 detail 数组拼 loc: msg', () => {
        const msg = responseErrorMessage({
            detail: [{ loc: ['body', 'glb_file'], msg: 'field required' }],
        }, 422);
        expect(msg).toContain('body.glb_file');
        expect(msg).toContain('field required');
    });

    it('取不到回退 HTTP 状态码', () => {
        expect(responseErrorMessage(null, 502)).toBe('HTTP 502');
        expect(responseErrorMessage('text', 500)).toBe('HTTP 500');
    });
});

describe('buildEditorFrameSrc（编辑器 iframe 地址）', () => {
    // v=<时间戳> 缓存指纹恒拼在末尾且每次打开必变：iframe src 由 JS 动态拼接、
    // Ctrl+F5 不覆盖动态 iframe 导航，防启发式缓存拿旧 editor.html（2026-12-17）。
    const stripV = (src) => src.replace(/[?&]v=\d+$/, '');
    const hasV = (src) => /[?&]v=\d{10,}$/.test(src);

    it('全参数：location_id/name/glb/readonly 按序拼且 URL 编码，末尾带 v= 指纹', () => {
        const src = buildEditorFrameSrc({
            locationId: 12,
            locationName: '夏朋捷府邸门厅',
            glbUrl: '/upload/scene/glb/a b.glb',
            readonly: true,
        });
        expect(stripV(src)).toBe('/editor.html?location_id=12&name='
            + encodeURIComponent('夏朋捷府邸门厅')
            + '&glb=' + encodeURIComponent('/upload/scene/glb/a b.glb')
            + '&readonly=1');
        expect(hasV(src)).toBe(true);
    });

    it("locationId='0' 哨兵不进 URL（旧 bug：'0' 是 truthy 被当有效场景）", () => {
        expect(stripV(buildEditorFrameSrc({ locationId: '0', locationName: 'x' }))).toBe('/editor.html?name=x');
        expect(stripV(buildEditorFrameSrc({ locationId: 0 }))).toBe('/editor.html');
    });

    it('缺省参数不拼；空/undefined 文本被过滤；v= 指纹仍拼', () => {
        const bare = buildEditorFrameSrc();
        expect(stripV(bare)).toBe('/editor.html');
        expect(hasV(bare)).toBe(true);
        const empty = buildEditorFrameSrc({ locationId: undefined, locationName: 'undefined', glbUrl: null });
        expect(stripV(empty)).toBe('/editor.html');
        expect(hasV(empty)).toBe(true);
    });

    it('v= 指纹每次打开都变（假时钟推进，彻底击穿旧启发式缓存条目）', () => {
        vi.useFakeTimers();
        try {
            vi.setSystemTime(1_700_000_000_000);
            const a = buildEditorFrameSrc({ locationId: 1 });
            vi.setSystemTime(1_700_000_001_000);
            const b = buildEditorFrameSrc({ locationId: 1 });
            expect(a).not.toBe(b);
            expect(hasV(a)).toBe(true);
            expect(hasV(b)).toBe(true);
        } finally {
            vi.useRealTimers();
        }
    });
});

describe('normalizeAnchorSet（anchor_json / anchors 归一化）', () => {
    it('dict 双侧合法 → 原样返回', () => {
        const raw = { default: anchor(0.5), opposite: anchor(-0.5) };
        const out = normalizeAnchorSet(raw);
        expect(out.default).toEqual(raw.default);
        expect(out.opposite).toEqual(raw.opposite);
    });

    it('JSON 字符串可解析', () => {
        const out = normalizeAnchorSet(JSON.stringify({ default: anchor() }));
        expect(out.default).toBeTruthy();
        expect(out.opposite).toBeNull();
    });

    it('非法侧置 null：eye/target 缺项或 NaN 坐标', () => {
        const out = normalizeAnchorSet({
            default: { eye: { x: 0, y: 1.6, z: 0 }, target: { x: 0, y: 1.4, z: 0 } },
            opposite: { eye: { x: 'a', y: 1.6, z: 0 }, target: { x: 0, y: 1.4, z: 0 } },
        });
        expect(out.default).toBeTruthy();
        expect(out.opposite).toBeNull();
    });

    it('脏数据 → null（fail-open，不抛异常）', () => {
        expect(normalizeAnchorSet(null)).toBeNull();
        expect(normalizeAnchorSet('')).toBeNull();
        expect(normalizeAnchorSet('{bad json')).toBeNull();
        expect(normalizeAnchorSet([])).toBeNull();
        expect(normalizeAnchorSet(42)).toBeNull();
        expect(normalizeAnchorSet({ default: {}, opposite: null })).toBeNull();
    });
});

describe('summarizeSceneAsset（场景 3D 资产概览，GLB 唯一权威）', () => {
    it('绑定 GLB → hasScene；锚点侧别列表', () => {
        const summary = summarizeSceneAsset({
            glbUrl: '/upload/scene/glb/a.glb',
            anchors: { default: anchor(), opposite: anchor() },
        });
        expect(summary.hasScene).toBe(true);
        expect(summary.glbUrl).toBe('/upload/scene/glb/a.glb');
        expect(summary.anchorNames).toEqual(['0°', '180°']);
        expect(summary.hasAnchor).toBe(true);
    });

    it('无 GLB → 无 3D 空间（锚点存在也不算）', () => {
        const summary = summarizeSceneAsset({ glbUrl: '', anchors: { default: anchor() } });
        expect(summary.hasScene).toBe(false);
        expect(summary.anchorNames).toEqual(['0°']);
    });

    it('锚点脏 → hasAnchor=false', () => {
        expect(summarizeSceneAsset({ glbUrl: 'g.glb', anchors: 'oops' }).hasAnchor).toBe(false);
    });
});

describe('anchorPollDecision（锚点后台生成轮询，§30.7.27）', () => {
    it('锚点已到手 → apply（即使服务端仍报 pending 也以锚点为准）', () => {
        const anchors = { default: anchor(), opposite: null };
        expect(anchorPollDecision({ anchor_generation: 'pending', anchors })).toEqual({
            action: 'apply', anchors,
        });
        // 兼容只带 anchor_json 的旧响应
        expect(anchorPollDecision({ anchor_json: JSON.stringify(anchors) }).action).toBe('apply');
    });

    it('无锚点 + pending → wait', () => {
        expect(anchorPollDecision({
            anchor_generation: 'pending',
            anchors: { default: null, opposite: null },
        })).toEqual({ action: 'wait', anchors: null });
    });

    it('无锚点 + 非 pending（ready / skipped / 缺省）→ stop', () => {
        for (const state of ['ready', 'skipped', '', undefined, null]) {
            expect(anchorPollDecision({ anchor_generation: state }).action).toBe('stop');
        }
        expect(anchorPollDecision(null).action).toBe('stop');
    });
});

describe('normalizePhotoAspect（场景照片实际宽高比）', () => {
    it('正数宽高 → 宽高比', () => {
        expect(normalizePhotoAspect(1920, 1080)).toBeCloseTo(16 / 9, 6);
        expect(normalizePhotoAspect('1080', '1920')).toBeCloseTo(0.5625, 6);
    });

    it('非法 / 缺省 → null（编辑器按 16:9 兜底）', () => {
        const bad = [[0, 1080], [1920, 0], [-1, 2], [NaN, 1], [1, Infinity],
            [null, null], [undefined, undefined], ['', '']];
        for (const [w, h] of bad) {
            expect(normalizePhotoAspect(w, h)).toBeNull();
        }
    });
});

describe('pickPhotoUrl（0° 照片地址 = spatial.reference_image）', () => {
    it('取 reference_image 并去空白', () => {
        expect(pickPhotoUrl({ reference_image: ' /upload/location/pic/a.jpg ' }))
            .toBe('/upload/location/pic/a.jpg');
    });

    it('空 / 哨兵文本 / 缺字段 → 空串（不读图）', () => {
        expect(pickPhotoUrl({ reference_image: '' })).toBe('');
        expect(pickPhotoUrl({ reference_image: 'undefined' })).toBe('');
        expect(pickPhotoUrl({})).toBe('');
        expect(pickPhotoUrl(null)).toBe('');
    });
});

describe('unsavedPromptDecision（关闭前是否弹三选一）', () => {
    it('无未保存改动 → 直接关', () => {
        expect(unsavedPromptDecision({ dirty: false, canSave: true })).toBe('close');
        expect(unsavedPromptDecision({})).toBe('close');
        expect(unsavedPromptDecision(null)).toBe('close');
    });

    it('有未保存改动且可保存 → 弹「保存 / 不保存 / 取消」', () => {
        expect(unsavedPromptDecision({ dirty: true, canSave: true })).toBe('prompt');
    });

    it('有未保存改动但不能保存（只读查看）→ 不弹，直接关', () => {
        expect(unsavedPromptDecision({ dirty: true, canSave: false })).toBe('close');
    });
});

describe('saveWaitOutcome（保存回执判定）', () => {
    it('saved 回执 → 可关闭', () => {
        expect(saveWaitOutcome({ type: 'zjt-editor-saved' })).toBe('saved');
    });

    it('save-failed 回执 → 保持打开', () => {
        expect(saveWaitOutcome({ type: 'zjt-editor-save-failed', reason: '场景是空的' }))
            .toBe('failed');
    });

    it('没等到回执（超时 / 会话失效）→ timeout，保持打开', () => {
        expect(saveWaitOutcome(null)).toBe('timeout');
        expect(saveWaitOutcome(undefined)).toBe('timeout');
    });
});