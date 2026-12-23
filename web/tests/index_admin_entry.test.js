// @vitest-environment jsdom
/**
 * 首页「管理后台」入口：全局管理员与分组管理员（大组和任意子组的管理员）都能看到。
 *
 * 分组管理员的 role 仍是 user，首页原先只认 role === 'admin'，登录后看不到按钮、
 * 只能手输网址。现在 /api/user/role 多带一个 is_group_admin，首页据此显示入口：
 * - 模板：按钮条件是 userRole === 'admin' || isGroupAdmin（按模板里的真实表达式求值）
 * - 赋值：fetchUserRole 把响应里的 is_group_admin 写进 isGroupAdmin（严格布尔）
 * - 清空：每一处清 userRole 的地方（登录失效、登出三分支、未登录、请求失败）都
 *   同步清掉，避免换账号登录后沿用上一个人的入口
 *
 * index_app.js 依赖大量全局对象，这里与 subscription_pay_guidance.test.js 相同：
 * 把方法源码切出来包成函数直接驱动。
 */
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8').replace(/\r\n/g, '\n');
const readJson = (relativePath) => JSON.parse(readSource(relativePath));

const appSource = readSource('web/js/index_app.js');
const htmlSource = readSource('web/index.html');
const TOKEN = 'secret-token';

/** 切出 index_app.js 里的一个方法（缩进 6 格的 options 成员），包成可执行函数 */
function loadMethod(name) {
    const match = new RegExp(`^      (?:async )?${name}\\([^)]*\\) \\{[\\s\\S]*?^      \\},?$`, 'm').exec(appSource);
    if (!match) throw new Error(`index_app.js 里找不到方法 ${name}`);
    // 方法定义不是表达式：放进对象字面量再取出来
    return new Function(`return { ${match[0].trim().replace(/,$/, '')} };`)()[name];
}

const roleResponse = (data) => ({ data: { code: 0, data: { id: 11, role: 'user', nickname: '甲', display_name: '甲', ...data } } });

function makeVm() {
    // 一个「已登录的分组管理员」：后续断言关注身份字段有没有被正确赋值 / 清空
    const vm = {
        authToken: TOKEN,
        cookieSession: false,
        userRole: 'user',
        isGroupAdmin: true,
        nickname: '甲',
        userPhone: '',
        userEmail: '',
        userId: '',
        inviteCode: '',
        computingPower: 1,
        extractFailedToken: vi.fn(() => TOKEN),
        clearLocalAuthInfo: vi.fn(),
    };
    for (const name of ['fetchUserRole', 'handleLogout', 'handleAuthError']) vm[name] = loadMethod(name);
    return vm;
}

let storage;

beforeEach(() => {
    // 本机 jsdom 的 localStorage 不可用，自带存储桩
    storage = {
        getItem: vi.fn((key) => (key === 'auth_token' ? TOKEN : null)),
        setItem: vi.fn(),
        removeItem: vi.fn(),
        clear: vi.fn(),
    };
    Object.defineProperty(window, 'localStorage', { configurable: true, value: storage });
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: storage });
});

afterEach(() => {
    vi.restoreAllMocks();
    delete globalThis.axios;
});

describe('首页模板：管理后台入口按钮的条件', () => {
    const anchor = htmlSource.match(/<a v-if="([^"]+)" href="\/admin"([^>]*)>([^<]*)<\/a>/);
    if (!anchor) throw new Error('index.html 里找不到指向 /admin 的入口按钮');

    it('按钮同时认全局管理员与分组管理员，链接到 /admin，文案键中英文都有', () => {
        expect(anchor[1]).toBe("userRole === 'admin' || isGroupAdmin");
        expect(anchor[3].trim()).toBe("{{ $t('admin_panel') }}");
        // 指向后台的链接只有这一个，且带条件：不存在绕过身份判断的第二个入口
        expect(htmlSource.match(/href="\/admin"/g)).toHaveLength(1);
        for (const locale of ['zh-CN', 'en']) {
            expect(readJson(`web/i18n/locales/${locale}/index.json`)).toHaveProperty('admin_panel');
        }
    });

    it('按模板里的真实表达式求值：只有普通用户看不到按钮', () => {
        const visible = new Function('userRole', 'isGroupAdmin', `return ${anchor[1]};`);
        expect(visible('admin', false)).toBe(true);   // 全局管理员
        expect(visible('user', true)).toBe(true);     // 分组管理员：角色仍是 user
        expect(visible('admin', true)).toBe(true);    // 全局兼分组管理员
        expect(visible('user', false)).toBe(false);   // 普通用户
        expect(visible('', false)).toBe(false);       // 身份未取到
    });
});

describe('index_app.js：isGroupAdmin 的声明、赋值与清空', () => {
    it('初始值与 userRole 并列声明为 false', () => {
        expect(appSource).toMatch(/^      userRole: '',\n      \/\/[^\n]*\n      isGroupAdmin: false,/m);
    });

    it('每一处清空 userRole 的地方都同步清空 isGroupAdmin（6 处）', () => {
        const resets = appSource.match(/this\.userRole = '';/g) || [];
        const synced = appSource.match(/this\.userRole = '';\n\s*this\.isGroupAdmin = false;/g) || [];
        expect(resets).toHaveLength(6);
        expect(synced).toHaveLength(6);
    });

    it('分组管理员：角色仍是 user，isGroupAdmin 为 true；凭据只走 Authorization 头', async () => {
        const vm = makeVm();
        const get = vi.fn(async () => roleResponse({ is_group_admin: true }));
        globalThis.axios = { get };

        await vm.fetchUserRole();

        expect(vm.userRole).toBe('user');
        expect(vm.isGroupAdmin).toBe(true);
        expect(vm.nickname).toBe('甲');
        expect(get).toHaveBeenCalledTimes(1);
        const [url, config] = get.mock.calls[0];
        expect(url).toBe('/api/user/role');
        expect(url).not.toContain(TOKEN);
        expect(config.headers.Authorization).toBe(`Bearer ${TOKEN}`);
    });

    it('全局管理员：role 为 admin、isGroupAdmin 如实为 false（入口由角色判定显示）', async () => {
        const vm = makeVm();
        globalThis.axios = { get: vi.fn(async () => roleResponse({ role: 'admin', is_group_admin: false })) };

        await vm.fetchUserRole();

        expect(vm.userRole).toBe('admin');
        expect(vm.isGroupAdmin).toBe(false);
    });

    it('接口没带标记、带 false、带字符串 "true" 或数字：都按 false 处理（严格布尔）', async () => {
        for (const value of [undefined, false, 'true', 1]) {
            const vm = makeVm();
            globalThis.axios = { get: vi.fn(async () => roleResponse({ is_group_admin: value })) };

            await vm.fetchUserRole();

            expect(vm.isGroupAdmin).toBe(false);
        }
    });

    it('未登录（无 token 也无 cookie 会话）：不发请求并清空两个身份字段', async () => {
        const vm = makeVm();
        vm.authToken = '';
        vm.cookieSession = false;
        const get = vi.fn();
        globalThis.axios = { get };

        await vm.fetchUserRole();

        expect(get).not.toHaveBeenCalled();
        expect(vm.userRole).toBe('');
        expect(vm.isGroupAdmin).toBe(false);
    });

    it('身份接口请求失败：清空，不残留上一次的身份', async () => {
        const vm = makeVm();
        globalThis.axios = { get: vi.fn(async () => { throw new Error('network error'); }) };
        vi.spyOn(console, 'error').mockImplementation(() => {});

        await vm.fetchUserRole();

        expect(vm.userRole).toBe('');
        expect(vm.isGroupAdmin).toBe(false);
    });

    it.each([
        ['后端登出成功', async () => ({ data: { success: true } })],
        ['后端登出失败', async () => ({ data: { success: false, message: 'boom' } })],
        ['登出请求抛错', async () => { throw new Error('network error'); }],
    ])('登出（%s）：isGroupAdmin 随登录态一起清空', async (_label, post) => {
        const vm = makeVm();
        globalThis.axios = { post: vi.fn(post) };
        vi.spyOn(console, 'error').mockImplementation(() => {});

        await vm.handleLogout();

        expect(vm.authToken).toBe('');
        expect(vm.userRole).toBe('');
        expect(vm.isGroupAdmin).toBe(false);
        expect(vm.isAdminMode).toBe(false);
    });

    it('登录失效（handleAuthError）：清空 isGroupAdmin', () => {
        const vm = makeVm();

        const handled = vm.handleAuthError({
            response: { status: 401, data: { error_code: 'invalid_auth_token' } },
        });

        expect(handled).toBe(true);
        expect(vm.userRole).toBe('');
        expect(vm.isGroupAdmin).toBe(false);
        expect(vm.clearLocalAuthInfo).toHaveBeenCalledTimes(1);
    });

    it('非登录失效的错误：不动身份', () => {
        const vm = makeVm();

        const handled = vm.handleAuthError({ response: { status: 500, data: {} } });

        expect(handled).toBe(false);
        expect(vm.isGroupAdmin).toBe(true);
        expect(vm.clearLocalAuthInfo).not.toHaveBeenCalled();
    });
});
