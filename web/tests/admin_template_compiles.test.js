// @vitest-environment jsdom
/**
 * 后台页模板回归。
 *
 * admin.html 没有构建步骤，模板是浏览器里由 vue.global.prod.js 现场编译的：
 * 写错一处只会在打开页面时表现为空白或缺块，单测与 lint 都不会报。这里做两件事：
 * 1. 用项目自带的 Vue 编译器把 #app 的 DOM 序列化结果编译一遍——与浏览器运行时
 *    拿到的模板字符串完全一致。它能抓出表达式语法错（会抛 SyntaxError）。
 * 2. 标签开闭配平。生产版编译器对结构错误不报错（标签错配、少了 </div> 都被
 *    静默容忍），所以单独数一遍每种标签的开闭数量。
 */
import fs from 'node:fs';
import path from 'node:path';
import { beforeAll, describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');

/** 编译模板，收集编译器报出的错误（表达式语法错会直接抛，一并收集） */
function compileErrors(vue, template) {
    const errors = [];
    try {
        const render = vue.compile(template, { onError: (error) => errors.push(error.message) });
        if (typeof render !== 'function') errors.push('compile() 没有返回渲染函数');
    } catch (error) {
        errors.push(error.message);
    }
    return errors;
}

/** #app 挂载区域的原始模板（从挂载点到 </body>，不含脚本） */
function adminTemplate() {
    const html = readSource('web/admin.html');
    const start = html.indexOf('<div id="app"');
    expect(start).toBeGreaterThan(-1);
    return html.slice(start, html.indexOf('</body>', start));
}

const VOID_TAGS = new Set([
    'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta',
    'param', 'source', 'track', 'wbr',
]);

/** 每种标签的「开 − 闭」，只返回不为 0 的项（空对象表示配平） */
function tagImbalance(template) {
    const body = template
        .replace(/<!--[\s\S]*?-->/g, '')
        .replace(/<(script|style)\b[\s\S]*?<\/\1>/gi, '');
    const counts = new Map();
    const bump = (name, delta) => counts.set(name, (counts.get(name) || 0) + delta);
    // 属性值里可以有 >（如 :disabled="a > b"），所以引号内的内容整体跳过
    const token = /<(\/?)([a-zA-Z][\w-]*)((?:"[^"]*"|'[^']*'|[^'">])*)>/g;
    for (const match of body.matchAll(token)) {
        const name = match[2].toLowerCase();
        if (VOID_TAGS.has(name)) continue;
        if (match[1]) bump(name, -1);
        else if (!/\/\s*$/.test(match[3])) bump(name, 1);
    }
    return Object.fromEntries(Array.from(counts).filter(([, delta]) => delta !== 0));
}

describe('后台页模板回归', () => {
    let vue;

    beforeAll(() => {
        window.eval(readSource('web/js/vendor/vue.global.prod.js'));
        vue = window.Vue;
    });

    it('admin.html 整页模板可被项目自带的 Vue 编译器编译', () => {
        const document = new DOMParser().parseFromString(readSource('web/admin.html'), 'text/html');
        const mountNode = document.querySelector('#app');
        expect(mountNode, '找不到挂载点 #app').not.toBeNull();

        expect(compileErrors(vue, mountNode.innerHTML)).toEqual([]);
    });

    it('admin.html 模板标签开闭配平', () => {
        expect(tagImbalance(adminTemplate())).toEqual({});
    });

    it('语言菜单与按钮起始边对齐，避免被侧栏裁剪', () => {
        const css = readSource('web/css/admin.css');
        const rule = css.match(/\.admin-i18n-switcher \.language-dropdown\s*\{[^}]*\}/)?.[0];

        expect(rule).toContain('inset-inline-start: 0');
        expect(rule).toContain('inset-inline-end: auto');
    });

    it('自检：两类检查都能抓到故意写坏的模板', () => {
        // 编译器：表达式语法错
        expect(compileErrors(vue, '<div>{{ user..name }}</div>')).not.toEqual([]);
        expect(compileErrors(vue, '<div v-if="count >">x</div>')).not.toEqual([]);
        expect(compileErrors(vue, '<div><p v-for="item in list">{{ item.name }}</p></div>')).toEqual([]);
        // 配平：编译器不报错的那类结构问题（span 开闭各一次是平的，多出来的 </div> 被抓到）
        expect(compileErrors(vue, '<div><span></div></span></div>')).toEqual([]);
        expect(tagImbalance('<div><span></div></span></div>')).toEqual({ div: -1 });
        expect(tagImbalance('<div><div><span>x</span></div>')).toEqual({ div: 1 });
        expect(tagImbalance('<section><input value="a > b"><br><path d="M0 0"/><p>x</p></section>')).toEqual({});
    });

    it('用户分组页的树形表格、父分组下拉与成员管理弹窗都在模板里', () => {
        const document = new DOMParser().parseFromString(readSource('web/admin.html'), 'text/html');
        // 模板里的指令（@click 等）不在 textContent 里，逐项从序列化结果里找
        const html = document.querySelector('#app').innerHTML;
        const sectionStart = html.indexOf("<section v-if=\"currentPage === 'userGroups'\">");
        expect(sectionStart).toBeGreaterThan(-1);
        const section = html.slice(sectionStart, html.indexOf('</section>', sectionStart));

        expect(section).toContain('toggleUserGroupRow(group)');
        expect(section).toContain('userGroupIndentStyle(group)');
        expect(section).toContain('openUserGroupCreateModal(group)');
        expect(section).toContain('openUserGroupMembersModal(group)');
        expect(section).toContain('openUserGroupEditModal(group)');
        expect(section).toContain('deleteUserGroup(group)');
        expect(section).toContain("groupAdminOnly ? t('btn_create_subgroup') : t('btn_create_group')");

        // 三个分组弹窗
        for (const hook of [
            'v-if="userGroupModal.show"',
            'v-model="userGroupModal.parentId"',
            'v-if="userGroupMembersModal.show"',
            'toggleUserGroupAdmin(member)',
            'removeUserGroupMember(member)',
            '@click="openUserGroupCandidates"',
            'v-if="userGroupSetModal.show"',
        ]) {
            expect(html).toContain(hook);
        }
    });

    it('分组管理员的「用户管理」模块：页签栏、成员页签、分组页签与添加成员弹窗都在模板里', () => {
        // 属性里的 && 序列化后会被转义，所以直接看源码（统一成 LF 后再做多行匹配）
        const source = readSource('web/admin.html').replace(/\r\n/g, '\n');
        const sectionStart = source.indexOf("<section v-if=\"currentPage === 'userGroups'\">");
        expect(sectionStart).toBeGreaterThan(-1);
        const section = source.slice(sectionStart, source.indexOf('</section>', sectionStart));
        const groupsBlockStart = section.indexOf("v-if=\"!groupAdminOnly || userGroupTab === 'groups'\"");
        expect(groupsBlockStart).toBeGreaterThan(-1);
        const membersTab = section.slice(0, groupsBlockStart);

        // 成员页签嵌在同一个 section 里（没有再开一层 <section>，页面上只有一个用户管理页）
        expect(section.match(/<section\b/g)).toHaveLength(1);
        // 页签栏与成员页签只对分组管理员显示；分组页签那一块对全局管理员始终显示
        expect(section).toContain('<div v-if="groupAdminOnly" class="scope-tabs">');
        expect(membersTab).toContain('<div v-if="groupAdminOnly && userGroupTab === \'members\'" class="table-container">');
        for (const hook of [
            "@click=\"setUserGroupTab('members')\"",
            "@click=\"setUserGroupTab('groups')\"",
            '@click="openScopeMemberAddModal"',
            '@keyup.enter="searchScopeMembers"',
            'v-for="member in scopeMembers.list"',
            ':disabled="!member.can_manage_admins"',
            '@click="toggleScopeMemberAdmin(member)"',
            '@click="openSetUserGroupModal(member)"',
            '@click="removeScopeMember(member)"',
        ]) {
            expect(section).toContain(hook);
        }
        // 添加成员弹窗（独立于上面的三个分组弹窗）
        const addModalStart = source.indexOf('v-if="scopeMemberAddModal.show"');
        expect(addModalStart).toBeGreaterThan(-1);
        const addModal = source.slice(addModalStart, source.indexOf('</div>\n        </div>', addModalStart));
        expect(addModal).toContain('v-model="scopeMemberAddModal.groupId"');
        expect(addModal).toContain('@click="confirmScopeMemberAdd"');
    });
});
