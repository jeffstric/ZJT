/**
 * 场景 3D 空间「没有 3D 空间」时的画布空状态守卫（2026-12-23 用户定稿）。
 *
 * 用户反馈：场景还没有 3D 空间时，打开 3D 空间面板只有一片黑色空白，找不到创建入口。
 * 定稿：画布中央空状态放「✨ 生成 3D 空间」大按钮；只读查看不显示。
 * 本文件用源码不变量把这两条边界锁死，防止后续改动把按钮挪出画布、塞进别的容器
 * （曾误放进隐藏的 #genOverlay 浮层里，页面上根本看不到），或在只读（「🌍 查看
 * 3D 空间」入口）里露出生成按钮。
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const editor = fs.readFileSync(path.join(root, 'web/editor.html'), 'utf8');

// 页面骨架（<div id="app"> 到第一个 <script src= 之前）：纯标记、div 标签配平
const markup = editor.slice(editor.indexOf('<div id="app">'), editor.indexOf('<script src='));

/** 某个 id 的 div 的祖先 id 链（不含自身）：按 <div> / </div> 顺序压栈出栈求得。 */
const ancestorsOf = (id) => {
    const stack = [];
    const tagRe = /<div\b[^>]*>|<\/div>/g;
    let match;
    while ((match = tagRe.exec(markup))) {
        if (match[0] === '</div>') { stack.pop(); continue; }
        const own = (match[0].match(/id="([^"]+)"/) || [])[1] || '';
        stack.push(own);
        if (own === id) return stack.slice(0, -1);
    }
    return null;
};

/** 顶层函数体（从声明到第一个顶格右花括号）。 */
const bodyOf = (name) => {
    const start = editor.indexOf('function ' + name + '(');
    expect(start, name).toBeGreaterThan(-1);
    const end = editor.indexOf('\n}', start);
    return editor.slice(start, end + 2);
};

const emptyStateFn = bodyOf('refreshEmptyState');

describe('场景 3D 空间：没有 3D 空间时的画布空状态', () => {
    it('空状态直接挂在画布区 #view 下（不在 #genOverlay / #left / #right 等别的容器里）', () => {
        expect(ancestorsOf('emptyState')).toEqual(['app', 'view']);
        expect(ancestorsOf('genOverlay')).toEqual(['app', 'view']);
        expect(editor).toMatch(/#emptyState\s*\{[^}]*position:\s*absolute/);
        // 居中于右侧视角按钮列以左的空白区（窄视口不压按钮）
        expect(editor).toMatch(/#emptyState\s*\{[^}]*left:\s*calc\(/);
        expect(editor).toMatch(/#emptyState\s*\{[^}]*width:\s*min\(420px,\s*calc\(100%\s*-\s*170px\)\)/);
        expect(editor).toMatch(/#emptyState\s*\{[^}]*top:\s*50%/);
        expect(editor).toMatch(/#emptyState\s*\{[^}]*transform:\s*translate\(-50%,\s*-50%\)/);
    });

    it('按钮文案是「✨ 生成 3D 空间」，与左侧面板走同一条生成路径', () => {
        expect(editor).toContain('>✨ 生成 3D 空间</button>');
        expect(editor).toContain("document.getElementById('emptyGenBtn').onclick = () => generateScene(false);");
    });

    it('只读查看 / 调试模式 / 已绑 GLB / 场景非空 / 生成中都不显示', () => {
        expect(emptyStateFn).toContain('!!EMBED_ID');
        expect(emptyStateFn).toContain('!EMBED_READONLY');
        expect(emptyStateFn).toContain('!EMBED_GLB');
        expect(emptyStateFn).toContain('!sceneGenBusy');
        expect(emptyStateFn).toContain('modelRoot.children.length === 0');
    });

    it('hidden 属性真的能收起（display:flex 不得盖过 [hidden]）', () => {
        expect(editor).toMatch(/#emptyState\[hidden\]\s*\{\s*display:\s*none/);
    });

    it('场景内容变化后都会重算空状态', () => {
        for (const name of ['renderOutliner', 'emptyScene', 'importGlbFile']) {
            expect(bodyOf(name), name).toContain('refreshEmptyState()');
        }
        // 生成开始收起一次、结束（失败可重试）再算一次
        const gen = bodyOf('generateScene');
        expect((gen.match(/refreshEmptyState\(\)/g) || []).length).toBeGreaterThanOrEqual(2);
    });
});
