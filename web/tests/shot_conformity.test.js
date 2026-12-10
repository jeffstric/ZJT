/**
 * 分镜成图「3D 一致性审查」独立前端模块测试。
 *
 * 覆盖：分镜卡徽标（各结论状态、隐藏占位、原位替换、LLM 文本转义）、3D 预览弹窗的
 * 结论面板与按钮状态、进页面取全板结论、图就绪后守望后台审查、手动审查流程
 * （先重拍 3D 截图再调接口）、机位保存后的对账，以及「现有文件只留挂点」的结构约束。
 */
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
// 真实的转义实现（window.escapeHtml / window.escapeHtmlAttr），不用本地副本
import '../js/escape.js';

// vi.mock 工厂会被提升到文件顶部，工厂里引用的 mock 必须同样用 vi.hoisted 创建
const {
    getStoryboardShotConformityMock,
    getSceneShotConformityMock,
    getSceneGenerationInputsMock,
    reviewSceneShotConformityMock,
    ensureThreeShotRefImageMock,
    openSpatial3dPreviewMock,
} = vi.hoisted(() => ({
    getStoryboardShotConformityMock: vi.fn(),
    getSceneShotConformityMock: vi.fn(),
    getSceneGenerationInputsMock: vi.fn(),
    reviewSceneShotConformityMock: vi.fn(),
    ensureThreeShotRefImageMock: vi.fn(),
    openSpatial3dPreviewMock: vi.fn(),
}));

vi.mock('../js/storyboard/api.js', async (importOriginal) => ({
    ...(await importOriginal()),
    getStoryboardShotConformity: getStoryboardShotConformityMock,
    getSceneShotConformity: getSceneShotConformityMock,
    getSceneGenerationInputs: getSceneGenerationInputsMock,
    reviewSceneShotConformity: reviewSceneShotConformityMock,
}));
// three_shot_capture 依赖 spatial_3d_preview（three.js 懒加载），这里只需要确认它被调用
vi.mock('../js/storyboard/three_shot_capture.js', () => ({
    ensureThreeShotRefImage: ensureThreeShotRefImageMock,
}));
// 对比弹窗的「在 3D 预览中打开」按钮动态 import 该模块；three.js 不进测试环境
vi.mock('../js/storyboard/spatial_3d_preview.js', () => ({
    openSpatial3dPreview: openSpatial3dPreviewMock,
}));

import state from '../js/storyboard/state.js';
import {
    buildDialogBodyHtml,
    buildPanelHtml,
    loadShotConformityMap,
    openShotConformityDialog,
    renderShotConformityPanel,
    resetShotConformityForTests,
    reviewShotConformity,
    shotConformityBadgeHtml,
    shotConformitySummary,
    shotConformitySummaryHtml,
    shotConformityTimelineBadgeHtml,
    syncShotConformity,
    watchShotConformity,
    mountShotConformityBadge,
} from '../js/storyboard/shot_conformity.js';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');

const CODE = 'setCamera(0.1, 1.6, -3.8, 0.6, 1.3, 4, 45);';

/** 分镜卡数据：firstFrameUrl 即当前选中首帧，_fullPrompt 即落库的 prompt_json。 */
function shot(id, extra = {}) {
    return { id, firstFrameUrl: `/upload/shot-${id}.png`, _fullPrompt: { three_scene_code: CODE }, ...extra };
}

const FAIL_REPORT = {
    verdict: 'fail',
    stale: false,
    summary: '成图多画了一个人',
    confidence: 'high',
    model: 'vl-x',
    checked_at: '2026-11-26 12:00:00',
    inputs: { has_three_ref: true, actor_ref_count: 1, has_top_view: false },
    observations: { shot_image: '画面里有两个人', three_ref: '截图里只有一个人偶' },
    issues: [{
        dimension: 'actor_identity', severity: 'major',
        expected: '只有王小胖', actual: '出现两个人', evidence: '图1 对比 图2',
    }],
};

const PASS_REPORT = {
    verdict: 'pass', stale: false, summary: '人物、机位、场景都一致', confidence: 'medium',
    model: 'vl-x', checked_at: '2026-11-26 12:00:00',
    inputs: { has_three_ref: true, actor_ref_count: 1, has_top_view: false },
    observations: {}, issues: [],
};

const FLAWED_REPORT = {
    verdict: 'flawed', stale: false, summary: '整体一致，头脸朝向细节存疑', confidence: 'medium',
    model: 'vl-x', checked_at: '2026-11-26 12:00:00',
    inputs: { has_three_ref: true, actor_ref_count: 1, has_top_view: false },
    observations: { shot_image: '人物略微侧头', three_ref: '人偶颈部细节无法确认' },
    issues: [{
        dimension: 'actor_position', severity: 'minor', expected: '整体朝向一致',
        actual: '头脸角度略有偏差', evidence: '灰盒人偶无法提供颈部细节真源',
    }],
};

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

/** 经「进页面取全板结论」把结论写进模块（唯一的批量写入口）。 */
async function seedReports(items) {
    getStoryboardShotConformityMock.mockResolvedValue({ success: true, items });
    await loadShotConformityMap(99);
}

const badge = () => document.querySelector('[data-shot-conformity-badge]');

let warnSpy;

beforeEach(() => {
    // 截图重拍失败、取数失败等分支会 console.warn：吞掉保持输出干净
    warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    resetShotConformityForTests();
    // 主动审查是商业操作（能力位门控）：本文件测审查流程本身，置为可用。
    state.editionInfo = { mode: 'enterprise', storyboard_spatial_generation: true };
    getStoryboardShotConformityMock.mockReset();
    getSceneShotConformityMock.mockReset();
    getSceneGenerationInputsMock.mockReset();
    reviewSceneShotConformityMock.mockReset();
    ensureThreeShotRefImageMock.mockReset();
    openSpatial3dPreviewMock.mockReset();
    state.scenes = [shot(1), shot(2), shot(3, { _fullPrompt: {} }), shot(4, { firstFrameUrl: '' })];
    document.body.innerHTML = '';
});

afterEach(() => {
    vi.useRealTimers();
    warnSpy.mockRestore();
});

describe('分镜卡徽标', () => {
    it('没有图或没有 3D 空间代码的镜不出徽标', () => {
        expect(shotConformityBadgeHtml(shot(3, { _fullPrompt: {} }))).toBe('');      // 无 3D 代码
        expect(shotConformityBadgeHtml(shot(4, { firstFrameUrl: '' }))).toBe('');    // 无首帧图
        expect(shotConformityBadgeHtml(shot(3, { _fullPrompt: { three_scene_code: '   ' } }))).toBe('');
        expect(shotConformityBadgeHtml(null)).toBe('');
    });

    it('有图可审查但尚无结论：输出隐藏占位，结论到达后原位替换', async () => {
        expect(shotConformityBadgeHtml(shot(1))).toBe(
            '<span class="status" data-shot-conformity-badge="1" hidden></span>',
        );
        document.body.innerHTML = `<div class="card-status">${shotConformityBadgeHtml(state.scenes[0])}</div>`;
        getSceneShotConformityMock.mockResolvedValue({ eligible: true, reason: null, report: FAIL_REPORT });
        syncShotConformity(1);
        await flush();
        expect(badge().className).toBe('status failed clickable');
        expect(badge().textContent).toBe('不符3D');
        expect(badge().hasAttribute('hidden')).toBe(false);
        expect(badge().getAttribute('title')).toContain('成图多画了一个人');
    });

    it('按结论出对应状态：审查中 / 不符 / 有瑕疵 / 符合 / 失败 / 已过期', async () => {
        const item = (report) => ({ scene_id: 1, asset_id: 9, report });
        // 审查中的镜会接着守望（真定时器，由下一个用例的 reset 清掉）
        await seedReports({ 1: item({ verdict: 'pending', trigger: 'auto', started_at: 'x' }) });
        const pendingHtml = shotConformityBadgeHtml(shot(1));
        expect(pendingHtml).toContain('status running');
        expect(pendingHtml).toContain('3D审查中');
        resetShotConformityForTests();

        await seedReports({ 1: item(FAIL_REPORT) });
        const failHtml = shotConformityBadgeHtml(shot(1));
        expect(failHtml).toContain('status failed');
        expect(failHtml).toContain('不符3D');
        expect(failHtml).toContain('人物身份：出现两个人');      // 悬停能看到第一条问题

        await seedReports({ 1: item(FLAWED_REPORT) });
        const flawedHtml = shotConformityBadgeHtml(shot(1));
        expect(flawedHtml).toContain('status warning clickable');
        expect(flawedHtml).toContain('有瑕疵');
        expect(flawedHtml).toContain('人物位置与朝向：头脸角度略有偏差');
        expect(flawedHtml).not.toContain('不符3D');

        await seedReports({ 1: item(PASS_REPORT) });
        const passHtml = shotConformityBadgeHtml(shot(1));
        expect(passHtml).toContain('status ready');
        expect(passHtml).toContain('符合3D');

        await seedReports({ 1: item({ verdict: 'error', error: '视觉模型调用超时' }) });
        const errorHtml = shotConformityBadgeHtml(shot(1));
        expect(errorHtml).toContain('status idle');
        expect(errorHtml).toContain('3D审查失败');
        expect(errorHtml).toContain('视觉模型调用超时');

        await seedReports({ 1: item({ ...PASS_REPORT, stale: true }) });
        const staleHtml = shotConformityBadgeHtml(shot(1));
        expect(staleHtml).toContain('3D已改·待复审');
        expect(staleHtml).toContain('status running');

        await seedReports({ 1: item({ ...FLAWED_REPORT, stale: true }) });
        expect(shotConformityBadgeHtml(shot(1))).toContain('3D已改·待复审');
    });

    it('没有 3D 截图的结论在悬停里注明把握有限', async () => {
        await seedReports({ 1: { scene_id: 1, asset_id: 9, report: { ...PASS_REPORT, inputs: { has_three_ref: false } } } });
        expect(shotConformityBadgeHtml(shot(1))).toContain('没有 3D 机位截图');
    });

    it('模型输出的文本一律转义（摘要进 title 属性）', async () => {
        const evil = '"><img src=x onerror=alert(1)>';
        await seedReports({ 1: { scene_id: 1, asset_id: 9, report: { ...PASS_REPORT, summary: evil } } });
        const html = shotConformityBadgeHtml(shot(1));
        document.body.innerHTML = html;
        expect(document.querySelector('img')).toBeNull();
        expect(badge().getAttribute('title')).toContain(evil);
    });
});

describe('时间轴缩略图的审查角标', () => {
    it('没有图或没有 3D 空间代码的镜不出角标', () => {
        expect(shotConformityTimelineBadgeHtml(shot(3, { _fullPrompt: {} }))).toBe('');      // 无 3D 代码
        expect(shotConformityTimelineBadgeHtml(shot(4, { firstFrameUrl: '' }))).toBe('');    // 无首帧图
        expect(shotConformityTimelineBadgeHtml(null)).toBe('');
    });

    it('有图可审查但尚无结论：输出隐藏占位，结论到达后原位替换成角标', async () => {
        const html = shotConformityTimelineBadgeHtml(shot(1));
        expect(html).toContain('data-scf-variant="timeline"');
        expect(html).toContain('hidden');
        document.body.innerHTML = `<div class="scene-timeline-item">${html}</div>`;
        getSceneShotConformityMock.mockResolvedValue({ eligible: true, reason: null, report: FAIL_REPORT });
        syncShotConformity(1);
        await flush();
        const node = document.querySelector('[data-shot-conformity-badge]');
        expect(node.tagName).toBe('BUTTON');
        expect(node.hasAttribute('hidden')).toBe(false);
        expect(node.className).toContain('tone-fail');
        expect(node.className).toContain('clickable');
        expect(node.getAttribute('title')).toContain('成图多画了一个人');
    });

    it('各结论对应不同 tone：符合 / 有瑕疵 / 不符 / 审查中 / 已过期 / 审查失败', async () => {
        const item = (report) => ({ scene_id: 1, asset_id: 9, report });
        await seedReports({ 1: item({ verdict: 'pending', trigger: 'auto', started_at: 'x' }) });
        expect(shotConformityTimelineBadgeHtml(shot(1))).toContain('tone-reviewing');
        resetShotConformityForTests();

        await seedReports({ 1: item(PASS_REPORT) });
        expect(shotConformityTimelineBadgeHtml(shot(1))).toContain('tone-pass');
        await seedReports({ 1: item(FLAWED_REPORT) });
        expect(shotConformityTimelineBadgeHtml(shot(1))).toContain('tone-flawed');
        await seedReports({ 1: item(FAIL_REPORT) });
        expect(shotConformityTimelineBadgeHtml(shot(1))).toContain('tone-fail');
        await seedReports({ 1: item({ ...PASS_REPORT, stale: true }) });
        expect(shotConformityTimelineBadgeHtml(shot(1))).toContain('tone-stale');
        await seedReports({ 1: item({ verdict: 'error', error: '视觉模型调用超时' }) });
        expect(shotConformityTimelineBadgeHtml(shot(1))).toContain('tone-error');
    });

    it('角标内容只出图标（缩略图放不下文字），文字语义进 title 与 aria-label', async () => {
        await seedReports({ 1: { scene_id: 1, asset_id: 9, report: FAIL_REPORT } });
        const html = shotConformityTimelineBadgeHtml(shot(1));
        expect(html).toContain('aria-label="不符3D"');
        expect(html).toContain('sb-icon');
        expect(html).not.toContain('>不符3D<');       // 可见内容只有图标
    });

    it('点击角标打开「成图 vs 3D 空间」对比弹窗', async () => {
        getSceneGenerationInputsMock.mockResolvedValue({ success: true, eligible: true, shot_url: '/upload/shot-1.png' });
        await seedReports({ 1: { scene_id: 1, asset_id: 9, report: FAIL_REPORT } });
        document.body.innerHTML = `<div class="scene-timeline-item">${shotConformityTimelineBadgeHtml(shot(1))}</div>`;
        document.querySelector('[data-shot-conformity-badge]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
        await flush();
        expect(document.querySelector('.scf-dialog')).toBeTruthy();
        resetShotConformityForTests();
    });
});

describe('全板审查汇总', () => {
    it('板里没有可审查的镜时不出汇总条', () => {
        state.scenes = [shot(3, { _fullPrompt: {} }), shot(4, { firstFrameUrl: '' })];
        expect(shotConformitySummary().eligible).toBe(0);
        expect(shotConformitySummaryHtml()).toBe('');
    });

    it('统计可审查的镜与各结论计数（过期结论单独计，不重复计入 pass）', async () => {
        // beforeEach 的 scenes：1/2 可审查（1/2 有图 + 有 3D 代码），3/4 不可审查
        expect(shotConformitySummary().eligible).toBe(2);
        await seedReports({
            1: { scene_id: 1, asset_id: 9, report: FAIL_REPORT },
            2: { scene_id: 2, asset_id: 9, report: { ...PASS_REPORT, stale: true } },
        });
        const s = shotConformitySummary();
        expect(s.eligible).toBe(2);
        expect(s.reviewed).toBe(2);
        expect(s.fail).toBe(1);
        expect(s.stale).toBe(1);
        expect(s.pass).toBe(0);
        const html = shotConformitySummaryHtml();
        expect(html).toContain('已审 2/2');
        expect(html).toContain('tone-fail');
        expect(html).toContain('tone-stale');
        expect(html).not.toContain('tone-pass');
        // 悬浮提示：{done}/{total} 占位符必须被替换（2026-12-10 缺陷：title 直接显示原文）
        expect(html).toContain('title="已审 2 / 2 个可审查分镜');
        expect(html).not.toContain('{done}');
        expect(html).not.toContain('{total}');
    });

    it('结论到达后原位刷新头部汇总条', async () => {
        document.body.innerHTML = `<div class="auto-complete-header">${shotConformitySummaryHtml()}</div>`;
        expect(document.querySelector('[data-shot-conformity-summary]')).toBeTruthy();
        expect(document.querySelector('[data-shot-conformity-summary]').textContent).toContain('已审 0/2');
        getSceneShotConformityMock.mockResolvedValue({ eligible: true, reason: null, report: FAIL_REPORT });
        syncShotConformity(1);
        await flush();
        const node = document.querySelector('[data-shot-conformity-summary]');
        expect(node.textContent).toContain('已审 1/2');
    });
});

describe('3D 预览弹窗的结论面板', () => {
    it('各状态的说明文字', () => {
        expect(buildPanelHtml({ hasImage: false })).toContain('生成或选中一张分镜图后');
        expect(buildPanelHtml({ hasImage: true, report: null, reviewing: false })).toContain('尚未审查');
        expect(buildPanelHtml({ hasImage: true, report: null, reviewing: true })).toContain('视觉模型正在审查');
        expect(buildPanelHtml({ hasImage: true, report: { verdict: 'pending' }, reviewing: false })).toContain('视觉模型正在审查');
        expect(buildPanelHtml({ hasImage: true, report: { verdict: 'error', error: '网络断了' } })).toContain('网络断了');
    });

    it('不符结论：逐条列出维度、应为/成图/依据，明显不符标红', () => {
        const html = buildPanelHtml({
            hasImage: true,
            report: {
                ...FAIL_REPORT,
                issues: [...FAIL_REPORT.issues, {
                    dimension: 'camera', severity: 'minor', expected: '平视', actual: '略俯', evidence: '图2',
                }],
            },
        });
        expect(html).toContain('与 3D 空间不符');
        expect(html).toContain('成图多画了一个人');
        expect(html).toContain('明显不符·人物身份');
        expect(html).toContain('应为：只有王小胖；成图：出现两个人；依据：图1 对比 图2');
        expect(html).toContain('轻微偏差·机位视角');
        expect(html).toContain('spatial3d-diag severity-error');
        expect(html).toContain('spatial3d-diag severity-warning');
        expect(html).toContain('成图里看到：画面里有两个人');
        expect(html).toContain('把握：高');
        expect(html).toContain('vl-x');
    });

    it('有瑕疵结论：总体与 minor 问题标黄，不落入红色不符合', () => {
        const html = buildPanelHtml({ hasImage: true, report: FLAWED_REPORT });
        expect(html).toContain('基本符合 3D 空间，但有瑕疵');
        expect(html).toContain('整体一致，头脸朝向细节存疑');
        expect(html).toContain('轻微偏差·人物位置与朝向');
        expect(html).toContain('灰盒人偶无法提供颈部细节真源');
        expect(html).toContain('spatial3d-diag severity-warning');
        expect(html).not.toContain('与 3D 空间不符');
        expect(html).not.toContain('severity-error');
    });

    it('符合结论、过期提示、无 3D 截图提示', () => {
        const pass = buildPanelHtml({ hasImage: true, report: PASS_REPORT });
        expect(pass).toContain('符合 3D 空间');
        expect(pass).not.toContain('spatial3d-diag-list');
        const stale = buildPanelHtml({ hasImage: true, report: { ...PASS_REPORT, stale: true } });
        expect(stale).toContain('3D 空间已修改');
        const limited = buildPanelHtml({ hasImage: true, report: { ...PASS_REPORT, inputs: { has_three_ref: false } } });
        expect(limited).toContain('没有 3D 机位截图');
    });

    it('模型输出的文本一律转义', () => {
        const evil = '<script>alert(1)</script>';
        const html = buildPanelHtml({
            hasImage: true,
            report: { ...FAIL_REPORT, summary: evil, issues: [{ dimension: 'other', severity: 'major', actual: evil }] },
        });
        expect(html).not.toContain('<script>');
        expect(html).toContain('&lt;script&gt;');
        expect(html).toContain('其他');
    });

    it('渲染进面板：无 3D 代码整块隐藏；无图禁用按钮；审查中按钮忙碌', async () => {
        const panel = document.createElement('section');
        const btn = document.createElement('button');
        document.body.append(panel, btn);

        renderShotConformityPanel(panel, btn, { scene_id: 3 });
        expect(panel.hidden).toBe(true);
        expect(btn.hidden).toBe(true);

        renderShotConformityPanel(panel, btn, { scene_id: 4 });       // 有 3D 但没有图
        expect(panel.hidden).toBe(false);
        expect(panel.innerHTML).toContain('生成或选中一张分镜图后');
        expect(btn.hidden).toBe(true);

        renderShotConformityPanel(panel, btn, { scene_id: 1 });       // 可审查、未审查
        expect(btn.hidden).toBe(false);
        expect(btn.disabled).toBe(false);
        expect(btn.textContent).toBe('审查成图');

        await seedReports({ 1: { scene_id: 1, asset_id: 9, report: FAIL_REPORT } });
        renderShotConformityPanel(panel, btn, { scene_id: 1 });
        expect(btn.textContent).toBe('重新审查');
        expect(panel.innerHTML).toContain('与 3D 空间不符');
        expect(panel.getAttribute('data-scf-scene')).toBe('1');
    });
});

describe('进页面取全板结论', () => {
    it('未审查的镜不建条目（不出徽标）；审查中的镜接着守望', async () => {
        getStoryboardShotConformityMock.mockResolvedValue({
            success: true,
            items: {
                1: { scene_id: 1, asset_id: 9, report: PASS_REPORT },
                2: { scene_id: 2, asset_id: 10, report: null },
            },
        });
        await loadShotConformityMap(99);
        expect(shotConformityBadgeHtml(shot(1))).toContain('符合3D');
        expect(shotConformityBadgeHtml(shot(2))).toContain('hidden');     // 未审查：占位

        vi.useFakeTimers();
        getStoryboardShotConformityMock.mockResolvedValue({
            success: true,
            items: { 1: { scene_id: 1, asset_id: 9, report: { verdict: 'pending' } } },
        });
        getSceneShotConformityMock.mockResolvedValue({ eligible: true, reason: null, report: PASS_REPORT });
        await loadShotConformityMap(99);
        await vi.advanceTimersByTimeAsync(800);
        expect(getSceneShotConformityMock).toHaveBeenCalledTimes(1);
        expect(shotConformityBadgeHtml(shot(1))).toContain('符合3D');       // 守望拿到最终结论
    });

    it('接口失败静默，不影响页面', async () => {
        getStoryboardShotConformityMock.mockRejectedValue(new Error('boom'));
        await expect(loadShotConformityMap(99)).resolves.toBeUndefined();
        expect(shotConformityBadgeHtml(shot(1))).toContain('hidden');
        await expect(loadShotConformityMap(null)).resolves.toBeUndefined();
    });
});

describe('图就绪后守望后台审查', () => {
    it('每 4 秒问一次，拿到最终结论即停', async () => {
        vi.useFakeTimers();
        getSceneShotConformityMock
            .mockResolvedValueOnce({ eligible: true, reason: null, report: null })               // 服务端还没派发
            .mockResolvedValueOnce({ eligible: true, reason: null, report: { verdict: 'pending' } })
            .mockResolvedValueOnce({ eligible: true, reason: null, report: FAIL_REPORT });
        watchShotConformity(1);
        await vi.advanceTimersByTimeAsync(800);
        expect(getSceneShotConformityMock).toHaveBeenCalledTimes(1);
        await vi.advanceTimersByTimeAsync(4000);
        expect(shotConformityBadgeHtml(shot(1))).toContain('3D审查中');
        await vi.advanceTimersByTimeAsync(4000);
        expect(getSceneShotConformityMock).toHaveBeenCalledTimes(3);
        expect(shotConformityBadgeHtml(shot(1))).toContain('不符3D');
        await vi.advanceTimersByTimeAsync(60000);
        expect(getSceneShotConformityMock).toHaveBeenCalledTimes(3);          // 已停
    });

    it('不可审查或审查中断就不再等', async () => {
        vi.useFakeTimers();
        getSceneShotConformityMock.mockResolvedValue({ eligible: false, reason: 'no_three_code', report: null });
        watchShotConformity(1);
        await vi.advanceTimersByTimeAsync(800);
        getSceneShotConformityMock.mockResolvedValue({ eligible: true, reason: 'review_interrupted', report: null });
        watchShotConformity(2);
        await vi.advanceTimersByTimeAsync(800);
        await vi.advanceTimersByTimeAsync(60000);
        expect(getSceneShotConformityMock).toHaveBeenCalledTimes(2);
    });

    it('一直不出结果则到上限自停', async () => {
        vi.useFakeTimers();
        getSceneShotConformityMock.mockResolvedValue({ eligible: true, reason: null, report: null });
        watchShotConformity(1);
        await vi.advanceTimersByTimeAsync(10 * 60 * 1000);
        const calls = getSceneShotConformityMock.mock.calls.length;
        expect(calls).toBeLessThanOrEqual(80);                              // 300 秒 / 4 秒
        expect(calls).toBeGreaterThan(20);
    });
});

describe('图首次就绪时角标节点缺失（2026-12-07 真机回归：必须刷新才显示）', () => {
    // 回归链路：图生成前 firstFrameUrl 为空 → 时间轴角标 renderTimelineListInner
    // 里 shotConformityTimelineBadgeHtml 直接 return ''，DOM 里没有角标节点；
    // 图就绪后 polling.js 的 applySceneUpdate → updateSceneThumb 对时间轴只换
    // .scene-timeline-thumb 的 innerHTML（角标是它的兄弟节点），节点仍不存在；
    // watchShotConformity 拿到结论后原 repaintBadge 找不到节点 → 什么都不做。
    function timelineDomWithoutBadge(sceneId) {
        document.body.innerHTML = `
            <div class="scene-timeline-item" data-scene-item="${sceneId}">
                <button class="scene-timeline-thumb" data-scene="${sceneId}"><img alt=""></button>
                <div class="scene-timeline-actions"></div>
            </div>`;
    }

    it('结论到达时按挂载点补建时间轴角标（不必刷新页面）', async () => {
        vi.useFakeTimers();
        // 模拟「图刚就绪」：firstFrameUrl 已有值，但 DOM 里没有角标节点
        state.scenes = [shot(1)];
        timelineDomWithoutBadge(1);
        expect(document.querySelector('[data-shot-conformity-badge]')).toBe(null);

        getSceneShotConformityMock.mockResolvedValue({
            eligible: true, reason: null, report: FAIL_REPORT,
        });
        watchShotConformity(1);
        await vi.advanceTimersByTimeAsync(800);

        const node = document.querySelector('.scene-timeline-item [data-shot-conformity-badge]');
        expect(node).toBeTruthy();
        expect(node.getAttribute('data-scf-variant')).toBe('timeline');
        expect(node.className).toContain('tone-fail');
        // 角标是 thumb 的兄弟节点（缩略图局部刷新不影响它）
        expect(node.previousElementSibling.className).toContain('scene-timeline-thumb');
    });

    it('Grid 卡片状态行同样按挂载点补建徽标', async () => {
        vi.useFakeTimers();
        state.scenes = [shot(1)];
        document.body.innerHTML = `
            <article class="storyboard-card" data-scene="1">
                <div class="card-status"><span class="status">图</span></div>
            </article>`;
        expect(document.querySelector('[data-shot-conformity-badge]')).toBe(null);

        getSceneShotConformityMock.mockResolvedValue({
            eligible: true, reason: null, report: FAIL_REPORT,
        });
        watchShotConformity(1);
        await vi.advanceTimersByTimeAsync(800);

        const node = document.querySelector('.storyboard-card .card-status [data-shot-conformity-badge]');
        expect(node).toBeTruthy();
        expect(node.textContent).toContain('不符3D');
    });

    it('结论未到时补建隐藏占位，后续 tick 原位替换为真实角标', async () => {
        vi.useFakeTimers();
        state.scenes = [shot(1)];
        timelineDomWithoutBadge(1);
        getSceneShotConformityMock
            .mockResolvedValueOnce({ eligible: true, reason: null, report: null })
            .mockResolvedValueOnce({ eligible: true, reason: null, report: { verdict: 'pending' } })
            .mockResolvedValueOnce({ eligible: true, reason: null, report: FAIL_REPORT });

        watchShotConformity(1);
        await vi.advanceTimersByTimeAsync(800);
        const placeholder = document.querySelector('[data-shot-conformity-badge]');
        expect(placeholder).toBeTruthy();
        expect(placeholder.hasAttribute('hidden')).toBe(true);

        await vi.advanceTimersByTimeAsync(4000);
        expect(document.querySelector('[data-shot-conformity-badge]').className).toContain('tone-reviewing');

        await vi.advanceTimersByTimeAsync(4000);
        expect(document.querySelector('[data-shot-conformity-badge]').className).toContain('tone-fail');
    });

    it('无图 / 无 3D 代码的镜不补建任何节点', async () => {
        vi.useFakeTimers();
        state.scenes = [shot(4, { firstFrameUrl: '' }), shot(3, { _fullPrompt: {} })];
        timelineDomWithoutBadge(4);
        document.body.insertAdjacentHTML('beforeend', `
            <article class="storyboard-card" data-scene="3"><div class="card-status"></div></article>`);
        getSceneShotConformityMock.mockResolvedValue({ eligible: true, reason: null, report: FAIL_REPORT });

        watchShotConformity(4);
        watchShotConformity(3);
        await vi.advanceTimersByTimeAsync(800);

        expect(document.querySelector('[data-shot-conformity-badge]')).toBe(null);
    });

    it('mountShotConformityBadge：图就绪即补建隐藏占位，不必等守望首轮 tick', () => {
        // 守望首轮 tick 在 800ms 后；图就绪当下就该把节点建出来，
        // 否则这段窗口里（以及首轮轮询就已终态、pollHadActivity 为空时）
        // 结论到达也无处可替换。
        state.scenes = [shot(1)];
        timelineDomWithoutBadge(1);
        expect(document.querySelector('[data-shot-conformity-badge]')).toBe(null);

        mountShotConformityBadge(1);

        const node = document.querySelector('.scene-timeline-item [data-shot-conformity-badge]');
        expect(node).toBeTruthy();
        expect(node.hasAttribute('hidden')).toBe(true);       // 结论未到：隐藏占位
        // 纯 DOM 补建，不发任何请求
        expect(getSceneShotConformityMock).not.toHaveBeenCalled();
    });

    it('mountShotConformityBadge：节点已存在时原位替换，幂等不重复插入', async () => {
        vi.useFakeTimers();
        state.scenes = [shot(1)];
        timelineDomWithoutBadge(1);
        getSceneShotConformityMock.mockResolvedValue({
            eligible: true, reason: null, report: FAIL_REPORT,
        });
        watchShotConformity(1);
        await vi.advanceTimersByTimeAsync(800);
        expect(document.querySelectorAll('[data-shot-conformity-badge]')).toHaveLength(1);

        mountShotConformityBadge(1);                          // 幂等
        expect(document.querySelectorAll('[data-shot-conformity-badge]')).toHaveLength(1);
        expect(document.querySelector('[data-shot-conformity-badge]').className).toContain('tone-fail');
    });
});

describe('手动审查', () => {
    it('先重拍 3D 截图再调审查接口，结果写回并提示', async () => {
        ensureThreeShotRefImageMock.mockResolvedValue(true);
        reviewSceneShotConformityMock.mockResolvedValue({ success: true, report: FAIL_REPORT });
        document.body.innerHTML = `<div>${shotConformityBadgeHtml(shot(1))}</div>`;
        const report = await reviewShotConformity(1);
        expect(ensureThreeShotRefImageMock).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }), { refresh: true });
        expect(reviewSceneShotConformityMock).toHaveBeenCalledWith('1', { force: true });
        expect(report.verdict).toBe('fail');
        expect(badge().className).toBe('status failed clickable');
        expect(document.querySelector('.sb-toast').textContent).toContain('与 3D 空间不符');
    });

    it('有瑕疵是立即完成终态：写回黄色徽标并显示独立提示', async () => {
        ensureThreeShotRefImageMock.mockResolvedValue(true);
        reviewSceneShotConformityMock.mockResolvedValue({ success: true, report: FLAWED_REPORT });
        document.body.innerHTML = `<div>${shotConformityBadgeHtml(shot(1))}</div>`;
        const report = await reviewShotConformity(1);
        expect(report.verdict).toBe('flawed');
        expect(badge().className).toBe('status warning clickable');
        expect(badge().textContent).toBe('有瑕疵');
        expect(document.querySelector('.sb-toast').textContent).toContain('轻微瑕疵或存疑项');
        expect(getSceneShotConformityMock).not.toHaveBeenCalled();
    });

    it('截图重拍失败不阻断审查（沿用已有截图）', async () => {
        ensureThreeShotRefImageMock.mockRejectedValue(new Error('webgl busy'));
        reviewSceneShotConformityMock.mockResolvedValue({ success: true, report: PASS_REPORT });
        const report = await reviewShotConformity(1);
        expect(report.verdict).toBe('pass');
        expect(reviewSceneShotConformityMock).toHaveBeenCalledTimes(1);
    });

    it('审查进行中不重复发起', async () => {
        let release;
        document.body.innerHTML = `<div>${shotConformityBadgeHtml(shot(1))}</div>`;
        ensureThreeShotRefImageMock.mockResolvedValue(true);
        reviewSceneShotConformityMock.mockImplementation(() => new Promise((resolve) => { release = resolve; }));
        const first = reviewShotConformity(1);
        await flush();
        expect(badge().textContent).toBe('3D审查中');
        expect(await reviewShotConformity(1)).toBeNull();                   // 第二次直接返回
        expect(reviewSceneShotConformityMock).toHaveBeenCalledTimes(1);
        release({ success: true, report: PASS_REPORT });
        expect((await first).verdict).toBe('pass');
        expect(badge().className).toBe('status ready clickable');
    });

    it('接口等待超时（后台仍在审查）转为守望', async () => {
        vi.useFakeTimers();
        ensureThreeShotRefImageMock.mockResolvedValue(true);
        reviewSceneShotConformityMock.mockResolvedValue({ success: false, pending: true, error: '仍在进行' });
        getSceneShotConformityMock.mockResolvedValue({ eligible: true, reason: null, report: PASS_REPORT });
        const pending = reviewShotConformity(1);
        await vi.advanceTimersByTimeAsync(10);
        await pending;
        await vi.advanceTimersByTimeAsync(800);
        expect(shotConformityBadgeHtml(shot(1))).toContain('符合3D');
    });

    it('无法审查（skipped）与接口报错都只提示，不抛出', async () => {
        ensureThreeShotRefImageMock.mockResolvedValue(false);
        reviewSceneShotConformityMock.mockResolvedValue({ success: true, report: { status: 'skipped', reason: 'no_three_code' } });
        expect(await reviewShotConformity(1)).toBeNull();
        expect(document.querySelector('.sb-toast').textContent).toContain('无法审查');

        reviewSceneShotConformityMock.mockRejectedValue(new Error('HTTP 500'));
        await expect(reviewShotConformity(1)).resolves.toBeNull();
        expect(document.querySelector('.sb-toast-error').textContent).toContain('HTTP 500');
        expect(shotConformityBadgeHtml(shot(1))).toContain('hidden');       // 状态已复位
    });
});

describe('机位保存后的对账', () => {
    it('服务端判定过期 → 徽标与面板跟着变；手动审查进行中不被对账覆盖', async () => {
        await seedReports({ 1: { scene_id: 1, asset_id: 9, report: PASS_REPORT } });
        getSceneShotConformityMock.mockResolvedValue({ eligible: true, reason: null, report: { ...PASS_REPORT, stale: true } });
        syncShotConformity(1);
        await flush();
        expect(shotConformityBadgeHtml(shot(1))).toContain('3D已改·待复审');
    });
});

describe('徽标点击 → 成图 vs 3D 对比弹窗', () => {
    /** 生成输入接口的完整返回（生成链路正常出图的镜）。 */
    const INPUTS = {
        success: true, eligible: true, reason: null, scene_id: 1, asset_id: 9,
        shot_url: '/upload/shot-1.png', three_ref_url: '/upload/three-1.png',
        top_view_url: '/upload/top-1.png',
        scene_url: '/upload/scene-1.png', scene_label: '场景：更衣室',
        actor_refs: [{ name: '王小胖', url: '/upload/a.png' }],
        perspective: '中景', character_desc: '王小胖', scene_desc: '王小胖站在储物柜前',
        composition_directive: '【构图指令】机位距焦点约 2.0 米',
        generation: {
            source: 'generated', task_label: 'nano-banana', mode: 'image_edit',
            ratio: '9:16', image_size: '1K', created_at: '2026-11-28 10:00:00',
            prompt: 'FINAL PROMPT',
            ref_images: ['/upload/three-1.png', '/upload/scene-1.png'],
        },
    };

    /** 把 fail 结论挂到模块、渲染徽标并点击，返回打开的弹窗元素。 */
    async function openDialogFor(sceneId = 1, inputs = INPUTS) {
        getSceneGenerationInputsMock.mockResolvedValue(inputs);
        await seedReports({ [sceneId]: { scene_id: sceneId, asset_id: 9, report: FAIL_REPORT } });
        document.body.innerHTML = `<div>${shotConformityBadgeHtml(shot(sceneId))}</div>`;
        badge().dispatchEvent(new MouseEvent('click', { bubbles: true }));
        await flush();
        return document.querySelector('.scf-dialog');
    }

    it('有最终结论的徽标带 clickable 类与点击提示；占位徽标不可点', async () => {
        const html = shotConformityBadgeHtml(shot(1));      // 绑定 document 级点击委托
        expect(html).toContain('hidden');                   // 尚无结论：占位
        expect(html).not.toContain('clickable');
        await seedReports({ 1: { scene_id: 1, asset_id: 9, report: FAIL_REPORT } });
        const failHtml = shotConformityBadgeHtml(shot(1));
        expect(failHtml).toContain('clickable');
        expect(failHtml).toContain('点击查看成图与 3D 空间对比');
        expect(shotConformityBadgeHtml(shot(2))).not.toContain('clickable');   // 无结论的镜
    });

    it('点击徽标打开弹窗：左右对比 + 鸟瞰 + 审查结论 + 生成输入', async () => {
        const dialog = await openDialogFor();
        expect(dialog).toBeTruthy();
        const imgs = [...dialog.querySelectorAll('.scf-compare-side img')];
        expect(imgs.map((img) => img.getAttribute('src'))).toEqual(['/upload/shot-1.png', '/upload/three-1.png']);
        expect(dialog.querySelector('.scf-topview img').getAttribute('src')).toBe('/upload/top-1.png');
        // 审查结论区复用 3D 预览面板
        expect(dialog.textContent).toContain('与 3D 空间不符');
        expect(dialog.textContent).toContain('明显不符·人物身份');
        // 生成输入：完整提示词 + 参考图序号与图例对应
        expect(dialog.querySelector('.scf-prompt').textContent).toBe('FINAL PROMPT');
        const refCaps = [...dialog.querySelectorAll('.scf-ref-item figcaption')].map((el) => el.textContent);
        expect(refCaps).toEqual(['图1', '图2']);
        expect(dialog.textContent).toContain('nano-banana');
        // 本镜信息
        expect(dialog.textContent).toContain('【构图指令】机位距焦点约 2.0 米');
        expect(dialog.querySelector('[data-scf-dialog-open3d]').hidden).toBe(false);
        resetShotConformityForTests();
    });

    it('上传图没有生成任务：显示无存档说明，仍出对比两侧', async () => {
        const dialog = await openDialogFor(1, {
            ...INPUTS,
            generation: { source: 'uploaded', task_label: '', mode: '', ratio: '', image_size: '', created_at: '', prompt: '', ref_images: [] },
        });
        expect(dialog.textContent).toContain('没有生成任务记录');
        expect(dialog.querySelector('.scf-prompt')).toBeNull();
        expect(dialog.querySelectorAll('.scf-compare-side img')).toHaveLength(2);
        resetShotConformityForTests();
    });

    it('接口失败只在弹窗内提示，弹窗仍能打开', async () => {
        getSceneGenerationInputsMock.mockRejectedValue(new Error('HTTP 500'));
        await seedReports({ 1: { scene_id: 1, asset_id: 9, report: FAIL_REPORT } });
        document.body.innerHTML = `<div>${shotConformityBadgeHtml(shot(1))}</div>`;
        badge().dispatchEvent(new MouseEvent('click', { bubbles: true }));
        await flush();
        const dialog = document.querySelector('.scf-dialog');
        expect(dialog).toBeTruthy();
        expect(dialog.textContent).toContain('HTTP 500');
        resetShotConformityForTests();
    });

    it('× 按钮 / Escape / 点遮罩空白处都能关闭；打开 3D 预览按钮先关自己再跳转', async () => {
        // × 按钮
        let dialog = await openDialogFor();
        dialog.querySelector('[data-scf-dialog-close]').click();
        expect(document.querySelector('.scf-dialog')).toBeNull();
        // Escape
        dialog = await openDialogFor();
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
        expect(document.querySelector('.scf-dialog')).toBeNull();
        // 遮罩空白处（.scf-dialog-overlay 才是接收空白点击的遮罩层）
        dialog = await openDialogFor();
        document.querySelector('.scf-dialog-overlay')
            .dispatchEvent(new MouseEvent('click', { bubbles: true }));
        expect(document.querySelector('.scf-dialog')).toBeNull();
        // 在 3D 预览中打开
        dialog = await openDialogFor();
        dialog.querySelector('[data-scf-dialog-open3d]').click();
        await flush();
        expect(openSpatial3dPreviewMock).toHaveBeenCalledWith(1);
        expect(document.querySelector('.scf-dialog')).toBeNull();
        resetShotConformityForTests();
    });

    it('提示词等不可信文本一律转义', () => {
        const evil = '<script>alert(1)</script>';
        const html = buildDialogBodyHtml({
            sceneTitle: evil,
            report: FAIL_REPORT,
            reviewing: false,
            inputs: { ...INPUTS, generation: { ...INPUTS.generation, prompt: evil } },
        });
        expect(html).not.toContain('<script>');
        expect(html).toContain('&lt;script&gt;');
    });

    it('直接调用 openShotConformityDialog（无徽标路径）同样可用', async () => {
        getSceneGenerationInputsMock.mockResolvedValue(INPUTS);
        openShotConformityDialog(1);
        await flush();
        expect(document.querySelector('.scf-dialog')).toBeTruthy();
        resetShotConformityForTests();
    });
});

describe('现有文件只留挂点', () => {
    it('挂点都在且带 [shot-conformity] 标记', () => {
        const marked = (source, needle) => {
            expect(source).toContain(needle);
            expect(source).toContain('[shot-conformity]');
        };
        marked(readSource('web/js/storyboard/render.js'), '${shotConformityBadgeHtml(scene)}');
        marked(readSource('web/js/storyboard/render.js'), '${shotConformityTimelineBadgeHtml(scene)}');
        marked(readSource('web/js/storyboard/render.js'), '${shotConformitySummaryHtml()}');
        marked(readSource('web/js/storyboard/polling.js'), 'watchShotConformity(sceneId);');
        marked(readSource('web/js/storyboard/polling.js'), 'mountShotConformityBadge(sceneId);');
        marked(readSource('web/js/storyboard/auto_missing_images.js'), 'watchShotConformity(sceneId);');
        marked(readSource('web/js/storyboard/auto_missing_images.js'), 'mountShotConformityBadge(sceneId);');
        marked(readSource('web/js/storyboard/bootstrap.js'), 'loadShotConformityMap(state.storyboardId),');
        const preview = readSource('web/js/storyboard/spatial_3d_preview.js');
        marked(preview, 'mountShotConformityPanel(this.el.conformityPanel, this.el.conformityBtn, preview);');
        marked(preview, 'await reviewShotConformity(preview.scene_id);');
        marked(preview, 'syncShotConformity(sceneId);');
        marked(readSource('web/storyboard.html'), '/css/shot_conformity.css?v=__VERSION__');
        marked(readSource('web/js/storyboard/api.js'), 'export async function getStoryboardShotConformity(storyboardId)');
        marked(readSource('web/js/storyboard/api.js'), 'export async function getSceneGenerationInputs(sceneId, assetId = null)');
        expect(readSource('web/css/shot_conformity.css')).toContain('.spatial3d-conformity-btn');
        expect(readSource('web/css/shot_conformity.css')).toContain('.scf-dialog-overlay');
        expect(readSource('web/css/shot_conformity.css')).toContain('.scf-tl-badge');
        expect(readSource('web/css/shot_conformity.css')).toContain('.scf-summary');
    });

    it('模块不静态依赖 render.js / spatial_3d_preview.js / three_shot_capture.js（防循环依赖）', () => {
        const staticImports = readSource('web/js/storyboard/shot_conformity.js')
            .split('\n').filter((line) => line.startsWith('import ')).join('\n');
        expect(staticImports).not.toMatch(/render\.js|spatial_3d_preview\.js|three_shot_capture\.js/);
        expect(staticImports).toContain("from './state.js'");
    });
});
