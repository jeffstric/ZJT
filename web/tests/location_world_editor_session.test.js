/**
 * 场景 3D 空间编辑器会话隔离测试（SESSION epoch）：
 * 「生成 A → 关闭 → 打开 B → A 的响应晚到」时，旧会话回调不得写 B 的
 * 代码框 / savedCode / 诊断 / 状态行 / root / RAF / busy / generating；
 * 缓存失效与 location-world-changed 通知显式携带请求捕获的 A locationId /
 * worldCode 照发（生成中允许关闭，服务端已落库），但不触碰 B 的 UI。
 *
 * 全部用 deferred Promise 精确控制响应顺序：
 * - A/B 空间 GET 乱序（B 先到，A 晚到不覆盖）；
 * - ensureEngine（loadThree）晚到：旧会话不得启动 RAF、不得发 GET；
 * - A 生成晚到：不写 B UI，缓存失效/事件携带 A 的 id 与代码；
 * - A/B 生成 finally 交错：A 的 finally 不得解 B 的 generating 锁；
 * - A 生成失败晚到：不得回写 B 的代码框与状态行；
 * - B 保存仍提交 B 的代码（PUT 用捕获的 locationId）。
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

// 编辑器内的动态 import（部署根路径，vitest.config.js 别名到 web/js/）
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
const CODE_A_GEN = "startScene('场景A生成');\nmakeStage('地面AG', 5, 5, 0, 0);";
const CODE_B_GEN = "startScene('场景B生成');\nmakeStage('地面BG', 7, 7, 0, 0);";

function deferred() {
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
    return { promise, resolve, reject };
}

function jsonResponse(body, status = 200) {
    return { ok: status >= 200 && status < 300, status, json: async () => body };
}

function spatialBody(code, referenceImage) {
    return {
        three_scene_code: code,
        three_scene_code_initial: code,
        diagnostics: [],
        reference_image: referenceImage,
    };
}

function generateBody(code) {
    return {
        code: 0,
        data: { three_scene_code: code, three_scene_code_initial: code },
        world_warnings: [],
        generated: { model: { name: 'vl-model' }, stage_count: 2 },
    };
}

/** fetch 路由：按 method+locationId 挂 deferred，测试侧精确控制响应顺序。 */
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
        // 能力位探测（商业门控）：生成流程前置调用，恒返回可用。
        if (text.includes('/api/edition')) {
            return Promise.resolve({ ok: true, json: async () => ({ data: {
                mode: 'enterprise', storyboard_spatial_generation: true } }) });
        }
        let match = text.match(/^\/api\/locations\/(\d+)\/spatial\/generate$/);
        if (match) return gateOf('POST', match[1]).promise;
        match = text.match(/^\/api\/locations\/(\d+)\/spatial$/);
        if (match) return gateOf(method === 'DELETE' ? 'DELETE' : 'GET', match[1]).promise;
        match = text.match(/^\/api\/locations\/(\d+)$/);
        if (match) return gateOf('PUT', match[1]).promise;
        return Promise.reject(new Error(`unexpected fetch: ${method} ${text}`));
    });
    const called = (fragment) => fetchMock.mock.calls.some((call) => String(call[0]).includes(fragment));
    return { fetchMock, gate: gateOf, called };
}

const codeBox = () => document.getElementById('lwe-code');
const statusBox = () => document.getElementById('lwe-status');
const generateBtn = () => document.getElementById('lwe-generate-btn');
const saveBtn = () => document.getElementById('lwe-save-btn');

/** flush 微任务链（stale 失败等无可观察事件的路径用） */
async function flushMicrotasks(times = 30) {
    for (let i = 0; i < times; i += 1) await Promise.resolve();
}

let worldChangedEvents = [];
let worldChangedListener = null;
let rafMock = null;

function openEditor(locationId, extra = {}) {
    return window.openLocationWorldEditor({
        locationId,
        locationName: `场景${locationId}`,
        authToken: 'tok',
        userId: 'user-1',
        ...extra,
    });
}

beforeEach(() => {
    mocks.loadThreeMock.mockReset().mockResolvedValue(mocks.fakeTHREE);
    mocks.replayWorldCodeMock.mockReset()
        .mockImplementation(() => ({ ctx: { anchors: {}, root: mocks.makeRoot(), replayErrors: [] } }));
    mocks.makeAnchorGizmoMock.mockReset().mockReturnValue(null);
    mocks.invalidateSpatialPreviewCacheMock.mockReset();
    mocks.invalidateWorldReplayCacheMock.mockReset();
    mocks.resetTopViewCacheMock.mockReset();
    rafMock = vi.fn(() => 1);
    vi.stubGlobal('requestAnimationFrame', rafMock);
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

describe('location world editor session epoch（A/B 会话隔离）', () => {
    it('A/B 空间 GET 乱序：B 先回来后 A 晚到不得覆盖 B 的代码框与状态', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);

        const openA = openEditor(1);
        await vi.waitFor(() => expect(router.called('/api/locations/1/spatial')).toBe(true));
        window.closeLocationWorldEditor();
        const openB = openEditor(2);
        await vi.waitFor(() => expect(router.called('/api/locations/2/spatial')).toBe(true));

        // B 的 GET 先回来：正常回填
        router.gate('GET', 2).resolve(jsonResponse(spatialBody(CODE_B, '/u/b.png')));
        await openB;
        expect(codeBox().value).toBe(CODE_B);

        // A 的 GET 晚到：不得写 B 的代码框 / 状态行
        router.gate('GET', 1).resolve(jsonResponse(spatialBody(CODE_A, '/u/a.png')));
        await openA;
        expect(codeBox().value).toBe(CODE_B);
        expect(statusBox().textContent).not.toContain('场景A');
        expect(statusBox().textContent).not.toContain('失败');
    });

    it('ensureEngine 晚到：旧会话不得启动 RAF，也不得再发空间 GET', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);
        const engineA = deferred();
        mocks.loadThreeMock.mockImplementationOnce(() => engineA.promise);

        const openA = openEditor(1);
        // 先让 A 确定地挂在 loadThree 上（并发动态 import 的解析顺序不保证
        // FIFO，不 flush 的话 once 实现可能被 B 的消费掉）
        await flushMicrotasks();
        expect(mocks.loadThreeMock).toHaveBeenCalledTimes(1);
        // A 卡在 ensureEngine；此时关闭并打开 B（第二次 loadThree 走默认立即解析）
        window.closeLocationWorldEditor();
        const openB = openEditor(2);
        router.gate('GET', 2).resolve(jsonResponse(spatialBody(CODE_B, '')));
        await openB;
        expect(rafMock).toHaveBeenCalledTimes(1); // 只有 B 启动了渲染循环
        expect(router.called('/api/locations/1/')).toBe(false);

        // A 的引擎晚到：不得再启动 RAF，也不得发 A 的 GET
        engineA.resolve(mocks.fakeTHREE);
        await openA;
        expect(rafMock).toHaveBeenCalledTimes(1);
        expect(router.called('/api/locations/1/')).toBe(false);
        expect(codeBox().value).toBe(CODE_B);
    });

    it('A 生成晚到：不写 B 的 UI，缓存失效与 location-world-changed 携带 A 的 id/代码', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);

        // A：空世界 + 有默认图 → 点「生成 3D 空间」
        router.gate('GET', 1).resolve(jsonResponse(spatialBody('', '/u/a.png')));
        await openEditor(1);
        generateBtn().click();
        await vi.waitFor(() => expect(router.called('/api/locations/1/spatial/generate')).toBe(true));

        // 生成中允许关闭；打开 B（已有世界）
        window.closeLocationWorldEditor();
        router.gate('GET', 2).resolve(jsonResponse(spatialBody(CODE_B, '/u/b.png')));
        await openEditor(2);
        expect(codeBox().value).toBe(CODE_B);

        // A 的生成晚到完成
        router.gate('POST', 1).resolve(jsonResponse(generateBody(CODE_A_GEN)));
        await vi.waitFor(() => {
            expect(worldChangedEvents.some((e) => e.action === 'generated')).toBe(true);
        });

        // 缓存失效与通知显式携带捕获的 A locationId / worldCode
        expect(mocks.invalidateWorldReplayCacheMock).toHaveBeenCalledWith(1);
        const event = worldChangedEvents.find((e) => e.action === 'generated');
        expect(event.locationId).toBe(1);
        expect(event.hasWorld).toBe(true);
        expect(event.worldCode).toBe(CODE_A_GEN);

        // B 的 UI 未被 A 触碰：代码框仍是 B，状态行没有 A 的生成成功文案，B 不 busy
        expect(codeBox().value).toBe(CODE_B);
        expect(statusBox().textContent).not.toContain('已根据默认图生成');
        expect(saveBtn().disabled).toBe(false);
    });

    it('A/B 生成 finally 交错：A 晚到的 finally 不得解 B 的 generating 锁', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);

        // A 空世界有默认图 → 生成（POST A 挂起）
        router.gate('GET', 1).resolve(jsonResponse(spatialBody('', '/u/a.png')));
        await openEditor(1);
        generateBtn().click();
        await vi.waitFor(() => expect(router.called('/api/locations/1/spatial/generate')).toBe(true));

        // B 空世界有默认图 → 生成（POST B 挂起）
        window.closeLocationWorldEditor();
        router.gate('GET', 2).resolve(jsonResponse(spatialBody('', '/u/b.png')));
        await openEditor(2);
        generateBtn().click();
        await vi.waitFor(() => expect(router.called('/api/locations/2/spatial/generate')).toBe(true));
        expect(generateBtn().textContent).toContain('生成中');

        // A 的生成晚到完成：B 仍在生成中，按钮不得被 A 的 finally 解锁
        router.gate('POST', 1).resolve(jsonResponse(generateBody(CODE_A_GEN)));
        await vi.waitFor(() => {
            expect(worldChangedEvents.some((e) => e.action === 'generated' && e.locationId === 1)).toBe(true);
        });
        expect(generateBtn().textContent).toContain('生成中');
        expect(generateBtn().disabled).toBe(true);
        expect(codeBox().value).toBe(''); // A 的世界没有写进 B 的代码框

        // B 完成：正常回填并恢复按钮
        router.gate('POST', 2).resolve(jsonResponse(generateBody(CODE_B_GEN)));
        await vi.waitFor(() => expect(codeBox().value).toBe(CODE_B_GEN));
        expect(generateBtn().textContent).toContain('重新生成');
        expect(generateBtn().disabled).toBe(false);
    });

    it('A 生成失败晚到：不得回写 B 的代码框（含未保存修改）与状态行', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);

        router.gate('GET', 1).resolve(jsonResponse(spatialBody('', '/u/a.png')));
        await openEditor(1);
        generateBtn().click();
        await vi.waitFor(() => expect(router.called('/api/locations/1/spatial/generate')).toBe(true));

        // B：有世界，且用户在代码框里有未保存修改
        window.closeLocationWorldEditor();
        router.gate('GET', 2).resolve(jsonResponse(spatialBody(CODE_B, '/u/b.png')));
        await openEditor(2);
        const edited = `${CODE_B}\nmakeProp('水杯B', 0.1, 0.5, {hold: false});`;
        codeBox().value = edited;
        codeBox().dispatchEvent(new Event('input', { bubbles: true }));

        // A 的生成晚到失败：不得把代码框回写成 savedCode，不得写失败状态
        router.gate('POST', 1).reject(new Error('network down'));
        await flushMicrotasks();
        expect(codeBox().value).toBe(edited);
        expect(statusBox().textContent).not.toContain('生成失败');
        expect(worldChangedEvents.some((e) => e.locationId === 1)).toBe(false);
        // B 的会话状态未被 A 的 finally 触碰：保存仍可用
        expect(saveBtn().disabled).toBe(false);
    });

    it('B 保存仍提交 B 的代码：PUT 用捕获的 locationId，响应回填 B 的编辑器', async () => {
        const router = setupFetchRouter();
        vi.stubGlobal('fetch', router.fetchMock);

        router.gate('GET', 2).resolve(jsonResponse(spatialBody(CODE_B, '/u/b.png')));
        await openEditor(2);
        const edited = `${CODE_B}\nmakeProp('台灯B', 0.2, 0.6, {hold: false});`;
        codeBox().value = edited;
        codeBox().dispatchEvent(new Event('input', { bubbles: true }));

        saveBtn().click();
        await vi.waitFor(() => expect(router.called('/api/locations/2')).toBe(true));
        const putCall = router.fetchMock.mock.calls.find((call) => call[1] && call[1].method === 'PUT');
        expect(putCall[0]).toBe('/api/locations/2');
        expect(putCall[1].body.get('three_scene_code')).toBe(edited);

        router.gate('PUT', 2).resolve(jsonResponse({
            code: 0,
            data: { three_scene_code: edited, three_scene_code_initial: CODE_B },
            world_warnings: [],
        }));
        await vi.waitFor(() => expect(statusBox().textContent).toContain('已保存'));
        expect(codeBox().value).toBe(edited);
        const event = worldChangedEvents.find((e) => e.action === 'saved');
        expect(event.locationId).toBe(2);
        expect(event.worldCode).toBe(edited);
        expect(mocks.invalidateWorldReplayCacheMock).toHaveBeenCalledWith(2);
    });
});
