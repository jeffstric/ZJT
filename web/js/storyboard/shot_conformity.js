/**
 * 分镜成图「3D 一致性审查」独立前端模块。
 *
 * 后端独立模块 services/shot_conformity 用视觉大模型判断分镜图是否符合 3D 空间与
 * 场景图（人不对、机位视角不对、多出/缺失物品等），结论跟着「生成这张图的任务」走。
 * 本模块负责：取数与写回、分镜卡徽标、3D 预览弹窗里的「审查成图」按钮与结论面板、
 * 图就绪后守望后台自动审查的结果。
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
import state from './state.js';
import * as api from './api.js';
import { t as i18nT, showToast } from './utils.js';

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
const FINAL_VERDICTS = ['pass', 'fail'];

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

function badgeView(sceneId) {
    const entry = entries.get(String(sceneId));
    if (!entry) return null;
    const report = entry.report;
    if (entry.reviewing || (report && report.verdict === 'pending')) {
        return {
            cls: 'running',
            label: i18nT('shot_conformity_badge_reviewing', '3D审查中'),
            title: i18nT('shot_conformity_title_reviewing', '视觉模型正在审查这张分镜图是否符合 3D 空间…'),
        };
    }
    if (!report) return null;
    const limitedNote = report.inputs && report.inputs.has_three_ref === false
        ? i18nT('shot_conformity_no_three_ref_note', '本次审查没有 3D 机位截图，机位与站位的判断把握有限。')
        : '';
    if (isFinalAndStale(report)) {
        return {
            cls: 'running',
            label: i18nT('shot_conformity_badge_stale', '3D已改·待复审'),
            title: i18nT('shot_conformity_title_stale', '审查之后 3D 空间已修改，这条结论可能已过期：请在 3D 预览里重新审查'),
        };
    }
    if (report.verdict === 'fail') {
        const first = (report.issues || [])[0];
        const detail = first ? `${dimensionLabel(first.dimension)}：${first.actual || first.expected || ''}` : '';
        return {
            cls: 'failed',
            label: i18nT('shot_conformity_badge_fail', '不符3D'),
            title: [report.summary, detail, limitedNote].filter(Boolean).join('\n'),
        };
    }
    if (report.verdict === 'pass') {
        return {
            cls: 'ready',
            label: i18nT('shot_conformity_badge_pass', '符合3D'),
            title: [report.summary, limitedNote].filter(Boolean).join('\n'),
        };
    }
    if (report.verdict === 'error') {
        return {
            cls: 'idle',
            label: i18nT('shot_conformity_badge_error', '3D审查失败'),
            title: [i18nT('shot_conformity_title_error', '审查未完成'), report.error].filter(Boolean).join('：'),
        };
    }
    return null;
}

/**
 * 分镜卡状态行的徽标 HTML。可审查（有图 + 有 3D 空间代码）但还没有结论时输出一个
 * 隐藏占位——结论到达后 shot_conformity 直接原位替换它，不需要整卡重绘。
 */
export function shotConformityBadgeHtml(scene) {
    const id = String(scene?.id ?? '');
    if (!id || !scene?.firstFrameUrl || !hasThreeCode(scene)) return '';
    const view = badgeView(id);
    if (!view) {
        return `<span class="status" data-shot-conformity-badge="${window.escapeHtmlAttr(id)}" hidden></span>`;
    }
    return `<span class="status ${view.cls}" data-shot-conformity-badge="${window.escapeHtmlAttr(id)}" `
        + `title="${window.escapeHtmlAttr(view.title)}">${window.escapeHtml(view.label)}</span>`;
}

/** 结论变化后原位替换分镜卡上的徽标元素（没有该元素的卡交给常规重绘）。 */
function repaintBadge(sceneId) {
    if (typeof document === 'undefined') return;
    const id = String(sceneId);
    const html = shotConformityBadgeHtml(findScene(id));
    document.querySelectorAll('[data-shot-conformity-badge]').forEach((node) => {
        if (String(node.getAttribute('data-shot-conformity-badge')) === id) node.outerHTML = html;
    });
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
        : diagHtml('error', i18nT('shot_conformity_verdict_fail', '与 3D 空间不符'), report.summary || '');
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
    if (changed) {
        repaintBadge(sceneId);
        repaintActivePanel(sceneId);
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
    // 页面已渲染过（重新拉取故事板）：原位刷新已有徽标
    if (typeof document !== 'undefined') {
        document.querySelectorAll('[data-shot-conformity-badge]').forEach((node) => {
            repaintBadge(node.getAttribute('data-shot-conformity-badge'));
        });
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
    const id = String(sceneId);
    const entry = entryOf(id, true);
    if (entry.reviewing) return entry.report;
    entry.reviewing = true;
    repaintBadge(id);
    repaintActivePanel(id);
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
        }
        const data = await api.reviewSceneShotConformity(id, { force: true });
        const report = (data && data.report) || null;
        if (report && ['pass', 'fail', 'error'].includes(report.verdict)) {
            entry.reviewing = false;
            applyReport(id, report);
            if (report.verdict === 'pass') {
                showToast(i18nT('shot_conformity_toast_pass', '审查完成：分镜图符合 3D 空间'), 'info');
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
        repaintBadge(id);
        repaintActivePanel(id);
    }
    return entry.report;
}

/** 仅供测试：清空模块内状态。 */
export function resetShotConformityForTests() {
    entries.clear();
    for (const id of Array.from(watchers.keys())) stopWatch(id);
    activePanel = null;
}
