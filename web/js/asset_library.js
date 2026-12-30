/**
 * asset_library.js — 资产库公共模块（marketing_agent / video_workflow / storyboard 三页共用）。
 *
 * 依赖（页面需先加载）：web/js/escape.js（HTML 转义，XSS 红线：所有用户内容必须转义）、
 * web/css/asset_library.css。
 *
 * 能力：
 *  - AssetLibrary.promptAdd({sourceUrl, name})      加入资产库弹窗（分组/权限设置）
 *  - AssetLibrary.openModal({onPick})               资产库浏览弹窗（分组筛选/搜索/分页；onPick 时为选择器模式）
 *  - AssetLibrary.fetchMentionItems(keyword)         @ 提及数据源（返回 [{id,name,thumb}])
 *  - AssetLibrary.MENTION_PREFIX                     提及 token 前缀 '@资产:'
 *  - AssetLibrary.buildMentionToken(asset)           生成 `@资产:{id}` token
 *  - AssetLibrary.resolveMentionTokens(text)         提交前把 token 解析为 ![名称](/upload/相对路径)
 *  - AssetLibrary.toast(message, isError)            轻提示
 *  - AssetLibrary.getStatus(force?)                  功能状态探测（TTL 缓存，返回 Promise）
 *  - AssetLibrary.isAddDisabled()                    同步查询「加入资产库」按钮是否应置灰（渲染点用）
 *  - AssetLibrary.applyAddButtonState(root?)         刷新当前页面或指定容器内入库按钮的置灰态
 *  - AssetLibrary.getAddDisabledTitle()              当前置灰原因的悬停提示文案
 *
 * 后端接口见 api/asset_library.py（/api/asset-library/*）与 docs/backend/asset_library.md。
 */
(function () {
    'use strict';

    var MENTION_PREFIX = '@资产:';
    var TOKEN_RE = /@资产:(\d+)(?![\d])/g;

    // id -> asset 详情缓存（提及解析用；页面级生命周期足够）
    var assetCache = {};

    // ============ 基础工具 ============

    function esc(value) {
        return window.escapeHtml ? window.escapeHtml(value) : String(value == null ? '' : value)
            .replace(/[&<>"']/g, function (c) {
                return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
            });
    }

    function getAuthToken() {
        try { return localStorage.getItem('auth_token') || ''; } catch (e) { return ''; }
    }

    function toast(message, isError) {
        var el = document.createElement('div');
        el.className = 'al-toast' + (isError ? ' al-toast--error' : '');
        el.textContent = message;
        document.body.appendChild(el);
        setTimeout(function () { el.remove(); }, isError ? 3500 : 2200);
    }

    function apiError(result, fallback) {
        if (result && result.detail) return result.detail;
        if (result && result.message) return result.message;
        return fallback || '操作失败，请稍后重试';
    }

    function api(path, options) {
        options = options || {};
        var headers = { 'Authorization': 'Bearer ' + getAuthToken() };
        if (options.body && !(options.body instanceof FormData)) {
            headers['Content-Type'] = 'application/json';
            options.body = JSON.stringify(options.body);
        }
        options.headers = headers;
        return fetch('/api/asset-library' + path, options).then(function (res) {
            return res.json().catch(function () { return {}; }).then(function (data) {
                if (!res.ok) {
                    var err = new Error(apiError(data, 'HTTP ' + res.status));
                    err.status = res.status;
                    err.payload = data;
                    throw err;
                }
                return data;
            });
        });
    }

    function formatSize(bytes) {
        var n = Number(bytes) || 0;
        if (n >= 1024 * 1024 * 1024) return (n / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
        if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
        if (n >= 1024) return (n / 1024).toFixed(0) + ' KB';
        return n + ' B';
    }

    function absoluteUrl(url) {
        if (!url) return '';
        if (/^https?:\/\//i.test(url)) return url;
        if (url.indexOf('data:') === 0) return url;
        return location.origin + (url.charAt(0) === '/' ? url : '/' + url);
    }

    // 分组操作图标（内联 SVG，避免 ✎/🗑 等字符跨平台渲染不一致）
    var ICON_EDIT = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/></svg>';
    var ICON_TRASH = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>';

    // ============ 弹窗骨架 ============

    /**
     * 弹窗层级互斥：
     * - kind='main'（浏览/入库）：顶级弹窗，打开前清除全部已有资产库弹窗
     *   （防止入口连点叠加多层 overlay）
     * - kind='sub'（编辑）：由浏览弹窗内触发，只清理同类，允许叠在浏览之上
     */
    function buildModal(className, title, bodyHtml, footerHtml, kind) {
        if (kind !== 'sub') {
            document.querySelectorAll('.al-overlay').forEach(function (el) { el.remove(); });
        } else {
            document.querySelectorAll('.al-overlay[data-al-kind="sub"]').forEach(function (el) { el.remove(); });
        }
        var overlay = document.createElement('div');
        overlay.className = 'al-overlay';
        if (kind) overlay.setAttribute('data-al-kind', kind);
        overlay.innerHTML =
            '<div class="al-modal ' + (className || '') + '" role="dialog" aria-label="' + esc(title) + '">' +
            '<div class="al-header"><h3 class="al-title">' + esc(title) + '</h3>' +
            '<button type="button" class="al-close" data-al-close title="关闭">×</button></div>' +
            '<div class="al-body">' + bodyHtml + '</div>' +
            (footerHtml ? '<div class="al-footer">' + footerHtml + '</div>' : '') +
            '</div>';
        overlay.addEventListener('click', function (ev) {
            if (ev.target === overlay || ev.target.closest('[data-al-close]')) overlay.remove();
        });
        document.body.appendChild(overlay);
        return overlay;
    }

    // ============ 权限设置组件（加入/编辑共用） ============

    var PERM_OPTIONS = [
        { value: 'private', label: '仅自己' },
        { value: 'specified', label: '指定成员' },
        { value: 'public', label: '所有人' }
    ];

    /**
     * 渲染一套权限设置（标题 + radio 式按钮 + 成员选择器）。
     * state: { view: {permission, members:[]}, edit: {...} }
     * labels: {title, hint}——标题由这里输出（section.innerHTML 是整体覆盖，
     * 静态写在容器里的 label 会被冲掉）
     */
    function renderPermSection(container, kind, state, labels) {
        var section = container.querySelector('[data-al-perm="' + kind + '"]');
        if (!section) return;
        var conf = state[kind];
        var html = '<label class="al-label">' + esc(labels.title || '') + '</label>';
        html += '<div class="al-perm-row" role="group">';
        PERM_OPTIONS.forEach(function (opt) {
            html += '<button type="button" class="al-perm-opt' + (conf.permission === opt.value ? ' is-active' : '') +
                '" data-al-perm-opt="' + kind + '" data-value="' + opt.value + '">' + esc(opt.label) + '</button>';
        });
        html += '</div>';
        if (conf.permission === 'specified') {
            html += renderMemberBox(kind, conf.members, labels.hint);
        }
        section.innerHTML = html;
        section.querySelectorAll('[data-al-perm-opt]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                conf.permission = btn.getAttribute('data-value');
                renderPermSection(container, kind, state, labels);
            });
        });
        bindMemberBox(section, kind, conf);
    }

    function renderMemberBox(kind, members, hint) {
        var html = '<div class="al-member-box" data-al-memberbox="' + kind + '">';
        html += '<div class="al-member-inputrow">';
        html += '<input type="text" class="al-input al-member-search" placeholder="输入完整账号（手机号 / 邮箱）后回车添加" data-al-member-search>';
        html += '<button type="button" class="al-btn al-btn--small" data-al-member-add>添加</button>';
        html += '</div>';
        html += '<div class="al-member-msg" data-al-member-msg></div>';
        html += '<div class="al-member-tags" data-al-member-tags></div>';
        html += '<div class="al-hint">' + esc(hint) + '</div>';
        html += '</div>';
        return html;
    }

    function renderMemberTags(section, conf) {
        var tagBox = section.querySelector('[data-al-member-tags]');
        if (!tagBox) return;
        if (!conf.members.length) { tagBox.innerHTML = ''; return; }
        var html = '';
        conf.members.forEach(function (m) {
            html += '<span class="al-member-tag">' + esc(m.name) +
                '<button type="button" data-al-member-remove="' + esc(String(m.user_id)) + '" title="移除">×</button></span>';
        });
        tagBox.innerHTML = html;
        tagBox.querySelectorAll('[data-al-member-remove]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var uid = Number(btn.getAttribute('data-al-member-remove'));
                conf.members = conf.members.filter(function (m) { return m.user_id !== uid; });
                renderMemberTags(section, conf);
            });
        });
    }

    /**
     * 指定成员添加：完整账号精确查找（回车 / 添加按钮触发）。
     * 命中 → 加入成员列表并提示「用户共享成功」；
     * 未命中 → 提示「没有查找到这个用户」。
     */
    function bindMemberBox(section, kind, conf) {
        var box = section.querySelector('[data-al-memberbox="' + kind + '"]');
        if (!box) return;
        renderMemberTags(section, conf);
        var input = box.querySelector('[data-al-member-search]');
        var addBtn = box.querySelector('[data-al-member-add]');
        var msg = box.querySelector('[data-al-member-msg]');
        if (!input || !addBtn || !msg) return;

        function setMsg(text, isError) {
            msg.textContent = text || '';
            msg.className = 'al-member-msg' + (text ? (isError ? ' is-error' : ' is-ok') : '');
        }

        function addMember() {
            var account = input.value.trim();
            if (!account) { setMsg('请先输入完整账号（手机号 / 邮箱）', true); return; }
            addBtn.disabled = true;
            input.disabled = true;
            setMsg('查找中…', false);
            api('/users?account=' + encodeURIComponent(account)).then(function (res) {
                var user = res.data && res.data.user;
                if (!user) { setMsg('没有查找到这个用户', true); return; }
                var exists = conf.members.some(function (m) { return m.user_id === user.user_id; });
                if (exists) { setMsg('该用户已在列表中', true); return; }
                conf.members.push({ user_id: user.user_id, name: user.display_name });
                renderMemberTags(section, conf);
                input.value = '';
                setMsg('用户共享成功', false);
            }).catch(function (e) {
                setMsg(e.message || '查找失败，请稍后重试', true);
            }).finally(function () {
                addBtn.disabled = false;
                input.disabled = false;
                input.focus();
            });
        }

        addBtn.addEventListener('click', addMember);
        input.addEventListener('keydown', function (ev) {
            if (ev.key === 'Enter') { ev.preventDefault(); addMember(); }
        });
    }

    // ============ 功能开关前置拦截 ============

    // 缓存过期后，下次访问入口时重新探测。
    var STATUS_TTL_MS = 30 * 1000;
    var ADD_DISABLED_TITLE = '资产库功能未开启，开启后恢复使用';
    var ADD_BUTTON_SELECTOR = [
        '[data-al-add-btn]',
        '.image-add-asset-lib-btn',
        '.publish-result-btn[data-asset-add-src]',
        '.preview-tool-btn[data-action="add-scene-image-to-asset-library"]',
        '#preview-add-asset-library-btn',
        '.history-asset-add-btn'
    ].join(',');
    var featureStatusCache = null;
    var statusPending = null;

    function getStatus(force) {
        if (statusPending) return statusPending;
        if (!force && featureStatusCache &&
            Date.now() - featureStatusCache.fetchedAt < STATUS_TTL_MS) {
            return Promise.resolve(featureStatusCache);
        }
        statusPending = Promise.resolve().then(function () {
            return api('/status');
        }).then(function (res) {
            var d = res.data || {};
            featureStatusCache = {
                enabled: !!d.enabled,
                allowed: !!d.allowed,
                message: !d.enabled ? '资产库功能未开启，请联系管理员' : '您还没有资产库使用权限，请联系管理员开启',
                fetchedAt: Date.now()
            };
            applyAddButtonState();
            document.dispatchEvent(new CustomEvent('al-status-change', { detail: featureStatusCache }));
            return featureStatusCache;
        }).catch(function () {
            // 探测失败时入口临时放行，界面保留最近一次成功探测的状态。
            return { enabled: true, allowed: true, message: '' };
        }).finally(function () {
            statusPending = null;
        });
        return statusPending;
    }

    function isAddDisabled() {
        return !!(featureStatusCache && !featureStatusCache.allowed);
    }

    function getAddDisabledTitle() {
        return featureStatusCache && featureStatusCache.enabled
            ? featureStatusCache.message
            : ADD_DISABLED_TITLE;
    }

    function applyAddButtonState(root) {
        var scope = root || document;
        var disabled = isAddDisabled();
        if (!root && document.body) {
            document.body.classList.toggle('al-feature-disabled', disabled);
        }
        scope.querySelectorAll(ADD_BUTTON_SELECTOR).forEach(function (btn) {
            var originalTitle = btn.getAttribute('data-al-add-title');
            if (disabled) {
                if (originalTitle === null) {
                    btn.setAttribute('data-al-add-title', btn.getAttribute('title') || '');
                }
                btn.classList.add('al-add-disabled');
                btn.setAttribute('aria-disabled', 'true');
                btn.setAttribute('title', getAddDisabledTitle());
            } else if (btn.classList.contains('al-add-disabled')) {
                btn.classList.remove('al-add-disabled');
                btn.removeAttribute('aria-disabled');
                if (originalTitle) btn.setAttribute('title', originalTitle);
                else btn.removeAttribute('title');
            }
        });
    }

    function ensureEnabled(done) {
        getStatus().then(function (status) {
            if (!status.allowed) toast(status.message, true);
            done(status.allowed);
        });
    }

    // ============ 分组下拉（含「新建分组」） ============

    /**
     * 填充分组下拉：未分组 + 已有分组 + 「＋ 新建分组…」。
     * 选中新建项时 prompt 输入组名 → 创建 → 重建下拉并选中新组。
     */
    function fillGroupSelect(groupRow, selectedId, onReady) {
        api('/groups').then(function (res) {
            var groups = (res.data && res.data.groups) || [];
            var html = '<select class="al-select" data-al-group style="max-width:100%">' +
                '<option value="">未分组</option>';
            groups.forEach(function (g) {
                html += '<option value="' + esc(String(g.id)) + '"' +
                    (selectedId != null && g.id === selectedId ? ' selected' : '') + '>' + esc(g.name) + '</option>';
            });
            html += '<option value="__new__">＋ 新建分组…</option>';
            html += '</select>';
            groupRow.innerHTML = html;
            var sel = groupRow.querySelector('[data-al-group]');
            sel.addEventListener('change', function () {
                if (sel.value !== '__new__') return;
                var name = prompt('分组名称（全局共享，所有人可见）');
                if (!name || !name.trim()) { fillGroupSelect(groupRow, selectedId, onReady); return; }
                api('/groups', { method: 'POST', body: { name: name.trim() } })
                    .then(function (created) {
                        toast('分组已创建');
                        var newId = created.data && created.data.id;
                        fillGroupSelect(groupRow, newId != null ? newId : selectedId, onReady);
                    })
                    .catch(function (e) {
                        toast(e.message || '创建失败', true);
                        fillGroupSelect(groupRow, selectedId, onReady);
                    });
            });
            if (typeof onReady === 'function') onReady();
        }).catch(function () {
            groupRow.innerHTML = '<span class="al-hint">分组加载失败，将保存为未分组</span>';
            if (typeof onReady === 'function') onReady();
        });
    }

    // ============ 加入资产库弹窗 ============

    /**
     * 打开「加入资产库」弹窗。
     * @param opts {sourceUrl, name?, assetType?, onAdded?}
     */
    function promptAdd(opts) {
        opts = opts || {};
        var sourceUrl = opts.sourceUrl || '';
        if (!sourceUrl) { toast('缺少源文件地址', true); return; }
        ensureEnabled(function (allowed) {
            if (!allowed) return;
            openPromptAdd(opts, sourceUrl);
        });
    }

    function openPromptAdd(opts, sourceUrl) {
        var state = {
            view: { permission: 'private', members: [] },
            edit: { permission: 'private', members: [] }
        };
        var body =
            '<div class="al-add-layout">' +
            '<div class="al-add-preview"><img src="' + esc(sourceUrl) + '" alt="预览" onerror="this.style.display=\'none\'"></div>' +
            '<div class="al-add-form">' +
            '<div class="al-field"><label class="al-label">资产名称</label>' +
            '<input type="text" class="al-input" data-al-name maxlength="200" value="' + esc(opts.name || '') + '" placeholder="给资产起个名字"></div>' +
            '<div class="al-field"><label class="al-label">分组（共享目录，所有人可见）</label><div class="al-perm-row" data-al-group-row></div></div>' +
            '<div class="al-field" data-al-perm="view"></div>' +
            '<div class="al-field" data-al-perm="edit"></div>' +
            '<div class="al-error" data-al-error></div>' +
            '</div></div>';
        var footer =
            '<button type="button" class="al-btn" data-al-close>取消</button>' +
            '<button type="button" class="al-btn al-btn--primary" data-al-submit>加入资产库</button>';
        var overlay = buildModal('al-modal--form', '加入资产库', body, footer, 'main');

        // 分组下拉（异步填充，含「＋ 新建分组…」）
        fillGroupSelect(overlay.querySelector('[data-al-group-row]'), null);

        renderPermSection(overlay, 'view', state, { title: '谁可以看', hint: '被指定的成员可以查看该资产' });
        renderPermSection(overlay, 'edit', state, { title: '谁可以编辑', hint: '被指定的成员可以编辑该资产的名称/分组/权限' });

        var submitBtn = overlay.querySelector('[data-al-submit]');
        var errBox = overlay.querySelector('[data-al-error]');
        submitBtn.addEventListener('click', function () {
            var name = (overlay.querySelector('[data-al-name]').value || '').trim() || '未命名资产';
            var groupSel = overlay.querySelector('[data-al-group]');
            var groupId = groupSel && groupSel.value ? Number(groupSel.value) : null;
            submitBtn.disabled = true;
            submitBtn.textContent = '加入中…';
            errBox.textContent = '';
            api('/assets', {
                method: 'POST',
                body: {
                    source_url: sourceUrl,
                    name: name,
                    group_id: groupId,
                    asset_type: opts.assetType || 'image',
                    view_permission: state.view.permission,
                    edit_permission: state.edit.permission,
                    view_members: state.view.members.map(function (m) { return m.user_id; }),
                    edit_members: state.edit.members.map(function (m) { return m.user_id; })
                }
            }).then(function (res) {
                overlay.remove();
                toast('已加入资产库');
                if (res.data) assetCache[res.data.id] = res.data;
                if (typeof opts.onAdded === 'function') opts.onAdded(res.data);
            }).catch(function (e) {
                submitBtn.disabled = false;
                submitBtn.textContent = '加入资产库';
                errBox.textContent = e.message || '加入失败';
                // 403 可能是运行期被后台关闭功能/回收权限：强制刷新置灰态（/status 为判定源）
                if (e.status === 403) getStatus(true);
            });
        });
    }

    // ============ 编辑资产弹窗 ============

    function promptEdit(asset, onChanged) {
        var state = {
            view: { permission: asset.view_permission, members: [] },
            edit: { permission: asset.edit_permission, members: [] }
        };
        // 已保存成员展示名以「用户{id}」兜底（搜索接口不支持批量 id 反查）
        function fillMembers(kind) {
            (asset[kind + '_members'] || []).forEach(function (uid) {
                state[kind].members.push({ user_id: uid, name: '用户' + uid });
            });
        }

        var body =
            '<div class="al-add-layout">' +
            '<div class="al-add-preview al-add-preview--sm"><img src="' + esc(asset.file_url) + '" alt="预览" onerror="this.style.display=\'none\'"></div>' +
            '<div class="al-add-form">' +
            '<div class="al-field"><label class="al-label">资产名称</label>' +
            '<input type="text" class="al-input" data-al-name maxlength="200" value="' + esc(asset.name || '') + '"></div>' +
            '<div class="al-field"><label class="al-label">分组</label><div class="al-perm-row" data-al-group-row></div></div>' +
            '<div class="al-field" data-al-perm="view"></div>' +
            '<div class="al-field" data-al-perm="edit"></div>' +
            '<div class="al-error" data-al-error></div>' +
            '</div></div>';
        var footer =
            '<button type="button" class="al-btn" data-al-close>取消</button>' +
            '<button type="button" class="al-btn al-btn--primary" data-al-submit>保存</button>';
        var overlay = buildModal('al-modal--form', '编辑资产', body, footer, 'sub');

        fillGroupSelect(overlay.querySelector('[data-al-group-row]'), asset.group_id || null);

        // 成员名兜底：借助搜索接口不可批量，直接用「用户{id}」占位
        fillMembers('view');
        fillMembers('edit');
        renderPermSection(overlay, 'view', state, { title: '谁可以看', hint: '被指定的成员可以查看该资产' });
        renderPermSection(overlay, 'edit', state, { title: '谁可以编辑', hint: '被指定的成员可以编辑该资产的名称/分组/权限' });

        overlay.querySelector('[data-al-submit]').addEventListener('click', function () {
            var btn = overlay.querySelector('[data-al-submit]');
            var errBox = overlay.querySelector('[data-al-error]');
            var groupSel = overlay.querySelector('[data-al-group]');
            // 分组下拉未加载完成时不提交 group_id（保持原分组），避免误改未分组
            var payload = {
                name: overlay.querySelector('[data-al-name]').value.trim(),
                view_permission: state.view.permission,
                edit_permission: state.edit.permission,
                view_members: state.view.members.map(function (m) { return m.user_id; }),
                edit_members: state.edit.members.map(function (m) { return m.user_id; })
            };
            if (groupSel) {
                payload.group_id = groupSel.value ? Number(groupSel.value) : null;
            }
            btn.disabled = true;
            errBox.textContent = '';
            api('/assets/' + asset.id, { method: 'PUT', body: payload }).then(function () {
                overlay.remove();
                toast('已保存');
                if (typeof onChanged === 'function') onChanged();
            }).catch(function (e) {
                btn.disabled = false;
                errBox.textContent = e.message || '保存失败';
            });
        });
    }

    // ============ 浏览弹窗 ============

    /**
     * 打开资产库浏览弹窗。
     * @param opts {mode?: 'browse', onPick?(asset), ownerUserId?}
     *  onPick 提供时卡片显示「引用」按钮，点击后回调并关窗。
     */
    function openModal(opts) {
        opts = opts || {};
        ensureEnabled(function (allowed) {
            if (!allowed) return;
            openBrowseModal(opts);
        });
    }

    function openBrowseModal(opts) {
        var view = {
            groupId: null,          // null=全部; 'ungrouped'=未分组; number=分组
            scope: 'all',
            keyword: '',
            page: 1,
            pageSize: 24,
            total: 0,
            groups: [],
            // 资产类型过滤：默认 image（既有弹窗语义）；传 'all' 列全部类型
            // （video_workflow 素材选择等场景，未来开放视频入库后自动可见）
            assetType: opts.assetType === 'all' ? '' : (opts.assetType || 'image')
        };

        var body =
            '<div class="al-browse">' +
            '<aside class="al-browse-side" data-al-side></aside>' +
            '<div class="al-browse-main">' +
            '<div class="al-toolbar">' +
            '<div class="al-scope-tabs">' +
            '<button type="button" class="al-scope-tab is-active" data-scope="all">全部</button>' +
            '<button type="button" class="al-scope-tab" data-scope="mine">我的</button>' +
            '<button type="button" class="al-scope-tab" data-scope="shared">共享给我</button>' +
            '</div>' +
            '<input type="text" class="al-input" placeholder="搜索资产名称" data-al-keyword>' +
            '<span class="al-quota" data-al-quota></span>' +
            '</div>' +
            '<div class="al-grid-wrap"><div class="al-grid" data-al-grid></div></div>' +
            '<div class="al-pager" data-al-pager></div>' +
            '</div></div>';
        var overlay = buildModal('al-modal--wide', opts.title || '资产库', body, '', 'main');

        var els = {
            side: overlay.querySelector('[data-al-side]'),
            grid: overlay.querySelector('[data-al-grid]'),
            pager: overlay.querySelector('[data-al-pager]'),
            quota: overlay.querySelector('[data-al-quota]'),
            keyword: overlay.querySelector('[data-al-keyword]')
        };

        // ---- 数据加载 ----
        function loadGroups() {
            api('/groups').then(function (res) {
                view.groups = (res.data && res.data.groups) || [];
                view.ungroupedCount = (res.data && res.data.ungrouped_count) || 0;
                renderSide();
            }).catch(function () { renderSide(); });
            api('/quota').then(function (res) {
                var q = res.data || {};
                els.quota.textContent = q.quota_bytes
                    ? '容量：' + formatSize(q.used_bytes) + ' / ' + formatSize(q.quota_bytes)
                    : '容量：' + formatSize(q.used_bytes) + '（不限）';
            }).catch(function () { els.quota.textContent = ''; });
        }

        function renderSide() {
            var html = '<button type="button" class="al-group-item' + (view.groupId === null ? ' is-active' : '') +
                '" data-al-g="">全部资产</button>';
            html += '<button type="button" class="al-group-item' + (view.groupId === 'ungrouped' ? ' is-active' : '') +
                '" data-al-g="ungrouped">未分组<span class="al-group-count">' + esc(String(view.ungroupedCount || 0)) + '</span></button>';
            view.groups.forEach(function (g) {
                // 外层用 div 而非 button：button 内嵌 button 会被 HTML 解析器强制闭合，
                // 导致操作按钮脱离 .al-group-item 布局（样式与点击区域全部失效）
                html += '<div role="button" tabindex="0" class="al-group-item' + (view.groupId === g.id ? ' is-active' : '') +
                    '" data-al-g="' + esc(String(g.id)) + '"><span class="al-group-name">' +
                    esc(g.name) + '</span><span class="al-group-count">' + esc(String(g.asset_count || 0)) + '</span>';
                if (g.can_manage) {
                    html += '<span class="al-group-ops">' +
                        '<button type="button" data-al-g-rename="' + esc(String(g.id)) + '" title="重命名">' + ICON_EDIT + '</button>' +
                        '<button type="button" data-al-g-del="' + esc(String(g.id)) + '" title="删除">' + ICON_TRASH + '</button></span>';
                }
                html += '</div>';
            });
            html += '<button type="button" class="al-new-group" data-al-new-group>＋ 新建分组</button>';
            els.side.innerHTML = html;

            els.side.querySelectorAll('[data-al-g]').forEach(function (btn) {
                function selectGroup() {
                    var raw = btn.getAttribute('data-al-g');
                    view.groupId = raw === '' ? null : (raw === 'ungrouped' ? 'ungrouped' : Number(raw));
                    view.page = 1;
                    renderSide();
                    loadAssets();
                }
                btn.addEventListener('click', function (ev) {
                    if (ev.target.closest('[data-al-g-rename]') || ev.target.closest('[data-al-g-del]')) return;
                    selectGroup();
                });
                // 外层是 div（button 不能内嵌 button），补回键盘 Enter/Space 触发
                btn.addEventListener('keydown', function (ev) {
                    if (ev.key !== 'Enter' && ev.key !== ' ') return;
                    if (ev.target.closest('[data-al-g-rename]') || ev.target.closest('[data-al-g-del]')) return;
                    ev.preventDefault();
                    selectGroup();
                });
            });
            els.side.querySelectorAll('[data-al-g-rename]').forEach(function (btn) {
                btn.addEventListener('click', function (ev) {
                    ev.stopPropagation();
                    var gid = Number(btn.getAttribute('data-al-g-rename'));
                    var g = view.groups.filter(function (x) { return x.id === gid; })[0];
                    var name = prompt('新的分组名称', g ? g.name : '');
                    if (!name || !name.trim()) return;
                    api('/groups/' + gid, { method: 'PUT', body: { name: name.trim() } })
                        .then(function () { loadGroups(); })
                        .catch(function (e) { toast(e.message || '重命名失败', true); });
                });
            });
            els.side.querySelectorAll('[data-al-g-del]').forEach(function (btn) {
                btn.addEventListener('click', function (ev) {
                    ev.stopPropagation();
                    var gid = Number(btn.getAttribute('data-al-g-del'));
                    if (!confirm((typeof window !== 'undefined' && window.t ? window.t("legacy_9b9c483e959a") : "确认删除该分组？（组内仍有资产时无法删除）"))) return;
                    api('/groups/' + gid, { method: 'DELETE' })
                        .then(function () {
                            if (view.groupId === gid) { view.groupId = null; loadAssets(); }
                            loadGroups();
                        })
                        .catch(function (e) { toast(e.message || '删除失败', true); });
                });
            });
            var newBtn = els.side.querySelector('[data-al-new-group]');
            if (newBtn) newBtn.addEventListener('click', function () {
                var name = prompt('分组名称（全局共享，所有人可见）');
                if (!name || !name.trim()) return;
                api('/groups', { method: 'POST', body: { name: name.trim() } })
                    .then(function () { loadGroups(); })
                    .catch(function (e) { toast(e.message || '创建失败', true); });
            });
        }

        function loadAssets() {
            els.grid.innerHTML = '<div class="al-empty">加载中…</div>';
            var params = '?page=' + view.page + '&page_size=' + view.pageSize +
                '&scope=' + view.scope;
            if (view.assetType) params += '&asset_type=' + encodeURIComponent(view.assetType);
            if (view.groupId === 'ungrouped') params += '&group_scope=ungrouped';
            else if (view.groupId !== null) params += '&group_id=' + view.groupId;
            if (view.keyword) params += '&keyword=' + encodeURIComponent(view.keyword);
            api('/assets' + params).then(function (res) {
                var data = res.data || {};
                view.total = data.total || 0;
                var items = data.items || [];
                renderGrid(items);
                renderPager();
            }).catch(function (e) {
                els.grid.innerHTML = '<div class="al-empty">' + esc(e.message || '加载失败') + '</div>';
            });
        }

        function renderGrid(items) {
            if (!items.length) {
                els.grid.innerHTML = '<div class="al-empty">暂无资产：在各页面生成图片后点击「加入资产库」</div>';
                return;
            }
            var html = '';
            items.forEach(function (a) {
                var isVideo = a.asset_type === 'video';
                var thumbInner = isVideo
                    ? '<video src="' + esc(a.file_url) + '" muted preload="metadata"></video>'
                    : '<img src="' + esc(a.file_url) + '" alt="' + esc(a.name) + '" loading="lazy">';
                html += '<div class="al-card" data-al-asset="' + esc(String(a.id)) + '">' +
                    '<div class="al-card-thumb" data-al-thumb="' + esc(String(a.id)) + '" data-al-url="' + esc(a.file_url) + '">' +
                    thumbInner +
                    (a.user_id !== currentUserId() ? '<span class="al-card-badge">' + esc(a.owner_name || '') + '</span>' : '') +
                    (a.file_missing ? '<span class="al-card-missing">文件缺失</span>' : '') +
                    '</div>' +
                    '<div class="al-card-info"><div class="al-card-name" title="' + esc(a.name) + '">' + esc(a.name) + '</div>' +
                    '<div class="al-card-meta">' + formatSize(a.file_size) + '</div></div>' +
                    '<div class="al-card-actions">' +
                    (typeof opts.onPick === 'function'
                        ? '<button type="button" class="al-btn al-btn--small al-btn--primary" data-al-pick="' + esc(String(a.id)) + '">引用</button>'
                        : '') +
                    (a.can_edit
                        ? '<button type="button" class="al-btn al-btn--small" data-al-edit="' + esc(String(a.id)) + '">编辑</button>'
                        : '') +
                    (a.can_delete
                        ? '<button type="button" class="al-btn al-btn--small al-btn--danger" data-al-del="' + esc(String(a.id)) + '">删除</button>'
                        : '') +
                    '</div></div>';
                assetCache[a.id] = a;
            });
            els.grid.innerHTML = html;

            els.grid.querySelectorAll('[data-al-thumb]').forEach(function (el) {
                el.addEventListener('click', function () {
                    window.open(el.getAttribute('data-al-url'), '_blank');
                });
            });
            els.grid.querySelectorAll('[data-al-pick]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    var id = Number(btn.getAttribute('data-al-pick'));
                    var asset = assetCache[id];
                    overlay.remove();
                    if (asset && typeof opts.onPick === 'function') opts.onPick(asset);
                });
            });
            els.grid.querySelectorAll('[data-al-edit]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    var id = Number(btn.getAttribute('data-al-edit'));
                    promptEdit(assetCache[id], function () { loadAssets(); loadGroups(); });
                });
            });
            els.grid.querySelectorAll('[data-al-del]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    var id = Number(btn.getAttribute('data-al-del'));
                    var asset = assetCache[id];
                    var label = asset && asset.name ? asset.name : String(id);
                    if (!confirm((typeof window !== 'undefined' && window.t ? window.t("legacy_cd734a095634") : "确认删除资产「") + label + (typeof window !== 'undefined' && window.t ? window.t("legacy_0aa5fdd91d7d") : "」？文件与记录将一并删除，不可恢复"))) return;
                    api('/assets/' + id, { method: 'DELETE' }).then(function () {
                        toast('已删除');
                        loadAssets();
                        loadGroups();
                    }).catch(function (e) {
                        toast(e.message || '删除失败', true);
                    });
                });
            });
        }

        function renderPager() {
            var pages = Math.max(1, Math.ceil(view.total / view.pageSize));
            if (pages <= 1) { els.pager.innerHTML = '共 ' + view.total + ' 项'; return; }
            els.pager.innerHTML =
                '<button type="button" class="al-btn al-btn--small" data-al-prev' + (view.page <= 1 ? ' disabled' : '') + '>上一页</button>' +
                '<span>' + view.page + ' / ' + pages + '（共 ' + view.total + ' 项）</span>' +
                '<button type="button" class="al-btn al-btn--small" data-al-next' + (view.page >= pages ? ' disabled' : '') + '>下一页</button>';
            var prev = els.pager.querySelector('[data-al-prev]');
            var next = els.pager.querySelector('[data-al-next]');
            if (prev && view.page > 1) prev.addEventListener('click', function () { view.page--; loadAssets(); });
            if (next && view.page < pages) next.addEventListener('click', function () { view.page++; loadAssets(); });
        }

        // ---- 工具条事件 ----
        overlay.querySelectorAll('[data-scope]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                overlay.querySelectorAll('[data-scope]').forEach(function (b) { b.classList.remove('is-active'); });
                btn.classList.add('is-active');
                view.scope = btn.getAttribute('data-scope');
                view.page = 1;
                loadAssets();
            });
        });
        var kwTimer = null;
        els.keyword.addEventListener('input', function () {
            if (kwTimer) clearTimeout(kwTimer);
            kwTimer = setTimeout(function () {
                view.keyword = els.keyword.value.trim();
                view.page = 1;
                loadAssets();
            }, 300);
        });

        loadGroups();
        loadAssets();
        return overlay;
    }

    function currentUserId() {
        var uid = null;
        try { uid = Number(localStorage.getItem('user_id')); } catch (e) { uid = null; }
        return uid;
    }

    // ============ @ 提及 ============

    /**
     * @ 提及数据源：返回 [{id, name, thumb}]（Promise）。
     * 各页提及菜单调用，选择后用 buildMentionToken 生成插入文本。
     * 注意：资产多时请改用 fetchMentionGroups + fetchMentionItemsPaged
     * 做目录两级懒加载（本函数保留为单次 50 条的兼容入口）。
     */
    function fetchMentionItems(keyword) {
        return fetchMentionItemsPaged({ keyword: keyword || '', page: 1, pageSize: 50 })
            .then(function (res) { return res.items; });
    }

    /**
     * 提及分组目录：GET /groups（轻量，一次聚合）。
     * 返回 Promise<[{id, name, asset_count}], ungroupedCount>（解构 {groups, ungroupedCount}）。
     */
    function fetchMentionGroups() {
        return api('/groups').then(function (res) {
            var d = res.data || {};
            return {
                groups: (d.groups || []).map(function (g) {
                    return { id: g.id, name: g.name, assetCount: g.asset_count || 0 };
                }),
                ungroupedCount: d.ungrouped_count || 0
            };
        }).catch(function () { return { groups: [], ungroupedCount: 0 }; });
    }

    /**
     * 提及资产分页拉取（lite 模式：后端跳过 COUNT/属主/成员/文件检查）。
     * @param opts {keyword?, groupId?|'ungrouped', page=1, pageSize=30}
     * @returns Promise<{items: [{id,name,thumb,url}], hasMore}>；条目会写入
     *          assetCache 供 resolveMentionTokens 兜底解析。
     */
    function fetchMentionItemsPaged(opts) {
        opts = opts || {};
        var params = '?page=' + (opts.page || 1) +
            '&page_size=' + (opts.pageSize || 30) +
            '&scope=all&asset_type=image&lite=1';
        if (opts.groupId === 'ungrouped') params += '&group_scope=ungrouped';
        else if (opts.groupId != null) params += '&group_id=' + encodeURIComponent(opts.groupId);
        if (opts.keyword) params += '&keyword=' + encodeURIComponent(opts.keyword);
        return api('/assets' + params).then(function (res) {
            var d = res.data || {};
            var items = (d.items || []).map(function (a) {
                // thumb/url 用相对路径（/upload/...）：浏览器原生解析，落库后不随 host/端口失效
                return { id: a.id, name: a.name, thumb: a.file_url, url: a.file_url };
            });
            items.forEach(function (a) {
                // lite 条目字段不全，合并缓存（保留先前完整详情字段）
                assetCache[a.id] = Object.assign({}, assetCache[a.id] || {}, a);
            });
            return { items: items, hasMore: !!d.has_more };
        }).catch(function () { return { items: [], hasMore: false }; });
    }

    function buildMentionToken(asset) {
        return MENTION_PREFIX + asset.id;
    }

    /**
     * 提交前解析文本中的 `@资产:{id}` token：
     * 已缓存的资产直接替换为 ![名称](/upload/相对路径)；未缓存的拉取详情后替换；
     * 拉取失败的 token 保留原文（不阻断提交）。
     * 用相对路径：落库（分镜/消息）后不随 host/端口失效，服务端消费链
     * （extract_local_path_from_url 等）域名无关解析，两种格式均认。
     */
    function resolveMentionTokens(text) {
        if (!text || text.indexOf(MENTION_PREFIX) < 0) return Promise.resolve(text);
        var ids = [];
        var m;
        TOKEN_RE.lastIndex = 0;
        while ((m = TOKEN_RE.exec(text)) !== null) {
            var id = Number(m[1]);
            if (ids.indexOf(id) < 0) ids.push(id);
        }
        if (!ids.length) return Promise.resolve(text);

        var missing = ids.filter(function (id) { return !assetCache[id]; });
        var ready = missing.length
            ? Promise.all(missing.map(function (id) {
                return api('/assets/' + id).then(function (res) {
                    if (res.data) assetCache[id] = res.data;
                }).catch(function () { /* 无权访问或已清除：保留原文 */ });
            }))
            : Promise.resolve();

        return ready.then(function () {
            return text.replace(new RegExp(MENTION_PREFIX + '(\\d+)(?![\\d])', 'g'), function (all, idStr) {
                var asset = assetCache[Number(idStr)];
                var fileUrl = asset && (asset.file_url || asset.url);
                if (!fileUrl) return all;
                // alt 清洗掉 markdown 语法字符（[]()），名称含括号时不破坏图片语法
                return '![' + String(asset.name || '资产').replace(/[\[\]()]/g, '') + '](' + fileUrl + ')';
            });
        });
    }

    // ============ 导出 ============

    window.AssetLibrary = {
        MENTION_PREFIX: MENTION_PREFIX,
        TOKEN_RE_SOURCE: '@资产:(\\d+)',
        ADD_DISABLED_TITLE: ADD_DISABLED_TITLE,
        getAddDisabledTitle: getAddDisabledTitle,
        api: api,
        toast: toast,
        promptAdd: promptAdd,
        promptEdit: promptEdit,
        openModal: openModal,
        getStatus: getStatus,
        isAddDisabled: isAddDisabled,
        applyAddButtonState: applyAddButtonState,
        fetchMentionItems: fetchMentionItems,
        fetchMentionGroups: fetchMentionGroups,
        fetchMentionItemsPaged: fetchMentionItemsPaged,
        buildMentionToken: buildMentionToken,
        resolveMentionTokens: resolveMentionTokens,
        absoluteUrl: absoluteUrl
    };

    // 模块加载即探测一次功能状态：探测完成后自动刷新页面上已渲染的
    // 「加入资产库」按钮置灰态（晚于此渲染的按钮由渲染点同步读 isAddDisabled()）。
    if (getAuthToken()) getStatus();
})();
