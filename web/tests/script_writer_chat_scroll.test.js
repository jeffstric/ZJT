import fs from 'node:fs';
import path from 'node:path';
import { beforeEach, describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/script_writer.js'), 'utf8');

function extractFunction(name) {
    const start = source.indexOf(`function ${name}(`);
    expect(start).toBeGreaterThan(-1);
    const bodyStart = source.indexOf('{', start);
    let depth = 0;
    for (let i = bodyStart; i < source.length; i++) {
        if (source[i] === '{') depth++;
        if (source[i] === '}') depth--;
        if (depth === 0) return source.slice(start, i + 1);
    }
    throw new Error(`Unable to extract ${name}`);
}

const scrollStart = source.indexOf('const CHAT_NEAR_BOTTOM_PX');
const scrollEnd = source.indexOf('function updateStatus', scrollStart);
const scrollSource = source.slice(scrollStart, scrollEnd);

function createScrollHelpers() {
    return new Function(
        'document',
        `${scrollSource}; return { isChatNearBottom, scrollToBottom };`
    )(document);
}

function mountChat({ height = 1200, clientHeight = 400, scrollTop = 200, growWithChildren = false } = {}) {
    document.body.innerHTML = '<div id="chat-messages"></div>';
    const chat = document.getElementById('chat-messages');
    let currentHeight = height;
    Object.defineProperties(chat, {
        scrollHeight: {
            configurable: true,
            get: () => currentHeight + (growWithChildren ? chat.children.length * 300 : 0),
        },
        clientHeight: { configurable: true, value: clientHeight },
    });
    chat.scrollTop = scrollTop;
    return {
        chat,
        setHeight: value => { currentHeight = value; },
    };
}

function createAddMessage(isChatNearBottom, scrollToBottom) {
    return new Function(
        'document',
        'renderMarkdown',
        'escapeHtml',
        'escapeHtmlAttr',
        'stopCarouselAutoplay',
        'isChatNearBottom',
        'scrollToBottom',
        `${extractFunction('addMessage')}; return addMessage;`
    )(
        document,
        content => content,
        value => String(value),
        value => String(value),
        () => {},
        isChatNearBottom,
        scrollToBottom,
    );
}

describe('script_writer 聊天区贴底跟随', () => {
    beforeEach(() => {
        document.body.innerHTML = '';
    });

    it('识别贴底状态，100px 容差之外视为用户正在阅读历史', () => {
        const { chat } = mountChat({ scrollTop: 700 });
        const { isChatNearBottom } = createScrollHelpers();
        expect(isChatNearBottom()).toBe(true);
        chat.scrollTop = 699;
        expect(isChatNearBottom()).toBe(false);
    });

    it('用户上滑后，默认滚动函数保持当前视野', () => {
        const { chat } = mountChat({ scrollTop: 240 });
        const { scrollToBottom } = createScrollHelpers();
        scrollToBottom();
        expect(chat.scrollTop).toBe(240);
    });

    it('用户原本贴底时，默认滚动函数继续跟随新内容', () => {
        const { chat } = mountChat({ scrollTop: 750 });
        const { scrollToBottom } = createScrollHelpers();
        scrollToBottom();
        expect(chat.scrollTop).toBe(1200);
    });

    it('DOM 增高前采样为贴底时，更新后仍跟随到底部', () => {
        const { chat, setHeight } = mountChat({ scrollTop: 800 });
        const { isChatNearBottom, scrollToBottom } = createScrollHelpers();
        const shouldStick = isChatNearBottom();
        setHeight(1700);
        scrollToBottom({ shouldStick });
        expect(chat.scrollTop).toBe(1700);
    });

    it('DOM 增高前已上滑时，更新后滚动位置保持不变', () => {
        const { chat, setHeight } = mountChat({ scrollTop: 240 });
        const { isChatNearBottom, scrollToBottom } = createScrollHelpers();
        const shouldStick = isChatNearBottom();
        setHeight(1700);
        scrollToBottom({ shouldStick });
        expect(chat.scrollTop).toBe(240);
    });

    it('真实 addMessage 在助手新消息到达时不抢走历史阅读位置', () => {
        const { chat } = mountChat({ scrollTop: 240, growWithChildren: true });
        const { isChatNearBottom, scrollToBottom } = createScrollHelpers();
        const addMessage = createAddMessage(isChatNearBottom, scrollToBottom);
        addMessage('assistant', 'new content');
        expect(chat.scrollTop).toBe(240);
        expect(chat.querySelector('.assistant-message')).not.toBeNull();
    });

    it('真实 addMessage 在原本贴底时跟随助手新消息', () => {
        const { chat } = mountChat({ scrollTop: 800, growWithChildren: true });
        const { isChatNearBottom, scrollToBottom } = createScrollHelpers();
        const addMessage = createAddMessage(isChatNearBottom, scrollToBottom);
        addMessage('assistant', 'new content');
        expect(chat.scrollTop).toBe(1500);
    });

    it('用户主动发送消息仍强制滚到底部', () => {
        const { chat } = mountChat({ scrollTop: 240, growWithChildren: true });
        const { isChatNearBottom, scrollToBottom } = createScrollHelpers();
        const addMessage = createAddMessage(isChatNearBottom, scrollToBottom);
        addMessage('user', 'my question');
        expect(chat.scrollTop).toBe(1500);
    });

    it('首连与重连流式路径都在 DOM 更新前采样，且没有遗留无条件滚底调用', () => {
        const streamPattern = /const shouldStick = isChatNearBottom\(\);\s+fullText \+= data\.content \+ '\\n\\n';\s+contentDiv\.innerHTML = renderMarkdown\(fullText\);\s+scrollToBottom\(\{ shouldStick \}\);/g;
        expect(source.match(streamPattern)).toHaveLength(2);
        expect(source).not.toContain('scrollToBottom();');
        expect(source).not.toContain('chatMessages.scrollTop = chatMessages.scrollHeight');
    });
});
