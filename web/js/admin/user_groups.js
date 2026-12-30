/**
 * 管理后台「用户分组」页面（mixin，挂载到 admin 根应用）。
 *
 * 分组支持无限层级嵌套（组中组）；用户单组制：一个用户最多属于一个组。
 * 全局管理员可管理全部分组；分组管理员（users.is_group_admin）登录后只有
 * 「用户管理」一个模块（成员 / 分组两个页签，成员页签见 user_members.js），
 * 只能管理其所在分组及其全部后代分组——管理范围由后端逐请求校验，这里只按
 * 接口返回的范围与开关（can_manage_admins）渲染。
 * 所有请求复用 admin 根应用中的 Bearer 凭据（this.authToken）。
 */
(function () {
    'use strict';

    const API_ROOT = '/api/admin';

    function unwrapData(response) {
        const body = response && response.data;
        if (body && Object.prototype.hasOwnProperty.call(body, 'code') && body.code !== 0) {
            throw new Error(body.detail || body.error || 'Operation failed');
        }
        return body && Object.prototype.hasOwnProperty.call(body, 'data') ? body.data : body;
    }

    function apiError(error) {
        return error?.response?.data?.detail
            || error?.response?.data?.error
            || error?.message
            || String(error);
    }

    // 同属「用户管理」模块的成员页签（user_members.js）复用这里的请求工具
    window.UserGroupsAdminShared = { API_ROOT, unwrapData, apiError };

    window.UserGroupsAdminMixin = {
        data() {
            return {
                userGroups: {
                    list: [], // 先序平铺的分组行（已按管理范围裁剪），每行带 depth
                    loading: false,
                    loaded: false,
                    error: '',
                    collapsed: {}, // { [分组id]: true } 被折叠的分组
                },
                userGroupModal: {
                    show: false,
                    mode: 'create', // create | edit
                    groupId: null,
                    name: '',
                    remark: '',
                    parentId: '', // 所属父分组；'' = 顶级（仅全局管理员可选）
                    originalParentId: '',
                    loading: false,
                },
                userGroupMembersModal: {
                    show: false,
                    groupId: null,
                    groupName: '',
                    members: [],
                    total: 0,
                    page: 1,
                    pageSize: 20,
                    loading: false,
                    // 是否连同后代分组一起查看
                    includeDescendants: false,
                    // 能否在本组任命/移除分组管理员（分组管理员对所在组为 false）
                    canManageAdmins: true,
                    // 「添加成员」候选搜索
                    showCandidates: false,
                    candidateKeyword: '',
                    candidateList: [],
                    candidateTotal: 0,
                    candidatePage: 1,
                    candidateLoading: false,
                },
                // 用户管理页「设组」弹窗
                userGroupSetModal: {
                    show: false,
                    userId: null,
                    userName: '',
                    currentGroupId: null,
                    selectedGroupId: '', // '' = 未分组
                    loading: false,
                },
            };
        },

        computed: {
            // 折叠状态下仍应显示的分组行（父分组折叠时，其后代整体隐藏）
            userGroupRows() {
                if (!window.UserGroupTree) return this.userGroups.list;
                return window.UserGroupTree.visibleRows(this.userGroups.list, this.userGroups.collapsed);
            },

            // 当前弹窗可选的父分组：编辑时排除自身及其后代（否则成环）
            userGroupParentOptions() {
                const modal = this.userGroupModal;
                const list = this.userGroups.list;
                if (!window.UserGroupTree) return list.map((row) => ({ id: row.id, label: row.name }));
                return window.UserGroupTree.eligibleParents(list, modal.groupId)
                    .map((row) => ({ id: row.id, label: window.UserGroupTree.indentLabel(row) }));
            },

            // 父分组下拉是否可操作：分组管理员编辑所在分组时既不能选顶级也没有可选上级
            userGroupParentEditable() {
                return this.userGroupCanUseRoot() || this.userGroupParentOptions.length > 0;
            },

            // 成员弹窗 / 候选列表里是否列着当前分组管理员本人（用于显示「不能对自己操作」的提示）
            userGroupMembersModalHasSelf() {
                return this.userGroupMembersModal.members.some((row) => this.isOwnMemberRow(row));
            },

            userGroupCandidatesHasSelf() {
                return this.userGroupMembersModal.candidateList.some((row) => this.isOwnMemberRow(row));
            },
        },

        methods: {
            // ---------- 分组列表（树形） ----------
            async loadUserGroups(force) {
                const state = this.userGroups;
                if (state.loading) return;
                if (state.loaded && !force) return;
                state.loading = true;
                state.error = '';
                try {
                    const data = unwrapData(await axios.get(`${API_ROOT}/user-groups`, {
                        headers: { 'Authorization': `Bearer ${this.authToken}` }
                    }));
                    state.list = Array.isArray(data) ? data : [];
                    state.loaded = true;
                    // 已不存在的分组不再保留折叠状态
                    const alive = new Set(state.list.map((row) => String(row.id)));
                    Object.keys(state.collapsed).forEach((id) => {
                        if (!alive.has(id)) delete state.collapsed[id];
                    });
                } catch (error) {
                    state.error = apiError(error);
                } finally {
                    state.loading = false;
                }
            },

            toggleUserGroupRow(row) {
                const collapsed = this.userGroups.collapsed;
                const key = String(row.id);
                if (collapsed[key]) delete collapsed[key];
                else collapsed[key] = true;
            },

            setAllUserGroupsCollapsed(collapsed) {
                const next = {};
                if (collapsed) {
                    this.userGroups.list.forEach((row) => {
                        if (row.has_children) next[String(row.id)] = true;
                    });
                }
                this.userGroups.collapsed = next;
            },

            userGroupIndentStyle(row) {
                return { paddingLeft: `${Math.max(0, Number(row.depth) || 0) * 20 + 10}px` };
            },

            userGroupAdminNames(group) {
                return (group.group_admins || []).map((admin) => admin.display_name).join('、');
            },

            // 当前账号是否为全局管理员（分组管理员只能把分组挂在自己管理范围的内部）
            userGroupCanUseRoot() {
                return !this.groupAdminOnly;
            },

            // 这一行是不是当前登录的分组管理员本人。分组管理员身份绑定归属：对自己设组、
            // 移出或加入别的分组，都会立刻失去管理员身份，所以界面上这类操作对本人一律
            // 置灰，方法入口也一并拦下。只是界面约束，后端接口没有改。
            isOwnMemberRow(member) {
                return Boolean(
                    this.groupAdminOnly && this.adminMe && member && member.user_id === this.adminMe.user_id
                );
            },

            // 成员归属变更后刷新分组列表的成员数；用户管理页列表只有全局管理员能看，
            // 分组管理员的「用户管理 → 成员」页签则由 reloadScopeMembersAfterChange 刷新
            async refreshAfterMembershipChange() {
                await this.loadUserGroups(true);
                if (!this.groupAdminOnly && typeof this.loadUsers === 'function') {
                    await this.loadUsers();
                }
                if (this.groupAdminOnly && typeof this.reloadScopeMembersAfterChange === 'function') {
                    await this.reloadScopeMembersAfterChange();
                }
            },

            // ---------- 创建/编辑分组 ----------
            // parent 可传分组行（在该组下新建子分组）。不传时：全局管理员新建顶级
            // 分组（可在弹窗里改选父分组）；分组管理员默认挂在其管理范围的根分组下。
            openUserGroupCreateModal(parent) {
                const parentNode = parent && parent.id != null ? parent : null;
                let parentId = parentNode ? String(parentNode.id) : '';
                if (!parentNode && this.groupAdminOnly && this.userGroups.list.length > 0) {
                    parentId = String(this.userGroups.list[0].id);
                }
                this.userGroupModal = {
                    show: true,
                    mode: 'create',
                    groupId: null,
                    name: '',
                    remark: '',
                    parentId,
                    originalParentId: '',
                    loading: false,
                };
            },

            openUserGroupEditModal(group) {
                const parentId = group.parent_id != null ? String(group.parent_id) : '';
                this.userGroupModal = {
                    show: true,
                    mode: 'edit',
                    groupId: group.id,
                    name: group.name || '',
                    remark: group.remark || '',
                    parentId,
                    originalParentId: parentId,
                    loading: false,
                };
            },

            closeUserGroupModal() {
                this.userGroupModal.show = false;
            },

            async submitUserGroupModal() {
                const modal = this.userGroupModal;
                const name = (modal.name || '').trim();
                if (!name) {
                    alert(this.t('user_group_name_required'));
                    return;
                }
                const isEdit = modal.mode === 'edit';
                if (!confirm(this.t(isEdit ? 'confirm_user_group_update' : 'confirm_user_group_create', { name }))) {
                    return;
                }
                const parentId = modal.parentId === '' ? null : parseInt(modal.parentId, 10);
                modal.loading = true;
                try {
                    if (isEdit) {
                        const payload = {
                            name,
                            remark: (modal.remark || '').trim() || null,
                        };
                        // 只在父分组真的变了的时候才带 parent_id（传 null 表示移到顶级）
                        if (modal.parentId !== modal.originalParentId) payload.parent_id = parentId;
                        await axios.put(`${API_ROOT}/user-groups/${modal.groupId}`, payload, {
                            headers: { 'Authorization': `Bearer ${this.authToken}` }
                        });
                    } else {
                        await axios.post(`${API_ROOT}/user-groups`, {
                            name,
                            remark: (modal.remark || '').trim() || null,
                            parent_id: parentId,
                        }, { headers: { 'Authorization': `Bearer ${this.authToken}` } });
                    }
                    this.closeUserGroupModal();
                    await this.loadUserGroups(true);
                } catch (error) {
                    alert(apiError(error));
                } finally {
                    modal.loading = false;
                }
            },

            // ---------- 删除分组（仍有子分组或成员时后端会拒绝） ----------
            async deleteUserGroup(group) {
                if (group.has_children) {
                    alert(this.t('user_group_delete_blocked_children', { name: group.name }));
                    return;
                }
                if (group.member_count > 0) {
                    alert(this.t('user_group_delete_blocked_members', { name: group.name, count: group.member_count }));
                    return;
                }
                if (!confirm(this.t('confirm_user_group_delete', { name: group.name }))) return;

                try {
                    await axios.delete(`${API_ROOT}/user-groups/${group.id}`, {
                        headers: { 'Authorization': `Bearer ${this.authToken}` }
                    });
                    await this.loadUserGroups(true);
                } catch (error) {
                    alert(apiError(error));
                }
            },

            // ---------- 分组成员 ----------
            openUserGroupMembersModal(group) {
                const state = this.userGroupMembersModal;
                state.show = true;
                state.groupId = group.id;
                state.groupName = group.name || '';
                state.members = [];
                state.total = 0;
                state.page = 1;
                state.includeDescendants = false;
                state.canManageAdmins = group.can_manage_admins !== false;
                state.showCandidates = false;
                state.candidateKeyword = '';
                state.candidateList = [];
                state.candidateTotal = 0;
                state.candidatePage = 1;
                this.loadUserGroupMembers();
            },

            closeUserGroupMembersModal() {
                this.userGroupMembersModal.show = false;
                this.userGroupMembersModal.groupId = null;
                this.userGroupMembersModal.members = [];
            },

            async loadUserGroupMembers() {
                const state = this.userGroupMembersModal;
                if (!state.groupId) return;
                state.loading = true;
                try {
                    const data = unwrapData(await axios.get(
                        `${API_ROOT}/user-groups/${state.groupId}/members`,
                        {
                            params: {
                                page: state.page,
                                page_size: state.pageSize,
                                include_descendants: state.includeDescendants,
                            },
                            headers: { 'Authorization': `Bearer ${this.authToken}` }
                        }
                    ));
                    state.members = Array.isArray(data.members) ? data.members : [];
                    state.total = data.total || 0;
                    if (typeof data.can_manage_admins === 'boolean') {
                        state.canManageAdmins = data.can_manage_admins;
                    }
                } catch (error) {
                    alert(apiError(error));
                } finally {
                    state.loading = false;
                }
            },

            setUserGroupMembersScope(includeDescendants) {
                const state = this.userGroupMembersModal;
                if (state.includeDescendants === includeDescendants) return;
                state.includeDescendants = includeDescendants;
                state.page = 1;
                this.loadUserGroupMembers();
            },

            userGroupMembersTotalPages() {
                const state = this.userGroupMembersModal;
                return Math.max(1, Math.ceil(state.total / state.pageSize));
            },

            prevGroupMembersPage() {
                const state = this.userGroupMembersModal;
                if (state.page > 1) {
                    state.page -= 1;
                    this.loadUserGroupMembers();
                }
            },

            nextGroupMembersPage() {
                const state = this.userGroupMembersModal;
                if (state.page < this.userGroupMembersTotalPages()) {
                    state.page += 1;
                    this.loadUserGroupMembers();
                }
            },

            // ---------- 任命 / 移除分组管理员（身份绑定归属：换组即自动撤销） ----------
            async toggleUserGroupAdmin(member) {
                const state = this.userGroupMembersModal;
                if (!state.canManageAdmins) return;
                const next = !member.is_group_admin;
                const message = this.t(next ? 'confirm_group_admin_grant' : 'confirm_group_admin_revoke', {
                    name: member.display_name || member.nickname,
                });
                if (!confirm(message)) return;

                try {
                    await axios.put(`${API_ROOT}/users/${member.user_id}/group-admin`, {
                        is_group_admin: next,
                    }, { headers: { 'Authorization': `Bearer ${this.authToken}` } });
                    await this.loadUserGroupMembers();
                    await this.loadUserGroups(true);
                } catch (error) {
                    alert(apiError(error));
                }
            },

            // ---------- 移出成员（回到未分组） ----------
            async removeUserGroupMember(member) {
                if (this.isOwnMemberRow(member)) return;
                const state = this.userGroupMembersModal;
                const name = member.display_name || member.nickname;
                if (!confirm(this.t('confirm_group_member_remove', { name, group: state.groupName }))) return;

                try {
                    await axios.put(`${API_ROOT}/users/${member.user_id}/group`, {
                        group_id: null,
                    }, { headers: { 'Authorization': `Bearer ${this.authToken}` } });
                    await this.refreshAfterMembershipChange();
                    await this.loadUserGroupMembers();
                    // 移出末页最后一人后当前页可能已空，回退一页
                    if (state.page > this.userGroupMembersTotalPages()) {
                        state.page = this.userGroupMembersTotalPages();
                        await this.loadUserGroupMembers();
                    }
                } catch (error) {
                    alert(apiError(error));
                }
            },

            // ---------- 添加成员：搜索可加入本组的用户 ----------
            // 全局管理员可把任何用户加入；分组管理员只能看到管理范围内的用户（未分组用户不可见）
            openUserGroupCandidates() {
                const state = this.userGroupMembersModal;
                state.showCandidates = true;
                state.candidateKeyword = '';
                state.candidateList = [];
                state.candidateTotal = 0;
                state.candidatePage = 1;
                this.loadUserGroupCandidates();
            },

            closeUserGroupCandidates() {
                this.userGroupMembersModal.showCandidates = false;
            },

            async loadUserGroupCandidates() {
                const state = this.userGroupMembersModal;
                if (!state.groupId) return;
                state.candidateLoading = true;
                try {
                    const data = unwrapData(await axios.get(
                        `${API_ROOT}/user-groups/${state.groupId}/member-candidates`,
                        {
                            params: {
                                keyword: (state.candidateKeyword || '').trim() || undefined,
                                page: state.candidatePage,
                                page_size: state.pageSize,
                            },
                            headers: { 'Authorization': `Bearer ${this.authToken}` }
                        }
                    ));
                    state.candidateList = Array.isArray(data.candidates) ? data.candidates : [];
                    state.candidateTotal = data.total || 0;
                } catch (error) {
                    alert(apiError(error));
                } finally {
                    state.candidateLoading = false;
                }
            },

            searchUserGroupCandidates() {
                this.userGroupMembersModal.candidatePage = 1;
                this.loadUserGroupCandidates();
            },

            userGroupCandidatesTotalPages() {
                const state = this.userGroupMembersModal;
                return Math.max(1, Math.ceil(state.candidateTotal / state.pageSize));
            },

            prevUserGroupCandidatesPage() {
                const state = this.userGroupMembersModal;
                if (state.candidatePage > 1) {
                    state.candidatePage -= 1;
                    this.loadUserGroupCandidates();
                }
            },

            nextUserGroupCandidatesPage() {
                const state = this.userGroupMembersModal;
                if (state.candidatePage < this.userGroupCandidatesTotalPages()) {
                    state.candidatePage += 1;
                    this.loadUserGroupCandidates();
                }
            },

            async addUserGroupCandidate(candidate) {
                // 把自己加进下级分组同样会换组：与移出一样不许对自己操作
                if (this.isOwnMemberRow(candidate)) return;
                const state = this.userGroupMembersModal;
                try {
                    await axios.put(`${API_ROOT}/users/${candidate.user_id}/group`, {
                        group_id: state.groupId,
                    }, { headers: { 'Authorization': `Bearer ${this.authToken}` } });
                    await this.refreshAfterMembershipChange();
                    await this.loadUserGroupCandidates();
                    await this.loadUserGroupMembers();
                } catch (error) {
                    alert(apiError(error));
                }
            },

            // ---------- 用户管理页「设组」 ----------
            async openSetUserGroupModal(user) {
                // 分组管理员不能给自己设组（成员页签里本人那一行的按钮已置灰，这里兜住入口）
                if (this.isOwnMemberRow(user)) return;
                // 分组下拉需要分组列表；未加载过则先拉取
                if (!this.userGroups.loaded) {
                    await this.loadUserGroups();
                }
                this.userGroupSetModal = {
                    show: true,
                    userId: user.user_id,
                    userName: user.display_name || this.t('user_fallback_label', { id: user.user_id }),
                    currentGroupId: user.group_id || null,
                    selectedGroupId: user.group_id != null ? String(user.group_id) : '',
                    loading: false,
                };
            },

            closeSetUserGroupModal() {
                this.userGroupSetModal.show = false;
            },

            async submitSetUserGroup() {
                const modal = this.userGroupSetModal;
                const groupId = modal.selectedGroupId === '' ? null : parseInt(modal.selectedGroupId, 10);
                modal.loading = true;
                try {
                    await axios.put(`${API_ROOT}/users/${modal.userId}/group`, {
                        group_id: groupId,
                    }, { headers: { 'Authorization': `Bearer ${this.authToken}` } });
                    this.closeSetUserGroupModal();
                    // 同步刷新分组列表，避免返回分组页时成员数仍是旧值
                    await this.refreshAfterMembershipChange();
                } catch (error) {
                    alert(apiError(error));
                } finally {
                    modal.loading = false;
                }
            },

            userGroupOptionLabel(group) {
                return window.UserGroupTree ? window.UserGroupTree.indentLabel(group) : (group.name || '');
            },

            userGroupNameById(groupId) {
                if (groupId == null) return '';
                const group = this.userGroups.list.find(g => g.id === groupId);
                return group ? group.name : '';
            },
        },
    };
})();
