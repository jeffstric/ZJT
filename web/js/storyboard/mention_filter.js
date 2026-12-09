/**
 * @ 提及筛选（分镜助手输入框的提及弹窗、画面/视频提示词的下拉共用）。
 *
 * 触发字符 @ 不写进正文：弹窗打开时的光标位置记为锚点（anchor），之后输入到
 * 光标的文字就是筛选词，列表只保留名称命中筛选词的条目；选中条目时把
 * [anchor, anchor + 筛选词长度) 整体替换成插入文本，筛选词不会残留在正文里。
 * 本模块只做纯文本计算，不碰 DOM。
 */

/** 资产库 tab 关键字搜索的防抖间隔（ms）：边输入边请求会打爆接口 */
export const ASSET_MENTION_SEARCH_DEBOUNCE_MS = 300;

/** 移动光标的按键：弹窗打开时按这些键，光标离开筛选词范围就关闭弹窗 */
export const MENTION_CARET_MOVE_KEYS = new Set([
    'ArrowLeft', 'ArrowRight', 'Home', 'End', 'PageUp', 'PageDown',
]);

/** 全半角、大小写归一：Li / li / ＬＩ 命中同一个名称 */
function normalizeMentionText(text) {
    return String(text == null ? '' : text).normalize('NFKC').toLowerCase();
}

/** 名称是否命中筛选词：子串匹配（「李」命中「李卫国」），大小写/全半角不敏感；空筛选词全部命中 */
export function mentionNameMatches(name, query) {
    const q = normalizeMentionText(query);
    return !q || normalizeMentionText(name).includes(q);
}

/**
 * 按筛选词过滤条目。nameOf 取条目的匹配文本，返回字符串或字符串数组
 * （如首尾帧同时按展示名「图1」和标记名「首帧图」匹配）。
 */
export function filterMentionItems(items, query, nameOf = (item) => (item ? item.name : '')) {
    const q = normalizeMentionText(query);
    const list = Array.isArray(items) ? items : [];
    if (!q) return list.slice();
    return list.filter((item) => {
        const names = nameOf(item);
        return (Array.isArray(names) ? names : [names]).some((name) => normalizeMentionText(name).includes(q));
    });
}

/** 筛选词到此为止的字符：空白结束输入，再输 @ 视为重新触发 */
const MENTION_TERMINATOR_RE = /[\s@＠]/;

/**
 * 读取 @ 之后的筛选词：正文里从锚点（触发时的光标）到当前光标的文字。
 * 返回 { query, end }；返回 null 表示提及已结束、调用方应关闭弹窗：
 * - 光标退回到锚点之前（删掉了触发点之前的内容，或移出了筛选词）；
 * - 筛选词里出现空白 / @。
 */
export function readMentionQuery({ value, caret, anchor } = {}) {
    const text = value == null ? '' : String(value);
    const pos = caret == null || caret === '' ? text.length : Number(caret);
    const from = Number(anchor);
    if (!Number.isFinite(pos) || !Number.isFinite(from)) return null;
    if (pos < from || pos > text.length) return null;
    const query = text.slice(from, pos);
    if (MENTION_TERMINATOR_RE.test(query)) return null;
    return { query, end: pos };
}

/**
 * 把正文 [pos, end) 替换成 @标记，返回 { value, caret }（pos/end 需已校验有效）。
 * 标记后补一个空格方便接着输入；但被替换区间后面紧跟的字符已是空白时不补，
 * 避免「让 @李 和…」选完变成连续两个空格。
 */
export function spliceMention(text, pos, end, token) {
    const body = text == null ? '' : String(text);
    const insert = `@${token == null ? '' : token}`;
    const next = body.charAt(end);
    const head = body.slice(0, pos) + insert + (next && /\s/.test(next) ? '' : ' ');
    return { value: head + body.slice(end), caret: head.length };
}
