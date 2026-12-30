/**
 * 管理后台「用户管理」模块的「成员」页签（mixin，挂载到 admin 根应用；仅分组管理员使用）。
 *
 * 分组管理员进入后台只有「用户管理」一个模块，分两个页签：
 * - 「成员」（本文件）：管理范围内（所在分组及其全部后代分组）全部成员的平铺列表，
 *   可搜索、按分组筛选、设为/取消分组管理员、移出、设组、添加成员，以及「分配算力」
 *   （把我自己账户里的算力转给成员，自己扣多少、对方加多少）；
 * - 「分组」（user_groups.js）：分组树。
 * 除「分配算力」（POST /api/admin/members/{user_id}/power-transfer，只动调用者自己的余额）
 * 外没有新增权限：列表读 GET /api/admin/members，其余操作全部复用分组的既有接口；
 * 管理范围由后端逐请求校验，这里只按接口返回的开关（can_manage_admins）渲染。
 * 请求工具（API_ROOT / unwrapData / apiError）与设组、成员弹窗由 user_groups.js 提供，
 * 须先于本文件加载。所有请求复用 admin 根应用中的 Bearer 凭据（this.authToken）。
 */
(function () {
    'use strict';

    const shared = window.UserGroupsAdminShared || {};
    const API_ROOT = shared.API_ROOT || '/api/admin';
    const unwrapData = shared.unwrapData;
    const apiError = shared.apiError;
    // 分配算力请求的客户端超时：在途期间不允许关闭/重开弹窗，必须保证 loading 一定会被收掉，
    // 否则一次挂死的请求会把弹窗锁死。超时后用同一个幂等号重试即可（服务端 409 视为已到账）。
    const SCOPE_POWER_TIMEOUT_MS = 30000;

    window.UserMembersAdminMixin = {
        data() {
            return {
                // 「用户管理」模块的当前页签：members | groups（页签栏只对分组管理员显示）
                userGroupTab: 'members',
                // 「成员」页签：管理范围内全部成员的平铺列表
                scopeMembers: {
                    list: [],
                    total: 0,
                    page: 1,
                    pageSize: 20,
                    keyword: '', // 输入框里的内容；回车或点搜索才生效
                    appliedKeyword: '', // 已生效到列表的搜索词
                    groupId: '', // 分组筛选；'' = 范围内全部分组
                    loading: false,
                    loaded: false,
                    error: '',
                    seq: 0, // 最近一次发出的请求序号：只采纳最新一次请求的结果
                    myPower: 0, // 我的可用算力（分配算力从这里转出）
                },
                // 「添加成员」：先选要加入的分组，再到该分组的成员弹窗里搜索候选
                scopeMemberAddModal: {
                    show: false,
                    groupId: '',
                },
                // 「分配算力」：把我自己的算力转给成员
                scopePowerModal: {
                    show: false,
                    userId: null,
                    userName: '',
                    targetPower: 0, // 成员当前余额（仅展示）
                    myPower: 0, // 打开弹窗时我的可用算力
                    amount: '', // 输入框里的值
                    note: '',
                    requestId: '', // 幂等号：每次打开弹窗生成一次，失败重试沿用
                    error: '',
                    loading: false,
                },
            };
        },

        computed: {
            scopeMembersTotalPages() {
                const state = this.scopeMembers;
                return Math.max(1, Math.ceil(state.total / state.pageSize));
            },

            // 当前列表里有没有分组管理员本人（用于显示「不能对自己操作」的提示）
            scopeMembersHasSelf() {
                return this.scopeMembers.list.some((row) => this.isOwnMemberRow(row));
            },
        },

        methods: {
            // ---------- 页签 ----------
            setUserGroupTab(tab) {
                if (tab !== 'members' && tab !== 'groups') return;
                this.userGroupTab = tab;
                // 每次切回成员页签都重新拉取：分组页签的成员弹窗里也可能改过归属与管理员
                if (tab === 'members' && this.groupAdminOnly) this.loadScopeMembers(true);
            },

            // ---------- 成员列表 ----------
            // force=false 时只在尚未加载过时拉取；force=true 总是重新拉取
            async loadScopeMembers(force) {
                const state = this.scopeMembers;
                if (state.loaded && !force) return;
                const seq = ++state.seq;
                state.loading = true;
                state.error = '';
                try {
                    const data = unwrapData(await axios.get(`${API_ROOT}/members`, {
                        params: {
                            keyword: state.appliedKeyword || undefined,
                            group_id: state.groupId === '' ? undefined : Number(state.groupId),
                            page: state.page,
                            page_size: state.pageSize,
                        },
                        headers: { 'Authorization': `Bearer ${this.authToken}` }
                    }));
                    // 期间又发过新请求（改筛选、翻页）：过期结果直接丢弃
                    if (seq !== state.seq) return;
                    state.list = Array.isArray(data.members) ? data.members : [];
                    state.total = data.total || 0;
                    state.myPower = Number(data.my_power) || 0;
                    state.loaded = true;
                } catch (error) {
                    if (seq === state.seq) state.error = apiError(error);
                } finally {
                    if (seq === state.seq) state.loading = false;
                }
            },

            searchScopeMembers() {
                const state = this.scopeMembers;
                state.appliedKeyword = (state.keyword || '').trim();
                state.page = 1;
                this.loadScopeMembers(true);
            },

            filterScopeMembersByGroup() {
                this.scopeMembers.page = 1;
                this.loadScopeMembers(true);
            },

            prevScopeMembersPage() {
                const state = this.scopeMembers;
                if (state.page > 1) {
                    state.page -= 1;
                    this.loadScopeMembers(true);
                }
            },

            nextScopeMembersPage() {
                const state = this.scopeMembers;
                if (state.page < this.scopeMembersTotalPages) {
                    state.page += 1;
                    this.loadScopeMembers(true);
                }
            },

            // 成员归属变化后同步成员页签。由 user_groups.js 的 refreshAfterMembershipChange
            // 调用：成员弹窗、设组弹窗里的增减也走那里，不必在各个操作里重复刷新。
            async reloadScopeMembersAfterChange() {
                if (!this.groupAdminOnly) return;
                await this.loadScopeMembers(true);
                // 移出末页最后一人后当前页可能已空，回退一页
                const state = this.scopeMembers;
                if (state.page > this.scopeMembersTotalPages) {
                    state.page = this.scopeMembersTotalPages;
                    await this.loadScopeMembers(true);
                }
            },

            // ---------- 设为 / 取消分组管理员（能否操作以后端返回的行级开关为准） ----------
            async toggleScopeMemberAdmin(member) {
                if (!member.can_manage_admins) return;
                const next = !member.is_group_admin;
                const message = this.t(next ? 'confirm_group_admin_grant' : 'confirm_group_admin_revoke', {
                    name: member.display_name || member.nickname,
                });
                if (!confirm(message)) return;

                try {
                    await axios.put(`${API_ROOT}/users/${member.user_id}/group-admin`, {
                        is_group_admin: next,
                    }, { headers: { 'Authorization': `Bearer ${this.authToken}` } });
                    await this.loadScopeMembers(true);
                    // 分组树上的管理员名单同步更新
                    await this.loadUserGroups(true);
                } catch (error) {
                    alert(apiError(error));
                }
            },

            // ---------- 移出成员（回到未分组） ----------
            async removeScopeMember(member) {
                // 分组管理员不能移出自己：身份绑定归属，移出会立刻失去管理员身份（设组按钮同理置灰）
                if (this.isOwnMemberRow(member)) return;
                const group = member.group_name || this.t('group_ungrouped');
                if (!confirm(this.t('confirm_group_member_remove', {
                    name: member.display_name || member.nickname,
                    group,
                }))) return;

                try {
                    await axios.put(`${API_ROOT}/users/${member.user_id}/group`, {
                        group_id: null,
                    }, { headers: { 'Authorization': `Bearer ${this.authToken}` } });
                    await this.refreshAfterMembershipChange();
                } catch (error) {
                    alert(apiError(error));
                }
            },

            // 设组直接复用用户管理页的 openSetUserGroupModal(member)：行字段与用户列表一致，
            // 分组下拉读 userGroups.list（对分组管理员已是管理范围内的分组）。

            // ---------- 添加成员：先选目标分组，再到该分组的成员弹窗里搜索候选 ----------
            async openScopeMemberAddModal() {
                // 分组下拉需要分组列表；未加载过则先拉取
                if (!this.userGroups.loaded) {
                    await this.loadUserGroups();
                }
                const list = this.userGroups.list;
                this.scopeMemberAddModal = {
                    show: true,
                    // 默认是管理范围的根分组（列表为先序平铺，首行即根）
                    groupId: list.length > 0 ? String(list[0].id) : '',
                };
            },

            closeScopeMemberAddModal() {
                this.scopeMemberAddModal.show = false;
            },

            confirmScopeMemberAdd() {
                const groupId = this.scopeMemberAddModal.groupId;
                const group = this.userGroups.list.find((row) => String(row.id) === String(groupId));
                if (!group) return;
                this.closeScopeMemberAddModal();
                // 打开该分组的成员弹窗并直接展开候选搜索
                this.openUserGroupMembersModal(group);
                this.openUserGroupCandidates();
            },

            // ---------- 分配算力：把我自己的算力转给成员 ----------
            // 幂等号：每次打开弹窗生成一次，失败重试沿用（服务端对同一请求号只会到账一次）
            newScopePowerRequestId() {
                if (window.crypto && typeof window.crypto.randomUUID === 'function') {
                    return window.crypto.randomUUID();
                }
                return `t${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
            },

            openScopePowerModal(member) {
                // 分组管理员不能给自己分配（按钮已置灰，这里兜住入口）
                if (this.isOwnMemberRow(member)) return;
                // 有划转在途时不允许重开：重开会生成新的幂等号，同一笔可能被提交两次
                if (this.scopePowerModal.loading) return;
                this.scopePowerModal = {
                    show: true,
                    userId: member.user_id,
                    userName: member.display_name || member.nickname || this.t('user_fallback_label', { id: member.user_id }),
                    targetPower: Number(member.computing_power) || 0,
                    myPower: this.scopeMembers.myPower,
                    amount: '',
                    note: '',
                    requestId: this.newScopePowerRequestId(),
                    error: '',
                    loading: false,
                };
            },

            closeScopePowerModal() {
                // 请求在途时不允许关闭（× / 遮罩 / 取消都走这里）：关掉再打开会换新的幂等号，
                // 同一笔可能被提交两次。提交结束后由 submitScopePowerTransfer 自己收尾。
                if (this.scopePowerModal.loading) return;
                this.scopePowerModal.show = false;
            },

            async submitScopePowerTransfer() {
                const modal = this.scopePowerModal;
                if (modal.loading) return;
                const amount = Number(modal.amount);
                modal.error = '';
                if (!Number.isInteger(amount) || amount <= 0) {
                    modal.error = this.t('transfer_power_amount_required');
                    return;
                }
                // 界面先拦一道；真正的余额校验在服务端（事务内加锁判断）
                if (amount > modal.myPower) {
                    modal.error = this.t('transfer_power_amount_exceeds', { power: modal.myPower });
                    return;
                }

                modal.loading = true;
                try {
                    await axios.post(`${API_ROOT}/members/${modal.userId}/power-transfer`, {
                        amount,
                        request_id: modal.requestId,
                        note: (modal.note || '').trim() || undefined,
                    }, {
                        headers: { 'Authorization': `Bearer ${this.authToken}` },
                        timeout: SCOPE_POWER_TIMEOUT_MS,
                    });
                    // 收尾只动本次提交的那个对象（在途期间不允许关闭/重开，这里再兜一层：万一
                    // 对象被换掉，也不会误关别人后开的弹窗）。不能走 closeScopePowerModal——
                    // 它在 loading 期间直接返回。
                    if (this.scopePowerModal === modal) modal.show = false;
                    this.showToast(this.t('toast_transfer_power_done', { name: modal.userName, amount }), 'success');
                    // 余额变了：成员的余额与我的余额都要重新拉
                    await this.loadScopeMembers(true);
                } catch (error) {
                    const status = error?.response?.status;
                    if (status === 409) {
                        // 这个请求号已经到过账（上一次提交其实成功了，只是响应没回来）：按成功处理
                        if (this.scopePowerModal === modal) modal.show = false;
                        await this.loadScopeMembers(true);
                        return;
                    }
                    // 其余失败（余额不足、成员已不在范围内等）：弹窗留着，同一个请求号可以直接重试
                    modal.error = apiError(error);
                    if (status === 404) this.loadScopeMembers(true);
                } finally {
                    modal.loading = false;
                }
            },
        },
    };
})();
