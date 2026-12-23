/**
 * 分镜成图「3D 一致性审查」独立前端模块。
 *
 * 后端独立模块 services/shot_conformity 用视觉大模型判断分镜图是否符合 3D 空间与
 * 场景图（人不对、机位视角不对、多出/缺失物品等），结论跟着「生成这张图的任务」走。
 * 本模块负责：取数与写回、分镜卡徽标（有结论时可点击打开「成图 vs 3D 空间」
 * 对比弹窗）、3D 预览弹窗里的「审查成图」按钮与结论面板、图就绪后守望后台
 * 自动审查的结果。
 *
 * 独立约定（与后端模块同等可整体搬走）：
 * - 不静态依赖 render.js / spatial_3d_preview.js（防循环依赖）：徽标自带
 *   data-shot-conformity-badge 标记，结论变化时本模块直接原位替换该元素，不需要
 *   调用方重绘；面板由挂载方传入容器元素，本模块自己刷新。
 * - 现有代码里的挂点均带 `[shot-conformity]` 注释，删掉即摘除本模块：
 *   render.js（徽标）、spatial_3d_preview.js（按钮 + 面板 + 机位保存后对账）、
 *   polling.js / auto_missing_images.js（图就绪后守望）、bootstrap.js（进页面取
 *   一次全板结论）、api.js（三个接口封装）、i18n 两个语言包（shot_conformity_* 键）。
 */
import state, { isSpatialGenerationAvailable } from './state.js';
import * as api from './api.js';
import { t as i18nT, showToast } from './utils.js';
// icons.js 无任何 import，不构成环：角标/汇总条复用站内同一套 SVG 图标
import { icon } from './icons.js';

// sceneId（字符串）→ { report, reviewing }。与分镜对象的生命周期解耦：页面重新
// 拉取故事板会换一批分镜对象，已取到的结论不能跟着丢。
const entries = new Map();
// sceneId → 正在进行的「守望」（轮询后台自动审查的结果）
const watchers = new Map();
// 当前挂载的结论面板（3D 预览弹窗打开期间有效）
let activePanel = null;

const WATCH_FIRST_DELAY_MS = 800;   // 首次查询前稍等，给服务端派发审查留时间
const WATCH_INTERVAL_MS = 4000;
// 守望上限：后台审查走队列逐个消费，批次尾部排队 + 多图调用可达数分钟
const WATCH_MAX_MS = 300000;
const FINAL_VERDICTS = ['pass', 'flawed', 'fail'];

const DIMENSION_TEXT = {
    actor_identity: ['shot_conformity_dim_actor_identity', '人物身份'],
    actor_position: ['shot_conformity_dim_actor_position', '人物位置与朝向'],
    camera: ['shot_conformity_dim_camera', '机位视角'],
    scene_layout: ['shot_conformity_dim_scene_layout', '布景方位'],
    scene_appearance: ['shot_conformity_dim_scene_appearance', '陈设外观'],
    extra_object: ['shot_conformity_dim_extra_object', '多出的物品'],
    missing_object: ['shot_conformity_dim_missing_object', '缺失的物品'],
    other: ['shot_conformity_dim_other', '其他'],
};

function findScene(sceneId) {
    const id = String(sceneId);
    return (state.scenes || []).find((item) => String(item?.id) === id) || null;
}

function hasThreeCode(scene) {
    return Boolean(scene && String(scene._fullPrompt?.three_scene_code || '').trim());
}

function entryOf(sceneId, create = false) {
    const id = String(sceneId);
    let entry = entries.get(id);
    if (!entry && create) {
        entry = { report: null, reviewing: false };
        entries.set(id, entry);
    }
    return entry || null;
}

function isFinalAndStale(report) {
    return Boolean(report) && FINAL_VERDICTS.includes(report.verdict) && Boolean(report.stale);
}

function dimensionLabel(code) {
    const [key, fallback] = DIMENSION_TEXT[code] || DIMENSION_TEXT.other;
    return i18nT(key, fallback);
}

function confidenceLabel(code) {
    if (code === 'high') return i18nT('shot_conformity_confidence_high', '高');
    if (code === 'low') return i18nT('shot_conformity_confidence_low', '低');
    return i18nT('shot_conformity_confidence_medium', '中');
}

// ==================== 分镜卡徽标 ====================

/**
 * 结论 → 视觉语义（tone + 图标名）。Grid 卡片徽标用文字 + 状态色，时间轴角标用
 * 图标 + 同一套色，两处语义必须一致，所以色与图标只在这里定义一次。
 */
const VERDICT_TONE = {
    reviewing: { tone: 'reviewing', icon: 'loading' },
    stale: { tone: 'stale', icon: 'warning' },
    fail: { tone: 'fail', icon: 'error' },
    flawed: { tone: 'flawed', icon: 'warning' },
    pass: { tone: 'pass', icon: 'success' },
    error: { tone: 'error', icon: 'error' },
};

function badgeView(sceneId) {
    const entry = entries.get(String(sceneId));
    if (!entry) return null;
    const report = entry.report;
    if (entry.reviewing || (report && report.verdict === 'pending')) {
        return {
            cls: 'running',
            ...VERDICT_TONE.reviewing,
            label: i18nT('shot_conformity_badge_reviewing', '3D审查中'),
            title: i18nT('shot_conformity_title_reviewing', '视觉模型正在审查这张分镜图是否符合 3D 空间…'),
        };
    }
    if (!report) return null;
    const limitedNote = report.inputs && report.inputs.has_three_ref === false
        ? i18nT('shot_conformity_no_three_ref_note', '本次审查没有 3D 机位截图，机位与站位的判断把握有限。')
        : '';
    // 有最终结论的徽标可点击：打开「成图 vs 3D 空间」对比弹窗
    const clickHint = i18nT('shot_conformity_badge_click_hint', '点击查看成图与 3D 空间对比');
    if (isFinalAndStale(report)) {
        return {
            cls: 'running',
            ...VERDICT_TONE.stale,
            clickable: true,
            label: i18nT('shot_conformity_badge_stale', '3D已改·待复审'),
            title: [i18nT('shot_conformity_title_stale', '审查之后 3D 空间已修改，这条结论可能已过期：请在 3D 预览里重新审查'), clickHint].filter(Boolean).join('\n'),
        };
    }
    if (report.verdict === 'fail') {
        const first = (report.issues || [])[0];
        const detail = first ? `${dimensionLabel(first.dimension)}：${first.actual || first.expected || ''}` : '';
        return {
            cls: 'failed',
            ...VERDICT_TONE.fail,
            clickable: true,
            label: i18nT('shot_conformity_badge_fail', '不符3D'),
            title: [report.summary, detail, limitedNote, clickHint].filter(Boolean).join('\n'),
        };
    }
    if (report.verdict === 'flawed') {
        const first = (report.issues || [])[0];
        const detail = first ? `${dimensionLabel(first.dimension)}：${first.actual || first.expected || ''}` : '';
        return {
            cls: 'warning',
            ...VERDICT_TONE.flawed,
            clickable: true,
            label: i18nT('shot_conformity_badge_flawed', '有瑕疵'),
            title: [report.summary, detail, limitedNote, clickHint].filter(Boolean).join('\n'),
        };
    }
    if (report.verdict === 'pass') {
        return {
            cls: 'ready',
            ...VERDICT_TONE.pass,
            clickable: true,
            label: i18nT('shot_conformity_badge_pass', '符合3D'),
            title: [report.summary, limitedNote, clickHint].filter(Boolean).join('\n'),
        };
    }
    if (report.verdict === 'error') {
        return {
            cls: 'idle',
            ...VERDICT_TONE.error,
            clickable: true,
            label: i18nT('shot_conformity_badge_error', '3D审查失败'),
            title: [i18nT('shot_conformity_title_error', '审查未完成'), report.error, clickHint].filter(Boolean).join('：'),
        };
    }
    return null;
}

/**
 * 分镜卡状态行的徽标 HTML。可审查（有图 + 有 3D 空间代码）但还没有结论时输出一个
 * 隐藏占位——结论到达后 shot_conformity 直接原位替换它，不需要整卡重绘。
 * 有最终结论时徽标可点击（打开「成图 vs 3D 空间」对比弹窗）。
 */
export function shotConformityBadgeHtml(scene) {
    const id = String(scene?.id ?? '');
    if (!id || !scene?.firstFrameUrl || !hasThreeCode(scene)) return '';
    ensureBadgeClickBinding();
    const view = badgeView(id);
    if (!view) {
        return `<span class="status" data-shot-conformity-badge="${window.escapeHtmlAttr(id)}" hidden></span>`;
    }
    const clickable = view.clickable ? ' clickable' : '';
    return `<span class="status ${view.cls}${clickable}" data-shot-conformity-badge="${window.escapeHtmlAttr(id)}" `
        + `title="${window.escapeHtmlAttr(view.title)}">${window.escapeHtml(view.label)}</span>`;
}

/**
 * 时间轴缩略图右上角的审查角标（Grid 卡片状态行徽标的紧凑版）。
 *
 * 与 Grid 用同一套结论语义（tone / 颜色 / 悬停摘要 / 点击开对比弹窗），只是尺寸
 * 太小放不下文字——时间轴缩略图竖屏时只有 72px 宽，右下已被时长与复制/删除占满，
 * 所以这里只出图标。
 *
 * 元素挂在 .scene-timeline-item 下、.scene-timeline-thumb **外面**（兄弟节点）：
 *  - 缩略图局部刷新（updateSceneThumb）只换 thumb 的 innerHTML，角标不受影响；
 *  - 点角标不会连带切镜（角标不在 [data-scene] 内），不会触发整板重绘。
 */
export function shotConformityTimelineBadgeHtml(scene) {
    const id = String(scene?.id ?? '');
    if (!id || !scene?.firstFrameUrl || !hasThreeCode(scene)) return '';
    ensureBadgeClickBinding();
    const view = badgeView(id);
    if (!view) {
        // 有图可审查但结论还没到：留隐藏占位，结论到达后由 mountOrRepaintBadge 原位替换
        return `<span class="scf-tl-badge" data-shot-conformity-badge="${window.escapeHtmlAttr(id)}" `
            + `data-scf-variant="timeline" hidden></span>`;
    }
    const clickable = view.clickable ? ' clickable' : '';
    return `<button type="button" class="scf-tl-badge tone-${view.tone}${clickable}"`
        + ` data-shot-conformity-badge="${window.escapeHtmlAttr(id)}" data-scf-variant="timeline"`
        + ` title="${window.escapeHtmlAttr(view.title)}" aria-label="${window.escapeHtmlAttr(view.label)}">`
        + `${icon(view.icon, 12)}</button>`;
}

// ==================== 全板审查概览 ====================

/** i18n 模板占位符替换（utils.t 不支持 params，这里自己补一份最小实现）。 */
function tpl(text, params) {
    return String(text || '').replace(/\{\{?(\w+)\}?}/g, (match, key) => (
        params && params[key] !== undefined ? String(params[key]) : match
    ));
}

/**
 * 全板审查进度与各结论计数。
 * eligible = 有首帧图 + 有 3D 空间代码的镜（只有这些镜会被后台审查）；
 * reviewed = 其中已经出结论的镜；其余结论计数互斥，加起来等于 reviewed。
 */
export function shotConformitySummary() {
    const scenes = Array.isArray(state.scenes) ? state.scenes : [];
    const counts = { pass: 0, flawed: 0, fail: 0, pending: 0, error: 0, stale: 0 };
    let eligible = 0;
    let reviewed = 0;
    for (const scene of scenes) {
        if (!scene || !scene.firstFrameUrl || !hasThreeCode(scene)) continue;
        eligible += 1;
        const entry = entries.get(String(scene.id));
        const report = entry ? entry.report : null;
        // 与 badgeView 的优先级一致：手动复审进行中一律算「审查中」
        if (entry && entry.reviewing) {
            reviewed += 1;
            counts.pending += 1;
            continue;
        }
        if (!report) continue;
        reviewed += 1;
        // 过期的最终结论单独计（不再计入 pass/flawed/fail），各计数互斥
        if (isFinalAndStale(report)) {
            counts.stale += 1;
            continue;
        }
        if (report.verdict === 'pending') counts.pending += 1;
        else if (report.verdict === 'pass') counts.pass += 1;
        else if (report.verdict === 'flawed') counts.flawed += 1;
        else if (report.verdict === 'fail') counts.fail += 1;
        else if (report.verdict === 'error') counts.error += 1;
    }
    return { eligible, reviewed, ...counts };
}

/**
 * 时间轴/Grid 头部的审查汇总条。板里没有可审查的镜时不出（不占位置）。
 * 结论计数只用图标 + 数字，文字含义放在 title 里。
 */
export function shotConformitySummaryHtml() {
    const s = shotConformitySummary();
    if (!s.eligible) return '';
    const reviewedText = tpl(
        i18nT('shot_conformity_summary_reviewed', '已审 {done}/{total}'),
        { done: s.reviewed, total: s.eligible },
    );
    const chips = [
        { tone: 'pass', icon: 'success', count: s.pass, label: i18nT('shot_conformity_badge_pass', '符合3D') },
        { tone: 'flawed', icon: 'warning', count: s.flawed, label: i18nT('shot_conformity_badge_flawed', '有瑕疵') },
        { tone: 'fail', icon: 'error', count: s.fail, label: i18nT('shot_conformity_badge_fail', '不符3D') },
        { tone: 'reviewing', icon: 'loading', count: s.pending, label: i18nT('shot_conformity_badge_reviewing', '3D审查中') },
        { tone: 'stale', icon: 'warning', count: s.stale, label: i18nT('shot_conformity_badge_stale', '3D已改·待复审') },
        { tone: 'error', icon: 'error', count: s.error, label: i18nT('shot_conformity_badge_error', '3D审查失败') },
    ].filter((chip) => chip.count > 0);
    const detail = [
        // 占位符 {done}/{total} 必须经 tpl 替换（与上方 reviewedText 同口径），
        // 否则悬浮提示会直接显示 "{done} / {total}" 原文
        tpl(
            i18nT('shot_conformity_summary_detail', '已审 {done} / {total} 个可审查分镜'),
            { done: s.reviewed, total: s.eligible },
        ),
        ...chips.map((chip) => `${chip.label} ${chip.count}`),
    ].join(' · ');
    return `<span class="scf-summary" data-shot-conformity-summary title="${window.escapeHtmlAttr(detail)}">`
        + `<span class="scf-summary-label">${window.escapeHtml(i18nT('shot_conformity_summary_label', '3D审查'))}</span>`
        + `<span class="scf-summary-count">${window.escapeHtml(reviewedText)}</span>`
        + chips.map((chip) => `<span class="scf-summary-item tone-${chip.tone}">${icon(chip.icon, 11)}`
            + `<b>${chip.count}</b></span>`).join('')
        + `</span>`;
}

// ==================== 「成图 vs 3D 空间」对比弹窗 ====================
//
// 分镜卡徽标（不符3D/有瑕疵/符合3D/审查失败）点击打开：左右对比分镜成图与 3D 机位
// 截图，下方展示审查结论与生成输入（生成时刻的完整提示词 + 实际传入的参考图，
// 序号与提示词图例对应）。数据来自审查只读接口 + 生成输入只读接口，不调模型。
//
// 弹窗由本模块自管理（插入 body、自绑事件、关闭时整体摘除），不依赖 render.js /
// spatial_3d_preview.js——「在 3D 预览中打开」按钮用动态 import（与本模块既有
// 手法一致，防循环依赖）。

let activeDialog = null;       // { overlay, sceneId } 弹窗打开期间有效
let badgeClicksBound = false;

/** document 级事件委托：徽标由本模块原位重绘（mountOrRepaintBadge），委托不依赖元素生命周期。 */
function ensureBadgeClickBinding() {
    if (badgeClicksBound || typeof document === 'undefined') return;
    badgeClicksBound = true;
    document.addEventListener('click', (event) => {
        const badge = event.target.closest?.('[data-shot-conformity-badge]');
        if (!badge || !badge.classList.contains('clickable')) return;
        openShotConformityDialog(badge.getAttribute('data-shot-conformity-badge'));
    });
}

function closeShotConformityDialog() {
    if (!activeDialog) return;
    const { overlay } = activeDialog;
    activeDialog = null;
    overlay.remove();
}

function dialogShellHtml() {
    return `
        <div class="scf-dialog-overlay">
            <div class="scf-dialog" role="dialog" aria-modal="true"
                aria-label="${window.escapeHtmlAttr(i18nT('shot_conformity_dialog_title', '成图 vs 3D 空间对比'))}">
                <header class="scf-dialog-header">
                    <div class="scf-dialog-title">
                        ${window.escapeHtml(i18nT('shot_conformity_dialog_title', '成图 vs 3D 空间对比'))}
                        <span class="scf-dialog-scene" data-scf-dialog-scene></span>
                    </div>
                    <button type="button" class="btn-ghost scf-open3d-btn" data-scf-dialog-open3d hidden>
                        ${window.escapeHtml(i18nT('shot_conformity_dialog_open_3d', '在 3D 预览中打开'))}
                    </button>
                    <button type="button" class="spatial3d-close" data-scf-dialog-close
                        aria-label="${window.escapeHtmlAttr(i18nT('shot_conformity_dialog_close', '关闭'))}">×</button>
                </header>
                <div class="scf-dialog-body" data-scf-dialog-body>
                    <p class="spatial3d-chain-note">${window.escapeHtml(i18nT('shot_conformity_dialog_loading', '正在加载…'))}</p>
                </div>
            </div>
        </div>`;
}

function compareSideHtml(labelText, url, emptyText) {
    const caption = `<figcaption>${window.escapeHtml(labelText)}</figcaption>`;
    if (!url) {
        return `<figure class="scf-compare-side">${caption}`
            + `<div class="scf-compare-empty">${window.escapeHtml(emptyText)}</div></figure>`;
    }
    return `<figure class="scf-compare-side">${caption}`
        + `<a href="${window.escapeHtmlAttr(url)}" target="_blank" rel="noopener noreferrer">`
        + `<img src="${window.escapeHtmlAttr(url)}" alt="${window.escapeHtmlAttr(labelText)}" loading="lazy"></a>`
        + `</figure>`;
}

function refGridHtml(refs) {
    const labelTpl = i18nT('shot_conformity_dialog_ref_img', '图{n}');
    return `<div class="scf-ref-grid">` + refs.map((url, index) =>
        `<figure class="scf-ref-item">`
        + `<a href="${window.escapeHtmlAttr(url)}" target="_blank" rel="noopener noreferrer">`
        + `<img src="${window.escapeHtmlAttr(url)}" alt="" loading="lazy"></a>`
        + `<figcaption>${window.escapeHtml(labelTpl.replace('{n}', String(index + 1)))}</figcaption>`
        + `</figure>`
    ).join('') + `</div>`;
}

function generationSectionHtml(gen) {
    const title = `<h4>${window.escapeHtml(i18nT('shot_conformity_dialog_section_inputs', '生成输入'))}</h4>`;
    if (!gen) return '';
    if (gen.source !== 'generated') {
        return title + noteHtml(i18nT('shot_conformity_dialog_source_uploaded',
            '本图为上传图，没有生成任务记录（无提示词与参考图存档）'));
    }
    const meta = [
        gen.task_label,
        gen.mode,
        gen.ratio,
        gen.image_size,
        gen.created_at,
    ].filter(Boolean).join(' · ');
    const promptBlock = gen.prompt
        ? `<details open class="scf-details"><summary>${window.escapeHtml(i18nT('shot_conformity_dialog_prompt_label', '提示词（生成时刻完整版）'))}</summary>`
            + `<pre class="scf-prompt">${window.escapeHtml(gen.prompt)}</pre></details>`
        : '';
    const refsBlock = (gen.ref_images || []).length
        ? `<details open class="scf-details"><summary>${window.escapeHtml(i18nT('shot_conformity_dialog_refs_label', '输入参考图（序号对应提示词里的图号）'))}</summary>`
            + refGridHtml(gen.ref_images) + `</details>`
        : '';
    return title
        + (meta ? `<p class="scf-gen-meta">${window.escapeHtml(meta)}</p>` : '')
        + promptBlock + refsBlock;
}

function infoDetailsHtml(data) {
    const rows = [
        [i18nT('shot_conformity_dialog_info_perspective', '景别'), data.perspective],
        [i18nT('shot_conformity_dialog_info_characters', '在场角色'), data.character_desc],
        [i18nT('shot_conformity_dialog_info_desc', '画面描述'), data.scene_desc],
        [i18nT('shot_conformity_dialog_info_directive', '构图指令（文字事实）'), data.composition_directive],
    ].filter(([, text]) => String(text || '').trim());
    if (!rows.length) return '';
    return `<details class="scf-details"><summary>${window.escapeHtml(i18nT('shot_conformity_dialog_info_details', '本镜信息与文字事实'))}</summary>`
        + `<dl class="scf-info-list">` + rows.map(([label, text]) =>
            `<div class="scf-info-row"><dt>${window.escapeHtml(label)}</dt><dd>${window.escapeHtml(String(text))}</dd></div>`
        ).join('') + `</dl></details>`;
}

/** 组装弹窗正文（纯函数，全部文本/属性经 escape；样式复用 3D 预览既有类）。 */
export function buildDialogBodyHtml({ sceneTitle, report, reviewing, inputs, inputsError }) {
    const sceneName = sceneTitle
        ? `<span class="scf-dialog-scene-name">${window.escapeHtml(sceneTitle)}</span>` : '';
    const compare = `<section class="scf-compare-row">`
        + compareSideHtml(i18nT('shot_conformity_dialog_shot', '分镜成图'),
            (inputs && inputs.shot_url) || '',
            i18nT('shot_conformity_dialog_no_image', '这张镜当前没有分镜图'))
        + compareSideHtml(i18nT('shot_conformity_dialog_three_ref', '3D 机位截图（灰盒布局图；彩色人偶=人物）'),
            (inputs && inputs.three_ref_url) || '',
            i18nT('shot_conformity_dialog_no_three_ref', '本镜没有 3D 机位截图（生成与审查时也未提供）'))
        + `</section>`;
    // 鸟瞰位的图有两种：绑定 GLB 的场景是生图时注入的「3D 场景平面图」，其余是前端鸟瞰图
    const topViewCaption = inputs && inputs.top_view_kind === 'plan'
        ? i18nT('shot_conformity_dialog_plan', '3D 场景平面图（生图时的参考图；蓝点=本镜机位，扇形=本镜拍摄范围，上方=画面深处）')
        : i18nT('shot_conformity_dialog_top_view', '俯视鸟瞰（绿色标记=本镜机位的位置与朝向）');
    const topView = inputs && inputs.top_view_url
        ? `<figure class="scf-topview"><figcaption>${window.escapeHtml(topViewCaption)}</figcaption>`
            + `<img src="${window.escapeHtmlAttr(inputs.top_view_url)}" alt="" loading="lazy"></figure>`
        : '';
    // 宽幅环境图复用顶视图 figure 展示通道，不新增样式或交互组件。
    const wideCaption = i18nT('shot_conformity_dialog_wide_scene', '场景宽幅环境图（只参考陈设、材质与色调，不代表本镜视角）');
    const wideScene = inputs && inputs.wide_scene_url
        ? `<figure class="scf-topview"><figcaption>${window.escapeHtml(wideCaption)}</figcaption>`
            + `<img src="${window.escapeHtmlAttr(inputs.wide_scene_url)}" alt="" loading="lazy"></figure>`
        : '';
    const reportSection = (report || reviewing)
        ? `<section class="scf-dialog-section">${buildPanelHtml({ hasImage: true, report, reviewing })}</section>`
        : '';
    const inputsSection = inputsError
        ? `<section class="scf-dialog-section">${diagHtml('warning',
            i18nT('shot_conformity_label_hint', '提示'), inputsError)}</section>`
        : `<section class="scf-dialog-section">${generationSectionHtml(inputs && inputs.generation)}`
            + infoDetailsHtml(inputs || {}) + `</section>`;
    return sceneName + compare + topView + wideScene + reportSection + inputsSection;
}

/** 打开对比弹窗：先出骨架立即返回，两组只读数据并行到位后原地渲染。 */
export function openShotConformityDialog(sceneId) {
    const id = String(sceneId);
    if (typeof document === 'undefined') return;
    if (activeDialog) closeShotConformityDialog();
    const overlay = document.createElement('div');
    overlay.innerHTML = dialogShellHtml();
    const root = overlay.firstElementChild;
    document.body.appendChild(root);
    activeDialog = { overlay: root, sceneId: id };

    const sceneTitle = findScene(id)?.title || '';
    const sceneNameEl = root.querySelector('[data-scf-dialog-scene]');
    if (sceneNameEl && sceneTitle) sceneNameEl.textContent = sceneTitle;
    const entry = entryOf(id);
    const report = entry ? entry.report : null;
    const reviewing = Boolean(entry && entry.reviewing);

    root.querySelector('[data-scf-dialog-close]').addEventListener('click', closeShotConformityDialog);
    root.addEventListener('click', (event) => {
        // 点遮罩空白处关闭（点在弹窗内容上不关）
        if (event.target === root) closeShotConformityDialog();
    });
    _bindDialogEscape(root);
    const open3dBtn = root.querySelector('[data-scf-dialog-open3d]');
    open3dBtn.hidden = !findScene(id)?.firstFrameUrl;
    open3dBtn.addEventListener('click', async () => {
        closeShotConformityDialog();
        // 动态 import：spatial_3d_preview 静态引入本模块会成环（防循环依赖）
        const { openSpatial3dPreview } = await import('./spatial_3d_preview.js');
        openSpatial3dPreview(parseInt(id, 10));
    });

    const bodyEl = root.querySelector('[data-scf-dialog-body]');
    const render = (inputs, inputsError) => {
        if (!activeDialog || activeDialog.sceneId !== id) return;   // 已关闭/已切镜
        bodyEl.innerHTML = buildDialogBodyHtml({ sceneTitle, report, reviewing, inputs, inputsError });
    };
    render(null, null);
    api.getSceneGenerationInputs(id).then((payload) => {
        render(payload && payload.eligible !== false ? payload : null, null);
    }).catch((error) => {
        render(null, error?.message || i18nT('shot_conformity_dialog_load_failed', '生成输入加载失败'));
    });
}

/** Escape 关闭弹窗（弹窗生命周期内有效，关闭时摘除）。 */
function _bindDialogEscape(root) {
    const onKey = (event) => {
        if (!activeDialog || activeDialog.overlay !== root) return;
        if (event.key === 'Escape') {
            event.stopPropagation();
            closeShotConformityDialog();
        }
    };
    document.addEventListener('keydown', onKey, true);
    const observer = new MutationObserver(() => {
        if (!root.isConnected) {
            observer.disconnect();
            document.removeEventListener('keydown', onKey, true);
            if (activeDialog && activeDialog.overlay === root) activeDialog = null;
        }
    });
    observer.observe(document.body, { childList: true });
}

/**
 * 确保该镜的角标节点**存在**并刷新。
 * 同一镜可能在两处出现（Grid 卡片状态行 + 时间轴角标），按元素上的
 * data-scf-variant 分派各自的渲染函数，两个视图一起刷新。
 *
 * 背景（2026-12-07 真机反馈「分镜右上角 3D 审查角标必须刷新页面才显示」）：
 * 1. 分镜图首次生成前 `scene.firstFrameUrl` 为空，`shotConformityTimelineBadgeHtml`
 *    直接 `return ''` → 时间轴上**根本没有角标节点**；
 * 2. 图就绪后 polling.js `finishScenePolling` → `applySceneUpdate` → `updateSceneThumb`
 *    对时间轴只换 `.scene-timeline-thumb` 的 innerHTML（角标是它的**兄弟节点**，
 *    见 shotConformityTimelineBadgeHtml 注释），节点依然不存在；
 * 3. `watchShotConformity` 轮询到结论 → `applyReport` → 原 repaintBadge →
 *    `querySelectorAll('[data-shot-conformity-badge]')` 找不到该镜节点 → 什么都不做；
 * 4. 刷新页面时 `loadShotConformityMap` 先把结论灌进 entries 再整板 render，
 *    `badgeView` 有值 → 角标才出现。
 *
 * 本函数在原 repaintBadge 基础上补「节点缺失就按挂载点插入」，让守望轮询自愈。
 * 挂载点用 DOM 属性契约定位（不 import render.js，保持本模块的独立约定）：
 * - 时间轴：`.scene-timeline-item[data-scene-item]` → 插到 `.scene-timeline-thumb` 之后；
 * - Grid：`.storyboard-card[data-scene]` → 追加到 `.card-status` 末尾。
 */
function mountOrRepaintBadge(sceneId) {
    if (typeof document === 'undefined') return;
    const id = String(sceneId);
    const scene = findScene(id);
    let found = false;
    document.querySelectorAll('[data-shot-conformity-badge]').forEach((node) => {
        if (String(node.getAttribute('data-shot-conformity-badge')) !== id) return;
        found = true;
        const html = node.getAttribute('data-scf-variant') === 'timeline'
            ? shotConformityTimelineBadgeHtml(scene)
            : shotConformityBadgeHtml(scene);
        node.outerHTML = html;
    });
    if (found) return;
    // 节点缺失：按挂载点补建。html 为空（无图 / 无 3D 代码）时不插。
    const timelineItem = document.querySelector(`.scene-timeline-item[data-scene-item="${id}"]`);
    if (timelineItem) {
        const html = shotConformityTimelineBadgeHtml(scene);
        const thumb = timelineItem.querySelector('.scene-timeline-thumb');
        if (html && thumb) thumb.insertAdjacentHTML('afterend', html);
    }
    const cardStatus = document.querySelector(`.storyboard-card[data-scene="${id}"] .card-status`);
    if (cardStatus) {
        const html = shotConformityBadgeHtml(scene);
        if (html) cardStatus.insertAdjacentHTML('beforeend', html);
    }
}

/**
 * 对外挂点：图刚就绪时先把角标节点补建出来（结论未到就是隐藏占位）。
 *
 * 与 `watchShotConformity` 分工：守望负责轮询后台结论并原位替换；本函数负责
 * 「节点先存在」——否则首帧就绪那一刻 DOM 里没有角标元素，结论到达时无处可替换。
 * 无图 / 无 3D 代码时内部 html 函数返回空串，不会插入任何节点，调用方无需预检。
 */
export function mountShotConformityBadge(sceneId) {
    mountOrRepaintBadge(sceneId);
}

/** 结论变化后原位刷新头部汇总条（不在当前视图时找不到元素，自动跳过）。 */
function repaintSummary() {
    if (typeof document === 'undefined') return;
    const node = document.querySelector('[data-shot-conformity-summary]');
    if (!node) return;
    node.outerHTML = shotConformitySummaryHtml();
}

// ==================== 3D 预览弹窗里的结论面板 ====================

function noteHtml(text) {
    return `<p class="spatial3d-chain-note">${window.escapeHtml(text)}</p>`;
}

function diagHtml(severity, head, body) {
    return `<li class="spatial3d-diag severity-${severity}"><b>${window.escapeHtml(head)}</b> `
        + `${window.escapeHtml(body)}</li>`;
}

/** 结论面板内容（纯函数，全部文本经 escapeHtml；样式复用 3D 预览弹窗既有类）。 */
export function buildPanelHtml({ hasImage, report, reviewing }) {
    const header = `<h4>${window.escapeHtml(i18nT('shot_conformity_panel_title', '成图一致性审查（3D 空间）'))}</h4>`;
    if (!hasImage) {
        return header + noteHtml(i18nT('shot_conformity_panel_no_image', '生成或选中一张分镜图后，可以审查它是否符合 3D 空间。'));
    }
    if (reviewing || (report && report.verdict === 'pending')) {
        return header + noteHtml(i18nT('shot_conformity_panel_reviewing', '视觉模型正在审查（多图对比，通常需要 30 秒到 2 分钟）…'));
    }
    if (!report) {
        return header + noteHtml(i18nT('shot_conformity_panel_empty', '尚未审查。审查会调用视觉模型，对照 3D 机位截图、场景图与角色参考图，判断这张分镜图里的人物、机位视角和场景是否符合 3D 空间。'));
    }
    if (report.verdict === 'error') {
        return header + diagHtml('warning', i18nT('shot_conformity_label_hint', '提示'),
            `${i18nT('shot_conformity_title_error', '审查未完成')}：${report.error || ''}`);
    }

    const hint = i18nT('shot_conformity_label_hint', '提示');
    const items = [];
    if (isFinalAndStale(report)) {
        items.push(diagHtml('warning', hint, i18nT('shot_conformity_title_stale', '审查之后 3D 空间已修改，这条结论可能已过期：请重新审查')));
    }
    if (report.inputs && report.inputs.has_three_ref === false) {
        items.push(diagHtml('warning', hint, i18nT('shot_conformity_no_three_ref_note', '本次审查没有 3D 机位截图，机位与站位的判断把握有限。')));
    }
    for (const issue of report.issues || []) {
        const major = issue.severity === 'major';
        const head = `${major ? i18nT('shot_conformity_severity_major', '明显不符') : i18nT('shot_conformity_severity_minor', '轻微偏差')}`
            + `·${dimensionLabel(issue.dimension)}`;
        const body = [
            issue.expected ? `${i18nT('shot_conformity_issue_expected', '应为')}：${issue.expected}` : '',
            issue.actual ? `${i18nT('shot_conformity_issue_actual', '成图')}：${issue.actual}` : '',
            issue.evidence ? `${i18nT('shot_conformity_issue_evidence', '依据')}：${issue.evidence}` : '',
        ].filter(Boolean).join('；');
        items.push(diagHtml(major ? 'error' : 'warning', head, body));
    }

    const verdictHtml = report.verdict === 'pass'
        ? `<div class="spatial3d-ok">✓ ${window.escapeHtml(i18nT('shot_conformity_verdict_pass', '符合 3D 空间'))}</div>`
        : (report.verdict === 'flawed'
            ? diagHtml('warning', i18nT('shot_conformity_verdict_flawed', '基本符合 3D 空间，但有瑕疵'), report.summary || '')
            : diagHtml('error', i18nT('shot_conformity_verdict_fail', '与 3D 空间不符'), report.summary || ''));
    const observations = report.observations || {};
    const meta = [
        `${i18nT('shot_conformity_confidence', '把握')}：${confidenceLabel(report.confidence)}`,
        report.model || '',
        report.checked_at || '',
    ].filter(Boolean).join(' · ');
    return header
        + verdictHtml
        + (items.length ? `<ul class="spatial3d-diag-list">${items.join('')}</ul>` : '')
        + (observations.shot_image ? noteHtml(`${i18nT('shot_conformity_observed_shot', '成图里看到')}：${observations.shot_image}`) : '')
        + (observations.three_ref ? noteHtml(`${i18nT('shot_conformity_observed_three', '3D 截图里看到')}：${observations.three_ref}`) : '')
        + noteHtml(meta);
}

/** 把当前结论渲染进面板容器，并同步「审查成图」按钮的可见/可用状态。 */
export function renderShotConformityPanel(panelEl, btnEl, preview) {
    if (!panelEl) return;
    const id = String(preview?.scene_id ?? '');
    const scene = findScene(id);
    if (!id || !hasThreeCode(scene)) {
        panelEl.hidden = true;
        panelEl.innerHTML = '';
        if (btnEl) btnEl.hidden = true;
        return;
    }
    const hasImage = Boolean(scene.firstFrameUrl);
    const entry = entryOf(id);
    const reviewing = Boolean(entry && entry.reviewing);
    const report = entry ? entry.report : null;
    panelEl.hidden = false;
    panelEl.setAttribute('data-scf-scene', id);
    panelEl.innerHTML = buildPanelHtml({ hasImage, report, reviewing });
    if (btnEl) {
        btnEl.hidden = !hasImage;
        btnEl.disabled = !hasImage || reviewing;
        btnEl.textContent = reviewing
            ? i18nT('shot_conformity_btn_reviewing', '审查中…')
            : (report ? i18nT('shot_conformity_btn_retry', '重新审查') : i18nT('shot_conformity_btn_review', '审查成图'));
        btnEl.title = i18nT('shot_conformity_btn_title', '调用视觉模型，对照 3D 空间与场景图检查这张分镜图（人是否对、机位视角是否对、场景是否对）');
    }
}

function repaintActivePanel(sceneId) {
    const id = String(sceneId);
    if (!activePanel || activePanel.sceneId !== id) return;
    if (!activePanel.panelEl.isConnected) {
        activePanel = null;       // 弹窗已关闭
        return;
    }
    renderShotConformityPanel(activePanel.panelEl, activePanel.btnEl, { scene_id: id });
}

// ==================== 写回与对账 ====================

function applyReport(sceneId, report) {
    const entry = entryOf(sceneId, true);
    const changed = JSON.stringify(entry.report) !== JSON.stringify(report || null);
    entry.report = report || null;
    // 角标每次都走 mountOrRepaintBadge（不受 changed 门控）：角标节点可能因
    // 「图刚就绪但整板还没重渲」而缺失，此时结论没变也需要补建节点。
    mountOrRepaintBadge(sceneId);
    if (changed) {
        repaintActivePanel(sceneId);
        repaintSummary();
    }
    return changed;
}

/** 只读对账：向服务端取某镜最新结论（如机位保存后确认是否过期），不调模型。 */
export function syncShotConformity(sceneId) {
    const id = String(sceneId);
    api.getSceneShotConformity(id).then((payload) => {
        if (!payload || payload.eligible === false) return;
        const entry = entryOf(id);
        if (entry && entry.reviewing) return;      // 手动审查进行中，以它的结果为准
        applyReport(id, payload.report || null);
    }).catch(() => { /* 对账失败不打扰用户 */ });
    return undefined;
}

/** 进页面（或重新拉取故事板）时取一次全板结论；审查中的镜接着守望。失败静默。 */
export async function loadShotConformityMap(storyboardId) {
    if (!storyboardId) return;
    let data = null;
    try {
        data = await api.getStoryboardShotConformity(storyboardId);
    } catch (error) {
        console.warn('[shot-conformity] 取全板审查结论失败:', error);
        return;
    }
    const items = (data && data.items) || {};
    const pendingIds = [];
    for (const [id, item] of Object.entries(items)) {
        const report = (item && item.report) || null;
        if (!report) continue;                     // 未审查：不建条目（不出徽标）
        entryOf(id, true).report = report;
        if (report.verdict === 'pending') pendingIds.push(id);
    }
    pendingIds.forEach((id) => watchShotConformity(id));
    // 页面已渲染过（重新拉取故事板）：原位刷新已有徽标；节点缺失的按挂载点补建
    if (typeof document !== 'undefined') {
        const ids = new Set(Object.keys(items));
        document.querySelectorAll('[data-shot-conformity-badge]').forEach((node) => {
            ids.add(String(node.getAttribute('data-shot-conformity-badge')));
        });
        ids.forEach((id) => mountOrRepaintBadge(id));
        repaintSummary();
    }
}

function stopWatch(sceneId) {
    const id = String(sceneId);
    const watch = watchers.get(id);
    if (watch) clearTimeout(watch.timer);
    watchers.delete(id);
}

/**
 * 守望后台自动审查：图刚就绪时服务端在后台审查，这里每 4 秒问一次，拿到最终结论
 * （或失败/中断、超时）即停。重复调用只保留最后一次。
 */
export function watchShotConformity(sceneId) {
    const id = String(sceneId);
    const previous = watchers.get(id);
    if (previous) clearTimeout(previous.timer);
    const startedAt = Date.now();
    const watch = { timer: 0, startedAt };
    watchers.set(id, watch);

    const tick = async () => {
        let payload = null;
        try {
            payload = await api.getSceneShotConformity(id);
        } catch (error) {
            payload = null;
        }
        if (watchers.get(id) !== watch) return;    // 已被新的守望取代
        if (payload && (payload.eligible === false || payload.reason)) {
            stopWatch(id);                         // 不可审查 / 审查中断：不再等
            return;
        }
        const report = (payload && payload.report) || null;
        applyReport(id, report);
        if (report && report.verdict !== 'pending') {
            stopWatch(id);
            return;
        }
        if (Date.now() - startedAt >= WATCH_MAX_MS) {
            stopWatch(id);
            return;
        }
        watch.timer = setTimeout(tick, WATCH_INTERVAL_MS);
    };
    watch.timer = setTimeout(tick, WATCH_FIRST_DELAY_MS);
}

/** 挂载面板：立即按已知结论渲染，再向服务端对一次账（3D 是否在审查后被改过）。 */
export function mountShotConformityPanel(panelEl, btnEl, preview) {
    const id = String(preview?.scene_id ?? '');
    activePanel = panelEl ? { panelEl, btnEl, sceneId: id } : null;
    renderShotConformityPanel(panelEl, btnEl, preview);
    if (!id || !findScene(id)?.firstFrameUrl) return;
    api.getSceneShotConformity(id).then((payload) => {
        if (!activePanel || activePanel.sceneId !== id) return;     // 已切到别的镜
        if (!payload || payload.eligible === false) return;
        const entry = entryOf(id);
        if (!(entry && entry.reviewing)) applyReport(id, payload.report || null);
        if (payload.report && payload.report.verdict === 'pending') watchShotConformity(id);
    }).catch(() => { /* 对账失败不打扰用户 */ });
}

/**
 * 手动审查：重拍本镜 3D 机位截图（让审查对照的是当前 3D 空间）→ 调审查接口 → 写回。
 * 接口等待超时（后台仍在审查）时转为守望。任何失败只提示，不影响分镜图。
 */
export async function reviewShotConformity(sceneId) {
    // 主动审查是商业操作：能力位关闭时提示并跳过（后端同口径 403）。
    if (!isSpatialGenerationAvailable()) {
        showToast(i18nT('msg_spatial_capability_unavailable', '3D 空间生成能力不可用（商业版功能）'), 'error');
        return null;
    }
    const id = String(sceneId);
    const entry = entryOf(id, true);
    if (entry.reviewing) return entry.report;
    entry.reviewing = true;
    mountOrRepaintBadge(id);
    repaintActivePanel(id);
    repaintSummary();
    try {
        const scene = findScene(id);
        if (hasThreeCode(scene)) {
            try {
                // 动态 import：three_shot_capture 依赖 spatial_3d_preview，静态引入会成环
                const { ensureThreeShotRefImage } = await import('./three_shot_capture.js');
                await ensureThreeShotRefImage(scene, { refresh: true });
            } catch (error) {
                console.warn('[shot-conformity] 3D 截图重拍失败，沿用已有截图:', error);
            }
            // 俯视鸟瞰同样保鲜：审查输入里的鸟瞰取自落库的 shot_top_view_image，修复前
            // 按旧链路渲出的鸟瞰缺房间（无 capture_ver），不在这里 ensure 就一直沿用。
            // ensureShotTopViewUrl 自带保鲜判定（ver 现行且机位一致才复用），不会每次审查都重渲
            try {
                const { ensureShotTopViewUrl } = await import('./three_topview_capture.js');
                await ensureShotTopViewUrl(id);
            } catch (error) {
                console.warn('[shot-conformity] 本镜鸟瞰保鲜失败，沿用已有鸟瞰:', error);
            }
        }
        const data = await api.reviewSceneShotConformity(id, { force: true });
        const report = (data && data.report) || null;
        if (report && ['pass', 'flawed', 'fail', 'error'].includes(report.verdict)) {
            entry.reviewing = false;
            applyReport(id, report);
            if (report.verdict === 'pass') {
                showToast(i18nT('shot_conformity_toast_pass', '审查完成：分镜图符合 3D 空间'), 'info');
            } else if (report.verdict === 'flawed') {
                showToast(i18nT('shot_conformity_toast_flawed', '审查完成：分镜图基本符合 3D 空间，但有轻微瑕疵或存疑项'), 'info');
            } else if (report.verdict === 'fail') {
                showToast(i18nT('shot_conformity_toast_fail', '审查完成：分镜图与 3D 空间不符，详见 3D 预览的结论面板'), 'info');
            } else {
                showToast(`${i18nT('shot_conformity_title_error', '审查未完成')}：${report.error || ''}`, 'error');
            }
            return report;
        }
        if (report && report.status === 'skipped') {
            entry.reviewing = false;
            showToast(i18nT('shot_conformity_toast_skipped', '这张图当前无法审查（没有 3D 空间代码、图片未就绪、审查已关闭或并发审查已满）'), 'info');
            return null;
        }
        watchShotConformity(id);                   // 接口等待超时：后台仍在审查
    } catch (error) {
        showToast(error?.message || i18nT('shot_conformity_title_error', '审查未完成'), 'error');
    } finally {
        entry.reviewing = false;
        mountOrRepaintBadge(id);
        repaintActivePanel(id);
        repaintSummary();
    }
    return entry.report;
}

/** 仅供测试：清空模块内状态。 */
export function resetShotConformityForTests() {
    entries.clear();
    for (const id of Array.from(watchers.keys())) stopWatch(id);
    activePanel = null;
    closeShotConformityDialog();
}
