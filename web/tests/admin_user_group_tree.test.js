/**
 * admin 用户分组树（组中组）前端纯逻辑。
 *
 * 契约：
 * - UserGroupTree.visibleRows：折叠只隐藏后代，全部祖先展开才可见
 * - UserGroupTree.descendantIds / eligibleParents：排除自身与全部后代（防成环）
 * - UserGroupTree.indentLabel：按深度缩进
 * - user_groups.js mixin：编辑弹窗仅在父分组变化时带 parent_id；
 *   非空分组前端先拦截删除；折叠状态不保留已删除分组
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8').replace(/\r\n/g, '\n');

const treeSource = readSource('web/js/admin/user_group_tree.js');
const mixinSource = readSource('web/js/admin/user_groups.js');

// 先序平铺的分组行：1 → 2 → 4 → 7、2 → 5、1 → 3、6（独立顶级）
const LIST = [
    { id: 1, parent_id: null, depth: 0, name: '总部', has_children: true },
    { id: 2, parent_id: 1, depth: 1, name: '华东', has_children: true },
    { id: 4, parent_id: 2, depth: 2, name: '上海', has_children: true },
    { id: 7, parent_id: 4, depth: 3, name: '浦东', has_children: false },
    { id: 5, parent_id: 2, depth: 2, name: '江苏', has_children: false },
    { id: 3, parent_id: 1, depth: 1, name: '华北', has_children: false },
    { id: 6, parent_id: null, depth: 0, name: '外部合作', has_children: false },
];
const ids = (rows) => rows.map((row) => row.id);

function loadTree() {
    const window = {};
    new Function('window', treeSource)(window);
    return window.UserGroupTree;
}

function makeContext(overrides = {}) {
    const window = {};
    new Function('window', treeSource)(window);
    const axios = {
        get: vi.fn(async () => ({ data: { code: 0, data: [] } })),
        post: vi.fn(async () => ({ data: { code: 0, data: {} } })),
        put: vi.fn(async () => ({ data: { code: 0, data: {} } })),
        delete: vi.fn(async () => ({ data: { code: 0, data: {} } })),
    };
    const confirm = vi.fn(() => true);
    const alert = vi.fn();
    const mixin = new Function(
        'window', 'axios', 'confirm', 'alert',
        `${mixinSource}\nreturn window.UserGroupsAdminMixin;`,
    )(window, axios, confirm, alert);

    const self = Object.assign(
        { authToken: 'secret-token', groupAdminOnly: false, loadUsers: vi.fn(async () => {}), t: (key) => key },
        mixin.data(),
        mixin.methods,
    );
    Object.keys(mixin.computed).forEach((key) => {
        Object.defineProperty(self, key, { get: () => mixin.computed[key].call(self) });
    });
    Object.assign(self, overrides);
    return { self, mixin, axios, confirm, alert, tree: window.UserGroupTree };
}

describe('UserGroupTree.visibleRows', () => {
    it('未折叠时全部可见，保持先序', () => {
        expect(ids(loadTree().visibleRows(LIST, {}))).toEqual([1, 2, 4, 7, 5, 3, 6]);
        expect(ids(loadTree().visibleRows(LIST))).toEqual([1, 2, 4, 7, 5, 3, 6]);
    });

    it('折叠只隐藏后代：被折叠的分组自身仍显示', () => {
        expect(ids(loadTree().visibleRows(LIST, { 2: true }))).toEqual([1, 2, 3, 6]);
    });

    it('嵌套折叠：全部祖先展开才可见', () => {
        expect(ids(loadTree().visibleRows(LIST, { 4: true }))).toEqual([1, 2, 4, 5, 3, 6]);
        expect(ids(loadTree().visibleRows(LIST, { 1: true }))).toEqual([1, 6]);
    });

    it('折叠键用字符串或数字等价（模板里是 String(group.id)）', () => {
        expect(ids(loadTree().visibleRows(LIST, { '2': true }))).toEqual([1, 2, 3, 6]);
    });

    it('脏数据成环不会死循环', () => {
        const dirty = [{ id: 1, parent_id: 2 }, { id: 2, parent_id: 1 }, { id: 3, parent_id: null }];
        expect(ids(loadTree().visibleRows(dirty, { 1: true }))).toEqual([1, 3]);
    });
});

describe('UserGroupTree.descendantIds / eligibleParents', () => {
    it('后代不含自身，叶子分组为空', () => {
        const tree = loadTree();
        expect([...tree.descendantIds(LIST, 2)].sort()).toEqual([4, 5, 7]);
        expect([...tree.descendantIds(LIST, 7)]).toEqual([]);
    });

    it('父分组候选排除自身及其全部后代（否则成环）', () => {
        expect(ids(loadTree().eligibleParents(LIST, 4))).toEqual([1, 2, 5, 3, 6]);
        expect(ids(loadTree().eligibleParents(LIST, 1))).toEqual([6]);
    });

    it('新建分组（groupId 为空）时全部分组都可作为父分组', () => {
        expect(ids(loadTree().eligibleParents(LIST, null))).toEqual([1, 2, 4, 7, 5, 3, 6]);
    });
});

describe('UserGroupTree.indentLabel', () => {
    it('按深度加前缀，根分组不缩进', () => {
        const tree = loadTree();
        expect(tree.indentLabel(LIST[0])).toBe('总部');
        expect(tree.indentLabel(LIST[2])).toBe('-- -- 上海');
        expect(tree.indentLabel({ depth: 1, name: 'x' }, '· ')).toBe('· x');
    });
});

describe('user_groups mixin', () => {
    it('userGroupParentOptions：编辑时排除自身与后代并带缩进', () => {
        const { self } = makeContext();
        self.userGroups.list = LIST;
        self.userGroupModal.groupId = 4;
        const options = self.userGroupParentOptions;
        expect(options.map((option) => option.id)).toEqual([1, 2, 5, 3, 6]);
        expect(options.find((option) => option.id === 2).label).toBe('-- 华东');
        expect(options.find((option) => option.id === 1).label).toBe('总部');
    });

    it('编辑弹窗：父分组没变时不带 parent_id', async () => {
        const { self, axios } = makeContext();
        self.userGroupModal = {
            show: true, mode: 'edit', groupId: 4, name: '上海', remark: '',
            parentId: '2', originalParentId: '2', loading: false,
        };
        await self.submitUserGroupModal();
        const [url, payload] = axios.put.mock.calls[0];
        expect(url).toBe('/api/admin/user-groups/4');
        expect(payload).toEqual({ name: '上海', remark: null });
    });

    it('编辑弹窗：父分组变了才带 parent_id（数字）', async () => {
        const { self, axios } = makeContext();
        self.userGroupModal = {
            show: true, mode: 'edit', groupId: 4, name: '上海', remark: '',
            parentId: '3', originalParentId: '2', loading: false,
        };
        await self.submitUserGroupModal();
        expect(axios.put.mock.calls[0][1]).toEqual({ name: '上海', remark: null, parent_id: 3 });
    });

    it('编辑弹窗：改选「顶级」时 parent_id 传 null（显式移动到顶级）', async () => {
        const { self, axios } = makeContext();
        self.userGroupModal = {
            show: true, mode: 'edit', groupId: 4, name: '上海', remark: '',
            parentId: '', originalParentId: '2', loading: false,
        };
        await self.submitUserGroupModal();
        expect(axios.put.mock.calls[0][1]).toEqual({ name: '上海', remark: null, parent_id: null });
    });

    it('新建弹窗总是带 parent_id（顶级为 null）', async () => {
        const { self, axios } = makeContext();
        self.openUserGroupCreateModal({ id: 2, name: '华东' });
        self.userGroupModal.name = '新子组';
        await self.submitUserGroupModal();
        expect(axios.post.mock.calls[0][1]).toEqual({ name: '新子组', remark: null, parent_id: 2 });

        self.openUserGroupCreateModal();
        self.userGroupModal.name = '新顶级';
        await self.submitUserGroupModal();
        expect(axios.post.mock.calls[1][1]).toEqual({ name: '新顶级', remark: null, parent_id: null });
    });

    it('openUserGroupCreateModal 收到点击事件而不是分组行时按顶级处理', () => {
        const { self } = makeContext();
        // 模板里 @click 直接绑定方法时首个参数是 MouseEvent（没有 id）
        self.openUserGroupCreateModal({ type: 'click', target: {} });
        expect(self.userGroupModal.parentId).toBe('');
        expect(self.userGroupModal.mode).toBe('create');
    });

    it('分组管理员不带父分组新建时默认挂在管理范围的根分组下', () => {
        const { self } = makeContext();
        self.userGroups.list = LIST.slice(1, 5); // 接口只返回其子树，首行即根
        self.groupAdminOnly = true;
        self.openUserGroupCreateModal();
        expect(self.userGroupModal.parentId).toBe('2');
    });

    it('删除：有子分组或有成员时前端先拦截，不发请求', async () => {
        const { self, axios, alert } = makeContext();
        await self.deleteUserGroup({ id: 4, name: '上海', has_children: true, member_count: 0 });
        expect(alert).toHaveBeenCalledWith('user_group_delete_blocked_children');
        await self.deleteUserGroup({ id: 5, name: '江苏', has_children: false, member_count: 3 });
        expect(alert).toHaveBeenCalledWith('user_group_delete_blocked_members');
        expect(axios.delete).not.toHaveBeenCalled();
    });

    it('删除：空分组确认后调用 DELETE 并刷新列表', async () => {
        const { self, axios, confirm } = makeContext();
        await self.deleteUserGroup({ id: 7, name: '浦东', has_children: false, member_count: 0 });
        expect(confirm).toHaveBeenCalledWith('confirm_user_group_delete');
        expect(axios.delete).toHaveBeenCalledWith('/api/admin/user-groups/7', expect.objectContaining({
            headers: { Authorization: 'Bearer secret-token' },
        }));
        expect(axios.get).toHaveBeenCalledWith('/api/admin/user-groups', expect.any(Object));
    });

    it('折叠/展开：全部折叠只记录有子分组的行，再全部展开清空', () => {
        const { self } = makeContext();
        self.userGroups.list = LIST;
        self.setAllUserGroupsCollapsed(true);
        expect(Object.keys(self.userGroups.collapsed).sort()).toEqual(['1', '2', '4']);
        expect(ids(self.userGroupRows)).toEqual([1, 6]);
        self.setAllUserGroupsCollapsed(false);
        expect(self.userGroups.collapsed).toEqual({});
        expect(ids(self.userGroupRows)).toEqual([1, 2, 4, 7, 5, 3, 6]);
    });

    it('toggleUserGroupRow 来回切换', () => {
        const { self } = makeContext();
        self.userGroups.list = LIST;
        self.toggleUserGroupRow(LIST[1]);
        expect(ids(self.userGroupRows)).toEqual([1, 2, 3, 6]);
        self.toggleUserGroupRow(LIST[1]);
        expect(ids(self.userGroupRows)).toEqual([1, 2, 4, 7, 5, 3, 6]);
    });

    it('loadUserGroups：列表刷新后清理已不存在分组的折叠状态', async () => {
        const { self, axios } = makeContext();
        axios.get.mockResolvedValue({ data: { code: 0, data: LIST } });
        await self.loadUserGroups(true);
        self.toggleUserGroupRow(LIST[1]);
        expect(self.userGroups.collapsed).toEqual({ 2: true });
        axios.get.mockResolvedValue({ data: { code: 0, data: [LIST[0], LIST[5], LIST[6]] } });
        await self.loadUserGroups(true);
        expect(self.userGroups.collapsed).toEqual({});
    });

    it('成员弹窗：含子组开关把 include_descendants 传给接口', async () => {
        const { self, axios } = makeContext();
        axios.get.mockResolvedValue({
            data: { code: 0, data: { members: [], total: 0, page: 1, page_size: 20, can_manage_admins: false } },
        });
        self.openUserGroupMembersModal({ id: 2, name: '华东', can_manage_admins: false });
        expect(axios.get.mock.calls[0][1].params).toEqual({ page: 1, page_size: 20, include_descendants: false });
        await self.setUserGroupMembersScope(true);
        expect(axios.get.mock.calls[1][1].params).toEqual({ page: 1, page_size: 20, include_descendants: true });
        expect(self.userGroupMembersModal.canManageAdmins).toBe(false);
    });

    it('任命开关：对所在分组（canManageAdmins=false）不发请求', async () => {
        const { self, axios } = makeContext();
        self.userGroupMembersModal.canManageAdmins = false;
        await self.toggleUserGroupAdmin({ user_id: 11, nickname: '张三', is_group_admin: false });
        expect(axios.put).not.toHaveBeenCalled();
    });

    it('移出成员：PUT group_id=null 并刷新分组列表；组管理员不去拉全局用户列表', async () => {
        const { self, axios } = makeContext({ groupAdminOnly: true });
        self.userGroupMembersModal.groupId = 4;
        self.userGroupMembersModal.groupName = '上海';
        axios.get.mockResolvedValue({ data: { code: 0, data: { members: [], total: 0, page: 1, page_size: 20 } } });
        await self.removeUserGroupMember({ user_id: 20, nickname: '小红', display_name: '小红' });
        expect(axios.put.mock.calls[0].slice(0, 2)).toEqual(['/api/admin/users/20/group', { group_id: null }]);
        expect(self.loadUsers).not.toHaveBeenCalled();
        expect(axios.get).toHaveBeenCalledWith('/api/admin/user-groups', expect.any(Object));
    });

    it('全局管理员改成员归属后会刷新用户列表', async () => {
        const { self } = makeContext({ groupAdminOnly: false });
        await self.refreshAfterMembershipChange();
        expect(self.loadUsers).toHaveBeenCalledTimes(1);
    });
});
