/**
 * 场景 3D 空间「按修改意见改写」测试（location_3d_space_design.md §4.7）：
 * 输入条 → POST /api/locations/{id}/spatial/modify → 新代码只写回代码框并重放
 * 预览，**不落库**（不发 location-world-changed、不失效缓存、不发 PUT）；
 * 重放跑不起来时回滚到改写前的代码；无改动时保持原样；只读模式隐藏输入条；
 * 会话切换后旧会话的改写结果不得写新会话的 UI。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
// 副作用加载 IIFE：挂 window.openLocationWorldEditor / closeLocationWorldEditor
import '../js/storyboard/location_world_editor.js';

const mocks = vi.hoisted(() => {
    const makeRoot = () => ({ traverse() {}, add() {}, remove() {} });
    class FakeRenderer { setClearColor() {} setSize() {} render() {} }
    class FakeScene { add() {} remove() {} updateMatrixWorld() {} }
    class FakeLight { constructor() { this.position = { set() {} }; } }
    class FakeCamera {
        constructor() { this.position = { set() {} }; this.aspect = 1; }
        lookAt() {}
        updateProjectionMatrix() {}
    }
    class FakeRaycaster { setFromCamera() {} intersectObjects() { return []; } }
    const fakeTHREE = {
        WebGLRenderer: FakeRenderer,
        Scene: FakeScene,
        AmbientLight: FakeLight,
        DirectionalLight: FakeLight,
        PerspectiveCamera: FakeCamera,
        Raycaster: FakeRaycaster,
    };
    return {
        fakeTHREE,
        makeRoot,
        loadThreeMock: vi.fn(),
        replayWorldCodeMock: vi.fn(),
        makeAnchorGizmoMock: vi.fn(),
        invalidateSpatialPreviewCacheMock: vi.fn(),
        invalidateWorldReplayCacheMock: vi.fn(),
        resetTopViewCacheMock: vi.fn(),
    };
});

vi.mock('/js/storyboard/spatial_3d_preview.js', () => ({
    loadThree: mocks.loadThreeMock,
    replayWorldCode: mocks.replayWorldCodeMock,
    makeAnchorGizmo: mocks.makeAnchorGizmoMock,
    invalidateSpatialPreviewCache: mocks.invalidateSpatialPreviewCacheMock,
    invalidateWorldReplayCache: mocks.invalidateWorldReplayCacheMock,
}));
vi.mock('/js/storyboard/three_topview_capture.js', () => ({
    resetTopViewCache: mocks.resetTopViewCacheMock,
}));

const CODE_A = "startScene('场景A');\nmakeStage('地面A', 4, 4, 0, 0);";
const CODE_B = "startScene('场景B');\nmakeStage('地面B', 6, 6, 0, 0);";
const CODE_A_NEW = "startScene('场景A');\nmakeStage('地面A', 4, 4, 0, 0);\nmakeStage('沙发', 2, 1, 1, 1, {h: 0.5});";

function deferred() {
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
    return { promise, resolve, reject };
}

function jsonResponse(body, status = 200) {
    return { ok: status >= 200 && status < 300, status, json: async () => body };
}

function spatialBody(code) {
    return {
        three_scene_code: code,
        three_scene_code_initial: code,
        diagnostics: [],
        reference_image: '/u/a.png',
    };
}

function modifyBody(code, warnings = []) {
    return {
        code: 0,
        message: '已按修改意见改写 3D 空间（未保存）',
        data: {
            three_scene_code: code,
            world_warnings: warnings,
            model: 'deepseek-v4-flash',
            attempts: 1,
            world_updated: false,
        },
    };
}

/** fetch 路由：改写请求按 locationId 挂 deferred，测试侧控制响应顺序。 */
function setupFetchRouter() {
    const pending = new Map();
    const gateOf = (kind, id) => {
        const key = `${kind}:${id}`;
        if (!pending.has(key)) pending.set(key, deferred());
        return pending.get(key);
    };
    const fetchMock = vi.fn((url, init = {}) => {
        const method = String(init.method || 'GET').toUpperCase();
        const text = String(url);
        if (text.includes('/api/edition')) {
            return Promise.resolve({ ok: true, json: async () => ({ data: {
                mode: 'enterprise', storyboard_spatial_generation: true } }) });
        }
        let match = text.match(/^\/api\/locations\/(\d+)\/spatial\/modify$/);
        if (match) return gateOf('MODIFY', match[1]).promise;
        match = text.match(/^\/api\/locations\/(\d+)\/spatial$/);
        if (match) return gateOf(method === 'DELETE' ? 'DELETE' : 'GET', match[1]).promise;
        match = text.match(/^\/api\/locations\/(\d+)$/);
        if (match) return gateOf('PUT', match[1]).promise;
        return Promise.reject(new Error(`unexpected fetch: ${method} ${text}`));
    });
    const called = (fragment) => fetchMock.mock.calls.some((call) => String(call[0]).includes(fragment));
    const lastCall = (fragment) => [...fetchMock.mock.calls].reverse()
        .find((call) => String(call[0]).includes(fragment));
    return { fetchMock, gate: gateOf, called, lastCall };
}

const codeBox = () => document.getElementById('lwe-code');
const statusBox = () => document.getElementById('lwe-status');
const chatBar = () => document.getElementById('lwe-chatbar');
const chatInput = () => document.getElementById('lwe-modify-input');
const chatSend = () => document.getElementById('lwe-modify-send');
const saveBtn = () => document.getElementById('lwe-save-btn');

function openEditor(locationId, extra = {}) {
    return window.openLocationWorldEditor({
        locationId,
        locationName: `场景${locationId}`,
        authToken: 'tok',
        userId: 'user-1',
        ...extra,
    });
}

function typeMessage(text) {
    chatInput().value = text;
    chatInput().dispatchEvent(new Event('input', { bubbles: true }));
}

async function flushMicrotasks(times = 30) {
    for (let i = 0; i < times; i += 1) await Promise.resolve();
}

let worldChangedEvents = [];
let worldChangedListener = null;

beforeEach(() => {
    mocks.loadThreeMock.mockReset().mockResolvedValue(mocks.fakeTHREE);
    // 代码里带 BAD 标记时重放出错（模拟模型写出跑不起来的代码）
    mocks.replayWorldCodeMock.mockReset().mockImplementation((_THREE, code) => ({
        ctx: {
            anchors: {},
            root: mocks.makeRoot(),
            replayErrors: String(code || '').includes('BAD') ? [{ message: 'boom' }] : [],
        },
    }));
    mocks.makeAnchorGizmoMock.mockReset().mockReturnValue(null);
    mocks.invalidateSpatialPreviewCacheMock.mockReset();
    mocks.invalidateWorldReplayCacheMock.mockReset();
    mocks.resetTopViewCacheMock.mockReset();
    vi.stubGlobal('requestAnimationFrame', vi.fn(() => 1));
    vi.stubGlobal('cancelAnimationFrame', vi.fn());
    worldChangedEvents = [];
    worldChangedListener = (event) => worldChangedEvents.push(event.detail);
    document.addEventListener('location-world-changed', worldChangedListener);
});

afterEach(() => {
    document.removeEventListener('location-world-changed', worldChangedListener);
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

describe('按修改意见改写 3D 空间', () => {
    it('成功：新代码写回代码框并重放，不落库（不发事件 / 不失效缓存 / 不发 PUT）', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);

        router.gate('GET', 1).resolve(jsonResponse(spatialBody(CODE_A)));
        await openEditor(1);
        expect(chatBar().hidden).toBe(false);
        expect(chatInput().disabled).toBe(false);

        typeMessage('加一张沙发');
        chatSend().click();
        await vi.waitFor(() => expect(router.called('/api/locations/1/spatial/modify')).toBe(true));

        // 请求体：修改意见 + 代码框当前世界（基准）
        const call = router.lastCall('/spatial/modify');
        expect(call[1].method).toBe('POST');
        expect(JSON.parse(call[1].body)).toEqual({ message: '加一张沙发', world_code: CODE_A });
        // 发送中：输入条与保存都锁定
        expect(chatInput().disabled).toBe(true);
        expect(saveBtn().disabled).toBe(true);

        router.gate('MODIFY', 1).resolve(jsonResponse(modifyBody(CODE_A_NEW)));
        await vi.waitFor(() => expect(codeBox().value).toBe(CODE_A_NEW));

        expect(statusBox().textContent).toContain('尚未保存');
        expect(chatInput().value).toBe('');
        expect(chatInput().disabled).toBe(false);
        // 不落库：没有保存请求、没有缓存失效、没有入口通知
        expect(router.fetchMock.mock.calls.some((c) => c[1] && c[1].method === 'PUT')).toBe(false);
        expect(mocks.invalidateWorldReplayCacheMock).not.toHaveBeenCalled();
        expect(worldChangedEvents).toEqual([]);
    });

    it('服务端 warnings 进入诊断浮层', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);
        router.gate('GET', 1).resolve(jsonResponse(spatialBody(CODE_A)));
        await openEditor(1);

        typeMessage('加一张沙发');
        chatSend().click();
        router.gate('MODIFY', 1).resolve(jsonResponse(modifyBody(CODE_A_NEW, [
            { code: 'location_world_modify_dropped', severity: 'warning', message: '已丢弃 1 条非布景语句' },
        ])));
        await vi.waitFor(() => expect(codeBox().value).toBe(CODE_A_NEW));
        expect(document.getElementById('lwe-warnings').textContent).toContain('已丢弃 1 条非布景语句');
    });

    it('重放跑不起来：回滚到改写前的代码并提示', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);
        router.gate('GET', 1).resolve(jsonResponse(spatialBody(CODE_A)));
        await openEditor(1);

        typeMessage('把房间改大');
        chatSend().click();
        router.gate('MODIFY', 1).resolve(jsonResponse(modifyBody(`${CODE_A}\nBAD`)));
        await vi.waitFor(() => expect(statusBox().textContent).toContain('无法执行'));

        expect(codeBox().value).toBe(CODE_A);
        expect(chatInput().disabled).toBe(false);
        expect(worldChangedEvents).toEqual([]);
    });

    it('未产生改动：代码框保持原样并提示', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);
        router.gate('GET', 1).resolve(jsonResponse(spatialBody(CODE_A)));
        await openEditor(1);

        typeMessage('今天天气不错');
        chatSend().click();
        router.gate('MODIFY', 1).resolve(jsonResponse(modifyBody(CODE_A)));
        await vi.waitFor(() => expect(statusBox().textContent).toContain('没有产生空间改动'));
        expect(codeBox().value).toBe(CODE_A);
    });

    it('接口失败：代码框不变，状态行给出原因', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);
        router.gate('GET', 1).resolve(jsonResponse(spatialBody(CODE_A)));
        await openEditor(1);

        typeMessage('加一张沙发');
        chatSend().click();
        router.gate('MODIFY', 1).resolve(jsonResponse({
            code: -1, error_code: 'modify_failed', message: '模型调用失败，请重试或手动修改世界代码',
        }, 502));
        await vi.waitFor(() => expect(statusBox().textContent).toContain('模型调用失败'));
        expect(codeBox().value).toBe(CODE_A);
        expect(chatInput().disabled).toBe(false);
    });

    it('空意见 / 无世界：不发请求', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);
        router.gate('GET', 1).resolve(jsonResponse(spatialBody(CODE_A)));
        await openEditor(1);

        typeMessage('   ');
        chatSend().click();
        await flushMicrotasks();
        expect(statusBox().textContent).toContain('请先输入修改意见');
        expect(router.called('/spatial/modify')).toBe(false);

        // 无世界：输入条禁用
        router.gate('GET', 2).resolve(jsonResponse(spatialBody('')));
        await openEditor(2);
        expect(chatInput().disabled).toBe(true);
        expect(chatSend().disabled).toBe(true);
    });

    it('只读模式：输入条整条隐藏', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);
        router.gate('GET', 1).resolve(jsonResponse(spatialBody(CODE_A)));
        await openEditor(1, { readonly: true });
        expect(chatBar().hidden).toBe(true);
    });

    it('会话切换：A 的改写晚到不得写 B 的代码框', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);

        router.gate('GET', 1).resolve(jsonResponse(spatialBody(CODE_A)));
        await openEditor(1);
        typeMessage('加一张沙发');
        chatSend().click();
        await vi.waitFor(() => expect(router.called('/api/locations/1/spatial/modify')).toBe(true));

        window.closeLocationWorldEditor();
        router.gate('GET', 2).resolve(jsonResponse(spatialBody(CODE_B)));
        await openEditor(2);
        expect(codeBox().value).toBe(CODE_B);

        // A 的改写晚到完成：B 的 UI 不得被触碰
        router.gate('MODIFY', 1).resolve(jsonResponse(modifyBody(CODE_A_NEW)));
        await flushMicrotasks();
        expect(codeBox().value).toBe(CODE_B);
        expect(statusBox().textContent).not.toContain('尚未保存');
        expect(chatInput().disabled).toBe(false);
        expect(worldChangedEvents).toEqual([]);
    });
});
