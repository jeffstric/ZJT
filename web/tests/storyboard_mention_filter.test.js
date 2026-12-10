/**
 * @ 提及筛选：@ 触发弹窗后继续输入的文字作为筛选词。
 * - 纯逻辑：mention_filter.js（筛选词读取 / 名称匹配 / 连筛选词一起替换的插入）
 * - 渲染：对话框 @ 弹窗按筛选词过滤（render.js syncModals）
 * - 接线：对话框输入框与提示词编辑器两条入口的事件挂点（events.js 依赖整页 DOM，
 *   按既有惯例做源码守卫，见 storyboard_frame_mention.test.js）
 */
import fs from 'node:fs';
import path from 'node:path';
import { beforeEach, describe, expect, it } from 'vitest';
import state from '../js/storyboard/state.js';
import { highlightMentionActive, mentionPopupButtons, syncModals } from '../js/storyboard/render.js';
import { insertChatMention } from '../js/storyboard/frame_mention.js';
import {
    ASSET_MENTION_SEARCH_DEBOUNCE_MS,
    MENTION_CARET_MOVE_KEYS,
    filterMentionItems,
    mentionNameMatches,
    readMentionQuery,
    spliceMention,
} from '../js/storyboard/mention_filter.js';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');

const characters = [
    { id: 1, name: '李卫国' },
    { id: 2, name: '王小胖' },
    { id: 3, name: 'Lisa' },
];

describe('readMentionQuery：@ 之后到光标的文字是筛选词', () => {
    it('锚点到光标的正文即筛选词', () => {
        expect(readMentionQuery({ value: '走到 李卫 门口', caret: 5, anchor: 3 })).toEqual({ query: '李卫', end: 5 });
        // 刚触发、还没输入：空筛选词（列出全部）
        expect(readMentionQuery({ value: '走到 门口', caret: 3, anchor: 3 })).toEqual({ query: '', end: 3 });
        // 光标位置缺省按正文末尾
        expect(readMentionQuery({ value: '走到 李', anchor: 3 })).toEqual({ query: '李', end: 4 });
    });

    it('光标退回锚点之前（删掉了触发点之前的内容）即结束提及', () => {
        expect(readMentionQuery({ value: '走到 李', caret: 2, anchor: 3 })).toBeNull();
        expect(readMentionQuery({ value: '走到 李', caret: 4, anchor: 9 })).toBeNull();
    });

    it('筛选词里出现空白 / 再次输入 @ 即结束提及', () => {
        expect(readMentionQuery({ value: '走到 李 卫', caret: 6, anchor: 3 })).toBeNull();
        expect(readMentionQuery({ value: '走到 李\n卫', caret: 6, anchor: 3 })).toBeNull();
        expect(readMentionQuery({ value: '走到 李　卫', caret: 6, anchor: 3 })).toBeNull();
        expect(readMentionQuery({ value: '走到 李@王', caret: 5, anchor: 3 })).toBeNull();
        expect(readMentionQuery({ value: '走到 李＠王', caret: 5, anchor: 3 })).toBeNull();
        // 其它标点不打断：「李，」只是筛不出东西
        expect(readMentionQuery({ value: '走到 李，', caret: 5, anchor: 3 })).toEqual({ query: '李，', end: 5 });
    });
});

describe('名称匹配', () => {
    it('子串匹配：「李」命中李卫国，不命中王小胖；空筛选词全部命中', () => {
        expect(mentionNameMatches('李卫国', '李')).toBe(true);
        expect(mentionNameMatches('王小胖', '李')).toBe(false);
        expect(mentionNameMatches('王小胖', '')).toBe(true);
    });

    it('大小写 / 全半角不敏感', () => {
        expect(mentionNameMatches('Lisa', 'li')).toBe(true);
        expect(mentionNameMatches('Lisa', 'SA')).toBe(true);
        expect(mentionNameMatches('ＬＩＳＡ', 'lis')).toBe(true);
        expect(mentionNameMatches('Lisa', 'ｌｉ')).toBe(true);
        expect(mentionNameMatches('Lisa', 'bob')).toBe(false);
    });

    it('filterMentionItems 默认按 name 过滤，可传多个匹配文本', () => {
        const items = characters.map((c) => ({ ...c }));
        expect(filterMentionItems(items, '李').map((c) => c.name)).toEqual(['李卫国']);
        expect(filterMentionItems(items, '').map((c) => c.name)).toEqual(['李卫国', '王小胖', 'Lisa']);
        expect(filterMentionItems(null, '李')).toEqual([]);
        // 首尾帧：展示名「图1」和标记名「首帧图」都能命中
        const frames = [
            { token: '首帧图:21b39c5b', label: '图1', name: '首帧图' },
            { token: '尾帧图:0be032f5', label: '图2', name: '尾帧图' },
        ];
        const textOf = (frame) => [frame.label, frame.name];
        expect(filterMentionItems(frames, '首', textOf).map((f) => f.token)).toEqual(['首帧图:21b39c5b']);
        expect(filterMentionItems(frames, '图2', textOf).map((f) => f.token)).toEqual(['尾帧图:0be032f5']);
        // 不跨拼接边界误命中（「1 首」不是任何一个名称的子串）
        expect(filterMentionItems(frames, '1 首', textOf)).toEqual([]);
    });
});

describe('选中条目时连同筛选词一起替换', () => {
    it('insertChatMention 传入筛选词终点后，筛选词不残留在标记后面', () => {
        // 「走到 李 门口」：触发点 3，筛选词「李」占 [3, 4)；后面已是空格，标记不再补空格
        expect(insertChatMention('走到 李 门口', 3, '李卫国', 4)).toEqual({ value: '走到 @李卫国 门口', caret: 7 });
        expect(insertChatMention('走到 李卫', 3, '李卫国', 5)).toEqual({ value: '走到 @李卫国 ', caret: 8 });
        // 首尾帧标记同理
        expect(insertChatMention('看 1c88', 2, '首帧图:1c88f7a9', 6).value).toBe('看 @首帧图:1c88f7a9 ');
    });

    it('不传筛选词终点时保持原行为；终点非法时忽略', () => {
        expect(insertChatMention('走到 门口', 3, '首帧图')).toEqual({ value: '走到 @首帧图 门口', caret: 8 });
        expect(insertChatMention('你好', null, '林')).toEqual({ value: '你好@林 ', caret: 5 });
        expect(insertChatMention('走到 李', 3, '李卫国', 99)).toEqual({ value: '走到 @李卫国 李', caret: 8 });
        expect(insertChatMention('走到 李', 3, '李卫国', 1)).toEqual({ value: '走到 @李卫国 李', caret: 8 });
    });

    it('标记后补空格，但后面已是空白时不补（避免连续两个空格）', () => {
        expect(spliceMention('让 李 和 小胖', 2, 3, '李卫国')).toEqual({ value: '让 @李卫国 和 小胖', caret: 6 });
        expect(spliceMention('让 李\n小胖', 2, 3, '李卫国').value).toBe('让 @李卫国\n小胖');
        expect(spliceMention('让 李', 2, 3, '李卫国').value).toBe('让 @李卫国 ');
        expect(spliceMention('走到 门口', 2, 2, '李卫国').value).toBe('走到@李卫国 门口');
    });
});

describe('对话框 @ 弹窗按筛选词渲染（render.js syncModals）', () => {
    beforeEach(() => {
        document.body.innerHTML = '<div id="app"></div>';
        Object.assign(state, {
            showMentionPopup: true,
            mentionQuery: '',
            mentionTab: 'character',
            mentionActiveIndex: 0,
            chatMode: 'dialogue',
            videoImageMode: 'first_frame',
            videoMediaItems: [],
            characters,
            locations: [{ id: 11, name: '李家大院' }, { id: 12, name: '学校操场' }],
            props: [{ id: 21, name: '李家的锄头' }, { id: 22, name: '手机' }],
        });
    });

    const listNames = () => Array.from(document.querySelectorAll('.mention-popup .mention-list button span'))
        .map((el) => el.textContent);

    it('空筛选词列出全部；输入「李」后只剩李卫国，王小胖消失', () => {
        syncModals();
        expect(listNames()).toEqual(['李卫国', '王小胖', 'Lisa']);
        state.mentionQuery = '李';
        syncModals();
        expect(listNames()).toEqual(['李卫国']);
    });

    it('筛选词作用于当前 tab：场景 / 道具各自过滤，条目仍是原 token', () => {
        state.mentionQuery = '李';
        state.mentionTab = 'scene';
        syncModals();
        expect(Array.from(document.querySelectorAll('.mention-popup [data-mention-item]')).map((el) => el.dataset.mentionItem))
            .toEqual(['李家大院']);
        state.mentionTab = 'prop';
        syncModals();
        expect(listNames()).toEqual(['李家的锄头']);
    });

    it('没有命中时显示「没有匹配」空态，筛选词按文本转义不拼成 HTML', () => {
        state.mentionQuery = '<img src=x onerror=alert(1)>';
        syncModals();
        expect(document.querySelector('.mention-popup .mention-list button')).toBeNull();
        const note = document.querySelector('.mention-popup .mention-list .empty-note');
        expect(note.textContent).toBe('没有匹配「<img src=x onerror=alert(1)>」的角色');
        expect(document.querySelector('.mention-popup .mention-list img')).toBeNull();
        // 空筛选词 + 世界里没有资产：仍是原来的「暂无资产」，不说「没有匹配」
        state.mentionQuery = '';
        state.characters = [];
        syncModals();
        expect(document.querySelector('.mention-popup .mention-list .empty-note').textContent).toBe('暂无资产');
    });

    it('全能参考模式的首尾帧按钮按展示名 / 标记名一起筛', () => {
        Object.assign(state, {
            chatMode: 'video',
            videoImageMode: 'multi_reference',
            videoMediaItems: [
                { id: 'v1', role: 'first_frame', url: '/upload/21b39c5b.png' },
                { id: 'v2', role: 'last_frame', url: '/upload/0be032f5.png' },
            ],
        });
        const frameTokens = () => Array.from(document.querySelectorAll('.mention-popup .mention-frames button')).map((el) => el.dataset.mentionItem);
        syncModals();
        expect(frameTokens()).toEqual(['首帧图:21b39c5b', '尾帧图:0be032f5']);
        state.mentionQuery = '首';
        syncModals();
        expect(frameTokens()).toEqual(['首帧图:21b39c5b']);
        expect(listNames()).toEqual([]); // 角色里没有带「首」的
        state.mentionQuery = '图2';
        syncModals();
        expect(frameTokens()).toEqual(['尾帧图:0be032f5']);
    });

    it('资产库 tab 带筛选词渲染跨组搜索结果，不出现「返回目录」行', () => {
        Object.assign(state, {
            mentionTab: 'asset',
            mentionQuery: '李',
            assetMentionView: {
                mode: 'search', groupId: null, groupName: '', keyword: '李', page: 1,
                items: [{ id: 5, name: '李家老宅', thumb: '' }, { id: 6, name: '海报', thumb: '' }],
                hasMore: false, loading: false,
            },
        });
        syncModals();
        expect(listNames()).toEqual(['李家老宅']);
        expect(document.querySelector('.mention-popup [data-mention-item]').dataset.mentionItem).toBe('资产:5');
        expect(document.querySelector('.mention-popup [data-mention-back]')).toBeNull();
        // 没有下一页了：底部是「已全部加载」，不是「没有匹配」
        expect(document.querySelector('.mention-popup .empty-note').textContent).toBe('已全部加载');
    });

    it('资产库 tab 筛选词变了、新搜索还在途：上一轮结果先按新筛选词顶着显示', () => {
        Object.assign(state, {
            mentionTab: 'asset',
            mentionQuery: '李家',
            assetMentionView: {
                mode: 'search', groupId: null, groupName: '', keyword: '李', page: 1,
                items: [{ id: 5, name: '李家老宅', thumb: '' }, { id: 6, name: '李家祠堂', thumb: '' }, { id: 7, name: '海报', thumb: '' }],
                hasMore: true, loading: false,
            },
        });
        syncModals();
        expect(listNames()).toEqual(['李家老宅', '李家祠堂']);
        // 关键字还是旧的「李」：标记仍在加载新结果
        const notes = Array.from(document.querySelectorAll('.mention-popup .empty-note')).map((el) => el.textContent);
        expect(notes).toEqual(['加载中…']);
    });

    it('键盘高亮：第 mentionActiveIndex 个可选项带 active', () => {
        syncModals();
        expect(mentionPopupButtons().map((btn) => btn.classList.contains('active'))).toEqual([true, false, false]);
        state.mentionActiveIndex = 2;
        syncModals();
        expect(mentionPopupButtons().map((btn) => btn.classList.contains('active'))).toEqual([false, false, true]);
        // 弹窗关了就不再套高亮
        state.showMentionPopup = false;
        syncModals();
        expect(document.querySelector('.mention-popup')).toBeNull();
    });
});

describe('两条入口的事件接线（events.js 源码守卫）', () => {
    const events = readSource('web/js/storyboard/events.js');

    it('对话框：非组词输入与组词提交后都按筛选词刷新（拼音组词过程中不筛）', () => {
        expect(events).toContain('if (!event.isComposing) updateChatMentionFilter(target)');
        expect(events).toMatch(/compositionend[\s\S]{0,500}updateChatMentionFilter\(target\)/);
    });

    it('对话框：选中条目时连同筛选词一起替换', () => {
        expect(events).toMatch(/insertSelectedChatMention\(mentionItem\.dataset\.mentionItem\)/);
        expect(events).toMatch(/insertChatMention\(base, chatMentionCaret, name, chatMentionCaret \+ query\.length\)/);
    });

    it('弹窗打开期间 Enter 是选中而不是发送；组词中的按键不拦、也不发送', () => {
        expect(events).toMatch(/state\.showMentionPopup && handleChatMentionKey\(event, target\)\) return;\n[\s\S]{0,600}isPlainEnter\(event\)[\s\S]{0,200}send-ai/);
        expect(events).toMatch(/handleChatMentionKey\(event, textarea\) \{[\s\S]{0,600}isImeComposingKey\(event\)/);
        // 移动光标的按键：离开筛选词范围才关闭弹窗
        expect(MENTION_CARET_MOVE_KEYS.has('ArrowLeft')).toBe(true);
        expect(MENTION_CARET_MOVE_KEYS.has('Enter')).toBe(false);
    });

    it('资产库 tab：带筛选词走 keyword 跨组搜索，防抖后再发请求', () => {
        expect(events).toContain("...(view.mode === 'search' ? { keyword: view.keyword } : { groupId: view.groupId }),");
        expect(events).toMatch(/scheduleAssetMentionSearch\(\)[\s\S]{0,400}ASSET_MENTION_SEARCH_DEBOUNCE_MS/);
        expect(ASSET_MENTION_SEARCH_DEBOUNCE_MS).toBeGreaterThan(0);
    });

    it('提示词编辑器：选中前先圈住筛选词，输入 / 组词提交后刷新', () => {
        expect(events).toContain('promptEditorSelectRange(textarea, session.anchor, session.anchor + session.query.length)');
        expect(events).toMatch(/handleMentionInput\(\);\s*updatePromptMentionFilter\(ta\)/);
        // ↓↓ 键处理注册在「Enter 换行」之前，Esc 只关下拉不退出编辑
        expect(events).toMatch(/addEventListener\('keydown', \(e\) => \{\s*if \(handlePromptMentionKey\(ta, e\)\) return;[\s\S]{0,200}insertLineBreak/);
        expect(events).toContain('event.stopImmediatePropagation()');
    });
});
