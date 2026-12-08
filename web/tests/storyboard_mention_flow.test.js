/**
 * @ 提及筛选的端到端行为：在 jsdom 里用 bindEvents() 挂上与线上一致的事件监听，
 * 模拟键盘 / 输入 / 点击，走通「@ → 输入筛选词 → 选中」两条入口的完整链路。
 * - 对话框：#chat-textarea + .mention-popup
 * - 画面 / 视频提示词：.prompt-display 富文本编辑器 + .mention-dropdown
 * 纯逻辑与弹窗渲染见 storyboard_mention_filter.test.js。
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import state from '../js/storyboard/state.js';
import { bindEvents } from '../js/storyboard/events.js';
import { ASSET_MENTION_SEARCH_DEBOUNCE_MS } from '../js/storyboard/mention_filter.js';

const characters = [
    { id: 1, name: '李卫国' },
    { id: 2, name: '王小胖' },
    { id: 3, name: 'Lisa' },
];

const mountApp = (inner) => {
    document.body.innerHTML = `<div id="app"><div class="app-shell">${inner}<div data-region="modals" class="storyboard-modals"></div></div></div>`;
};

const CHAT_DOM = `
    <section class="ai-chat-section">
        <div class="chat-textarea-wrap">
            <div class="chat-textarea-mirror" data-chat-textarea-mirror aria-hidden="true"></div>
            <textarea id="chat-textarea" class="chat-textarea"></textarea>
        </div>
        <button class="tool-button" data-action="mention">@</button>
        <button class="chat-send-btn" data-action="send-ai">send</button>
    </section>`;

const popupNames = () => Array.from(document.querySelectorAll('.mention-popup .mention-list button span'))
    .map((el) => el.textContent);
const activeNames = () => Array.from(document.querySelectorAll('.mention-popup button.active span'))
    .map((el) => el.textContent);

/** 发送按钮被点了几次：mock 掉原型 click，只计数、不触发真实发送 */
let sendClicks = 0;
let realButtonClick = null;

beforeAll(() => {
    bindEvents();
});

beforeEach(() => {
    vi.restoreAllMocks();
    sendClicks = 0;
    realButtonClick = HTMLButtonElement.prototype.click;
    vi.spyOn(HTMLButtonElement.prototype, 'click').mockImplementation(function mockedClick() {
        if (this.dataset && this.dataset.action === 'send-ai') {
            sendClicks += 1;
            return;
        }
        return realButtonClick.call(this);
    });
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: true, json: async () => ({ success: true }) })));
    Object.assign(state, {
        showMentionPopup: false,
        mentionQuery: '',
        mentionTab: 'character',
        mentionActiveIndex: 0,
        inputMessage: '',
        chatMode: 'dialogue',
        videoImageMode: 'first_frame',
        videoMediaItems: [],
        characters,
        locations: [],
        props: [],
    });
});

afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

describe('对话框 @ 提及：真实事件流', () => {
    const ta = () => document.getElementById('chat-textarea');
    /** 把输入框置为 value、光标放在末尾 */
    const setup = (value) => {
        mountApp(CHAT_DOM);
        state.inputMessage = value;
        ta().value = value;
        ta().focus();
        ta().setSelectionRange(value.length, value.length);
    };
    /** 模拟打字：浏览器写入字符后派发的 input 事件 */
    const type = (text, { composing = false } = {}) => {
        const el = ta();
        el.setRangeText(text, el.selectionStart, el.selectionEnd, 'end');
        el.dispatchEvent(new InputEvent('input', {
            bubbles: true, inputType: 'insertText', data: text, isComposing: composing,
        }));
    };
    const press = (key, init = {}) => {
        const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init });
        ta().dispatchEvent(event);
        return event;
    };

    it('输入 @ 弹出全部；再输入「李」只剩李卫国；点选后连同「李」一起替换', () => {
        setup('走到 ');
        press('@');
        expect(state.showMentionPopup).toBe(true);
        expect(popupNames()).toEqual(['李卫国', '王小胖', 'Lisa']);

        type('李');
        expect(state.mentionQuery).toBe('李');
        expect(popupNames()).toEqual(['李卫国']);

        document.querySelector('.mention-popup [data-mention-item]').click();
        expect(state.showMentionPopup).toBe(false);
        expect(state.mentionQuery).toBe('');
        expect(ta().value).toBe('走到 @李卫国 ');
        expect(state.inputMessage).toBe('走到 @李卫国 ');
        expect(ta().selectionStart).toBe('走到 @李卫国 '.length);
    });

    it('筛到一半继续多输：删字回到更宽的结果；全部删空回到完整列表', () => {
        setup('');
        press('@');
        type('李');
        expect(popupNames()).toEqual(['李卫国']);
        ta().setRangeText('', ta().selectionStart - 1, ta().selectionEnd, 'end');
        ta().dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'deleteContentBackspace' }));
        expect(state.mentionQuery).toBe('');
        expect(popupNames()).toEqual(['李卫国', '王小胖', 'Lisa']);
    });

    it('没有命中显示「没有匹配」；输入空格结束提及、弹窗关闭、正文保留', () => {
        setup('');
        press('@');
        type('赵');
        expect(popupNames()).toEqual([]);
        expect(document.querySelector('.mention-popup .empty-note').textContent).toBe('没有匹配「赵」的角色');
        type(' ');
        expect(state.showMentionPopup).toBe(false);
        expect(ta().value).toBe('赵 ');
    });

    it('弹窗打开时 Enter 是选中高亮项而不是发送', () => {
        setup('');
        const sendButton = document.querySelector('[data-action="send-ai"]');
        press('@');
        type('李');
        const event = press('Enter');
        expect(event.defaultPrevented).toBe(true);
        expect(sendClicks).toBe(0);
        expect(sendButton.classList.contains('active')).toBe(false);
        expect(ta().value).toBe('@李卫国 ');
        expect(state.showMentionPopup).toBe(false);
    });

    it('弹窗没开时 Enter 照旧发送', () => {
        setup('你好');
        press('Enter');
        expect(sendClicks).toBe(1);
    });

    it('没有命中时 Enter 只关弹窗，不发送也不换行', () => {
        setup('你好');
        press('@');
        type('赵');
        const event = press('Enter');
        expect(event.defaultPrevented).toBe(true);
        expect(state.showMentionPopup).toBe(false);
        expect(sendClicks).toBe(0);
        expect(ta().value).toBe('你好赵');
    });

    it('↑↓ 移动高亮，Enter 选中的是高亮那一项', () => {
        setup('');
        press('@');
        expect(activeNames()).toEqual(['李卫国']);
        press('ArrowDown');
        press('ArrowDown');
        expect(activeNames()).toEqual(['Lisa']);
        press('ArrowUp');
        expect(activeNames()).toEqual(['王小胖']);
        press('Enter');
        expect(ta().value).toBe('@王小胖 ');
    });

    it('中文输入法：组词过程中不筛、组词里的 Enter 不选；提交后才按「李」筛', () => {
        setup('');
        press('@');
        type('li', { composing: true });
        expect(state.mentionQuery).toBe('');
        expect(popupNames()).toEqual(['李卫国', '王小胖', 'Lisa']);
        press('Enter', { isComposing: true });
        expect(state.showMentionPopup).toBe(true);
        expect(sendClicks).toBe(0);
        expect(ta().value).toBe('li');

        // 提交：浏览器把组词文字替换成「李」后派发 compositionend
        ta().value = '李';
        ta().setSelectionRange(1, 1);
        ta().dispatchEvent(new CompositionEvent('compositionend', { bubbles: true, data: '李' }));
        expect(state.mentionQuery).toBe('李');
        expect(popupNames()).toEqual(['李卫国']);
    });

    it('筛选词删空后再退格 = 取消提及：关弹窗、不误删正文', () => {
        setup('走到 ');
        press('@');
        const event = press('Backspace');
        expect(event.defaultPrevented).toBe(true);
        expect(state.showMentionPopup).toBe(false);
        expect(ta().value).toBe('走到 ');
    });

    it('弹窗已开时再按 @：以当前位置重新触发，筛选词清空', () => {
        setup('');
        press('@');
        type('李');
        expect(popupNames()).toEqual(['李卫国']);
        press('@');
        expect(state.mentionQuery).toBe('');
        expect(popupNames()).toEqual(['李卫国', '王小胖', 'Lisa']);
        type('王');
        expect(popupNames()).toEqual(['王小胖']);
        document.querySelector('.mention-popup [data-mention-item]').click();
        expect(ta().value).toBe('李@王小胖 ');
    });

    it('方向键把光标移出筛选词范围后弹窗关闭', async () => {
        setup('前缀 ');
        press('@');
        type('李');
        expect(state.showMentionPopup).toBe(true);
        ta().setSelectionRange(0, 0);
        press('Home');
        await new Promise((resolve) => setTimeout(resolve, 0));
        expect(state.showMentionPopup).toBe(false);
    });

    it('工具栏 @ 按钮开弹窗后同样可以接着打字筛选；再点一次关闭', () => {
        setup('走到 ');
        document.querySelector('[data-action="mention"]').click();
        expect(state.showMentionPopup).toBe(true);
        ta().focus();
        ta().setSelectionRange(3, 3);
        type('李');
        expect(popupNames()).toEqual(['李卫国']);
        document.querySelector('[data-action="mention"]').click();
        expect(state.showMentionPopup).toBe(false);
        expect(state.mentionQuery).toBe('');
        expect(ta().value).toBe('走到 李');
    });

    it('提及过程中输入框被重建（正文换成了别的提示词）：选中条目插在当前光标处，不按过期位置删字', () => {
        setup('走到 ');
        press('@');
        type('李');
        // 模拟面板重绘：换上新的输入框，正文是另一段提示词、光标在末尾
        const fresh = ta().cloneNode();
        fresh.value = '完全不同的正文';
        ta().replaceWith(fresh);
        state.inputMessage = '完全不同的正文';
        fresh.focus();
        fresh.setSelectionRange(fresh.value.length, fresh.value.length);
        document.querySelector('.mention-popup [data-mention-item]').click();
        expect(fresh.value).toBe('完全不同的正文@李卫国 ');
        expect(state.inputMessage).toBe('完全不同的正文@李卫国 ');
        expect(state.showMentionPopup).toBe(false);
    });

    it('点弹窗外面关闭', () => {
        setup('');
        press('@');
        type('李');
        document.getElementById('app').click();
        expect(state.showMentionPopup).toBe(false);
        expect(state.mentionQuery).toBe('');
        expect(document.querySelector('.mention-popup')).toBeNull();
    });

    it('Esc 关闭弹窗，正文保留', () => {
        setup('');
        press('@');
        type('李');
        const event = press('Escape');
        expect(event.defaultPrevented).toBe(true);
        expect(state.showMentionPopup).toBe(false);
        expect(ta().value).toBe('李');
    });

    it('资产库 tab：带筛选词防抖后按 keyword 跨组搜索，清空筛选词回目录', async () => {
        const fetchMentionItemsPaged = vi.fn(() => Promise.resolve({
            items: [{ id: 9, name: '李家老宅', thumb: '' }], hasMore: false,
        }));
        vi.stubGlobal('AssetLibrary', {
            fetchMentionGroups: () => Promise.resolve({ groups: [], ungroupedCount: 0 }),
            fetchMentionItemsPaged,
        });
        vi.useFakeTimers();
        setup('');
        // 不在资产库 tab 上：敲筛选词不为资产发搜索请求
        press('@');
        type('李');
        await vi.advanceTimersByTimeAsync(ASSET_MENTION_SEARCH_DEBOUNCE_MS * 2);
        expect(fetchMentionItemsPaged).not.toHaveBeenCalled();

        document.querySelector('.mention-popup [data-mention-tab="asset"]').click();
        // 切到资产库 tab 时筛选词已经在：立即搜索，不用再等防抖
        await vi.advanceTimersByTimeAsync(0);
        expect(fetchMentionItemsPaged).toHaveBeenCalledTimes(1);
        expect(fetchMentionItemsPaged.mock.calls[0][0]).toEqual({ keyword: '李', page: 1, pageSize: 30 });
        expect(popupNames()).toEqual(['李家老宅']);
        expect(document.querySelector('.mention-popup [data-mention-item]').dataset.mentionItem).toBe('资产:9');

        // 在资产库 tab 上继续输入：防抖后用新关键字再搜
        fetchMentionItemsPaged.mockClear();
        type('家');
        await vi.advanceTimersByTimeAsync(ASSET_MENTION_SEARCH_DEBOUNCE_MS - 1);
        expect(fetchMentionItemsPaged).not.toHaveBeenCalled();
        // 新结果没回来之前：上一轮结果按新筛选词顶着显示
        expect(popupNames()).toEqual(['李家老宅']);
        await vi.advanceTimersByTimeAsync(2);
        expect(fetchMentionItemsPaged).toHaveBeenCalledTimes(1);
        expect(fetchMentionItemsPaged.mock.calls[0][0]).toEqual({ keyword: '李家', page: 1, pageSize: 30 });

        // 清空筛选词：回到分组目录
        ta().setRangeText('', 0, 2, 'end');
        ta().dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'deleteContentBackspace' }));
        expect(state.mentionQuery).toBe('');
        expect(state.assetMentionView.mode).toBe('groups');
        expect(Array.from(document.querySelectorAll('.mention-popup .mention-group-name')).map((el) => el.textContent))
            .toEqual(['全部资产', '未分组']);
    });
});

describe('画面 / 视频提示词 @ 下拉：真实事件流', () => {
    const editor = () => document.querySelector('.prompt-edit-editor');
    const dropdownRows = () => Array.from(document.querySelectorAll('.mention-dropdown .mention-list .asset-dropdown-item span'))
        .map((el) => el.textContent);
    const selectedRows = () => Array.from(document.querySelectorAll('.mention-dropdown .asset-dropdown-item.selected span'))
        .map((el) => el.textContent);

    /** 挂上左栏工作台，点提示词框进入编辑态，光标落在末尾 */
    const setup = (scene, promptType) => {
        mountApp(`<div class="main-layout"><aside class="left-sidebar"><div class="sidebar-content">
            <div class="prompt-display" data-prompt-type="${promptType}" data-scene-id="${scene.id}"></div>
        </div></aside></div>`);
        Object.assign(state, {
            scenes: [scene],
            currentSceneId: scene.id,
            // 底部输入框与提示词不同步时才回写；置成无关内容避免触发助手面板重绘
            inputMessage: '用户自己改过的输入',
        });
        document.querySelector('.prompt-display').click();
        const el = editor();
        el.focus();
        el.setSelectionRange(el.value.length, el.value.length);
        return el;
    };
    /** 模拟浏览器在 contenteditable 光标处插入文本 */
    const type = (text, { composing = false } = {}) => {
        const sel = window.getSelection();
        const range = sel.getRangeAt(0);
        range.deleteContents();
        const node = document.createTextNode(text);
        range.insertNode(node);
        range.setStartAfter(node);
        range.collapse(true);
        sel.removeAllRanges();
        sel.addRange(range);
        editor().dispatchEvent(new InputEvent('input', {
            bubbles: true, inputType: 'insertText', data: text, isComposing: composing,
        }));
    };
    const press = (key, init = {}) => {
        const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init });
        editor().dispatchEvent(event);
        return event;
    };
    const mousedownFirstRow = () => {
        const row = document.querySelector('.mention-dropdown .asset-dropdown-item');
        row.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
    };

    it('画面提示词：@ → 输入「李」只剩李卫国 → 点选后替换成【【李卫国】】并保存', () => {
        const scene = { id: 's1', title: '镜头1', promptJson: { scene_desc: '走到 门口' }, videoPrompt: '' };
        const el = setup(scene, 'scene');
        press('@');
        expect(dropdownRows()).toEqual(['李卫国', '王小胖', 'Lisa']);
        expect(selectedRows()).toEqual(['李卫国']);

        type('李');
        expect(el.value).toBe('走到 门口李');
        expect(dropdownRows()).toEqual(['李卫国']);

        mousedownFirstRow();
        expect(el.value).toBe('走到 门口【【李卫国】】');
        expect(document.querySelector('.mention-dropdown')).toBeNull();
        expect(scene.promptJson.scene_desc).toBe('走到 门口【【李卫国】】');
    });

    it('光标在行中间：连同筛选词一起替换，前后文字不动', () => {
        const scene = { id: 's1', title: '镜头1', promptJson: { scene_desc: '走到\n门口' }, videoPrompt: '' };
        const el = setup(scene, 'scene');
        el.setSelectionRange(4, 4); // 「门」与「口」之间
        press('@');
        type('李');
        expect(dropdownRows()).toEqual(['李卫国']);
        mousedownFirstRow();
        expect(el.value).toBe('走到\n门【【李卫国】】口');
        expect(el.selectionStart).toBe('走到\n门【【李卫国】】'.length);
    });

    it('已有角色胶囊 + 换行的内容里，筛选词的区间换算不串位', () => {
        const scene = { id: 's1', title: '镜头1', promptJson: { scene_desc: '【【王小胖】】走到\n门口' }, videoPrompt: '' };
        const el = setup(scene, 'scene');
        expect(el.value).toBe('【【王小胖】】走到\n门口');
        // 胶囊是原子单位占 7 个字符，其后「走到\n门」4 个字符：11 落在「门」与「口」之间
        el.setSelectionRange(11, 11);
        press('@');
        type('李');
        expect(dropdownRows()).toEqual(['李卫国']);
        mousedownFirstRow();
        expect(el.value).toBe('【【王小胖】】走到\n门【【李卫国】】口');
    });

    it('道具 tab：筛选后插入 〖〖道具〗〗', () => {
        Object.assign(state, { props: [{ id: 21, name: '李家的锄头' }, { id: 22, name: '手机' }] });
        const scene = { id: 's1', title: '镜头1', promptJson: { scene_desc: '' }, videoPrompt: '' };
        const el = setup(scene, 'scene');
        press('@');
        document.querySelector('.mention-dropdown .asset-dropdown-tabs button:nth-child(2)')
            .dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
        expect(dropdownRows()).toEqual(['李家的锄头', '手机']);
        type('手机');
        expect(dropdownRows()).toEqual(['手机']);
        mousedownFirstRow();
        expect(el.value).toBe('〖〖手机〗〗');
    });

    it('键盘：↓ 移动高亮、Enter 选高亮项；Enter 不再插入换行', () => {
        const scene = { id: 's1', title: '镜头1', promptJson: { scene_desc: '走到' }, videoPrompt: '' };
        const el = setup(scene, 'scene');
        press('@');
        expect(selectedRows()).toEqual(['李卫国']);
        const down = press('ArrowDown');
        expect(down.defaultPrevented).toBe(true);
        expect(selectedRows()).toEqual(['王小胖']);
        const enter = press('Enter');
        expect(enter.defaultPrevented).toBe(true);
        expect(el.value).toBe('走到【【王小胖】】');
        expect(document.querySelector('.mention-dropdown')).toBeNull();
    });

    it('Esc 只关下拉、不退出编辑；输入空格结束提及', () => {
        const scene = { id: 's1', title: '镜头1', promptJson: { scene_desc: '走到' }, videoPrompt: '' };
        const el = setup(scene, 'scene');
        press('@');
        type('李');
        press('Escape');
        expect(document.querySelector('.mention-dropdown')).toBeNull();
        expect(el.parentNode).not.toBeNull();

        press('@');
        type(' ');
        expect(document.querySelector('.mention-dropdown')).toBeNull();
        expect(el.value).toBe('走到李 ');
    });

    it('中文输入法：组词过程中不筛，提交后按「李」筛', () => {
        const scene = { id: 's1', title: '镜头1', promptJson: { scene_desc: '' }, videoPrompt: '' };
        const el = setup(scene, 'scene');
        press('@');
        type('li', { composing: true });
        expect(dropdownRows()).toEqual(['李卫国', '王小胖', 'Lisa']);
        // 提交：浏览器把组词文字「li」原地替换成「李」，再派发 compositionend
        const sel = window.getSelection();
        const node = sel.getRangeAt(0).startContainer;
        node.textContent = '李';
        const range = sel.getRangeAt(0);
        range.setStart(node, 1);
        range.collapse(true);
        sel.removeAllRanges();
        sel.addRange(range);
        el.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true, data: '李' }));
        expect(dropdownRows()).toEqual(['李卫国']);
        mousedownFirstRow();
        expect(el.value).toBe('【【李卫国】】');
    });

    it('视频提示词（全能参考）：输入「首」只剩首帧图，Enter 插入 @首帧图 标记', () => {
        Object.assign(state, {
            chatMode: 'video',
            videoImageMode: 'multi_reference',
            videoMediaItems: [
                { id: 'v1', role: 'first_frame', url: '/upload/21b39c5b.png' },
                { id: 'v2', role: 'last_frame', url: '/upload/0be032f5.png' },
            ],
        });
        const scene = { id: 's1', title: '镜头1', promptJson: { scene_desc: '' }, videoPrompt: '缓慢推进' };
        const el = setup(scene, 'video');
        press('@');
        expect(dropdownRows()).toEqual(['图1', '图2', '李卫国', '王小胖', 'Lisa']);
        type('首');
        expect(dropdownRows()).toEqual(['图1']);
        press('Enter');
        // 编辑器序列化时会去掉行尾空白（renderPromptWithInlineRoles 的既有行为），标记本身完整
        expect(el.value).toBe('缓慢推进@首帧图:21b39c5b');
        expect(scene.videoPrompt).toBe('缓慢推进@首帧图:21b39c5b');
    });
});
