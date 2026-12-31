import fs from 'node:fs';
import path from 'node:path';
import { beforeEach, describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/script_writer.js'), 'utf8');
const html = fs.readFileSync(path.join(root, 'web/script_writer.html'), 'utf8');
const css = fs.readFileSync(path.join(root, 'web/css/script_writer.css'), 'utf8');
const NEW_CONTENT_BTN_ID = 'chat-new-content-btn';
const NEW_CONTENT_VISIBLE_CLASS = 'is-visible';
const NEW_CONTENT_I18N_KEY = 'chat_new_content';
const LOCALES = ['zh-CN', 'en'];

function readLocale(locale) {
    // 本机 CRLF/BOM 检出下 JSON.parse 会把 BOM 当成非法字符
    const raw = fs.readFileSync(path.join(root, `web/i18n/locales/${locale}/index.json`), 'utf8');
    return JSON.parse(raw.replace(/^\uFEFF/, ''));
}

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
        `${scrollSource}; return { isChatNearBottom, scrollToBottom, handleChatScroll, initNewContentHint };`
    )(document);
}

function mountChat({ height = 1200, clientHeight = 400, scrollTop = 200, growWithChildren = false } = {}) {
    document.body.innerHTML = `<div id="chat-messages"></div><button id="${NEW_CONTENT_BTN_ID}"></button>`;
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
        hint: document.getElementById(NEW_CONTENT_BTN_ID),
        setHeight: value => { currentHeight = value; },
    };
}

function isHintVisible(hint) {
    return hint.classList.contains(NEW_CONTENT_VISIBLE_CLASS);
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
        `${extractFunction('getUserMessageTextForDisplay')}\n${extractFunction('addMessage')}; return addMessage;`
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

describe('script_writer 聊天区「下方有新内容」箭头', () => {
    beforeEach(() => {
        document.body.innerHTML = '';
    });

    it('上滑阅读时有新内容到达：亮箭头且视野不动', () => {
        const { chat, hint } = mountChat({ scrollTop: 240 });
        const { isChatNearBottom, scrollToBottom } = createScrollHelpers();
        expect(isHintVisible(hint)).toBe(false);
        const shouldStick = isChatNearBottom();
        scrollToBottom({ shouldStick });
        expect(chat.scrollTop).toBe(240);
        expect(isHintVisible(hint)).toBe(true);
    });

    it('真实 addMessage 链路：上滑时助手新消息同样亮箭头', () => {
        const { chat, hint } = mountChat({ scrollTop: 240, growWithChildren: true });
        const { isChatNearBottom, scrollToBottom } = createScrollHelpers();
        const addMessage = createAddMessage(isChatNearBottom, scrollToBottom);
        addMessage('assistant', 'new content');
        expect(chat.scrollTop).toBe(240);
        expect(isHintVisible(hint)).toBe(true);
    });

    it('流式分片连续到达时箭头持续显示', () => {
        const { hint } = mountChat({ scrollTop: 240 });
        const { scrollToBottom } = createScrollHelpers();
        const STREAM_CHUNK_COUNT = 5;
        for (let i = 0; i < STREAM_CHUNK_COUNT; i++) {
            scrollToBottom({ shouldStick: false });
        }
        expect(isHintVisible(hint)).toBe(true);
    });

    it('原本贴底时新内容到达不亮箭头', () => {
        const { hint } = mountChat({ scrollTop: 750 });
        const { scrollToBottom } = createScrollHelpers();
        scrollToBottom();
        expect(isHintVisible(hint)).toBe(false);
    });

    it('点击箭头强制回到底部并撤掉箭头', () => {
        const { chat, hint } = mountChat({ scrollTop: 240 });
        const { scrollToBottom, initNewContentHint } = createScrollHelpers();
        initNewContentHint();
        scrollToBottom({ shouldStick: false });
        expect(isHintVisible(hint)).toBe(true);
        hint.click();
        expect(chat.scrollTop).toBe(1200);
        expect(isHintVisible(hint)).toBe(false);
    });

    it('用户自行滚回底部后撤掉箭头', () => {
        const { chat, hint } = mountChat({ scrollTop: 240 });
        const { scrollToBottom, initNewContentHint } = createScrollHelpers();
        initNewContentHint();
        scrollToBottom({ shouldStick: false });
        chat.scrollTop = 1200;
        chat.dispatchEvent(new Event('scroll'));
        expect(isHintVisible(hint)).toBe(false);
    });

    it('只是上滑、没有新内容时不亮箭头', () => {
        const { chat, hint } = mountChat({ scrollTop: 240 });
        const { initNewContentHint } = createScrollHelpers();
        initNewContentHint();
        chat.dispatchEvent(new Event('scroll'));
        expect(isHintVisible(hint)).toBe(false);
    });

    it('箭头亮着时仍未贴底的滚动不会误撤', () => {
        const { chat, hint } = mountChat({ scrollTop: 240 });
        const { scrollToBottom, initNewContentHint } = createScrollHelpers();
        initNewContentHint();
        scrollToBottom({ shouldStick: false });
        chat.scrollTop = 100;
        chat.dispatchEvent(new Event('scroll'));
        expect(isHintVisible(hint)).toBe(true);
    });

    it('静态接线：按钮在输入区内、样式与文案齐备、初始化时挂监听', () => {
        const inputSectionAt = html.indexOf('class="input-section"');
        const buttonAt = html.indexOf(`id="${NEW_CONTENT_BTN_ID}"`);
        expect(inputSectionAt).toBeGreaterThan(-1);
        expect(buttonAt).toBeGreaterThan(inputSectionAt);
        expect(buttonAt).toBeLessThan(html.indexOf('class="input-container"'));
        expect(html).toContain(`data-i18n="${NEW_CONTENT_I18N_KEY}:title,aria-label"`);
        expect(css).toContain(`.chat-new-content-btn.${NEW_CONTENT_VISIBLE_CLASS}`);
        expect(css).toMatch(/@keyframes chatNewContentArrowBob\s*\{/);
        expect(css).toMatch(/animation:\s*chatNewContentArrowBob[^;]*infinite/);
        for (const locale of LOCALES) {
            expect(readLocale(locale)[NEW_CONTENT_I18N_KEY]).toBeTruthy();
        }
        expect(source).toMatch(/initNewContentHint\(\);\s+\/\/ 设置发送按钮事件监听器/);
    });
});
