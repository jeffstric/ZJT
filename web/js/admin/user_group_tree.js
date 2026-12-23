/**
 * 用户分组树（组中组）的纯函数工具。不依赖 Vue，便于单测。
 *
 * 分组列表接口返回的是「先序平铺」的分组行：父分组一定排在子分组之前，
 * 每行带 parent_id 与 depth（相对树根为 0）。这里只做展示层的行过滤与
 * 选项计算；管理范围与成环校验由后端负责。
 */
(function () {
    'use strict';

    function toId(value) {
        return typeof value === 'string' ? Number(value) : value;
    }

    function childIds(list) {
        const children = new Map(); // 父分组 id（顶级为 null）-> [子分组 id]
        (list || []).forEach((row) => {
            if (!row || row.id == null) return;
            const parentId = row.parent_id == null ? null : toId(row.parent_id);
            if (!children.has(parentId)) children.set(parentId, []);
            children.get(parentId).push(toId(row.id));
        });
        return children;
    }

    /**
     * 折叠状态下仍应显示的分组行。
     * 折叠只隐藏后代表示「其后代整体隐藏」，自身照常显示；脏数据导致父链
     * 成环时最多遍历一遍，不会死循环。
     *
     * @param {Array}  list      先序平铺的分组行
     * @param {Object} collapsed { [分组id]: true } 被折叠的分组
     */
    function visibleRows(list, collapsed) {
        const blocked = new Set();
        const rows = [];
        (list || []).forEach((row) => {
            const id = toId(row.id);
            const parentId = row.parent_id == null ? null : toId(row.parent_id);
            const parentBlocked = parentId != null && blocked.has(parentId);
            if (!parentBlocked) rows.push(row);
            if (parentBlocked || (collapsed && collapsed[id])) blocked.add(id);
        });
        return rows;
    }

    /** 某分组的全部后代 id（不含自身）；rootId 为空（新建分组）时没有后代 */
    function descendantIds(list, rootId) {
        const children = childIds(list);
        const root = toId(rootId);
        const result = new Set();
        // 不能拿 null 去查子分组表：null 是「顶级分组」的父键，会把整棵树都算进来
        if (rootId == null) return result;
        const stack = [root];
        while (stack.length) {
            (children.get(stack.pop()) || []).forEach((childId) => {
                if (result.has(childId)) return;
                result.add(childId);
                stack.push(childId);
            });
        }
        result.delete(root);
        return result;
    }

    /** 可作为某分组父分组的候选：排除自身及其全部后代（否则会成环） */
    function eligibleParents(list, groupId) {
        const blocked = descendantIds(list, groupId);
        if (groupId != null) blocked.add(toId(groupId));
        return (list || []).filter((row) => row && !blocked.has(toId(row.id)));
    }

    /** 下拉选项用的缩进文本：根分组不缩进，每深一层加一段前缀 */
    function indentLabel(row, unit) {
        const depth = Math.max(0, Number(row && row.depth) || 0);
        return (unit || '-- ').repeat(depth) + ((row && row.name) || '');
    }

    window.UserGroupTree = {
        visibleRows: visibleRows,
        descendantIds: descendantIds,
        eligibleParents: eligibleParents,
        indentLabel: indentLabel,
    };
})();
