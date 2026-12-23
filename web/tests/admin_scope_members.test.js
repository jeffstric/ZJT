// @vitest-environment jsdom
/**
 * 分组管理员的「用户管理 → 成员」页签（web/js/admin/user_members.js）。
 *
 * 契约：
 * - 列表只读 GET /api/admin/members：搜索词回车才生效、分组筛选传数字 id、翻页；
 *   先发后至的旧请求结果被丢弃，不会把列表换回旧筛选条件的数据
 * - 任命 / 移出 / 设组全部复用分组的既有接口；行级开关 can_manage_admins 为假时
 *   连请求都不发
 * - 成员归属变化后经 refreshAfterMembershipChange 回到成员页签刷新（全局管理员不触发）
 * - 添加成员：先选目标分组，再打开该分组的成员弹窗并展开候选搜索
 * - 分组管理员不能改自己的归属（身份绑定归属，改了会立刻失去管理员身份）：成员页签的
 *   设组 / 移出、成员弹窗的移出、候选里的加入，对本人那一行一律置灰且方法入口直接返回；
 *   只是界面约束，全局管理员不受影响
 * - 模板：页签栏与成员页签只对分组管理员显示，全局管理员的分组页不受影响；
 *   不可信文本全部走插值（没有 v-html）
 *
 * 做法同 admin_group_admin_scope.test.js：假的 Vue.createApp 截获 AdminApp 选项，
 * 两个分组相关 mixin 加载真实文件，逐条断言发出的请求。
 */
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8').replace(/\r\n/g, '\n');
const readJson = (relativePath) => JSON.parse(readSource(relativePath));

const TOKEN = 'secret-token';
const GROUPS_URL = '/api/admin/user-groups';
const MEMBERS_URL = '/api/admin/members';

const GLOBAL_ADMIN = { user_id: 1, is_global_admin: true, is_group_admin: false, scope_group_id: null, scope_group_name: null };
const GROUP_ADMIN = { user_id: 11, is_global_admin: false, is_group_admin: true, scope_group_id: 2, scope_group_name: 'A1' };

// 分组管理员看到的分组树：已按管理范围裁剪、先序平铺（首行是管理范围的根）
const GROUP_ROWS = [
    { id: 2, parent_id: 1, name: 'A1', depth: 0, has_children: true, member_count: 2, total_member_count: 3, group_admins: [{ user_id: 11, display_name: '分组管理员' }], can_manage_admins: false },
    { id: 3, parent_id: 2, name: 'A1a', depth: 1, has_children: false, member_count: 1, total_member_count: 1, group_admins: [], can_manage_admins: true },
];

/** /api/admin/members 的一行；手机号对分组管理员是脱敏值 */
function member(user_id, overrides = {}) {
    return {
        user_id,
        phone: `139****${String(user_id).padStart(4, '0')}`,
        email: null,
        nickname: `成员${user_id}`,
        remark: '',
        display_name: `成员${user_id}`,
        status: 1,
        created_at: '2026-12-01T10:00:00',
        group_id: 2,
        group_name: 'A1',
        is_group_admin: false,
        is_global_admin: false,
        // 当前算力余额；没有算力记录的成员在接口里是 0
        computing_power: 0,
        // 所在分组是管理范围的根：分组管理员不能改本组的管理员
        can_manage_admins: false,
        ...overrides,
    };
}

const SELF = member(11, {
    is_group_admin: true, nickname: '分组管理员', display_name: '分组管理员', computing_power: 150,
});
const IN_ROOT = member(20, { computing_power: 7 });
// 下级分组的成员：可以任命 / 移除其管理员
const IN_CHILD = member(21, { group_id: 3, group_name: 'A1a', can_manage_admins: true, computing_power: 3 });
const MEMBER_ROWS = [SELF, IN_ROOT, IN_CHILD];

const memberPage = (rows, page = 1, myPower = 150) => ({
    scope_group_id: 2, total: rows.length, page, page_size: 20, members: rows, my_power: myPower,
});

const respond = (data) => ({ respond: { data: { code: 0, data } } });
const httpError = (status, detail = '') => Object.assign(new Error(detail || `HTTP ${status}`), {
    response: { status, data: { detail } },
});

/** 按「方法 + URL」应答的 axios 桩；代码发出任何未登记的请求都会让断言失败 */
function installAxios(responses) {
    const calls = [];
    const record = (method) => vi.fn(async (url, second, third) => {
        // axios.get(url, config) / axios.put(url, payload, config)
        const [payload, config] = method === 'GET' ? [undefined, second] : [second, third];
        calls.push({ method, url, payload, config });
        const entry = responses[`${method} ${url}`];
        if (!entry) throw new Error(`测试未预期地发出了请求: ${method} ${url}`);
        if (entry.handler) return entry.handler(payload, config);
        if (entry.error) throw entry.error;
        return entry.respond;
    });
    const axios = { get: record('GET'), put: record('PUT'), post: record('POST'), delete: record('DELETE') };
    window.axios = axios;
    globalThis.axios = axios;
    return { axios, calls, urls: () => calls.map((call) => `${call.method} ${call.url}`) };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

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

let confirmSpy;
let alertSpy;
const originalConfirm = globalThis.confirm;
const originalAlert = globalThis.alert;
const originalAxios = globalThis.axios;

beforeEach(() => {
    // 本机 jsdom 的 localStorage 不可用；根应用的 data() 会读它
    Object.defineProperty(window, 'localStorage', {
        configurable: true,
        value: { getItem: vi.fn((key) => (key === 'auth_token' ? TOKEN : null)), setItem: vi.fn(), removeItem: vi.fn(), clear: vi.fn() },
    });
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: window.localStorage });
    confirmSpy = vi.fn(() => true);
    alertSpy = vi.fn();
    globalThis.confirm = confirmSpy;
    window.confirm = confirmSpy;
    globalThis.alert = alertSpy;
    window.alert = alertSpy;
});

afterEach(() => {
    globalThis.confirm = originalConfirm;
    window.confirm = originalConfirm;
    globalThis.alert = originalAlert;
    window.alert = originalAlert;
    if (originalAxios === undefined) {
        delete globalThis.axios;
        delete window.axios;
    } else {
        globalThis.axios = originalAxios;
        window.axios = originalAxios;
    }
});

function makeAdmin(identity = GROUP_ADMIN) {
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
    vm.authToken = TOKEN;
    vm.adminMe = identity;
    // 进入后台时 verifyAdmin 已加载过分组列表
    vm.userGroups.list = GROUP_ROWS.map((row) => ({ ...row }));
    vm.userGroups.loaded = true;
    return vm;
}

describe('成员列表：加载、搜索、筛选、翻页', () => {
    it('加载：请求 /api/admin/members，无筛选时只带分页参数；凭据只走 Authorization 头', async () => {
        const vm = makeAdmin();
        const axios = installAxios({ [`GET ${MEMBERS_URL}`]: respond(memberPage(MEMBER_ROWS)) });

        await vm.loadScopeMembers(true);

        expect(axios.urls()).toEqual([`GET ${MEMBERS_URL}`]);
        const { url, config } = axios.calls[0];
        expect(config.params).toEqual({ page: 1, page_size: 20 });
        expect(config.headers.Authorization).toBe(`Bearer ${TOKEN}`);
        expect(url).not.toContain(TOKEN);
        expect(vm.scopeMembers.list).toEqual(MEMBER_ROWS);
        expect(vm.scopeMembers.total).toBe(3);
        // 「我的余额」随列表一起带回：分配算力从这里转出
        expect(vm.scopeMembers.myPower).toBe(150);
        expect(vm.scopeMembers.loaded).toBe(true);
        expect(vm.scopeMembers.loading).toBe(false);
        expect(vm.scopeMembers.error).toBe('');
        expect(vm.scopeMembersTotalPages).toBe(1);
    });

    it('懒加载：加载过后不带 force 不再请求；带 force 总是重新请求', async () => {
        const vm = makeAdmin();
        const axios = installAxios({ [`GET ${MEMBERS_URL}`]: respond(memberPage(MEMBER_ROWS)) });

        await vm.loadScopeMembers();      // 尚未加载过 → 请求
        await vm.loadScopeMembers();      // 已加载 → 不请求
        await vm.loadScopeMembers(true);  // 强制 → 请求

        expect(axios.calls).toHaveLength(2);
    });

    it('搜索：输入的词去空白后回车才生效，并回到第一页；清空后不带 keyword', async () => {
        const vm = makeAdmin();
        const axios = installAxios({ [`GET ${MEMBERS_URL}`]: respond(memberPage(MEMBER_ROWS)) });
        await vm.loadScopeMembers(true);
        vm.scopeMembers.page = 3;
        vm.scopeMembers.keyword = '  成员21  ';

        await vm.searchScopeMembers();

        expect(vm.scopeMembers.appliedKeyword).toBe('成员21');
        expect(vm.scopeMembers.page).toBe(1);
        expect(axios.calls[1].config.params).toEqual({ keyword: '成员21', page: 1, page_size: 20 });

        vm.scopeMembers.keyword = '   ';
        await vm.searchScopeMembers();
        expect(vm.scopeMembers.appliedKeyword).toBe('');
        expect(axios.calls[2].config.params).toEqual({ page: 1, page_size: 20 });
    });

    it('分组筛选：传数字 id 并回到第一页；选「全部分组」不带 group_id', async () => {
        const vm = makeAdmin();
        const axios = installAxios({ [`GET ${MEMBERS_URL}`]: respond(memberPage(MEMBER_ROWS)) });
        await vm.loadScopeMembers(true);
        vm.scopeMembers.page = 2;

        vm.scopeMembers.groupId = '3';
        await vm.filterScopeMembersByGroup();

        expect(vm.scopeMembers.page).toBe(1);
        expect(axios.calls[1].config.params).toEqual({ group_id: 3, page: 1, page_size: 20 });

        vm.scopeMembers.groupId = '';
        await vm.filterScopeMembersByGroup();
        expect(axios.calls[2].config.params).toEqual({ page: 1, page_size: 20 });
    });

    it('翻页：上一页 / 下一页在边界处不发请求', async () => {
        const vm = makeAdmin();
        const axios = installAxios({ [`GET ${MEMBERS_URL}`]: respond(memberPage(MEMBER_ROWS)) });
        vm.scopeMembers.total = 45; // 20 条 / 页 → 3 页
        expect(vm.scopeMembersTotalPages).toBe(3);

        await vm.prevScopeMembersPage(); // 已在第一页
        expect(axios.calls).toHaveLength(0);

        await vm.nextScopeMembersPage();
        expect(vm.scopeMembers.page).toBe(2);
        expect(axios.calls[0].config.params).toEqual({ page: 2, page_size: 20 });

        vm.scopeMembers.page = 3;
        await vm.nextScopeMembersPage(); // 已在末页
        expect(axios.calls).toHaveLength(1);

        await vm.prevScopeMembersPage();
        expect(vm.scopeMembers.page).toBe(2);
        expect(axios.calls).toHaveLength(2);
    });

    it('总数为 0 时至少算 1 页（分页按钮不越界）', () => {
        const vm = makeAdmin();
        vm.scopeMembers.total = 0;
        expect(vm.scopeMembersTotalPages).toBe(1);
    });

    it('先发后至的旧请求被丢弃：连改两次筛选，列表只反映最后一次；旧请求晚到的失败也不覆盖', async () => {
        const vm = makeAdmin();
        const pending = [];
        installAxios({
            [`GET ${MEMBERS_URL}`]: {
                handler: (payload, config) => new Promise((resolve, reject) => pending.push({ config, resolve, reject })),
            },
        });

        // 筛选方法是「发出请求即返回」：这里不靠返回值，等微任务跑完再看
        vm.scopeMembers.groupId = '3';
        vm.filterScopeMembersByGroup();
        vm.scopeMembers.groupId = '';
        vm.filterScopeMembersByGroup();
        expect(pending.map((request) => request.config.params.group_id)).toEqual([3, undefined]);
        expect(vm.scopeMembers.loading).toBe(true);

        // 第二个请求先返回
        pending[1].resolve({ data: { code: 0, data: memberPage([IN_ROOT]) } });
        await flush();
        expect(vm.scopeMembers.list.map((row) => row.user_id)).toEqual([20]);
        expect(vm.scopeMembers.loading).toBe(false);

        // 第一个请求（旧筛选条件）后才返回
        pending[0].resolve({ data: { code: 0, data: memberPage([IN_CHILD]) } });
        await flush();
        expect(vm.scopeMembers.list.map((row) => row.user_id)).toEqual([20]);

        // 旧请求以失败告终时同理
        const vm2 = makeAdmin();
        const pending2 = [];
        installAxios({
            [`GET ${MEMBERS_URL}`]: {
                handler: (payload, config) => new Promise((resolve, reject) => pending2.push({ config, resolve, reject })),
            },
        });
        vm2.loadScopeMembers(true);
        vm2.loadScopeMembers(true);
        pending2[1].resolve({ data: { code: 0, data: memberPage([SELF]) } });
        await flush();
        pending2[0].reject(httpError(500, '旧请求失败'));
        await flush();
        expect(vm2.scopeMembers.list.map((row) => row.user_id)).toEqual([11]);
        expect(vm2.scopeMembers.error).toBe('');
        expect(vm2.scopeMembers.loading).toBe(false);
    });

    it('请求失败：显示错误、保留上一次的列表、loading 复位', async () => {
        const vm = makeAdmin();
        installAxios({
            [`GET ${MEMBERS_URL}`]: {
                handler: vi.fn()
                    .mockResolvedValueOnce(respond(memberPage(MEMBER_ROWS)).respond)
                    .mockRejectedValueOnce(httpError(500, '服务器内部错误')),
            },
        });

        await vm.loadScopeMembers(true);
        await vm.loadScopeMembers(true);

        expect(vm.scopeMembers.error).toBe('服务器内部错误');
        expect(vm.scopeMembers.list).toEqual(MEMBER_ROWS);
        expect(vm.scopeMembers.loading).toBe(false);
    });
});

describe('设为 / 取消分组管理员', () => {
    it('行级开关为假（所在分组是管理范围的根，含管理员本人）：按钮点了也不发请求', async () => {
        const vm = makeAdmin();
        const axios = installAxios({});

        await vm.toggleScopeMemberAdmin(SELF);
        await vm.toggleScopeMemberAdmin(IN_ROOT);

        expect(axios.calls).toEqual([]);
        expect(confirmSpy).not.toHaveBeenCalled();
    });

    it('下级分组的成员：确认后任命，随后刷新成员列表与分组树', async () => {
        const vm = makeAdmin();
        const axios = installAxios({
            'PUT /api/admin/users/21/group-admin': respond({ target_user_id: 21, is_group_admin: true }),
            [`GET ${MEMBERS_URL}`]: respond(memberPage(MEMBER_ROWS)),
            [`GET ${GROUPS_URL}`]: respond(GROUP_ROWS),
        });

        await vm.toggleScopeMemberAdmin(IN_CHILD);

        expect(confirmSpy).toHaveBeenCalledTimes(1);
        expect(confirmSpy).toHaveBeenCalledWith('confirm_group_admin_grant');
        expect(axios.urls()).toEqual([
            'PUT /api/admin/users/21/group-admin',
            `GET ${MEMBERS_URL}`,
            `GET ${GROUPS_URL}`,
        ]);
        expect(axios.calls[0].payload).toEqual({ is_group_admin: true });
        expect(axios.calls[0].config.headers.Authorization).toBe(`Bearer ${TOKEN}`);
        expect(alertSpy).not.toHaveBeenCalled();
    });

    it('已是管理员：确认后撤销（is_group_admin=false）', async () => {
        const vm = makeAdmin();
        const axios = installAxios({
            'PUT /api/admin/users/21/group-admin': respond({}),
            [`GET ${MEMBERS_URL}`]: respond(memberPage(MEMBER_ROWS)),
            [`GET ${GROUPS_URL}`]: respond(GROUP_ROWS),
        });

        await vm.toggleScopeMemberAdmin({ ...IN_CHILD, is_group_admin: true });

        expect(confirmSpy).toHaveBeenCalledWith('confirm_group_admin_revoke');
        expect(axios.calls[0].payload).toEqual({ is_group_admin: false });
    });

    it('确认框点了取消：不发请求', async () => {
        const vm = makeAdmin();
        const axios = installAxios({});
        confirmSpy.mockReturnValue(false);

        await vm.toggleScopeMemberAdmin(IN_CHILD);

        expect(axios.calls).toEqual([]);
    });

    it('后端拒绝（403）：提示错误，不发后续刷新', async () => {
        const vm = makeAdmin();
        const axios = installAxios({
            'PUT /api/admin/users/21/group-admin': { error: httpError(403, '只能任命或移除所管理分组下级分组的管理员') },
        });

        await vm.toggleScopeMemberAdmin(IN_CHILD);

        expect(alertSpy).toHaveBeenCalledWith('只能任命或移除所管理分组下级分组的管理员');
        expect(axios.calls).toHaveLength(1);
    });
});

describe('移出成员', () => {
    it('确认后移出（group_id=null），再刷新分组树与成员列表', async () => {
        const vm = makeAdmin();
        const axios = installAxios({
            'PUT /api/admin/users/21/group': respond({ target_user_id: 21, group_id: null }),
            [`GET ${GROUPS_URL}`]: respond(GROUP_ROWS),
            [`GET ${MEMBERS_URL}`]: respond(memberPage([SELF, IN_ROOT])),
        });

        await vm.removeScopeMember(IN_CHILD);

        expect(confirmSpy).toHaveBeenCalledWith('confirm_group_member_remove');
        expect(axios.urls()).toEqual(['PUT /api/admin/users/21/group', `GET ${GROUPS_URL}`, `GET ${MEMBERS_URL}`]);
        expect(axios.calls[0].payload).toEqual({ group_id: null });
        expect(vm.scopeMembers.list.map((row) => row.user_id)).toEqual([11, 20]);
    });

    it('确认框点了取消：不发请求', async () => {
        const vm = makeAdmin();
        const axios = installAxios({});
        confirmSpy.mockReturnValue(false);

        await vm.removeScopeMember(IN_CHILD);

        expect(axios.calls).toEqual([]);
    });

    it('末页最后一人被移出后回退一页', async () => {
        const vm = makeAdmin();
        vm.scopeMembers.page = 3; // 41 人 → 3 页，末页 1 人
        vm.scopeMembers.total = 41;
        const axios = installAxios({
            'PUT /api/admin/users/21/group': respond({}),
            [`GET ${GROUPS_URL}`]: respond(GROUP_ROWS),
            // 移出后共 40 人 → 只剩 2 页
            [`GET ${MEMBERS_URL}`]: respond({ scope_group_id: 2, total: 40, page: 3, page_size: 20, members: [] }),
        });

        await vm.removeScopeMember(IN_CHILD);

        const pages = axios.calls
            .filter((call) => call.url === MEMBERS_URL)
            .map((call) => call.config.params.page);
        expect(pages).toEqual([3, 2]);
        expect(vm.scopeMembers.page).toBe(2);
    });
});

describe('成员归属变化后的联动刷新', () => {
    it('分组管理员：refreshAfterMembershipChange 依次刷新分组树与成员页签', async () => {
        const vm = makeAdmin();
        vm.loadUsers = vi.fn();
        const axios = installAxios({
            [`GET ${GROUPS_URL}`]: respond(GROUP_ROWS),
            [`GET ${MEMBERS_URL}`]: respond(memberPage(MEMBER_ROWS)),
        });

        await vm.refreshAfterMembershipChange();

        expect(axios.urls()).toEqual([`GET ${GROUPS_URL}`, `GET ${MEMBERS_URL}`]);
        expect(vm.loadUsers).not.toHaveBeenCalled();
    });

    it('全局管理员：不请求成员页签（分组管理员专用的模块），照旧刷新用户列表', async () => {
        const vm = makeAdmin(GLOBAL_ADMIN);
        vm.loadUsers = vi.fn();
        const axios = installAxios({ [`GET ${GROUPS_URL}`]: respond(GROUP_ROWS) });

        await vm.refreshAfterMembershipChange();

        expect(axios.urls()).toEqual([`GET ${GROUPS_URL}`]);
        expect(vm.loadUsers).toHaveBeenCalledTimes(1);
    });

    it('设组：成员行直接喂给用户管理页的设组弹窗，提交后成员页签跟着刷新', async () => {
        const vm = makeAdmin();
        const axios = installAxios({
            'PUT /api/admin/users/21/group': respond({ target_user_id: 21, group_id: 2 }),
            [`GET ${GROUPS_URL}`]: respond(GROUP_ROWS),
            [`GET ${MEMBERS_URL}`]: respond(memberPage(MEMBER_ROWS)),
        });

        await vm.openSetUserGroupModal(IN_CHILD);

        expect(vm.userGroupSetModal).toMatchObject({
            show: true, userId: 21, userName: '成员21', currentGroupId: 3, selectedGroupId: '3',
        });

        vm.userGroupSetModal.selectedGroupId = '2';
        await vm.submitSetUserGroup();

        expect(axios.urls()).toEqual(['PUT /api/admin/users/21/group', `GET ${GROUPS_URL}`, `GET ${MEMBERS_URL}`]);
        expect(axios.calls[0].payload).toEqual({ group_id: 2 });
        expect(vm.userGroupSetModal.show).toBe(false);
    });

    it('设组弹窗里的用户名：有备注用备注，两者都没有时回退「用户{id}」', async () => {
        const vm = makeAdmin();
        installAxios({});

        await vm.openSetUserGroupModal({ ...IN_CHILD, remark: '张三', display_name: '张三' });
        expect(vm.userGroupSetModal.userName).toBe('张三');

        await vm.openSetUserGroupModal({ ...IN_CHILD, display_name: '' });
        expect(vm.userGroupSetModal.userName).toBe('user_fallback_label');
    });
});

describe('添加成员', () => {
    it('默认选中管理范围的根分组；确认后打开该分组的成员弹窗并展开候选搜索', async () => {
        const vm = makeAdmin();
        const axios = installAxios({
            'GET /api/admin/user-groups/3/members': respond({
                group_id: 3, group_name: 'A1a', include_descendants: false, can_manage_admins: true,
                total: 0, page: 1, page_size: 20, members: [],
            }),
            'GET /api/admin/user-groups/3/member-candidates': respond({
                candidates: [{ user_id: 30, display_name: '未分组用户', current_group_name: null }],
                total: 1,
            }),
        });

        await vm.openScopeMemberAddModal();
        expect(vm.scopeMemberAddModal).toEqual({ show: true, groupId: '2' }); // 首行即管理范围的根

        vm.scopeMemberAddModal.groupId = '3';
        vm.confirmScopeMemberAdd();
        await flush();

        expect(vm.scopeMemberAddModal.show).toBe(false);
        expect(vm.userGroupMembersModal).toMatchObject({
            show: true, groupId: 3, groupName: 'A1a', showCandidates: true, canManageAdmins: true,
        });
        expect(vm.userGroupMembersModal.candidateList).toEqual([
            { user_id: 30, display_name: '未分组用户', current_group_name: null },
        ]);
        expect(axios.urls()).toEqual([
            'GET /api/admin/user-groups/3/members',
            'GET /api/admin/user-groups/3/member-candidates',
        ]);
        // 候选只含管理范围内的用户（未分组用户由后端排除）：由后端按管理范围裁剪，前端不带范围参数
        expect(axios.calls[1].config.params).toEqual({ page: 1, page_size: 20 });
        expect(axios.calls[1].config.headers.Authorization).toBe(`Bearer ${TOKEN}`);
    });

    it('分组列表还没加载时先拉分组，再打开弹窗', async () => {
        const vm = makeAdmin();
        vm.userGroups.list = [];
        vm.userGroups.loaded = false;
        const axios = installAxios({ [`GET ${GROUPS_URL}`]: respond(GROUP_ROWS) });

        await vm.openScopeMemberAddModal();

        expect(axios.urls()).toEqual([`GET ${GROUPS_URL}`]);
        expect(vm.scopeMemberAddModal).toEqual({ show: true, groupId: '2' });
    });

    it('没有选中任何分组时不打开成员弹窗', () => {
        const vm = makeAdmin();
        installAxios({});
        vm.scopeMemberAddModal = { show: true, groupId: '' };

        vm.confirmScopeMemberAdd();

        expect(vm.userGroupMembersModal.show).toBe(false);
    });
});

describe('页签切换', () => {
    it('默认在「成员」页签；切到「分组」不请求成员列表；切回「成员」总是重新拉取', async () => {
        const vm = makeAdmin();
        expect(vm.userGroupTab).toBe('members');
        const axios = installAxios({ [`GET ${MEMBERS_URL}`]: respond(memberPage(MEMBER_ROWS)) });
        await vm.loadScopeMembers(true);

        vm.setUserGroupTab('groups');
        await flush();
        expect(vm.userGroupTab).toBe('groups');
        expect(axios.calls).toHaveLength(1);

        // 分组页的成员弹窗里也可能改过归属与管理员：即使加载过也刷新
        vm.setUserGroupTab('members');
        await flush();
        expect(vm.userGroupTab).toBe('members');
        expect(axios.calls).toHaveLength(2);
    });

    it('未知页签名被忽略；全局管理员没有这个页签栏，切页签不请求成员列表', async () => {
        const vm = makeAdmin(GLOBAL_ADMIN);
        const axios = installAxios({});

        vm.setUserGroupTab('dashboard');
        expect(vm.userGroupTab).toBe('members');

        vm.setUserGroupTab('members');
        await flush();
        expect(axios.calls).toEqual([]);
    });
});

describe('不能对自己设组 / 移出 / 加入其他分组（仅界面约束）', () => {
    it('本人判定：只对分组管理员、且 user_id 与后台身份一致的那一行为真', () => {
        const vm = makeAdmin();
        expect(vm.isOwnMemberRow(SELF)).toBe(true);
        expect(vm.isOwnMemberRow(IN_ROOT)).toBe(false);
        expect(vm.isOwnMemberRow(IN_CHILD)).toBe(false);
        expect(vm.isOwnMemberRow(null)).toBe(false);

        // 身份未知时不算本人（不能把所有人当成一个人拦掉，也不能放开）
        vm.adminMe = null;
        expect(vm.isOwnMemberRow(SELF)).toBe(false);

        // 全局管理员没有这个限制：即便正在看自己所在的分组
        const globalVm = makeAdmin(GLOBAL_ADMIN);
        expect(globalVm.isOwnMemberRow({ ...SELF, user_id: GLOBAL_ADMIN.user_id })).toBe(false);
    });

    it('成员页签：对自己点「移出」不弹确认、不发请求', async () => {
        const vm = makeAdmin();
        const axios = installAxios({});

        await vm.removeScopeMember(SELF);

        expect(confirmSpy).not.toHaveBeenCalled();
        expect(axios.calls).toEqual([]);
    });

    it('成员页签：对自己点「设组」打不开弹窗；全局管理员不受影响', async () => {
        const vm = makeAdmin();
        installAxios({});

        await vm.openSetUserGroupModal(SELF);
        expect(vm.userGroupSetModal.show).toBe(false);

        const globalVm = makeAdmin(GLOBAL_ADMIN);
        await globalVm.openSetUserGroupModal({ ...IN_CHILD, user_id: GLOBAL_ADMIN.user_id });
        expect(globalVm.userGroupSetModal).toMatchObject({ show: true, userId: GLOBAL_ADMIN.user_id });
    });

    it('成员弹窗：对自己点「移出」不发请求；对别人照常', async () => {
        const vm = makeAdmin();
        const axios = installAxios({
            'PUT /api/admin/users/20/group': respond({ target_user_id: 20, group_id: null }),
            [`GET ${GROUPS_URL}`]: respond(GROUP_ROWS),
            [`GET ${MEMBERS_URL}`]: respond(memberPage([SELF])),
            'GET /api/admin/user-groups/2/members': respond({ group_id: 2, group_name: 'A1', total: 1, page: 1, page_size: 20, members: [SELF] }),
        });
        vm.userGroupMembersModal.groupId = 2;
        vm.userGroupMembersModal.groupName = 'A1';

        await vm.removeUserGroupMember(SELF);
        expect(confirmSpy).not.toHaveBeenCalled();
        expect(axios.calls).toEqual([]);

        await vm.removeUserGroupMember(IN_ROOT);
        expect(axios.calls[0]).toMatchObject({ method: 'PUT', url: '/api/admin/users/20/group', payload: { group_id: null } });
        // 归属变化后的联动照常：分组树 → 成员页签 → 弹窗自己的成员列表
        expect(axios.urls().slice(1)).toEqual([
            `GET ${GROUPS_URL}`,
            `GET ${MEMBERS_URL}`,
            'GET /api/admin/user-groups/2/members',
        ]);
    });

    it('添加成员候选：把自己「加入」下级分组不发请求；对别人照常', async () => {
        const vm = makeAdmin();
        const axios = installAxios({
            'PUT /api/admin/users/30/group': respond({ target_user_id: 30, group_id: 3 }),
            [`GET ${GROUPS_URL}`]: respond(GROUP_ROWS),
            [`GET ${MEMBERS_URL}`]: respond(memberPage(MEMBER_ROWS)),
            'GET /api/admin/user-groups/3/member-candidates': respond({ candidates: [], total: 0 }),
            'GET /api/admin/user-groups/3/members': respond({ group_id: 3, group_name: 'A1a', total: 0, page: 1, page_size: 20, members: [] }),
        });
        vm.userGroupMembersModal.groupId = 3;

        // 候选列表里的本人：不加
        await vm.addUserGroupCandidate({ ...SELF, current_group_name: 'A1' });
        expect(axios.calls).toEqual([]);

        await vm.addUserGroupCandidate({ user_id: 30, display_name: '未分组用户', current_group_name: null });
        expect(axios.calls[0]).toMatchObject({
            method: 'PUT', url: '/api/admin/users/30/group', payload: { group_id: 3 },
        });
    });

    it('提示只在列表里确实有本人时出现', () => {
        const vm = makeAdmin();
        expect(vm.scopeMembersHasSelf).toBe(false);
        expect(vm.userGroupMembersModalHasSelf).toBe(false);
        expect(vm.userGroupCandidatesHasSelf).toBe(false);

        vm.scopeMembers.list = [IN_ROOT, IN_CHILD];
        expect(vm.scopeMembersHasSelf).toBe(false);
        vm.scopeMembers.list = [IN_ROOT, SELF];
        expect(vm.scopeMembersHasSelf).toBe(true);

        vm.userGroupMembersModal.members = [SELF];
        expect(vm.userGroupMembersModalHasSelf).toBe(true);
        vm.userGroupMembersModal.candidateList = [IN_CHILD];
        expect(vm.userGroupCandidatesHasSelf).toBe(false);
        vm.userGroupMembersModal.candidateList = [SELF];
        expect(vm.userGroupCandidatesHasSelf).toBe(true);
    });
});

describe('分配算力：把我自己的算力转给成员', () => {
    it('打开弹窗：记录目标与余额、生成幂等号、备注与错误复位', async () => {
        const vm = makeAdmin();
        vm.scopeMembers.myPower = 150;
        const axios = installAxios({});

        vm.openScopePowerModal(IN_CHILD);

        const modal = vm.scopePowerModal;
        expect(modal).toMatchObject({
            show: true, userId: 21, userName: '成员21', targetPower: 3, myPower: 150,
            amount: '', note: '', error: '', loading: false,
        });
        // 幂等号：每次打开生成一次、非空、重开会变（crypto.randomUUID 在 jsdom 可用）
        expect(modal.requestId).toBeTruthy();
        const first = modal.requestId;
        vm.openScopePowerModal(IN_CHILD);
        expect(vm.scopePowerModal.requestId).not.toBe(first);
        expect(axios.calls).toEqual([]);
    });

    it('不能对自己分配：方法入口直接返回，弹窗不打开', () => {
        const vm = makeAdmin();
        installAxios({});

        vm.openScopePowerModal(SELF);

        expect(vm.scopePowerModal.show).toBe(false);
    });

    it('数量校验：非正整数、超过我的余额都拦在界面上，不发请求', async () => {
        const vm = makeAdmin();
        vm.scopeMembers.myPower = 150;
        const axios = installAxios({});
        vm.openScopePowerModal(IN_CHILD);

        for (const amount of ('', '0', '-5', '1.5', 'abc')) {
            vm.scopePowerModal.amount = amount;
            await vm.submitScopePowerTransfer();
            expect(vm.scopePowerModal.error).toBe('transfer_power_amount_required');
            expect(vm.scopePowerModal.show).toBe(true);
        }
        vm.scopePowerModal.amount = '151';
        await vm.submitScopePowerTransfer();
        expect(vm.scopePowerModal.error).toBe('transfer_power_amount_exceeds');
        expect(axios.calls).toEqual([]);
    });

    it('成功：POST 幂等号与备注，关弹窗、提示、刷新成员列表（余额变了）', async () => {
        const vm = makeAdmin();
        vm.scopeMembers.myPower = 150;
        vm.scopeMembers.list = [SELF, IN_CHILD];
        const refreshed = memberPage([SELF, member(21, { computing_power: 33 })], 1, 120);
        const axios = installAxios({
            'POST /api/admin/members/21/power-transfer': respond({ amount: 30 }),
            [`GET ${MEMBERS_URL}`]: respond(refreshed),
        });
        vm.openScopePowerModal(IN_CHILD);
        vm.scopePowerModal.amount = '30';
        vm.scopePowerModal.note = '  项目补贴  ';
        const requestId = vm.scopePowerModal.requestId;

        await vm.submitScopePowerTransfer();

        expect(axios.calls[0]).toMatchObject({
            method: 'POST', url: '/api/admin/members/21/power-transfer',
            payload: { amount: 30, request_id: requestId, note: '项目补贴' },
        });
        expect(axios.calls[0].config.headers.Authorization).toBe(`Bearer ${TOKEN}`);
        expect(vm.scopePowerModal.show).toBe(false);
        expect(vm.showToast).toHaveBeenCalledWith('toast_transfer_power_done', 'success');
        // 成功后重拉列表：我的余额与成员余额都更新
        expect(axios.urls()).toEqual(['POST /api/admin/members/21/power-transfer', `GET ${MEMBERS_URL}`]);
        expect(vm.scopeMembers.myPower).toBe(120);
        expect(vm.scopeMembers.list[1].computing_power).toBe(33);
    });

    it('备注留空时不带 note 字段', async () => {
        const vm = makeAdmin();
        vm.scopeMembers.myPower = 150;
        const axios = installAxios({
            'POST /api/admin/members/21/power-transfer': respond({ amount: 5 }),
            [`GET ${MEMBERS_URL}`]: respond(memberPage([SELF, IN_CHILD], 1, 145)),
        });
        vm.openScopePowerModal(IN_CHILD);
        vm.scopePowerModal.amount = '5';

        await vm.submitScopePowerTransfer();

        expect(axios.calls[0].payload).toEqual({ amount: 5, request_id: vm.scopePowerModal.requestId, note: undefined });
    });

    it('409（重复提交其实已到账）：按成功处理——关弹窗并刷新', async () => {
        const vm = makeAdmin();
        vm.scopeMembers.myPower = 150;
        const axios = installAxios({
            'POST /api/admin/members/21/power-transfer': { error: httpError(409, '该分配已处理') },
            [`GET ${MEMBERS_URL}`]: respond(memberPage([SELF, IN_CHILD], 1, 120)),
        });
        vm.openScopePowerModal(IN_CHILD);
        vm.scopePowerModal.amount = '30';

        await vm.submitScopePowerTransfer();

        expect(vm.scopePowerModal.show).toBe(false);
        expect(vm.scopePowerModal.error).toBe('');
        expect(vm.showToast).not.toHaveBeenCalled();
        expect(vm.scopeMembers.myPower).toBe(120);
    });

    it('失败（余额不足 400 / 成员已不在范围内 404）：弹窗留着、显示错误、同一个请求号可重试', async () => {
        const vm = makeAdmin();
        vm.scopeMembers.myPower = 1500; // 金额通过界面预检，由后端事务判余额不足
        const axios = installAxios({
            'POST /api/admin/members/21/power-transfer': { error: httpError(400, '算力不足，无法转移') },
        });
        vm.openScopePowerModal(IN_CHILD);
        vm.scopePowerModal.amount = '500';
        const requestId = vm.scopePowerModal.requestId;

        await vm.submitScopePowerTransfer();

        expect(vm.scopePowerModal.show).toBe(true);
        expect(vm.scopePowerModal.error).toBe('算力不足，无法转移');
        // 重试沿用同一个请求号
        axios.axios.post.mockResolvedValueOnce({ data: { code: 0, data: {} } });
        axios.axios.get.mockResolvedValueOnce({ data: { code: 0, data: memberPage([SELF, IN_CHILD], 1, 1000) } });
        await vm.submitScopePowerTransfer();
        expect(axios.axios.post.mock.calls[1][1].request_id).toBe(requestId);
        expect(vm.scopePowerModal.show).toBe(false);
    });

    it('404 时除了报错还顺手刷新列表（成员可能已被移出范围）', async () => {
        const vm = makeAdmin();
        vm.scopeMembers.myPower = 150;
        const axios = installAxios({
            'POST /api/admin/members/21/power-transfer': { error: httpError(404, '成员不存在或不在管理范围内') },
            [`GET ${MEMBERS_URL}`]: respond(memberPage([SELF], 1, 150)),
        });
        vm.openScopePowerModal(IN_CHILD);
        vm.scopePowerModal.amount = '10';

        await vm.submitScopePowerTransfer();

        expect(vm.scopePowerModal.show).toBe(true);
        expect(vm.scopePowerModal.error).toBe('成员不存在或不在管理范围内');
        expect(vm.scopeMembers.list.map((row) => row.user_id)).toEqual([11]);
    });

    it('在途不可关闭、不可重开：幂等号不会被换掉，提交结束后自己收尾', async () => {
        const vm = makeAdmin();
        vm.scopeMembers.myPower = 150;
        let release;
        const pending = new Promise((resolve) => { release = resolve; });
        const axios = installAxios({
            'POST /api/admin/members/21/power-transfer': { handler: () => pending },
            ['GET ' + MEMBERS_URL]: respond(memberPage([SELF, IN_CHILD], 1, 120)),
        });
        vm.openScopePowerModal(IN_CHILD);
        vm.scopePowerModal.amount = '30';
        const modal = vm.scopePowerModal;
        const requestId = modal.requestId;

        const inflight = vm.submitScopePowerTransfer();
        expect(modal.loading).toBe(true);

        // × / 遮罩 / 取消都关不掉
        vm.closeScopePowerModal();
        expect(vm.scopePowerModal.show).toBe(true);
        // 重开不会换掉幂等号——否则同一笔会被提交两次
        vm.openScopePowerModal(IN_CHILD);
        expect(vm.scopePowerModal).toBe(modal);
        expect(vm.scopePowerModal.requestId).toBe(requestId);
        // 在途时重复点提交不会再发第二个请求
        await vm.submitScopePowerTransfer();
        expect(axios.urls()).toEqual(['POST /api/admin/members/21/power-transfer']);

        release({ data: { code: 0, data: { amount: 30 } } });
        await inflight;

        expect(vm.scopePowerModal.show).toBe(false);
        expect(axios.urls()).toEqual(['POST /api/admin/members/21/power-transfer', 'GET ' + MEMBERS_URL]);
    });

    it('收尾只关本次提交的对象：对象在途被换掉时不会误关新弹窗', async () => {
        const vm = makeAdmin();
        vm.scopeMembers.myPower = 150;
        let release;
        const pending = new Promise((resolve) => { release = resolve; });
        installAxios({
            'POST /api/admin/members/21/power-transfer': { handler: () => pending },
            ['GET ' + MEMBERS_URL]: respond(memberPage([SELF, IN_CHILD], 1, 120)),
        });
        vm.openScopePowerModal(IN_CHILD);
        vm.scopePowerModal.amount = '30';
        const modal = vm.scopePowerModal;

        const inflight = vm.submitScopePowerTransfer();
        // 兜底路径：对象在途期间被别处替换，提交返回时不能误关新对象
        const other = { ...modal, show: true, requestId: 'other-request-id', loading: false };
        vm.scopePowerModal = other;

        release({ data: { code: 0, data: { amount: 30 } } });
        await inflight;

        expect(vm.scopePowerModal).toBe(other);
        expect(other.show).toBe(true);
        expect(modal.show).toBe(true);
    });
});

describe('模板与资源', () => {
    const html = readSource('web/admin.html');
    const sectionStart = html.indexOf("<section v-if=\"currentPage === 'userGroups'\">");
    const groupsBlock = 'v-if="!groupAdminOnly || userGroupTab === \'groups\'"';
    const section = html.slice(sectionStart, html.indexOf('</section>', sectionStart));
    // 成员页签 = section 开头到分组页签那一块之前
    const membersTab = section.slice(0, section.indexOf(groupsBlock));
    const addModalStart = html.indexOf('v-if="scopeMemberAddModal.show"');
    const addModal = html.slice(addModalStart, html.indexOf('<!-- 报表下钻', addModalStart));

    it('用户管理页只有一个 section：成员页签嵌在里面，分组页签整块受页签控制', () => {
        expect(sectionStart).toBeGreaterThan(-1);
        expect(section.match(/<section\b/g)).toHaveLength(1);
        expect(section).toContain(groupsBlock);
    });

    it('页签栏与成员页签只对分组管理员显示', () => {
        expect(section).toContain('<div v-if="groupAdminOnly" class="scope-tabs">');
        expect(section).toContain('<div v-if="groupAdminOnly && userGroupTab === \'members\'" class="table-container">');
        expect(section).toContain("@click=\"setUserGroupTab('members')\"");
        expect(section).toContain("@click=\"setUserGroupTab('groups')\"");
    });

    it('成员页签的每个交互都接到 mixin 的方法上', () => {
        for (const hook of [
            '@click="openScopeMemberAddModal"',
            '@click="loadScopeMembers(true)"',
            'v-model="scopeMembers.groupId"',
            '@change="filterScopeMembersByGroup"',
            'v-model="scopeMembers.keyword"',
            '@keyup.enter="searchScopeMembers"',
            'v-for="member in scopeMembers.list"',
            ':disabled="!member.can_manage_admins"',
            '@click="toggleScopeMemberAdmin(member)"',
            '@click="openScopePowerModal(member)"',
            '@click="openSetUserGroupModal(member)"',
            '@click="removeScopeMember(member)"',
            '@click="prevScopeMembersPage"',
            '@click="nextScopeMembersPage"',
        ]) {
            expect(membersTab).toContain(hook);
        }
    });

    it('分配算力：算力列、我的可用算力与弹窗都在模板里', () => {
        // 每行算力余额 + 表头里的「我的可用算力」
        expect(membersTab).toContain('{{ member.computing_power || 0 }}');
        expect(membersTab).toContain("t('scope_my_power', { power: scopeMembers.myPower })");
        // 分配弹窗：目标、我的余额、数量、备注、提交与取消各有入口
        const modalStart = html.indexOf('v-if="scopePowerModal.show"');
        expect(modalStart).toBeGreaterThan(-1);
        const modal = html.slice(modalStart, html.indexOf('<!-- 报表下钻', modalStart));
        for (const hook of [
            ':value="scopePowerModal.userName"',
            ':value="scopePowerModal.myPower"',
            'v-model="scopePowerModal.amount"',
            'v-model="scopePowerModal.note"',
            '@click="submitScopePowerTransfer"',
            '@click="closeScopePowerModal"',
            ':disabled="scopePowerModal.loading || scopePowerModal.myPower <= 0"',
            '{{ scopePowerModal.loading ? t(\'btn_submit_loading\') : t(\'btn_confirm\') }}',
        ]) {
            expect(modal).toContain(hook);
        }
        // 在途期间关闭入口一律无效：× 与取消都带 loading 置灰（遮罩点击由方法守卫拦下）
        expect(modal).toContain('@click="closeScopePowerModal" :disabled="scopePowerModal.loading"');
    });

    it('本人那一行的按钮置灰：成员页签的分配算力 / 设组 / 移出、成员弹窗的移出、候选里的加入；三处各有一条提示', () => {
        // 成员页签：分配算力、设组与移出三处都带本人判定
        expect(membersTab).toContain('@click="openScopePowerModal(member)" :disabled="isOwnMemberRow(member)"');
        expect(membersTab).toContain('@click="openSetUserGroupModal(member)" :disabled="isOwnMemberRow(member)"');
        expect(membersTab).toContain('@click="removeScopeMember(member)" :disabled="isOwnMemberRow(member)"');
        expect(membersTab.split(':disabled="isOwnMemberRow(member)"').length - 1).toBe(3);
        // 成员弹窗与候选列表
        expect(html).toContain('@click="removeUserGroupMember(member)" :disabled="isOwnMemberRow(member)"');
        expect(html).toContain('@click="addUserGroupCandidate(candidate)" :disabled="isOwnMemberRow(candidate)"');
        // 全局管理员的用户列表不受影响：那颗设组按钮没有本人判定
        const usersPageSetGroup = html.match(/@click="openSetUserGroupModal\(user\)"[^>]*/);
        expect(usersPageSetGroup).not.toBeNull();
        expect(usersPageSetGroup[0]).not.toContain('isOwnMemberRow');
        // 提示
        expect(membersTab).toContain('v-if="scopeMembersHasSelf"');
        expect(html).toContain('v-if="userGroupMembersModalHasSelf"');
        expect(html).toContain('v-if="userGroupCandidatesHasSelf"');
    });

    it('添加成员弹窗：先选分组，确认与取消各有入口', () => {
        expect(addModalStart).toBeGreaterThan(-1);
        expect(addModal).toContain('v-model="scopeMemberAddModal.groupId"');
        expect(addModal).toContain('@click="closeScopeMemberAddModal"');
        expect(addModal).toContain('@click="confirmScopeMemberAdd"');
        expect(addModal).toContain(':disabled="!scopeMemberAddModal.groupId"');
    });

    it('脚本顺序：成员页签依赖分组 mixin 暴露的请求工具，必须后加载；两者都先于 admin.js', () => {
        const order = ['user_group_tree.js', 'user_groups.js', 'user_members.js', 'admin.js']
            .map((file) => html.indexOf(`/js/${file === 'admin.js' ? '' : 'admin/'}${file}?v=`));
        expect(order.every((index) => index > -1)).toBe(true);
        expect(order).toEqual([...order].sort((a, b) => a - b));
    });

    it('文案键在中英文里都有，且两种语言键集合一致', () => {
        const zh = readJson('web/i18n/locales/zh-CN/admin.json');
        const en = readJson('web/i18n/locales/en/admin.json');
        expect(Object.keys(en).sort()).toEqual(Object.keys(zh).sort());

        const used = new Set([
            ...Array.from(membersTab.matchAll(/\bt\('([A-Za-z0-9_]+)'/g), (match) => match[1]),
            ...Array.from(addModal.matchAll(/\bt\('([A-Za-z0-9_]+)'/g), (match) => match[1]),
            ...Array.from(readSource('web/js/admin/user_members.js').matchAll(/\bt\('([A-Za-z0-9_]+)'/g), (match) => match[1]),
        ]);
        expect(used.size).toBeGreaterThan(10);
        const missing = Array.from(used).filter((key) => !(key in zh) || !(key in en));
        expect(missing).toEqual([]);
    });

    it('不可信文本（昵称、备注、分组名、错误信息）全部走插值，没有 v-html', () => {
        expect(section).not.toContain('v-html');
        expect(addModal).not.toContain('v-html');
        expect(membersTab).toContain('{{ member.nickname }}');
        expect(membersTab).toContain('{{ member.remark }}');
        expect(membersTab).toContain('{{ member.group_name || t(\'group_ungrouped\') }}');
    });

    it('页签样式存在', () => {
        const css = readSource('web/css/admin_groups_reports.css');
        expect(css).toMatch(/\.scope-tabs\s*\{/);
        expect(css).toMatch(/\.scope-tab\.active\s*\{/);
    });
});
