/**
 * 场景 3D 空间面板（编辑器宿主，§30 彻底替换）会话隔离测试（SESSION epoch）：
 * 「打开 A → 关闭 → 打开 B → A 的空间 GET 晚到」时，旧会话不得写 B 的
 * iframe src / 状态浮层 / 资产；iframe postMessage 握手（ready → 鉴权+锚点，
 * saved → 资产更新 + 缓存失效 + location-world-changed）按当前 locationId
 * 过滤——旧场景晚到的 saved 消息不得广播；关闭后 iframe 复位 about:blank。
 *
 * invalidateCaches 的动态 import 用 vi.mock 替换（不引入 three.js 依赖）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('/js/storyboard/spatial_3d_preview.js', () => ({
    invalidateSpatialPreviewCache: vi.fn(),
    invalidateWorldReplayCache: vi.fn(),
}));
vi.mock('/js/storyboard/three_topview_capture.js', () => ({
    resetTopViewCache: vi.fn(),
}));

// 副作用加载 IIFE：挂 window.openLocationWorldEditor / closeLocationWorldEditor
import '../js/storyboard/location_world_editor.js';

const ANCHORS = {
    default: { eye: { x: 0.5, y: 1.6, z: -2.5 }, target: { x: 0, y: 1.4, z: 0 }, fov: 45 },
    opposite: null,
};

const GLB_A = '/upload/scene/glb/a.glb';
const GLB_B = '/upload/scene/glb/b.glb';

function jsonResponse(payload) {
    return { ok: true, status: 200, json: async () => payload };
}

/** 以「来自 iframe」的名义派发 message 事件（origin/source 手工定义）。 */
function postFromFrame(data) {
    const frame = document.getElementById('lwe-frame');
    expect(frame).toBeTruthy();
    const event = new Event('message');
    Object.defineProperty(event, 'origin', { value: window.location.origin });
    Object.defineProperty(event, 'source', { value: frame.contentWindow });
    Object.defineProperty(event, 'data', { value: data });
    window.dispatchEvent(event);
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

beforeEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
});

afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

describe('打开面板：GET /spatial → iframe 装载编辑器', () => {
    it('glb_url / anchors 落会话，iframe src 带 location_id/name/glb', async () => {
        const fetchSpy = vi.fn().mockResolvedValue(jsonResponse({
            glb_url: GLB_A,
            anchors: ANCHORS,
        }));
        vi.stubGlobal('fetch', fetchSpy);
        await window.openLocationWorldEditor({
            locationId: 5,
            locationName: '门厅',
            authToken: 'tok-1',
            userId: 1,
        });
        expect(fetchSpy).toHaveBeenCalledWith(
            '/api/locations/5/spatial',
            expect.objectContaining({
                headers: expect.objectContaining({
                    Authorization: 'Bearer tok-1',
                    'X-User-Id': '1',
                }),
            }),
        );
        const frame = document.getElementById('lwe-frame');
        expect(frame.src).toContain('location_id=5');
        expect(frame.src).toContain('name=' + encodeURIComponent('门厅'));
        expect(frame.src).toContain('glb=' + encodeURIComponent(GLB_A));
    });

    it('未入库（locationId 缺失/为 0）不发起请求，显示错误浮层', async () => {
        const fetchSpy = vi.fn();
        vi.stubGlobal('fetch', fetchSpy);
        await window.openLocationWorldEditor({ locationId: '0', userId: 1 });
        expect(fetchSpy).not.toHaveBeenCalled();
        const state = document.getElementById('lwe-state');
        expect(state.hidden).toBe(false);
        expect(state.className).toContain('is-error');
    });

    it('GET 失败 → 错误浮层 + 状态行，不装 iframe', async () => {
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
            ok: false,
            status: 500,
            json: async () => ({ code: -1, message: 'boom' }),
        }));
        await window.openLocationWorldEditor({ locationId: 6, userId: 1 });
        const state = document.getElementById('lwe-state');
        expect(state.hidden).toBe(false);
        expect(document.getElementById('lwe-state-desc').textContent).toBe('boom');
        expect(document.getElementById('lwe-frame').src).toBe('about:blank');
    });
});

describe('iframe 握手：ready → 鉴权+锚点；saved → 广播', () => {
    it('saved 消息更新资产并广播 location-world-changed（携带 GLB/锚点）', async () => {
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({
            glb_url: '',
            anchors: null,
        })));
        await window.openLocationWorldEditor({ locationId: 7, userId: 1 });
        const events = [];
        const listener = (event) => events.push(event.detail);
        document.addEventListener('location-world-changed', listener);
        try {
            postFromFrame({
                type: 'zjt-editor-saved',
                location_id: '7',
                glbUrl: GLB_A,
                anchors: ANCHORS,
            });
            await flush();
            expect(events.length).toBe(1);
            expect(events[0]).toMatchObject({
                locationId: '7',
                action: 'saved',
                hasScene: true,
                glbUrl: GLB_A,
            });
            expect(events[0].anchors.default.eye.x).toBe(0.5);
            expect(document.getElementById('lwe-status').textContent).toContain('已保存');
        } finally {
            document.removeEventListener('location-world-changed', listener);
        }
    });

    it('旧场景晚到的 saved（location_id 不匹配）不广播', async () => {
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ glb_url: GLB_B })));
        await window.openLocationWorldEditor({ locationId: 8, userId: 1 });
        const events = [];
        const listener = (event) => events.push(event.detail);
        document.addEventListener('location-world-changed', listener);
        try {
            postFromFrame({ type: 'zjt-editor-saved', location_id: '99', glbUrl: GLB_A });
            await flush();
            expect(events).toEqual([]);
        } finally {
            document.removeEventListener('location-world-changed', listener);
        }
    });
});

describe('会话隔离：打开 A → 关闭 → 打开 B → A 响应晚到', () => {
    it('A 的 GET 结果不得覆盖 B 的 iframe src / 资产', async () => {
        let resolveA;
        vi.stubGlobal('fetch', vi.fn((url) => {
            if (String(url).includes('/locations/1/spatial')) {
                return new Promise((resolve) => { resolveA = resolve; });
            }
            return Promise.resolve(jsonResponse({ glb_url: GLB_B, anchors: null }));
        }));
        const promiseA = window.openLocationWorldEditor({ locationId: 1, userId: 1 });
        window.closeLocationWorldEditor();
        const promiseB = window.openLocationWorldEditor({ locationId: 2, userId: 1 });
        await promiseB;
        // A 晚到：会话已换 B（epoch 不同），响应被丢弃
        resolveA(jsonResponse({ glb_url: GLB_A, anchors: ANCHORS }));
        await promiseA;
        const frame = document.getElementById('lwe-frame');
        expect(frame.src).toContain('location_id=2');
        expect(frame.src).toContain('glb=' + encodeURIComponent(GLB_B));
        expect(frame.src).not.toContain('a.glb');
    });

    it('关闭后 iframe 复位 about:blank，且不再响应握手消息', async () => {
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ glb_url: GLB_A })));
        await window.openLocationWorldEditor({ locationId: 3, userId: 1 });
        window.closeLocationWorldEditor();
        const frame = document.getElementById('lwe-frame');
        expect(frame.src).toBe('about:blank');
        const events = [];
        const listener = (event) => events.push(event.detail);
        document.addEventListener('location-world-changed', listener);
        try {
            postFromFrame({ type: 'zjt-editor-saved', location_id: '3', glbUrl: GLB_A });
            await flush();
            // 监听器已解绑：无任何广播
            expect(events).toEqual([]);
        } finally {
            document.removeEventListener('location-world-changed', listener);
        }
    });
});