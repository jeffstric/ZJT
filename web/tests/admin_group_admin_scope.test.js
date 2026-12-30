// @vitest-environment jsdom
/**
 * 管理后台「仅分组管理员」受限模式的行为回归。
 *
 * 关注点是「收紧只作用于分组管理员」：
 * - 全局管理员：/api/admin/me → 仪表盘 → 各加载器 → 两个定时器，与引入 /me 之前一致
 * - 仅分组管理员：只请求 /api/admin/me、分组列表与范围内成员列表（「用户管理」
 *   模块的成员页签），不碰任何全局接口；许可证轮询必须被守卫拦下
 *   （它遇到 403 会触发 handleAuthError 直接跳回首页）
 * - 401/403/5xx 的提示与跳转沿用原有分支，只是前移到了 /me 这一步
 *
 * 做法与 admin_implementation_drag_sort.test.js 相同：用假的 Vue.createApp 截获
 * AdminApp 选项，把 data/computed/methods 绑到普通对象上直接驱动。分组 mixin
 * 加载真实文件，这样「到底发了哪些请求」可以逐条断言。
 */
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8').replace(/\r\n/g, '\n');
const readJson = (relativePath) => JSON.parse(readSource(relativePath));

const ME_URL = '/api/admin/me';
const DASHBOARD_URL = '/api/admin/dashboard';
const GROUPS_URL = '/api/admin/user-groups';
const MEMBERS_URL = '/api/admin/members';
const LICENSE_URL = '/api/admin/commercial-license/status';
const TOKEN = 'secret-token';

const GLOBAL_ADMIN = { user_id: 1, is_global_admin: true, is_group_admin: false, scope_group_id: null, scope_group_name: null };
const GROUP_ADMIN = { user_id: 11, is_global_admin: false, is_group_admin: true, scope_group_id: 2, scope_group_name: 'A1' };

const DASHBOARD = {
    total_users: 10,
    active_users: 3,
    max_active_users: 8,
    active_workflows_3d: 2,
    is_community_edition: false,
    enterprise: { package: 'enterprise' },
    features: {
        runninghub_key_pool: true,
        commission: true,
        vendor_auto_switch: true,
        user_modules: true,
        branding: true,
    },
};

const GROUP_ROWS = [
    { id: 2, parent_id: 1, name: 'A1', depth: 0, has_children: true, member_count: 2, total_member_count: 4, group_admins: [] },
    { id: 3, parent_id: 2, name: 'A1a', depth: 1, has_children: false, member_count: 2, total_member_count: 2, group_admins: [] },
];

const MEMBER_ROWS = [
    { user_id: 11, phone: '139****0000', email: null, nickname: '分组管理员', remark: '', display_name: '分组管理员', created_at: '2026-12-01T10:00:00', group_id: 2, group_name: 'A1', is_group_admin: true, is_global_admin: false, can_manage_admins: false },
    { user_id: 20, phone: '138****0000', email: null, nickname: '成员甲', remark: '', display_name: '成员甲', created_at: '2026-12-02T10:00:00', group_id: 3, group_name: 'A1a', is_group_admin: false, is_global_admin: false, can_manage_admins: true },
];
const MEMBER_PAGE = { scope_group_id: 2, total: MEMBER_ROWS.length, page: 1, page_size: 20, members: MEMBER_ROWS };

const respond = (data) => ({ respond: { data: { code: 0, data } } });
const fail = (status, detail = '') => {
    const error = new Error(detail || `HTTP ${status}`);
    error.response = { status, data: { detail } };
    return { fail: error };
};

/** 按 URL 应答的 axios 桩；代码发出任何未登记的请求都会让断言失败 */
function installAxios(responses) {
    const calls = [];
    const get = vi.fn(async (url) => {
        calls.push(url);
        const entry = responses[url];
        if (!entry) throw new Error(`测试未预期地发出了请求: GET ${url}`);
        if ('fail' in entry) throw entry.fail;
        return entry.respond;
    });
    const axios = { get, post: vi.fn(), put: vi.fn(), delete: vi.fn() };
    window.axios = axios;
    globalThis.axios = axios;
    return { ...axios, calls };
}

let appOptions;
let groupMixin;
let membersMixin;

beforeAll(() => {
    window.eval(readSource('web/js/admin/user_group_tree.js'));
    // 与 admin.html 的脚本顺序一致：成员页签复用分组 mixin 暴露的请求工具
    window.eval(readSource('web/js/admin/user_groups.js'));
    groupMixin = window.UserGroupsAdminMixin;
    window.eval(readSource('web/js/admin/user_members.js'));
    membersMixin = window.UserMembersAdminMixin;
    window.UserModulesAdminMixin = undefined;
    window.ReportsAdminMixin = undefined;
    window.Vue = {
        createApp(options) {
            appOptions = options;
            return { mount: vi.fn() };
        },
    };
    window.eval(readSource('web/js/admin.js'));
    if (!appOptions) throw new Error('AdminApp 未通过 Vue.createApp 注册');
});

let locationDescriptor;

beforeEach(() => {
    vi.useFakeTimers();
    const storage = {
        getItem: vi.fn((key) => ({ auth_token: TOKEN, phone: '13800000000' }[key] ?? null)),
        setItem: vi.fn(),
        removeItem: vi.fn(),
        clear: vi.fn(),
    };
    Object.defineProperty(window, 'localStorage', { configurable: true, value: storage });
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: storage });
    locationDescriptor = Object.getOwnPropertyDescriptor(window, 'location');
    Object.defineProperty(window, 'location', {
        configurable: true,
        writable: true,
        value: { href: 'http://localhost/admin' },
    });
});

afterEach(() => {
    if (locationDescriptor) Object.defineProperty(window, 'location', locationDescriptor);
    else delete window.location;
    vi.useRealTimers();
});

/** 只有全局管理员才会走到的加载器：换成 spy，用来断言「触发 / 没触发」 */
const GLOBAL_LOADERS = [
    'loadUsers', 'loadModelAnalysis', 'loadDailyPowerStats', 'loadQueueBacklog', 'startQueueBacklogPoll',
    'checkQuickConfigParam', 'pollLicenseStatus', 'loadDashboard', 'loadLicenseStatus',
    'applyEnterpriseStatus', 'applyBrandingAvailability',
];

function makeAdmin() {
    const vm = Object.assign(appOptions.data(), groupMixin.data(), membersMixin.data());
    const methods = Object.assign({}, groupMixin.methods, membersMixin.methods, appOptions.methods);
    for (const [name, method] of Object.entries(methods)) {
        vm[name] = method.bind(vm);
    }
    const computed = Object.assign({}, groupMixin.computed, membersMixin.computed, appOptions.computed);
    for (const [name, getter] of Object.entries(computed)) {
        Object.defineProperty(vm, name, { get: () => getter.call(vm), configurable: true });
    }
    vm.t = (key) => key;
    vm.showToast = vi.fn();
    const spies = {};
    for (const name of GLOBAL_LOADERS) {
        spies[name] = vi.fn();
        vm[name] = spies[name];
    }
    return { vm, spies };
}

const noGlobalLoaderRan = (spies) => Object.values(spies).every((spy) => spy.mock.calls.length === 0);
const flush = () => vi.advanceTimersByTimeAsync(0);

describe('后台身份识别：先调 /api/admin/me 再决定加载什么', () => {
    // 失败分支里真实代码会 console.error 记录，属于预期输出，测试中静音
    const silenceConsoleError = () => vi.spyOn(console, 'error').mockImplementation(() => {});

    it('根应用确实挂上了分组与成员页签两个 mixin（后面的用例是手工合并 mixin 的，这里单独把关接线）', () => {
        // UserModules / Reports 两个 mixin 在本文件里被置空，剩下的应当恰好是分组相关的两个
        expect(appOptions.mixins).toEqual([groupMixin, membersMixin]);
        // 成员页签依赖分组 mixin 暴露的请求工具，注册顺序上排在后面
        expect(window.UserGroupsAdminShared).toEqual({
            API_ROOT: '/api/admin',
            unwrapData: expect.any(Function),
            apiError: expect.any(Function),
        });
    });

    it('全局管理员：仍按原流程请求仪表盘并触发各加载器', async () => {
        const { vm, spies } = makeAdmin();
        const axios = installAxios({ [ME_URL]: respond(GLOBAL_ADMIN), [DASHBOARD_URL]: respond(DASHBOARD) });

        await vm.initAuth();

        // 顺序固定：先确认身份，再加载仪表盘
        expect(axios.calls).toEqual([ME_URL, DASHBOARD_URL]);
        expect(vm.groupAdminOnly).toBe(false);
        expect(vm.adminMe).toEqual(GLOBAL_ADMIN);
        expect(vm.adminUser).toEqual({ phone: '13800000000' });
        expect(vm.dashboard).toMatchObject({
            totalUsers: 10,
            activeUsers: 3,
            maxActiveUsers: 8,
            activeWorkflows3d: 2,
            loading: false,
        });
        expect(vm.isCommunityEdition).toBe(false);
        expect(vm.runninghubKeyPoolAvailable).toBe(true);
        expect(vm.commissionAvailable).toBe(true);
        expect(vm.vendorAutoSwitchAvailable).toBe(true);
        expect(vm.userModulesAvailable).toBe(true);
        expect(spies.applyEnterpriseStatus).toHaveBeenCalledWith(DASHBOARD.enterprise);
        expect(spies.applyBrandingAvailability).toHaveBeenCalledWith(true);
        expect(spies.loadUsers).toHaveBeenCalledTimes(1);
        expect(spies.loadModelAnalysis).toHaveBeenCalledTimes(1);
        expect(spies.loadDailyPowerStats).toHaveBeenCalledTimes(1);
        expect(spies.loadQueueBacklog).toHaveBeenCalledWith(false);
        expect(spies.startQueueBacklogPoll).toHaveBeenCalledTimes(1);
        expect(spies.checkQuickConfigParam).toHaveBeenCalledTimes(1);
        expect(spies.pollLicenseStatus).toHaveBeenCalledTimes(1);

        // 凭据只走 Authorization 头，不进 URL
        for (const [url, config] of axios.get.mock.calls) {
            expect(url).not.toContain(TOKEN);
            expect(config.headers.Authorization).toBe(`Bearer ${TOKEN}`);
        }

        // 默认仍停在仪表盘；用户分组页按需懒加载
        expect(vm.currentPage).toBe('dashboard');
        expect(vm.authReady).toBe(true);
        expect(vm.showToast).not.toHaveBeenCalled();
        expect(window.location.href).toBe('http://localhost/admin');
    });

    it('仅分组管理员：只请求身份、分组列表和范围内成员列表，不碰任何全局接口', async () => {
        const { vm, spies } = makeAdmin();
        const axios = installAxios({
            [ME_URL]: respond(GROUP_ADMIN),
            [GROUPS_URL]: respond(GROUP_ROWS),
            [MEMBERS_URL]: respond(MEMBER_PAGE),
        });

        await vm.initAuth();

        expect(axios.calls).toEqual([ME_URL, GROUPS_URL, MEMBERS_URL]);
        expect(axios.post).not.toHaveBeenCalled();
        expect(axios.put).not.toHaveBeenCalled();
        expect(axios.delete).not.toHaveBeenCalled();
        expect(vm.groupAdminOnly).toBe(true);
        expect(vm.currentPage).toBe('userGroups');
        // 唯一的「用户管理」模块默认停在「成员」页签
        expect(vm.userGroupTab).toBe('members');
        expect(vm.userGroups.list).toEqual(GROUP_ROWS);
        expect(vm.userGroups.loaded).toBe(true);
        expect(vm.userGroups.error).toBe('');
        expect(vm.scopeMembers.list).toEqual(MEMBER_ROWS);
        expect(vm.scopeMembers.loaded).toBe(true);
        expect(vm.scopeMembers.error).toBe('');
        expect(vm.authReady).toBe(true);
        expect(noGlobalLoaderRan(spies)).toBe(true);
        // 凭据只走 Authorization 头，不进 URL
        for (const [url, config] of axios.get.mock.calls) {
            expect(url).not.toContain(TOKEN);
            expect(config.headers.Authorization).toBe(`Bearer ${TOKEN}`);
        }
        // 仪表盘保持「未加载」，页面上也不存在依赖它的内容
        expect(vm.dashboard.loading).toBe(true);
        expect(vm.showToast).not.toHaveBeenCalled();
    });

    it('全局管理员：进入后台不请求分组与成员列表，用户分组页仍按需懒加载', async () => {
        const { vm, spies } = makeAdmin();
        const axios = installAxios({ [ME_URL]: respond(GLOBAL_ADMIN), [DASHBOARD_URL]: respond(DASHBOARD) });

        await vm.initAuth();

        // 成员页签只属于分组管理员的「用户管理」模块：全局管理员的原有两个页面不变
        expect(axios.calls).toEqual([ME_URL, DASHBOARD_URL]);
        expect(vm.scopeMembers.loaded).toBe(false);
        expect(spies.loadUsers).toHaveBeenCalledTimes(1);
    });

    it('全局管理员同时带分组管理员标记：以全局身份为准，与后端 require_group_admin 一致', async () => {
        const { vm, spies } = makeAdmin();
        const axios = installAxios({
            [ME_URL]: respond({ ...GLOBAL_ADMIN, is_group_admin: true }),
            [DASHBOARD_URL]: respond(DASHBOARD),
        });

        await vm.initAuth();

        expect(vm.groupAdminOnly).toBe(false);
        expect(axios.calls).toEqual([ME_URL, DASHBOARD_URL]);
        expect(spies.loadUsers).toHaveBeenCalledTimes(1);
    });

    it('身份判定：只有「是分组管理员且不是全局管理员」才进入受限模式', () => {
        const { vm } = makeAdmin();
        const identity = (flags) => ({ user_id: 31, scope_group_id: null, scope_group_name: null, ...flags });

        // 身份未知（adminMe 为空）：不进入受限模式
        expect(vm.adminMe).toBeNull();
        expect(vm.groupAdminOnly).toBe(false);

        // 明确不是分组管理员：即便拿到这种身份也不能进受限模式
        vm.adminMe = identity({ is_global_admin: false, is_group_admin: false });
        expect(vm.groupAdminOnly).toBe(false);

        vm.adminMe = identity({ is_global_admin: false, is_group_admin: true });
        expect(vm.groupAdminOnly).toBe(true);

        // 全局优先
        vm.adminMe = identity({ is_global_admin: true, is_group_admin: true });
        expect(vm.groupAdminOnly).toBe(false);
    });

    it('普通用户（/me 返回 403）：提示无权限并回首页，不再请求仪表盘', async () => {
        silenceConsoleError();
        const { vm, spies } = makeAdmin();
        const axios = installAxios({ [ME_URL]: fail(403, '权限不足') });

        await vm.initAuth();

        expect(axios.calls).toEqual([ME_URL]);
        expect(vm.adminMe).toBeNull();
        expect(vm.showToast).toHaveBeenCalledWith('toast_no_admin_permission', 'error');
        expect(window.location.href).toBe('http://localhost/admin');
        await vi.advanceTimersByTimeAsync(1500);
        expect(window.location.href).toBe('/');
        expect(vm.authReady).toBe(true);
        expect(noGlobalLoaderRan(spies)).toBe(true);
    });

    it('未登录或登录过期（/me 返回 401）：提示后跳登录页并带回跳地址', async () => {
        silenceConsoleError();
        const { vm, spies } = makeAdmin();
        const axios = installAxios({ [ME_URL]: fail(401, '未登录') });

        await vm.initAuth();

        expect(axios.calls).toEqual([ME_URL]);
        expect(vm.showToast).toHaveBeenCalledWith('toast_login_expired', 'error');
        await vi.advanceTimersByTimeAsync(1500);
        expect(window.location.href).toBe('/?login=1&redirect_url=/admin');
        expect(vm.authReady).toBe(true);
        expect(noGlobalLoaderRan(spies)).toBe(true);
    });

    it('/me 返回异常结构（code=0 但没有身份）：按无权限处理，不猜测身份', async () => {
        silenceConsoleError();
        const { vm } = makeAdmin();
        const axios = installAxios({ [ME_URL]: respond(null) });

        await vm.initAuth();

        expect(axios.calls).toEqual([ME_URL]);
        expect(vm.adminMe).toBeNull();
        expect(vm.showToast).toHaveBeenCalledWith('toast_no_admin_permission', 'error');
        await vi.advanceTimersByTimeAsync(1500);
        expect(window.location.href).toBe('/');
    });

    it('/me 返回 5xx：提示加载失败，不跳转（网络抖动不应把管理员踢出去）', async () => {
        silenceConsoleError();
        const { vm, spies } = makeAdmin();
        const axios = installAxios({ [ME_URL]: fail(500, '服务器内部错误') });

        await vm.initAuth();

        expect(axios.calls).toEqual([ME_URL]);
        expect(vm.showToast).toHaveBeenCalledWith('toast_load_failed: 服务器内部错误', 'error');
        await vi.advanceTimersByTimeAsync(1500);
        expect(window.location.href).toBe('http://localhost/admin');
        expect(vm.authReady).toBe(true);
        expect(noGlobalLoaderRan(spies)).toBe(true);
    });

    it('全局管理员 /me 通过但仪表盘 403：仍走原有的无权限处理', async () => {
        silenceConsoleError();
        const { vm, spies } = makeAdmin();
        const axios = installAxios({ [ME_URL]: respond(GLOBAL_ADMIN), [DASHBOARD_URL]: fail(403, '管理员权限不足') });

        await vm.initAuth();

        expect(axios.calls).toEqual([ME_URL, DASHBOARD_URL]);
        expect(vm.showToast).toHaveBeenCalledWith('toast_no_admin_permission', 'error');
        await vi.advanceTimersByTimeAsync(1500);
        expect(window.location.href).toBe('/');
        expect(vm.authReady).toBe(true);
        expect(noGlobalLoaderRan(spies)).toBe(true);
    });
});

describe('受限模式的页面与定时器守卫', () => {
    function navPages() {
        const html = readSource('web/admin.html');
        const navStart = html.indexOf('<ul class="admin-nav"');
        const nav = html.slice(navStart, html.indexOf('</ul>', navStart));
        return Array.from(new Set(Array.from(nav.matchAll(/switchPage\('([A-Za-z]+)'\)/g), (match) => match[1])));
    }

    it('分组管理员 switchPage 到导航里的任何其他页面都是空操作', () => {
        const { vm, spies } = makeAdmin();
        vm.adminMe = GROUP_ADMIN;
        // 分组管理员进来时已被 verifyAdmin 放到用户分组页
        vm.currentPage = 'userGroups';
        const axios = installAxios({ [GROUPS_URL]: respond(GROUP_ROWS) });
        const others = navPages().filter((page) => page !== 'userGroups');
        expect(others.length).toBeGreaterThan(10);

        for (const page of others) {
            vm.switchPage(page);
            expect(vm.currentPage).toBe('userGroups');
        }

        expect(axios.calls).toEqual([]);
        expect(noGlobalLoaderRan(spies)).toBe(true);
    });

    it('分组管理员 switchPage("userGroups") 懒加载分组列表与成员列表', async () => {
        const { vm, spies } = makeAdmin();
        vm.adminMe = GROUP_ADMIN;
        const axios = installAxios({ [GROUPS_URL]: respond(GROUP_ROWS), [MEMBERS_URL]: respond(MEMBER_PAGE) });

        vm.switchPage('userGroups');
        await flush();

        expect(vm.currentPage).toBe('userGroups');
        expect(axios.calls).toEqual([GROUPS_URL, MEMBERS_URL]);
        expect(vm.userGroups.list).toEqual(GROUP_ROWS);
        expect(vm.scopeMembers.list).toEqual(MEMBER_ROWS);
        // 已加载过后再次切到本页不再重复请求
        vm.switchPage('userGroups');
        await flush();
        expect(axios.calls).toEqual([GROUPS_URL, MEMBERS_URL]);
        expect(noGlobalLoaderRan(spies)).toBe(true);
    });

    it('全局管理员 switchPage 不受守卫影响（含品牌页前置拒绝的旧行为）', async () => {
        const { vm, spies } = makeAdmin();
        vm.adminMe = GLOBAL_ADMIN;
        // 报表 mixin 未加载：这里只关心守卫不拦全局管理员
        vm.loadMonthlyGroupReport = vi.fn();

        vm.switchPage('users');
        expect(vm.currentPage).toBe('users');
        expect(spies.loadUsers).toHaveBeenCalledTimes(1);

        vm.switchPage('reports');
        expect(vm.currentPage).toBe('reports');
        expect(vm.loadMonthlyGroupReport).toHaveBeenCalledTimes(1);

        // 无品牌权限时切品牌页 → 回到仪表盘并重新拉取（原有行为）
        vm.switchPage('branding');
        expect(vm.currentPage).toBe('dashboard');
        expect(spies.loadDashboard).toHaveBeenCalledTimes(1);
        expect(spies.startQueueBacklogPoll).toHaveBeenCalledTimes(1);

        // 全局管理员可以切到用户分组页：只加载分组树，不请求成员页签的数据
        const axios = installAxios({ [GROUPS_URL]: respond(GROUP_ROWS) });
        vm.switchPage('userGroups');
        await flush();
        expect(vm.currentPage).toBe('userGroups');
        expect(axios.calls).toEqual([GROUPS_URL]);
    });

    it('许可证轮询：分组管理员被守卫拦下；全局管理员照常请求', async () => {
        // 用真实的 pollLicenseStatus：它遇到 403 会 handleAuthError → 跳 /index.html。
        // 分组管理员无权访问许可证接口，若没有守卫，每 60 秒就会被踢出后台一次。
        const run = async (identity) => {
            const { vm } = makeAdmin();
            vm.adminMe = identity;
            // 与 initAuth 之后的状态一致：已拿到凭据
            vm.authToken = TOKEN;
            // computed，按「许可证控制面已注册」处理，确保守卫是唯一能拦住请求的东西
            Object.defineProperty(vm, 'licenseControlAvailable', { value: true, configurable: true, writable: true });
            vm.handleAuthError = vi.fn();
            const axios = installAxios({ [LICENSE_URL]: fail(403, '权限不足') });
            await appOptions.methods.pollLicenseStatus.call(vm);
            return { vm, axios };
        };

        const scoped = await run(GROUP_ADMIN);
        expect(scoped.axios.calls).toEqual([]);
        expect(scoped.vm.handleAuthError).not.toHaveBeenCalled();
        expect(scoped.vm.licenseStatusInFlight).toBe(false);

        const global = await run(GLOBAL_ADMIN);
        expect(global.axios.calls).toEqual([LICENSE_URL]);
        expect(global.vm.handleAuthError).toHaveBeenCalledWith(403);
        expect(global.vm.licenseStatusInFlight).toBe(false);
    });

    function stubMountedEnvironment(vm) {
        vm.initI18n = vi.fn(async () => {});
        vm.initModelAnalysisDates = vi.fn();
        vm.initDailyPowerStatsDates = vi.fn();
        vm.fetchServerConfig = vi.fn();
        vm.pollNotifications = vi.fn();
    }

    it('mounted：分组管理员不启动许可证轮询；通知轮询（公开接口）照常', async () => {
        const { vm, spies } = makeAdmin();
        installAxios({ [ME_URL]: respond(GROUP_ADMIN), [GROUPS_URL]: respond(GROUP_ROWS), [MEMBERS_URL]: respond(MEMBER_PAGE) });
        stubMountedEnvironment(vm);

        appOptions.mounted.call(vm);
        await flush();

        expect(vm.groupAdminOnly).toBe(true);
        expect(vm.authReady).toBe(true);
        // 只剩通知轮询这一个定时器
        expect(vi.getTimerCount()).toBe(1);
        expect(vm.pollNotifications).toHaveBeenCalledTimes(1);

        await vi.advanceTimersByTimeAsync(120000);
        expect(vm.pollNotifications.mock.calls.length).toBeGreaterThanOrEqual(4);
        expect(spies.pollLicenseStatus).not.toHaveBeenCalled();
        expect(vm.licensePollTimer).toBeFalsy();
        expect(noGlobalLoaderRan(spies)).toBe(true);
    });

    it('mounted：全局管理员两个定时器照旧启动', async () => {
        const { vm, spies } = makeAdmin();
        installAxios({ [ME_URL]: respond(GLOBAL_ADMIN), [DASHBOARD_URL]: respond(DASHBOARD) });
        stubMountedEnvironment(vm);

        appOptions.mounted.call(vm);
        await flush();

        expect(vm.groupAdminOnly).toBe(false);
        expect(vi.getTimerCount()).toBe(2);
        expect(spies.pollLicenseStatus).toHaveBeenCalledTimes(1);

        await vi.advanceTimersByTimeAsync(60000);
        expect(spies.pollLicenseStatus).toHaveBeenCalledTimes(2);
        expect(vm.pollNotifications.mock.calls.length).toBeGreaterThanOrEqual(2);
        expect(vm.licensePollTimer).toBeTruthy();
        expect(vm.notificationsPollTimer).toBeTruthy();
    });

    it('unmounted 清掉两个定时器（分组管理员没有许可证定时器时也不报错）', async () => {
        for (const identity of [GROUP_ADMIN, GLOBAL_ADMIN]) {
            const { vm } = makeAdmin();
            installAxios({
                [ME_URL]: respond(identity),
                [DASHBOARD_URL]: respond(DASHBOARD),
                [GROUPS_URL]: respond(GROUP_ROWS),
                [MEMBERS_URL]: respond(MEMBER_PAGE),
            });
            stubMountedEnvironment(vm);
            vm.stopQueueBacklogPoll = vi.fn();
            vm.stopXgyProvisionTimers = vi.fn();

            appOptions.mounted.call(vm);
            await flush();
            expect(vi.getTimerCount()).toBe(identity === GROUP_ADMIN ? 1 : 2);

            appOptions.unmounted.call(vm);
            expect(vi.getTimerCount()).toBe(0);
        }
    });
});

describe('模板：受限导航与文案', () => {
    function adminTemplateParts() {
        const html = readSource('web/admin.html');
        const navStart = html.indexOf('<ul class="admin-nav"');
        const sectionStart = html.indexOf("<section v-if=\"currentPage === 'userGroups'\">");
        const modalsStart = html.indexOf('v-if="userGroupModal.show"');
        const setModalStart = html.indexOf('v-if="userGroupSetModal.show"', modalsStart);
        return {
            html,
            nav: html.slice(navStart, html.indexOf('</ul>', navStart)),
            page: html.slice(sectionStart, html.indexOf('</section>', sectionStart)),
            modals: html.slice(modalsStart, html.indexOf('class="modal-overlay"', setModalStart + 10)),
        };
    }

    it('导航对分组管理员只保留「返回首页」和「用户管理」，其余菜单项全部受 switchPage 守卫约束', () => {
        const { html, nav } = adminTemplateParts();
        expect(nav).toContain(":class=\"{ 'nav-scoped': groupAdminOnly }\"");

        const items = nav.match(/<li[^>]*>[\s\S]*?<\/li>/g);
        expect(items.length).toBeGreaterThan(10);
        const isAlways = (item) => /\bnav-always\b/.test(item.slice(0, item.indexOf('>')));
        const always = items.filter(isAlways);
        expect(always).toHaveLength(2);
        const userManagement = always.find((item) => item.includes("switchPage('userGroups')"));
        expect(userManagement).toBeTruthy();
        expect(always.some((item) => item.includes('href="/"'))).toBe(true);
        // 同一个页面：分组管理员看到的名称是「用户管理」，全局管理员仍是「用户分组」
        const scopedTitle = "groupAdminOnly ? t('nav_users') : t('nav_user_groups')";
        expect(userManagement).toContain(scopedTitle);
        expect(html).toContain(`<h2 v-else-if="currentPage === 'userGroups'">{{ ${scopedTitle} }}</h2>`);
        // 被样式隐藏的每一项都通过 switchPage 切页，守卫能兜住（手输/残留调用也进不去）
        for (const item of items.filter((candidate) => !isAlways(candidate))) {
            expect(item).toMatch(/switchPage\('(?!userGroups')[A-Za-z]+'\)/);
        }
        // 主内容区等身份确认后再渲染，避免受限账号闪现仪表盘骨架
        expect(html).toContain('<main class="admin-main" v-if="authReady">');
    });

    it('受限导航的样式规则存在', () => {
        const css = readSource('web/css/admin_groups_reports.css');
        expect(css).toMatch(/\.admin-nav\.nav-scoped\s+li:not\(\.nav-always\)\s*\{[^}]*display\s*:\s*none/);
    });

    it('分组页与分组弹窗用到的文案键在中英文里都有，且两种语言键集合一致', () => {
        const zh = readJson('web/i18n/locales/zh-CN/admin.json');
        const en = readJson('web/i18n/locales/en/admin.json');
        expect(Object.keys(en).sort()).toEqual(Object.keys(zh).sort());

        const used = new Set([
            ...Array.from(adminTemplateParts().page.matchAll(/\bt\('([A-Za-z0-9_]+)'/g), (match) => match[1]),
            ...Array.from(adminTemplateParts().modals.matchAll(/\bt\('([A-Za-z0-9_]+)'/g), (match) => match[1]),
            ...Array.from(readSource('web/js/admin/user_groups.js').matchAll(/\bt\('([A-Za-z0-9_]+)'/g), (match) => match[1]),
            ...Array.from(readSource('web/js/admin/user_members.js').matchAll(/\bt\('([A-Za-z0-9_]+)'/g), (match) => match[1]),
        ]);
        expect(used.size).toBeGreaterThan(20);
        const missing = Array.from(used).filter((key) => !(key in zh) || !(key in en));
        expect(missing).toEqual([]);
    });
});
