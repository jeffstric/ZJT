/**
 * 场景 3D 空间编辑器纯逻辑测试（location_3d_space_design.md §5.2 / §4.5 / §4.6）：
 * 鉴权头构造（"Bearer undefined" 回归）、接口错误信息提取、setAnchor 行序列化
 * 与锚点改动写回、世界代码概览、诊断项归一化、按默认图生成的按钮状态与请求。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
// 副作用加载 IIFE：挂 window.__lweInternals 测试钩子
import '../js/storyboard/location_world_editor.js';

const {
    buildAuthHeaders,
    cleanText,
    formatSetAnchorLine,
    generateButtonState,
    initialOrbitTheta,
    normalizeCodeText,
    normalizeDiagnostics,
    responseErrorMessage,
    rewriteAnchorLines,
    summarizeWorldCode,
    buildDeleteConfirmation,
} = window.__lweInternals;

describe('initialOrbitTheta（编辑器初始视角从 0° 照片机位一侧看进房间）', () => {
    it('相机在 -Z 端（照片拍摄点在近端）：theta≈π，从照片侧看向房间', () => {
        // 305室内真机数据：default 锚点 eye=(0.2,-2.7)，房间中心≈(0,0)
        const theta = initialOrbitTheta({ x: 0.2, z: -2.7 }, { x: 0, z: 0 });
        expect(theta).toBeCloseTo(Math.atan2(0.2, -2.7), 5);
        expect(Math.abs(theta)).toBeGreaterThan(Math.PI / 2);
    });

    it('相机在 +Z 端（如 305门前锚点 (0.58,1.48)）：theta≈0，同样从照片侧看', () => {
        const theta = initialOrbitTheta({ x: 0.58, z: 1.48 }, { x: 0.6, z: 0 });
        expect(theta).toBeCloseTo(Math.atan2(-0.02, 1.48), 5);
        expect(Math.abs(theta)).toBeLessThan(Math.PI / 2);
    });

    it('无锚点 / 锚点退化时回退固定值 0.6（旧行为）', () => {
        expect(initialOrbitTheta(null, { x: 0, z: 0 })).toBe(0.6);
        expect(initialOrbitTheta(undefined, { x: 0, z: 0 })).toBe(0.6);
        expect(initialOrbitTheta({ x: 0, z: 0 }, { x: 0, z: 0 })).toBe(0.6);
        expect(initialOrbitTheta({ x: 'a', z: 1 }, { x: 0, z: 0 })).toBe(0.6);
    });
});

afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

describe('location world editor newline normalization', () => {
    it('turns CRLF / CR into LF so stored code compares equal to the textarea', () => {
        // 浏览器 FormData 发文本字段时换行被统一成 CRLF；textarea 读出恒为 LF
        const stored = "startScene('x');\r\nmakeStage('地面', 1, 1, 0, 0);\rmakeProp('p');";
        expect(normalizeCodeText(stored)).toBe("startScene('x');\nmakeStage('地面', 1, 1, 0, 0);\nmakeProp('p');");
        expect(normalizeCodeText(stored)).toBe(normalizeCodeText(stored.replace(/[\r\n]+/g, '\n')));
    });

    it('treats null / undefined as empty text', () => {
        expect(normalizeCodeText(null)).toBe('');
        expect(normalizeCodeText(undefined)).toBe('');
        expect(normalizeCodeText(7)).toBe('7');
    });
});

describe('location world editor auth headers', () => {
    it('passes explicit token and user id through', () => {
        expect(buildAuthHeaders({ token: 'tok-123', userId: 7 })).toEqual({
            Authorization: 'Bearer tok-123',
            'X-User-Id': '7',
        });
    });

    it('never sends "Bearer undefined" when the globals are missing (入口失效回归)', () => {
        // script_writer.js 的 AUTH_TOKEN / USER_ID 是顶层 const，不挂 window——
        // 读 window.AUTH_TOKEN 得到 undefined，旧实现拼出 "Bearer undefined" → 422
        const headers = buildAuthHeaders({
            token: window.AUTH_TOKEN,
            userId: window.USER_ID,
        });
        expect(headers.Authorization).toBeUndefined();
        expect(headers['X-User-Id']).toBeUndefined();
        expect(JSON.stringify(headers)).not.toContain('undefined');
    });

    it('omits Authorization when there is no token so cookie translation takes over', () => {
        expect(buildAuthHeaders({ token: '', userId: 1 })).toEqual({ 'X-User-Id': '1' });
        expect(buildAuthHeaders(null)).toEqual({});
    });

    it('normalizes the Bearer prefix without doubling it', () => {
        expect(buildAuthHeaders({ token: 'Bearer abc' }).Authorization).toBe('Bearer abc');
        expect(buildAuthHeaders({ token: 'bearer abc' }).Authorization).toBe('bearer abc');
        expect(buildAuthHeaders({ token: '  abc  ' }).Authorization).toBe('Bearer abc');
    });

    it('treats the literals "undefined"/"null" as absent', () => {
        expect(cleanText(undefined)).toBe('');
        expect(cleanText(null)).toBe('');
        expect(cleanText('undefined')).toBe('');
        expect(cleanText(' null ')).toBe('');
        expect(buildAuthHeaders({ token: 'undefined', userId: 'null' })).toEqual({});
        expect(cleanText(0)).toBe('0');
    });
});

describe('location world editor error message', () => {
    it('prefers the API message field', () => {
        expect(responseErrorMessage({ code: -1, message: '场景不存在' }, 404)).toBe('场景不存在');
    });

    it('flattens FastAPI 422 detail lists', () => {
        const message = responseErrorMessage({
            detail: [{ loc: ['header', 'x-user-id'], msg: 'value is not a valid integer' }],
        }, 422);
        expect(message).toBe('header.x-user-id: value is not a valid integer');
    });

    it('falls back to the HTTP status when the body carries nothing readable', () => {
        expect(responseErrorMessage({ detail: 'Forbidden' }, 403)).toBe('Forbidden');
        expect(responseErrorMessage({ error: 'boom' }, 400)).toBe('boom');
        expect(responseErrorMessage(null, 502)).toBe('HTTP 502');
        expect(responseErrorMessage({ detail: [] }, 500)).toBe('HTTP 500');
    });
});

describe('location world editor anchor serialization', () => {
    const anchor = {
        eye: { x: -2, y: 1.55, z: 1.5 },
        target: { x: 0, y: 1, z: 0 },
        fov: 45,
    };

    it('formats setAnchor line with fixed decimals', () => {
        const line = formatSetAnchorLine('default', anchor);
        expect(line).toBe("setAnchor('default', -2.000, 1.550, 1.500, 0.000, 1.000, 0.000, 45.0);");
    });

    it('rewrites anchor lines replacing old ones (拖拽改位写回代码真源)', () => {
        const worldCode = [
            "startScene('更衣室');",
            "makeStage('地板', 6, 4, 0, 0, {h: 0.1});",
            "setAnchor('default', 0, 1.55, 4, 0, 1, 0, 45);",
            "setAnchor('opposite', 0, 1.55, -4, 0, 1.55, 0, 45);",
        ].join('\n');
        const moved = {
            default: { eye: { x: -1.8, y: 1.55, z: 3.6 }, target: { x: 0, y: 1, z: 0 }, fov: 45 },
            opposite: { eye: { x: 1.8, y: 1.55, z: -3.6 }, target: { x: 0, y: 1.55, z: 0 }, fov: 45 },
        };
        const out = rewriteAnchorLines(worldCode, moved);
        // 旧 setAnchor 行被剥掉（拖改后不残留双份）
        expect(out.match(/setAnchor\(/g).length).toBe(2);
        expect(out).toContain("startScene('更衣室');");
        expect(out).toContain("setAnchor('default', -1.800, 1.550, 3.600, 0.000, 1.000, 0.000, 45.0);");
        // 布景行顺序保持
        expect(out.indexOf('makeStage')).toBeGreaterThan(out.indexOf('startScene'));
        expect(out.indexOf("setAnchor('default'")).toBeGreaterThan(out.indexOf('makeStage'));
    });

    it('keeps world unchanged when anchors missing (缺失锚点 fail-open)', () => {
        const worldCode = "startScene('空房');\nmakeStage('地板', 4, 4, 0, 0, {h: 0.1});";
        expect(rewriteAnchorLines(worldCode, { default: null, opposite: null })).toBe(worldCode);
    });

    it('keeps anchor target fixed when only the eye moves (拖拽只改机位站位)', () => {
        const moved = rewriteAnchorLines("startScene('x');", {
            default: { eye: { x: 0.2, y: 1.6, z: -2.6 }, target: { x: 0.6, y: 1.3, z: 2.5 }, fov: 45 },
        });
        expect(moved).toContain('0.200, 1.600, -2.600, 0.600, 1.300, 2.500');
    });
});

describe('location world editor world summary', () => {
    const world = [
        "startScene('保安更衣室');",
        "makeStage('地面', 4.2, 6.0, 0, 0, {h: 0.06});",
        "makeStage('左墙', 0.2, 6.2, -2.1, 0, {h: 2.9});",
        "makeProp('水杯', 0.1, 0.5, {hold: false});",
        "// makeStage('注释里的不算', 1, 1, 0, 0);",
        "setAnchor('default', 0.2, 1.6, -2.6, 0.6, 1.3, 2.5, 45.0);",
        'setAnchor("opposite", 0.6, 1.6, 2.6, 0.2, 1.6, -2.6, 45.0);',
    ].join('\n');

    it('counts stage/props and collects anchor names, skipping comment lines', () => {
        expect(summarizeWorldCode(world)).toEqual({
            hasWorld: true,
            stageCount: 2,
            propCount: 1,
            anchorNames: ['default', 'opposite'],
        });
    });

    it('reports an empty world for blank / null / whitespace code', () => {
        for (const code of [null, undefined, '', '   \n ']) {
            expect(summarizeWorldCode(code).hasWorld).toBe(false);
        }
        expect(summarizeWorldCode(null).stageCount).toBe(0);
    });

    it('does not count similarly named calls', () => {
        const summary = summarizeWorldCode("remakeStage('a', 1, 1, 0, 0);\nmy_makeProp('b');");
        expect(summary.stageCount).toBe(0);
        expect(summary.propCount).toBe(0);
    });
});

describe('location world editor diagnostics', () => {
    it('drops junk entries and defaults unknown severity to warning', () => {
        const out = normalizeDiagnostics([
            { code: 'entrance_missing', severity: 'warning', message: ' 封闭房间没有门 ' },
            { code: 'x', severity: 'error', message: 'err' },
            { code: 'weird', severity: 'fatal', message: '未知级别按 warning' },
            { code: 'no-message' },
            null,
            'text',
            { message: 123 },
        ]);
        expect(out).toEqual([
            { code: 'entrance_missing', severity: 'warning', message: '封闭房间没有门' },
            { code: 'x', severity: 'error', message: 'err' },
            { code: 'weird', severity: 'warning', message: '未知级别按 warning' },
        ]);
    });

    it('keeps info severity so notes are not shown as warnings', () => {
        // 入口候选 / 锚点来源是 info：之前被降级成 warning，渲染成黄色告警
        const out = normalizeDiagnostics([
            { code: 'entrance_candidates', severity: 'info', message: '检测到 1 个入口候选' },
            { code: 'location_world_generated', severity: 'info', message: '已生成' },
        ]);
        expect(out.map((item) => item.severity)).toEqual(['info', 'info']);
    });

    it('treats non-list input as no diagnostics', () => {
        expect(normalizeDiagnostics(undefined)).toEqual([]);
        expect(normalizeDiagnostics({ message: 'x' })).toEqual([]);
    });
});

describe('location world editor generate button', () => {
    it('is the primary action when the scene has a default image but no 3D space', () => {
        expect(generateButtonState({ hasWorld: false, referenceImage: '/upload/a.png', busy: false }))
            .toEqual({ text: 'generate', disabled: false });
    });

    it('switches to regenerate once a world exists', () => {
        expect(generateButtonState({ hasWorld: true, referenceImage: '/upload/a.png', busy: false }))
            .toEqual({ text: 'regenerate', disabled: false });
    });

    it('is disabled without a default image (needs an image to generate from)', () => {
        expect(generateButtonState({ hasWorld: false, referenceImage: '', busy: false }))
            .toEqual({ text: 'generate', disabled: true });
        expect(generateButtonState({ hasWorld: true, referenceImage: '', busy: false }))
            .toEqual({ text: 'regenerate', disabled: true });
    });

    it('shows the generating label and stays disabled while busy', () => {
        expect(generateButtonState({ hasWorld: false, referenceImage: '/upload/a.png', generating: true }))
            .toEqual({ text: 'generating', disabled: true });
        expect(generateButtonState({ hasWorld: false, referenceImage: '/upload/a.png', busy: true }).disabled)
            .toBe(true);
    });
});

describe('location world editor generate request', () => {
    const json = (body, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => body });

    it('posts to the generate endpoint with auth headers and returns the persisted world', async () => {
        const world = "startScene('保安更衣室');\r\nmakeStage('地面', 4.2, 6, 0, 0);\r\nsetAnchor('default', 0, 1.6, -2.6, 0, 1.3, 2.5, 45);";
        const fetchMock = vi.fn(async () => json({
            code: 0,
            data: { three_scene_code: world, three_scene_code_initial: world },
            world_warnings: [{ code: 'location_world_generated', severity: 'info', message: '已生成' }],
            generated: { model: { name: 'deepseek-v4-flash' }, attempts: 1, stage_count: 4 },
        }));
        vi.stubGlobal('fetch', fetchMock);
        const result = await window.LocationWorldEditor.generate({
            locationId: 10, authToken: 'tok', userId: 1, overwrite: true,
        });
        expect(fetchMock).toHaveBeenCalledTimes(1);
        const [url, init] = fetchMock.mock.calls[0];
        expect(url).toBe('/api/locations/10/spatial/generate');
        expect(init.method).toBe('POST');
        expect(init.headers.Authorization).toBe('Bearer tok');
        expect(init.headers['X-User-Id']).toBe('1');
        expect(init.headers['Content-Type']).toBe('application/json');
        expect(JSON.parse(init.body)).toEqual({ overwrite: true });
        // 换行归一化（与保存/读取同一口径）
        expect(result.worldCode).toBe("startScene('保安更衣室');\nmakeStage('地面', 4.2, 6, 0, 0);\nsetAnchor('default', 0, 1.6, -2.6, 0, 1.3, 2.5, 45);");
        expect(result.initialCode).toBe(result.worldCode);
        expect(result.generated.model.name).toBe('deepseek-v4-flash');
        expect(result.diagnostics).toHaveLength(1);
    });

    it('only claims overwrite when explicitly asked', async () => {
        const fetchMock = vi.fn(async () => json({ code: 0, data: { three_scene_code: "startScene('x');" }, generated: {} }));
        vi.stubGlobal('fetch', fetchMock);
        await window.LocationWorldEditor.generate({ locationId: 10, authToken: 'tok', userId: 1 });
        expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ overwrite: false });
    });

    it('surfaces the server error_code so the UI can ask for overwrite confirmation', async () => {
        vi.stubGlobal('fetch', vi.fn(async () => json(
            { code: -1, error_code: 'world_exists', message: '场景已有 3D 空间；覆盖重新生成请传 overwrite=true' }, 409)));
        await expect(window.LocationWorldEditor.generate({ locationId: 10, authToken: 'tok', userId: 1 }))
            .rejects.toMatchObject({ code: 'world_exists', status: 409, message: '场景已有 3D 空间；覆盖重新生成请传 overwrite=true' });
    });

    it('maps server-side failure codes (no image / timeout / invalid output) to readable errors', async () => {
        const cases = [
            [{ code: -1, error_code: 'no_reference_image', message: '场景没有默认图' }, 400, 'no_reference_image', '场景没有默认图'],
            [{ code: -1, error_code: 'generate_timeout', message: '生成 3D 空间超时，请稍后重试' }, 504, 'generate_timeout', '生成 3D 空间超时，请稍后重试'],
            [{ code: -1, error_code: 'invalid_output', message: '模型输出不构成有效的 3D 空间' }, 502, 'invalid_output', '模型输出不构成有效的 3D 空间'],
            [null, 502, 'http_502', 'HTTP 502'],
        ];
        for (const [body, status, code, message] of cases) {
            vi.stubGlobal('fetch', vi.fn(async () => json(body, status)));
            await expect(window.LocationWorldEditor.generate({ locationId: 10, authToken: 'tok', userId: 1 }))
                .rejects.toMatchObject({ code, status, message });
        }
    });

    it('never sends "Bearer undefined" when no token is given', async () => {
        const fetchMock = vi.fn(async () => json({ code: 0, data: { three_scene_code: "startScene('x');" }, generated: {} }));
        vi.stubGlobal('fetch', fetchMock);
        await window.LocationWorldEditor.generate({ locationId: 10 });
        expect(fetchMock.mock.calls[0][1].headers.Authorization).toBeUndefined();
        expect(JSON.stringify(fetchMock.mock.calls[0][1].headers)).not.toContain('undefined');
    });
});

describe('buildDeleteConfirmation（对话删除统一二次确认）', () => {
    it('普通物件删除也返回确认信息', () => {
        const info = buildDeleteConfirmation(
            [{ action: 'delete', target: '行道树', name: '行道树' }],
            [{ name: '行道树', related: [] }],
        );
        expect(info).toBeTruthy();
        expect(info.text).toContain('行道树');
        expect(info.yesLabel).toBeTruthy();
    });

    it('找不到任何可删除对象时不弹确认（后续会提示未找到）', () => {
        const info = buildDeleteConfirmation(
            [{ action: 'delete', target: '不存在的对象' }],
            [],
        );
        expect(info).toBeNull();
    });

    it('桌椅删除确认列出会保留的关联椅子', () => {
        const info = buildDeleteConfirmation(
            [{ action: 'delete', target: '黑色折叠桌', name: '黑色折叠桌' }],
            [{
                name: '黑色折叠桌',
                related: [
                    { target: '折叠椅左', name: '折叠椅左' },
                    { target: '折叠椅右', name: '折叠椅右' },
                ],
            }],
        );
        expect(info.text).toContain('黑色折叠桌');
        expect(info.text).toContain('折叠椅左');
        expect(info.text).toContain('折叠椅右');
    });
});
