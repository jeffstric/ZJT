import state, {
    addSceneToState,
    addDialogueToState,
    getCurrentScene,
    removeSceneFromState,
    removeDialogueFromState,
    replaceSceneInState,
    resolveSelectedLlmModel,
    resolveSelectedScriptSplitLlmModel,
    serializeUiConfig,
    loadStoryboardData,
    setAssets,
    applyThinkingDefaultsForModel,
    applyGenerateProgressStatus,
    saveThinkingStateToStorage,
    getThinkingParams,
    syncVideoMediaFromScene,
    refreshSceneFirstFrameSlot,
    ensureVideoImageModeSupported,
    ensureVideoGenerationPrefsSupported,
    clampMaxGroupDurationToSplitModel,
    buildVideoSlotUrls,
    currentVideoFrameUrls,
    mentionableVideoFrameUrls,
    submitVideoFrameUrls,
    buildVideoGenerationPayloadExtras,
    canAddVideoMedia,
    createVideoMediaItem,
    syncReferenceImagesCompat,
    getMaxVideoMediaCount,
    videoModelSupportsLastFrame,
    getAvailableVideoImageModes,
    setAgentChatFontStep,
    isSceneAgentRunning,
    startSceneAgentRun,
    setSceneAgentTaskId,
    finishSceneAgentRun,
    setSceneAgentMessages,
    appendSceneAgentMessage,
    activateSceneAgentMessages,
    getSelectedVideoTaskId,
    getSelectedVideoModel,
    getSelectedImageTaskId,
    composeSceneImagePrompt,
    nextDirectInputIfUnedited,
    onPowerEstimateUpdated,
    getSelectedImageToVideoModel,
    modelNeedsFaceMask,
    isEnterpriseEdition,
    isSpatialGenerationAvailable,
    getEffectiveEnableFaceMask,
    getSceneDurationTiers,
} from './state.js';
import * as api from './api.js';
import { sceneToPromptPayload, sceneToUpdatePayload } from './adapters.js';
import {
    applySceneDuration,
    formatSceneDurationInput,
    getSceneDurationMax,
    getSceneDurationMin,
    parseSceneDuration,
    syncSceneDurationOptions,
} from './scene_duration.js';
import { ensureThreeShotRefImage } from './three_shot_capture.js';
import { showToast, t } from './utils.js';
import { ensureSpatialSnapshotsQuiet } from './spatial_snapshot.js';
import { ensureScenePlatesQuiet } from './scene_plate_cache.js';
import { ensurePhotoTopViewForScene } from './photo_topview_cache.js';
import { ensureSceneWideForScene } from './scene_wide_cache.js';
import {
    findFrameMentionError,
    frameMentionErrorMessage,
    insertChatMention,
    promptHasFrameMention,
    stripMentionTrigger,
} from './frame_mention.js';
import {
    ASSET_MENTION_SEARCH_DEBOUNCE_MS,
    MENTION_CARET_MOVE_KEYS,
    filterMentionItems,
    readMentionQuery,
    spliceMention,
} from './mention_filter.js';
import { syncChatMentionChips, setupHoverPreview, shortImageId } from './chat_mention_chips.js';
import { downloadAsAttachment } from './download.js';
import { loadSceneCandidates } from './scene_candidates.js';
import {
    refresh,
    renderPromptWithInlineRoles,
    getThumbnailUrl,
    updateDialogueRow,
    Region,
    syncSequenceModeIntroCards,
    patchHeaderPower,
    isDigitalHumanScene,
    syncSceneDurationLimit,
    frameMentionRowLabels,
    mentionPopupButtons,
    highlightMentionActive,
    scrollMentionRowIntoView,
} from './render.js';
import {
    REGIONS_ON_SCENE_CHANGE,
    REGIONS_ON_SCENE_STRUCT,
    REGIONS_AGENT_STREAM,
    REGIONS_MODAL,
} from './ui_regions.js';
import { pollSceneTaskStatus, pollScriptSplitTask, stopScriptSplitTaskPolling, pollVoiceReplace, hydrateVoiceReplace } from './polling.js';
import {
    togglePlayback,
    stopPlayback,
    syncSelectionToTimeline,
    scrollTimelineToScene,
    applySubtitleMargin,
    showSubtitleSample,
    clearSubtitleSample,
    normalizedSubtitleMarginRatio,
} from './playback.js';
import {
    autoCompleteMissingFirstFrames,
    autoGenerateMissingFirstFrames,
    autoImageBatchTakenOverMessage,
    resetAutoMissingImagesFlag,
    retryFailedImageBatch,
} from './auto_missing_images.js';
import { getAutoCompleteSummary } from './auto_missing_images_state.js';
import { autoCompleteMissingVideos } from './auto_missing_videos.js';
import {
    applyVideoTypeSwitchResult,
    canSwitchToDigitalHuman,
} from './video_type_switch_state.js';
import {
    clearLocationReferenceSelection,
    closeReferenceVariantSelector,
    openReferenceVariantSelector,
} from './reference_variant_selector.js';
import {
    applyVideoCandidateSelection,
    captureVideoCandidateSelection,
    restoreVideoCandidateSelection,
} from './candidate_selection_state.js';
import { openFirstFrameColoring } from './first_frame_coloring.js';
import {
    clearSceneSelection,
    enterBatchSelection,
    exitBatchSelection,
    getSelectedSceneIds,
    invertSceneSelection,
    isBatchSelectionActive,
    pruneSceneSelection,
    selectAllScenes,
    setBatchSubmittingAction,
    setSceneSelected,
    toggleSceneSelected,
} from './batch_selection_state.js';
import {
    batchDeleteScenes,
    batchGenerateFirstFrames,
    batchGenerateVideos,
    batchGenerateVoiceovers,
    getBatchImageSelectionSummary,
    generationResultMessage,
} from './batch_operations.js';

let generateProgressTimer = null;
let isTimelineHovered = false;
/** 分镜助手输入框打开提及框时的插入位置：即 @ 的触发点，
 *  之后输入到光标的文字是筛选词（见 mention_filter.js readMentionQuery）。 */
let chatMentionCaret = null;
const savingSceneDurationIds = new Set();

function notify(message) {
    window.alert(message);
}

/** 默认拆分进度步骤（与提交 / 刷新恢复共用） */
function createGenerateProgressSteps() {
    return [
        { name: t('status_step_planning', '规划分段'), status: 'pending', phase: 'planning' },
        { name: t('status_step_splitting', '逐段拆分'), status: 'pending', phase: 'segment_generation' },
        { name: t('status_step_merging', '合并校验'), status: 'pending', phase: 'merging' },
        { name: t('status_step_publishing', '发布分镜'), status: 'pending', phase: 'publishing' },
    ];
}

/** 将仍处于 running 的步骤标为 failed（失败/暂停后停转 loading） */
function markRunningGenerateStepsFailed() {
    const steps = state.generateProgressSteps || [];
    steps.forEach((s) => {
        if (s.status === 'running') s.status = 'failed';
    });
    // 兜底：按 stepIndex 标记
    const idx = state.generateProgressStepIndex;
    if (Number.isFinite(idx) && idx >= 0 && idx < steps.length && steps[idx].status !== 'completed') {
        steps[idx].status = 'failed';
    }
}

/** 根据后端 status/phase 更新进度步骤 UI */
function updateGenerateProgressStepsByStatus(statusData) {
    applyGenerateProgressStatus(statusData);
    const steps = state.generateProgressSteps || [];
    const phase = statusData.phase;
    const status = statusData.status;
    const phaseToStep = {
        planning: 0,
        segment_generation: 1,
        replan_segment: 1,
        merging: 2,
        global_qc: 2,
        publishing: 3,
        // 角色形象变体生成是发布阶段的子阶段（见后端 PHASE_CHARACTER_VARIANT）
        character_variant: 3,
        done: 4,
    };
    const targetStep = phaseToStep[phase] !== undefined
        ? phaseToStep[phase]
        : (phaseToStep[status] || 0);
    const isTerminalFail = status === 'failed' || status === 'cancelled'
        || status === 'paused' || status === 'waiting_auth';
    steps.forEach((s, i) => {
        if (status === 'completed') s.status = 'completed';
        else if (i < targetStep) s.status = 'completed';
        else if (i === targetStep) s.status = isTerminalFail ? 'failed' : 'running';
        else s.status = 'pending';
    });
    state.generateProgressStepIndex = Math.min(targetStep, Math.max(steps.length - 1, 0));
    // 弹窗打开刷弹窗；最小化时刷 Header 徽章进度
    if (state.showGenerateProgressDialog) {
        rerenderModals();
    } else {
        rerender([Region.HEADER]);
    }
}

/**
 * 挂载剧本拆分任务轮询（幂等：同一 taskId 已在轮询则 no-op）。
 * 用于首次提交、遮罩误关后重开、空态「查看进度」。
 */
function attachGenerateFromScriptPolling(taskId) {
    if (!taskId) return;
    pollScriptSplitTask(taskId, {
        onUpdate: (statusData) => {
            updateGenerateProgressStepsByStatus(statusData);
        },
        onComplete: async () => {
            const steps = state.generateProgressSteps || [];
            steps.forEach((s) => { s.status = 'completed'; });
            state.generateProgressStepIndex = steps.length;
            rerenderModals();
            try {
                const sbResp = await api.getStoryboard(state.storyboardId);
                loadStoryboardData(sbResp);
                // 发布阶段可能自动创建了新角色（character bootstrap），且用户可能
                // 在拆分期间改动过角色库：同步刷新资产缓存，避免新角色被误标"未入库"
                if (state.worldId) {
                    const [characters, locations, props] = await Promise.all([
                        api.fetchCharacters(state.worldId),
                        api.fetchLocations(state.worldId),
                        api.fetchProps(state.worldId),
                    ]);
                    setAssets({ characters, locations, props });
                }
            } catch (e) { /* ignore */ }
            state.showGenerateProgressDialog = false;
            state.isGeneratingFromScript = false;
            state.generateFromScriptTaskId = null;
            resetAutoMissingImagesFlag(state.storyboardId);
            autoGenerateMissingFirstFrames();
            notify(t('msg_generated_n_scenes', '已生成 {n} 个分镜').replace('{n}', String(state.scenes.length)));
            rerender('all', { forcePreview: true });
        },
        onPaused: (statusData) => {
            markRunningGenerateStepsFailed();
            state.generateProgressError = statusData.error_message || statusData.message || t('msg_task_paused_refresh', '任务暂停，请刷新页面后继续');
            state.isGeneratingFromScript = false;
            // 最小化时不强制弹窗，仅在 Header 徽章显示「拆分待处理」
            if (!state.showGenerateProgressDialog) {
                rerender([Region.HEADER, Region.LEFT_TAB_BODY]);
            } else {
                rerenderModals();
            }
        },
        onError: (error) => {
            markRunningGenerateStepsFailed();
            state.generateProgressError = error.message || t('msg_generate_scenes_failed', '生成分镜失败');
            state.isGeneratingFromScript = false;
            // 最小化时不强制弹窗，仅在 Header 徽章显示「拆分待处理」
            if (!state.showGenerateProgressDialog) {
                rerender([Region.HEADER, Region.LEFT_TAB_BODY]);
            } else {
                rerenderModals();
            }
        },
    });
}

/** 重新展示进度弹窗并确保轮询在跑（误关/空态恢复/徽章点击） */
function reopenGenerateProgressDialog() {
    const taskId = state.generateFromScriptTaskId;
    if (!taskId) return false;
    if (!state.generateProgressSteps || !state.generateProgressSteps.length) {
        state.generateProgressSteps = createGenerateProgressSteps();
    }
    state.showGenerateFromScriptDialog = false;
    state.showGenerateProgressDialog = true;
    if (!state.generateProgressError) {
        state.isGeneratingFromScript = true;
    }
    attachGenerateFromScriptPolling(taskId);
    // 弹窗重开 + Header 徽章隐藏（徽章仅在弹窗关闭时显示）
    rerender([Region.MODAL, Region.HEADER]);
    return true;
}

function resetRechargeState() {
    state.showRechargeModal = false;
    state.rechargeState = 'loading';
    state.rechargePackages = [];
    state.selectedRechargePackage = null;
    state.rechargeQrCodeUrl = '';
    state.rechargeError = '';
}

async function loadRechargePackages() {
    state.showRechargeModal = true;
    state.rechargeState = 'loading';
    state.selectedRechargePackage = null;
    state.rechargeQrCodeUrl = '';
    state.rechargeError = '';
    rerenderModals();
    try {
        const packages = await api.fetchRechargePackages();
        state.rechargePackages = packages;
        state.rechargeState = 'packages';
    } catch (error) {
        state.rechargeError = error.message || t('msg_load_packages_failed', '加载套餐失败');
        state.rechargeState = 'error';
    }
    rerenderModals();
}

function ensureRechargeCenter() {
    if (window.RechargeCenter && typeof window.RechargeCenter.open === 'function') {
        return Promise.resolve(true);
    }
    return new Promise((resolve) => {
        const script = document.createElement('script');
        script.src = '/js/recharge_center.js?v=20260923b';
        script.onload = () => resolve(!!(window.RechargeCenter && window.RechargeCenter.open));
        script.onerror = () => resolve(false);
        document.head.appendChild(script);
    });
}

async function openRechargeModal() {
    const ready = await ensureRechargeCenter();
    if (ready) {
        await window.RechargeCenter.open({
            onLocalBlocked: (msg) => notify(msg),
            onPaid: async () => {
                try {
                    const power = await api.fetchComputingPower();
                    state.computingPower = power.computing_power ?? power.balance ?? state.computingPower;
                    rerender([Region.HEADER_POWER]);
                } catch (_) { /* 余额刷新失败不影响支付结果 */ }
            },
        });
        return;
    }
    try {
        const config = await api.fetchServerConfig();
        if (config && config.is_local) {
            notify(t('msg_cloud_payment_only', '只有云端环境才能开启二维码支付。本地模式下，管理员用户请进入后台增加算力，非管理员用户请通知管理员。'));
            return;
        }
    } catch (e) {
        console.error('获取配置失败:', e);
    }
    await loadRechargePackages();
}

async function selectRechargePackage(pkg) {
    if (!pkg) return;
    state.selectedRechargePackage = pkg;
    state.rechargeState = 'qrcode';
    state.rechargeQrCodeUrl = '';
    state.rechargeError = '';
    rerenderModals();

    try {
        let paymentIp = '0.0.0.0';
        try {
            const ipResponse = await fetch('https://api.ipify.org?format=json');
            const ipData = await ipResponse.json();
            paymentIp = ipData.ip || '0.0.0.0';
        } catch (e) {
            console.error('获取用户IP失败:', e);
        }

        const data = await api.createWechatPayOrder({
            package_id: pkg.package_id,
            payment_ip: paymentIp,
        });
        if (data.code_url) {
            state.rechargeQrCodeUrl = window.buildPaymentQrUrl(data.code_url, 200);
            state.rechargeState = 'qrcode';
        } else {
            throw new Error(data.error || t('msg_create_pay_order_failed', '创建支付订单失败'));
        }
    } catch (error) {
        console.error('创建支付订单失败:', error);
        state.rechargeError = error.message || t('msg_create_pay_order_failed', '创建支付订单失败');
        state.rechargeState = 'error';
    }
    rerenderModals();
}

function handleAutoDialogueAudioPolling(response) {
    const summary = response && response.audio_auto_generate;
    if (!summary || !summary.enabled) return null;
    const sceneIds = new Set();
    (summary.submitted || []).forEach(item => {
        const sceneId = parseInt(item.scene_id, 10);
        if (Number.isFinite(sceneId)) sceneIds.add(sceneId);
    });
    sceneIds.forEach(sceneId => {
        pollSceneTaskStatus(sceneId);
    });
    const submitted = Number(summary.submitted_count || 0);
    const skipped = Number(summary.skipped_count || 0);
    if (submitted > 0 || skipped > 0) {
        return t('msg_voice_tasks_submitted_skipped', '已提交 {n} 条配音任务，{m} 条跳过')
            .replace('{n}', String(submitted))
            .replace('{m}', String(skipped));
    }
    return null;
}

/**
 * 分区刷新入口。默认 all（仍受 preview busy 保护）。
 * 高频路径请传明确 regions，禁止依赖全量。
 * @param {string|string[]|'all'} [regions]
 * @param {{ forcePreview?: boolean }} [options]
 */
function rerender(regions = 'all', options = {}) {
    refresh(regions, options);
}

/** Agent 流式：只刷对话 log */
function rerenderAgentUi() {
    refresh(REGIONS_AGENT_STREAM);
}

/** 弹窗开闭：只刷 modal 层 */
function rerenderModals() {
    refresh(REGIONS_MODAL);
}

/** 助手面板（输入区/模式/字号等） */
function rerenderAgentPanel() {
    refresh([Region.AGENT_PANEL]);
}

function rerenderAgentUiForScene(sceneId) {
    if (String(state.currentSceneId) === String(sceneId)) rerenderAgentUi();
}

function rerenderAgentPanelForScene(sceneId) {
    if (String(state.currentSceneId) === String(sceneId)) rerenderAgentPanel();
}

function closeSceneDurationMenus(except = null) {
    document.querySelectorAll('[data-scene-duration-combobox]').forEach(combobox => {
        if (combobox === except) return;
        const menu = combobox.querySelector('[data-scene-duration-menu]');
        if (menu) menu.hidden = true;
        combobox.querySelector('[data-scene-duration-input]')?.setAttribute('aria-expanded', 'false');
        combobox.querySelector('[data-action="toggle-scene-duration-menu"]')?.setAttribute('aria-expanded', 'false');
    });
}

function setSceneDurationMenuOpen(combobox, open) {
    if (!combobox) return;
    if (open) closeSceneDurationMenus(combobox);
    const menu = combobox.querySelector('[data-scene-duration-menu]');
    if (!menu) return;
    menu.hidden = !open;
    combobox.querySelector('[data-scene-duration-input]')?.setAttribute('aria-expanded', String(open));
    combobox.querySelector('[data-action="toggle-scene-duration-menu"]')?.setAttribute('aria-expanded', String(open));
}

function focusSceneDurationOption(combobox, fromEnd = false) {
    const options = [...(combobox?.querySelectorAll('[data-scene-duration]') || [])];
    if (!options.length) return;
    const selected = options.findIndex(option => option.getAttribute('aria-selected') === 'true');
    const index = selected >= 0 ? selected : (fromEnd ? options.length - 1 : 0);
    options[index].focus();
}

export async function saveSceneDuration(input) {
    const combobox = input?.closest?.('[data-scene-duration-combobox]');
    const toggle = combobox?.querySelector('[data-action="toggle-scene-duration-menu"]');
    closeSceneDurationMenus();
    const sceneId = Number(input?.dataset?.sceneId);
    const scene = state.scenes.find(item => Number(item.id) === sceneId);
    if (!scene) return false;

    const previousValue = formatSceneDurationInput(scene.duration);
    const duration = parseSceneDuration(input.value);
    if (duration === null) {
        input.value = previousValue;
        showToast(t('msg_duration_non_negative', '时长必须为非负数字'), 'error');
        return false;
    }

    input.value = formatSceneDurationInput(duration);
    // 值未变化：静默返回（存量超上限时长重新输入同一个值不应报错）
    if (duration === Number(scene.duration)) return true;

    // 模型上限（生效实现方档位）：超出则拒绝保存，避免时间轴写 15 秒而模型只出 10 秒。
    // 低于最小档不拦截：按最小档生成并计费、导出时裁剪，代价已在输入框下方提示。
    const maxSeconds = getSceneDurationMax(getSceneDurationTiers(scene));
    if (maxSeconds !== null && duration > maxSeconds) {
        input.value = previousValue;
        showToast(
            t('msg_scene_duration_exceeds_model', '当前模型最长 {max} 秒，无法保存更长的分镜时长')
                .replace('{max}', String(maxSeconds)),
            'error',
        );
        return false;
    }

    if (savingSceneDurationIds.has(sceneId)) return true;

    savingSceneDurationIds.add(sceneId);
    input.disabled = true;
    if (toggle) toggle.disabled = true;
    input.setAttribute('aria-busy', 'true');
    try {
        await api.updateScene(sceneId, { duration });
        applySceneDuration(scene, duration);
        input.value = formatSceneDurationInput(duration);
        syncSceneDurationOptions(combobox, duration);
        syncSceneDurationLimit(scene);

        const regions = [Region.TIMELINE_LIST, Region.GRID, Region.TIMELINE_CHROME];
        if (Number(state.currentSceneId) === sceneId) {
            state.lastPowerSpend = null;
            regions.push(Region.PREVIEW, Region.AGENT_PANEL);
            if (state.showModelConfigModal) regions.push(Region.MODAL);
        }
        rerender(regions);
        showToast(t('msg_scene_duration_updated', '分镜时长已更新'), 'success');
        return true;
    } catch (error) {
        input.value = previousValue;
        showToast(
            `${t('msg_autosave_failed', '自动保存失败')}: ${error?.message || String(error)}`,
            'error',
        );
        return false;
    } finally {
        savingSceneDurationIds.delete(sceneId);
        input.disabled = false;
        if (toggle) toggle.disabled = false;
        input.removeAttribute('aria-busy');
    }
}

function buildQuery(base, params) {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
        if (value !== null && value !== undefined && value !== '') query.set(key, value);
    });
    const qs = query.toString();
    return qs ? `${base}?${qs}` : base;
}

/**
 * 候选媒体可展示 URL：必须是单条路径/URL。
 * 生成中的 ai_tools.image_path 常为逗号拼接的多张参考图，不能当作结果图。
 */
export { isRenderableCandidateUrl } from './scene_candidates.js';

function setCandidateUploadState(sceneId, assetType, uploading) {
    if (!state.candidateUploadsBySceneId) state.candidateUploadsBySceneId = {};
    if (!state.candidateUploadsBySceneId[sceneId]) {
        state.candidateUploadsBySceneId[sceneId] = {};
    }
    state.candidateUploadsBySceneId[sceneId][assetType] = { uploading };
}

function setCandidateDeleteState(sceneId, assetId, deleting) {
    if (!state.candidateDeletesBySceneId) state.candidateDeletesBySceneId = {};
    if (!state.candidateDeletesBySceneId[sceneId]) {
        state.candidateDeletesBySceneId[sceneId] = {};
    }
    if (deleting) {
        state.candidateDeletesBySceneId[sceneId][assetId] = true;
    } else {
        delete state.candidateDeletesBySceneId[sceneId][assetId];
        if (!Object.keys(state.candidateDeletesBySceneId[sceneId]).length) {
            delete state.candidateDeletesBySceneId[sceneId];
        }
    }
}

export function validateCandidateUploadFile(file, assetType) {
    const filename = String(file?.name || '').toLowerCase();
    const extension = filename.includes('.') ? filename.slice(filename.lastIndexOf('.')) : '';
    if (assetType === 'video') {
        return ['.mp4', '.webm'].includes(extension)
            ? ''
            : t('msg_video_format_unsupported', '视频仅支持 MP4、WebM 格式');
    }
    const imageExtensions = ['.jpg', '.jpeg', '.jfif', '.png', '.gif', '.webp'];
    return imageExtensions.includes(extension) || String(file?.type || '').startsWith('image/')
        ? ''
        : t('msg_image_format_unsupported', '仅支持 JPG、PNG、GIF、WebP、JFIF 图片');
}

function isSceneCandidateTaskRunning(status) {
    return [0, 1, 3, 4, 5, 6, '0', '1', '3', '4', '5', '6',
        'pending', 'queued', 'running', 'processing', 'downloading'].includes(status);
}

async function handleCandidateUploadFileChange(input) {
    const file = input.files?.[0];
    const sceneId = Number(input.dataset.sceneId);
    const assetType = input.dataset.candidateUploadInput === 'video' ? 'video' : 'first_frame';
    // 允许用户连续选择同一个文件；先捕获 File，再清空原生 input。
    input.value = '';
    if (!file || !Number.isFinite(sceneId)) return;
    if (state.candidateUploadsBySceneId?.[sceneId]?.[assetType]?.uploading) return;

    const validationError = validateCandidateUploadFile(file, assetType);
    if (validationError) {
        notify(validationError);
        return;
    }

    setCandidateUploadState(sceneId, assetType, true);
    if (String(state.currentSceneId) === String(sceneId)) {
        rerender([Region.CANDIDATES]);
    }

    try {
        const response = await api.uploadSceneAsset(sceneId, file, {
            assetType,
            setSelected: true,
        });
        await loadSceneCandidates(sceneId);

        const listKey = assetType === 'video' ? 'videos' : 'images';
        const candidates = state.sceneCandidates?.[sceneId]?.[listKey] || [];
        let uploaded = candidates.find(item => String(item.id) === String(response.asset_id));
        if (!uploaded) {
            uploaded = {
                id: response.asset_id,
                url: response.result_url || '',
                status: null,
                selected: true,
            };
            candidates.unshift(uploaded);
        }
        candidates.forEach(item => {
            item.selected = String(item.id) === String(response.asset_id);
        });

        const scene = state.scenes.find(item => String(item.id) === String(sceneId));
        applySelectedCandidateToScene(
            scene,
            assetType,
            response.asset_id,
            uploaded.url || response.result_url || '',
        );
        if (scene && assetType === 'first_frame' && (state.chatMode === 'video' || state.chatMode === 'aivideo')) {
            refreshSceneFirstFrameSlot(scene);
        }
        if (String(state.currentSceneId) === String(sceneId)) {
            rerender(
                [Region.PREVIEW, Region.CANDIDATES, Region.AGENT_PANEL, Region.TIMELINE_LIST],
                { forcePreview: true },
            );
        }
        notify(assetType === 'video' ? t('msg_video_uploaded_selected', '视频已上传并选中') : t('msg_scene_image_uploaded_selected', '分镜图已上传并选中'));
    } catch (error) {
        notify(error.message || t('msg_upload_failed_retry', '上传失败，请重试'));
    } finally {
        setCandidateUploadState(sceneId, assetType, false);
        if (String(state.currentSceneId) === String(sceneId)) {
            rerender([Region.CANDIDATES]);
        }
    }
}

async function handleDeleteSceneCandidate(target) {
    const scene = getCurrentScene();
    if (!scene) return;
    const sceneId = Number(scene.id);
    const assetId = Number(target.dataset.candidateDeleteId);
    const assetType = target.dataset.candidateDeleteType === 'video' ? 'video' : 'first_frame';
    if (!Number.isFinite(sceneId) || !Number.isFinite(assetId)) return;
    if (state.candidateDeletesBySceneId?.[sceneId]?.[assetId]) return;

    const listKey = assetType === 'video' ? 'videos' : 'images';
    const candidates = state.sceneCandidates?.[sceneId]?.[listKey] || [];
    const candidate = candidates.find(item => String(item.id) === String(assetId));
    if (candidate && isSceneCandidateTaskRunning(candidate.status)) {
        notify(t('msg_candidate_generating_no_delete', '候选仍在生成中，请完成后再删除'));
        return;
    }

    const mediaLabel = assetType === 'video' ? t('label_video_candidate', '视频候选') : t('label_scene_image_candidate', '分镜图候选');
    const selectedHint = candidate?.selected
        ? '\n' + t('msg_candidate_selected_hint', '这是当前选中项，删除后会自动切换到其他可用候选。')
        : '';
    if (!window.confirm(t('confirm_delete_candidate', '确定删除这个{label}吗？').replace('{label}', mediaLabel) + selectedHint + '\n' + t('msg_irreversible', '此操作不可撤销。'))) return;

    if (assetType === 'video' && candidate?.selected) stopPlayback();
    setCandidateDeleteState(sceneId, assetId, true);
    rerender([Region.CANDIDATES]);

    try {
        await api.deleteSceneAsset(sceneId, assetId);
        await loadSceneCandidates(sceneId);

        const refreshedCandidates = state.sceneCandidates?.[sceneId]?.[listKey] || [];
        const selected = refreshedCandidates.find(item => item.selected) || null;
        if (assetType === 'video') {
            scene.selectedVideoId = selected?.id ?? null;
            scene.videoUrl = selected?.url || '';
            if (!selected && scene.previewAssetType === 'video') {
                scene.previewAssetType = 'first_frame';
            }
        } else {
            scene.selectedFirstFrameId = selected?.id ?? null;
            scene.firstFrameUrl = selected?.url || '';
            if (!selected && scene.previewAssetType === 'first_frame' && scene.videoUrl) {
                scene.previewAssetType = 'video';
            }
            if (state.chatMode === 'video' || state.chatMode === 'aivideo') refreshSceneFirstFrameSlot(scene);
        }

        pollSceneTaskStatus(sceneId);
        if (String(state.currentSceneId) === String(sceneId)) {
            rerender(
                [Region.PREVIEW, Region.CANDIDATES, Region.AGENT_PANEL, Region.TIMELINE_LIST],
                { forcePreview: true },
            );
        }
        notify(t('msg_candidate_deleted', '{label}已删除').replace('{label}', mediaLabel));
    } catch (error) {
        notify(error.message || t('msg_delete_candidate_failed_retry', '删除候选失败，请重试'));
    } finally {
        setCandidateDeleteState(sceneId, assetId, false);
        if (String(state.currentSceneId) === String(sceneId)) {
            rerender([Region.CANDIDATES]);
        }
    }
}

function sceneTaskCancelKey(aiToolId) {
    return aiToolId == null || aiToolId === '' ? '' : String(aiToolId);
}

/** 本地把图片/视频候选与 taskStatus 标成已取消（-2）。同一 ai_tool 多候选（宫格拆分）一并命中。 */
function markSceneTaskCancelled(scene, aiToolId) {
    const key = sceneTaskCancelKey(aiToolId);
    if (!scene || !key) return;
    const bucket = state.sceneCandidates?.[scene.id] || {};
    ['videos', 'images'].forEach((listKey) => {
        (bucket[listKey] || []).forEach((item) => {
            if (sceneTaskCancelKey(item.aiToolId) !== key) return;
            item.status = -2;
            if (!String(item.url || '').trim()) item.url = '';
        });
    });
    if (!scene.taskStatus) scene.taskStatus = {};
    if (sceneTaskCancelKey(scene.taskStatus.video_ai_tool_id) === key) {
        scene.taskStatus.video = -2;
    }
    if (sceneTaskCancelKey(scene.taskStatus.first_frame_ai_tool_id) === key) {
        scene.taskStatus.first_frame = -2;
    }
}

async function refreshPowerAfterTaskCancel() {
    try {
        const power = await api.fetchComputingPower();
        state.computingPower = power.computing_power ?? power.balance ?? state.computingPower;
        rerender([Region.HEADER_POWER]);
    } catch (_) { /* 余额刷新失败不阻断取消结果 */ }
}

async function handleCancelSceneTask(target) {
    const scene = getCurrentScene();
    if (!scene) return;
    const key = sceneTaskCancelKey(target.dataset.aiToolId);
    if (!key) return;
    if (!state.sceneTaskCancelByToolId) state.sceneTaskCancelByToolId = {};
    if (state.sceneTaskCancelByToolId[key]) return;

    const confirmed = window.confirm(t(
        'ai_task_cancel_confirm', '确认取消该排队中的任务？取消后将退还已扣算力。',
    ));
    if (!confirmed) return;

    state.sceneTaskCancelByToolId[key] = 'busy';
    rerender([Region.CANDIDATES]);
    try {
        const result = await api.cancelAiToolTask(key);
        if (!result || !result.success) {
            delete state.sceneTaskCancelByToolId[key];
            notify((result && result.message) || t('ai_task_cancel_failed', '取消任务失败'));
            return;
        }
        if (result.status === 'CANCELLING') {
            state.sceneTaskCancelByToolId[key] = 'cancelling';
            showToast(t('ai_task_cancel_pending', '取消中，当前步骤结束后退还算力'), 'success');
        } else {
            state.sceneTaskCancelByToolId[key] = 'cancelled';
            markSceneTaskCancelled(scene, key);
            const serverMessage = result.message || '';
            if (serverMessage.indexOf('退款处理中') !== -1) {
                showToast(serverMessage, 'warning');
            } else {
                showToast(t('ai_task_cancel_done', '任务已取消，算力将自动退还'), 'success');
            }
            refreshPowerAfterTaskCancel();
        }
        pollSceneTaskStatus(scene.id);
    } catch (error) {
        delete state.sceneTaskCancelByToolId[key];
        notify(error.message || t('ai_task_cancel_failed', '取消任务失败'));
    } finally {
        if (String(state.currentSceneId) === String(scene.id)) {
            rerender([Region.CANDIDATES]);
        }
    }
}

function applySelectedCandidateToScene(scene, assetType, assetId, url) {
    if (!scene) return;
    if (assetType === 'first_frame') {
        scene.selectedFirstFrameId = assetId;
        if (url) scene.firstFrameUrl = url;
        scene.previewAssetType = 'first_frame';
    } else if (assetType === 'video') {
        scene.selectedVideoId = assetId;
        if (url) scene.videoUrl = url;
        scene.previewAssetType = 'video';
    }
}

async function selectSceneCandidate(target, { autoplay = false } = {}) {
    const current = getCurrentScene();
    if (!current) return;
    const candidateType = target.dataset.candidateType;
    const assetType = candidateType === 'video' ? 'video' : 'first_frame';
    const assetId = parseInt(target.dataset.candidateId, 10);
    if (!Number.isFinite(assetId)) return;

    const listKey = assetType === 'video' ? 'videos' : 'images';
    const candidates = state.sceneCandidates?.[current.id]?.[listKey] || [];
    const selected = candidates.find(item => String(item.id) === String(assetId));
    const shouldAutoplay = autoplay && assetType === 'video' && Boolean(selected?.url);
    const selectionSnapshot = shouldAutoplay
        ? captureVideoCandidateSelection(current, candidates)
        : null;

    if (shouldAutoplay) {
        applyVideoCandidateSelection(current, candidates, assetId, selected.url);
        rerender([Region.PREVIEW, Region.CANDIDATES, Region.TIMELINE_LIST], { forcePreview: true });
        const previewVideo = document.querySelector('.preview-wrapper video.preview-media');
        const playPromise = previewVideo?.play();
        if (playPromise?.catch) {
            playPromise.catch(error => {
                console.warn('主预览自动播放被浏览器拒绝，可使用原生 controls 手动播放', error);
            });
        }
    }

    try {
        await api.selectSceneAsset(current.id, assetType, assetId);
    } catch (error) {
        if (selectionSnapshot) {
            restoreVideoCandidateSelection(current, candidates, selectionSnapshot);
            rerender([Region.PREVIEW, Region.CANDIDATES, Region.TIMELINE_LIST], { forcePreview: true });
        }
        throw error;
    }

    if (!shouldAutoplay) {
        applySelectedCandidateToScene(current, assetType, assetId, selected?.url || '');
        candidates.forEach(item => {
            item.selected = String(item.id) === String(assetId);
        });
    }
    if (assetType === 'first_frame' && (state.chatMode === 'video' || state.chatMode === 'aivideo')) {
        refreshSceneFirstFrameSlot(current);
    }
    pollSceneTaskStatus(current.id);
    // 候选选择：预览 + 右侧 +（视频模式时助手首帧槽）
    rerender([Region.PREVIEW, Region.CANDIDATES, Region.AGENT_PANEL, Region.TIMELINE_LIST], { forcePreview: true });
}

async function persistUiConfig() {
    if (!state.storyboardId) return;
    await api.updateStoryboard(state.storyboardId, { config_json: serializeUiConfig() }).catch(() => {});
}

function patchDialogueInState(dialogueId, patch) {
    for (const scene of state.scenes) {
        const dialogue = scene.dialogues.find(item => item.id === dialogueId);
        if (dialogue) {
            Object.assign(dialogue, patch);
            return true;
        }
    }
    return false;
}

// 数值兜底：非法/越界时收敛到 [min, max]，NaN 时用 fallback
function clampNumber(value, min, max, fallback) {
    if (!Number.isFinite(value)) return fallback;
    return Math.min(max, Math.max(min, value));
}

function collectDialoguePayload(row) {
    const characterRaw = row.querySelector('[data-dialogue-field="characterId"]')?.value;
    const text = row.querySelector('[data-dialogue-field="text"]')?.value || '';
    // 语速范围与 IndexTTS duration_factor 接口上限（0.5~2.0）对称，>1 更快
    const speed = clampNumber(parseFloat(row.querySelector('[data-dialogue-field="speed"]')?.value || 1.0), 0.5, 2, 1.0);
    const volume = Math.round(clampNumber(parseInt(row.querySelector('[data-dialogue-field="volume"]')?.value || 100, 10), 0, 100, 100));
    const dialogueId = parseInt(row?.dataset?.dialogueId, 10);
    let emoVec = null;
    if (dialogueId) {
        for (const scene of state.scenes) {
            const d = (scene.dialogues || []).find((item) => item.id === dialogueId);
            if (d) {
                emoVec = d.emoVec ?? null;
                break;
            }
        }
    }
    return {
        character_id: characterRaw ? parseInt(characterRaw, 10) : null,
        text,
        speed,
        volume,
        emo_vec: emoVec,
    };
}

async function saveDialogueFromRow(row, { silent = false } = {}) {
    const dialogueId = parseInt(row.dataset.dialogueId, 10);
    if (!dialogueId) return null;
    const payload = collectDialoguePayload(row);
    const response = await api.updateDialogue(dialogueId, payload);
    // 台词/角色/语速/音量/情感任一变化且已有配音 → 标记旧配音，行内提示重新生成
    let prev = null;
    for (const scene of state.scenes) {
        prev = (scene.dialogues || []).find((item) => item.id === dialogueId) || null;
        if (prev) break;
    }
    const voiceChanged = prev && prev.audioUrl && (
        prev.text !== payload.text
        || (prev.characterId || null) !== payload.character_id
        || Number(prev.speed ?? 1.0) !== payload.speed
        || Number(prev.volume ?? 100) !== payload.volume
        || (prev.emoVec || null) !== (payload.emo_vec ?? null)
    );
    patchDialogueInState(dialogueId, {
        characterId: payload.character_id,
        text: payload.text,
        speed: payload.speed,
        volume: payload.volume,
        emoVec: payload.emo_vec ?? null,
        ...(voiceChanged ? { audioStale: true } : {}),
    });
    if (!silent) {
        notify(t('msg_dialogue_saved', '对话已保存'));
    }
    return response;
}

function pushAgentMessageForScene(sceneId, role, content, meta = {}) {
    if (!content && !meta.status) return;
    appendSceneAgentMessage(sceneId, {
        role,
        content: content || '',
        status: meta.status || '',
        createdAt: new Date().toISOString(),
    });
}

export async function loadSceneAgentMessages(sceneId, skipRerender = false) {
    if (!sceneId) {
        state.agentMessages = [];
        return;
    }
    try {
        const response = await api.fetchSceneAgentChatHistory(sceneId);
        const rows = Array.isArray(response.messages) ? response.messages : [];
        setSceneAgentMessages(sceneId, rows.map(item => ({
            role: item.role || 'assistant',
            content: typeof item.content === 'string'
                ? item.content
                : (item.content?.content || item.content?.message || ''),
            status: item.status || '',
            createdAt: item.timestamp || item.create_at || new Date().toISOString(),
        })));
        if (String(state.currentSceneId) !== String(sceneId)) return;
        // 只刷助手对话区，禁止全量 renderApp
        if (!skipRerender) rerenderAgentUi();
    } catch (error) {
        console.warn('Failed to load storyboard agent chat history', error);
    }
}

function getAgentContent(data) {
    if (!data) return '';
    if (typeof data.content === 'string') return data.content;
    if (data.message) return data.message;
    if (data.error) return data.error;
    if (data.result && typeof data.result === 'string') return data.result;
    if (data.result && data.result.result) return data.result.result;
    return '';
}

async function bindSubmittedAgentTasks(sceneId, projectIds, assetType = 'first_frame') {
    const ids = Array.isArray(projectIds) ? projectIds : [projectIds].filter(Boolean);
    if (!ids.length) return;
    const response = await api.bindAgentImageTask(sceneId, { project_ids: ids, asset_type: assetType });
    const scene = state.scenes.find(item => item.id === sceneId);
    if (response?.selected_asset_id) {
        applySelectedCandidateToScene(scene, assetType, response.selected_asset_id, '');
    }
    await loadSceneCandidates(sceneId).catch(() => {});
    pollSceneTaskStatus(sceneId);
}

function resolveNextVideoUploadRole() {
    const items = state.videoMediaItems || [];
    if (state.videoImageMode === 'multi_reference') {
        if (!items.some(item => item.role === 'first_frame')) return 'first_frame';
        if (!items.some(item => item.role === 'last_frame')) return 'last_frame';
        return 'reference';
    }
    if (!items.some(item => item.role === 'first_frame')) return 'first_frame';
    if (videoModelSupportsLastFrame() && !items.some(item => item.role === 'last_frame')) return 'last_frame';
    return null;
}

async function handleReferenceFileChange(input) {
    if (state.chatMode !== 'video') {
        input.value = '';
        return;
    }
    const files = Array.from(input.files || []);
    if (!files.length) return;
    for (const file of files) {
        if (!canAddVideoMedia()) {
            notify(t('msg_max_images_for_mode', '当前模式最多 {n} 张图片').replace('{n}', String(getMaxVideoMediaCount())));
            break;
        }
        const role = resolveNextVideoUploadRole();
        if (!role) {
            notify(state.videoImageMode === 'first_last_frame'
                ? (videoModelSupportsLastFrame() ? t('msg_first_last_full', '首尾帧已满（最多2张）') : t('msg_model_first_frame_only_one', '该模型仅支持1张首帧'))
                : t('msg_reference_limit_reached', '参考图数量已达上限'));
            break;
        }
        const tempId = `vm_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        const item = createVideoMediaItem({
            id: tempId,
            role,
            source: 'upload',
            url: '',
            thumbnailUrl: '',
            name: file.name,
            uploading: true,
        });
        if (role === 'first_frame') {
            state.videoMediaItems = (state.videoMediaItems || []).filter(m => m.role !== 'first_frame');
            state.videoFirstFrameDismissedSceneId = null;
        }
        if (role === 'last_frame') {
            state.videoMediaItems = (state.videoMediaItems || []).filter(m => m.role !== 'last_frame');
            state.videoLastFrameDismissedSceneId = null;
        }
        state.videoMediaItems = [...(state.videoMediaItems || []), item];
        state.videoMediaItems.sort((a, b) => {
            const order = { first_frame: 0, last_frame: 1, reference: 2 };
            return (order[a.role] ?? 9) - (order[b.role] ?? 9);
        });
        syncReferenceImagesCompat();
        rerenderAgentPanel();
        try {
            const res = await api.uploadReferenceImage(file);
            const current = (state.videoMediaItems || []).find(r => r.id === tempId);
            if (res && res.success && res.url) {
                if (current) {
                    current.url = res.url;
                    current.thumbnailUrl = res.thumbnail_url || res.url;
                    current.uploading = false;
                }
            } else {
                state.videoMediaItems = (state.videoMediaItems || []).filter(r => r.id !== tempId);
                notify((res && res.error) || t('msg_reference_upload_failed', '参考图上传失败'));
            }
        } catch (err) {
            state.videoMediaItems = (state.videoMediaItems || []).filter(r => r.id !== tempId);
            notify(t('msg_reference_upload_failed', '参考图上传失败') + ': ' + (err.message || err));
        }
        syncReferenceImagesCompat();
        rerenderAgentPanel();
    }
    // 重置以允许重复选择同一文件
    input.value = '';
}

function activeFrameMentionPrompt(userText, scene) {
    if (promptHasFrameMention(userText)) return userText;
    return scene?.videoPrompt || '';
}

/** 共享资产库提及数据（提及菜单与胶囊层共用 state.assetMentionItems）。
 *  资产多时不再一次性全量拉取：@ 弹窗资产 tab 改为目录两级懒加载——
 *  先显示分组目录（ensureAssetMentionData 拉一次），点击分组进入组内
 *  资产列表，滚动到近底部翻下一页（loadAssetMentionPage，lite 接口）。
 *  @ 后带了筛选词则不进目录，直接按 keyword 跨组搜索（syncAssetMentionQuery）。
 *  浏览到的条目渐进合并进 assetMentionItems 供胶囊层/提交还原使用。 */
let assetMentionGroupsLoadStarted = false;
function ensureAssetMentionData() {
    if (!window.AssetLibrary) return;
    if (!assetMentionGroupsLoadStarted) {
        assetMentionGroupsLoadStarted = true;
        window.AssetLibrary.fetchMentionGroups().then((res) => {
            state.assetMentionGroups = res.groups || [];
            state.assetMentionUngroupedCount = res.ungroupedCount || 0;
            state.assetMentionGroupsLoaded = true;
            rerenderModals();
        }).catch(() => { assetMentionGroupsLoadStarted = false; });
    }
    // 已处于某分组视图但首屏还没拉过（如切 tab 回来）：补拉
    const view = state.assetMentionView;
    if (view.mode === 'assets' && view.page === 0 && !view.loading) {
        loadAssetMentionPage(1);
    }
}

/** 资产库关键字搜索的防抖句柄（@ 后每敲一个字都请求会打爆接口） */
let assetMentionSearchTimer = null;

function resetAssetMentionView(mode, groupId = null, groupName = '', keyword = '') {
    state.assetMentionView = { mode, groupId, groupName, keyword, page: 0, items: [], hasMore: false, loading: false };
}

function enterAssetMentionGroup(groupId, groupName) {
    resetAssetMentionView('assets', groupId, groupName);
    state.mentionActiveIndex = 0;
    loadAssetMentionPage(1);
}

function backToAssetMentionGroups() {
    resetAssetMentionView('groups');
    state.mentionActiveIndex = 0;
    ensureAssetMentionData();
    rerenderModals();
}

/**
 * 资产库 tab 与筛选词对齐（同 marketing_agent 的 search 模式）：@ 后带了筛选词就走
 * lite 接口的 keyword 跨组搜索；筛选词清空回分组目录。只切视图，重绘由调用方负责。
 */
function syncAssetMentionQuery() {
    if (!state.showMentionPopup || state.mentionTab !== 'asset' || !window.AssetLibrary) return;
    const view = state.assetMentionView;
    const query = state.mentionQuery || '';
    if (query) {
        // 首屏请求失败后视图停在 search 且 page=0：切回 tab 时补拉
        const stale = view.mode !== 'search' || view.keyword !== query;
        if (stale || (view.page === 0 && !view.loading)) {
            resetAssetMentionView('search', null, '', query);
            loadAssetMentionPage(1);
        }
    } else if (view.mode === 'search') {
        resetAssetMentionView('groups');
        ensureAssetMentionData();
        rerenderModals();
    }
}

/** 资产库 tab 上筛选词变化：防抖后再发起跨组搜索（弹窗不在资产 tab 时是空操作） */
function scheduleAssetMentionSearch() {
    if (assetMentionSearchTimer) clearTimeout(assetMentionSearchTimer);
    assetMentionSearchTimer = setTimeout(() => {
        assetMentionSearchTimer = null;
        syncAssetMentionQuery();
    }, ASSET_MENTION_SEARCH_DEBOUNCE_MS);
}

function cancelAssetMentionSearch() {
    if (!assetMentionSearchTimer) return;
    clearTimeout(assetMentionSearchTimer);
    assetMentionSearchTimer = null;
}

/** 拉取当前视图的一页资产（lite 模式）：分组内资产，或 search 模式下按筛选词跨组搜索。
 *  条目渐进合并进 assetMentionItems 池 */
function loadAssetMentionPage(nextPage) {
    const view = state.assetMentionView;
    if (!window.AssetLibrary || view.loading || (view.page >= 1 && !view.hasMore)) return;
    view.loading = true;
    const snapshot = view;  // 防竞态：目录已切走时丢弃过期响应
    window.AssetLibrary.fetchMentionItemsPaged({
        ...(view.mode === 'search' ? { keyword: view.keyword } : { groupId: view.groupId }),
        page: nextPage,
        pageSize: 30,
    }).then((res) => {
        if (state.assetMentionView !== snapshot) return;
        view.items = view.items.concat(res.items);
        view.page = nextPage;
        view.hasMore = res.hasMore;
        const seen = new Set((state.assetMentionItems || []).map((a) => Number(a.id)));
        res.items.forEach((a) => {
            if (!seen.has(Number(a.id))) state.assetMentionItems.push(a);
        });
        view.loading = false;
        rerenderModals();
        syncChatMentionChips();
    }).catch(() => {
        if (state.assetMentionView === snapshot) view.loading = false;
    });
}

/** mention-list 滚动到近底部时翻下一页（scroll 不冒泡，用捕获委托） */
function bindMentionListScroll() {
    document.addEventListener('scroll', (event) => {
        const list = event.target;
        // 只认对话框 @ 弹窗里的列表（提示词下拉的列表也叫 mention-list，走各自的翻页）
        if (!(list instanceof Element) || !list.classList.contains('mention-list') || !list.closest('.mention-popup')) return;
        if (state.mentionTab !== 'asset') return;
        const view = state.assetMentionView;
        if (view.mode === 'groups' || !view.hasMore || view.loading) return;
        // 搜索视图：等当前筛选词的结果到位再翻页，别为过期的关键字翻页
        if (view.mode === 'search' && view.keyword !== (state.mentionQuery || '')) return;
        if (list.scrollHeight - list.scrollTop - list.clientHeight > 60) return;
        loadAssetMentionPage(view.page + 1);
    }, true);
}

/** 以当前光标为触发点打开提及弹窗。@ 不写进正文：之后输入到光标的文字是筛选词，
 *  选中条目时连同筛选词一起替换（见 mention_filter.js）。 */
function openChatMentionPopup(textarea) {
    chatMentionCaret = textarea && typeof textarea.selectionStart === 'number'
        ? textarea.selectionStart
        : (state.inputMessage || '').length;
    state.showMentionPopup = true;
    // 弹窗已开时再次触发（又按了 @）：以当前位置为新触发点，筛选词从头算
    resetChatMentionQuery();
    ensureAssetMentionData();
    syncAssetMentionQuery();
    rerenderModals();
}

/** 筛选词只在一次提及会话内有效：触发点重新定位 / 弹窗关闭时作废。 */
function resetChatMentionQuery() {
    cancelAssetMentionSearch();
    state.mentionQuery = '';
    state.mentionActiveIndex = 0;
}

/** 中文输入法提交 @ 时 key 不是 @，从已写入的字符识别并打开提及框。 */
function consumeChatMentionTrigger(textarea) {
    if (!textarea) return false;
    const stripped = stripMentionTrigger(textarea.value, textarea.selectionStart);
    if (!stripped) return false;
    textarea.value = stripped.value;
    textarea.setSelectionRange(stripped.caret, stripped.caret);
    state.inputMessage = stripped.value;
    chatMentionCaret = stripped.caret;
    resetChatMentionQuery();
    state.showMentionPopup = true;
    ensureAssetMentionData();
    rerenderModals();
    return true;
}

function closeChatMentionPopup() {
    resetChatMentionQuery();
    state.showMentionPopup = false;
    rerenderModals();
}

/** 选中提及条目：在触发点插入 @标记，并连同之后输入的筛选词一起替换。
 *  筛选词已不在触发点上（输入框被重建、正文换成了别的提示词）时会话已过期，
 *  改为插在输入框当前光标处，不按过期位置替换。 */
function insertSelectedChatMention(name) {
    const base = state.inputMessage || '';
    const query = state.mentionQuery || '';
    if (base.slice(chatMentionCaret, chatMentionCaret + query.length) === query) {
        return insertChatMention(base, chatMentionCaret, name, chatMentionCaret + query.length);
    }
    const ta = document.getElementById('chat-textarea');
    const live = ta && typeof ta.value === 'string' ? ta.value : base;
    return insertChatMention(live, ta ? ta.selectionStart : null, name);
}

/** 弹窗打开期间，@ 之后输入到光标的文字即筛选词，列表只留名称命中的条目。
 *  输入空白 / 再次输入 @、或光标退回触发点之前，都视为结束提及：关闭弹窗。 */
function updateChatMentionFilter(textarea) {
    if (!state.showMentionPopup) return;
    const read = readMentionQuery({
        value: state.inputMessage,
        caret: textarea.selectionStart,
        anchor: chatMentionCaret,
    });
    if (!read) {
        closeChatMentionPopup();
        return;
    }
    if (read.query === state.mentionQuery) return;
    state.mentionQuery = read.query;
    state.mentionActiveIndex = 0;
    if (read.query) scheduleAssetMentionSearch();
    else syncAssetMentionQuery();
    rerenderModals();
}

/** 输入法组词中的按键（选字的 Enter / 方向键、删拼音的退格）。
 *  WebKit 下组词确认的 Enter 是 isComposing=false 但 keyCode=229，两个都要看。 */
function isImeComposingKey(event) {
    return Boolean(event.isComposing) || event.keyCode === 229;
}

/** 无修饰键的 Enter，且不是输入法组词确认——只有它才算「发送 / 选中」，
 *  否则正在组词的内容会被当成消息发出。 */
function isPlainEnter(event) {
    if (event.key !== 'Enter') return false;
    if (event.ctrlKey || event.shiftKey || event.altKey || event.metaKey) return false;
    return !isImeComposingKey(event);
}

/** 提及弹窗打开期间的按键处理；返回 true 表示已消费（不再触发发送等默认行为）。 */
function handleChatMentionKey(event, textarea) {
    const key = event.key;
    if (key === 'Escape') {
        event.preventDefault();
        closeChatMentionPopup();
        return true;
    }
    // 组词中的按键是给输入法的，不拦（放行后发送分支同样不认组词 Enter，见 isPlainEnter）
    if (isImeComposingKey(event)) return false;
    // 筛选词已删空再退格：视为取消提及，吃掉这次退格（@ 本就没写进正文，没东西可删）
    if (key === 'Backspace' && !state.mentionQuery) {
        event.preventDefault();
        closeChatMentionPopup();
        return true;
    }
    // 方向键 / Home / End 移动光标：离开筛选词范围就关闭（默认动作完成后才读得到新光标）
    if (MENTION_CARET_MOVE_KEYS.has(key)) {
        setTimeout(() => {
            if (!state.showMentionPopup) return;
            const caret = textarea.selectionStart;
            const inside = caret >= chatMentionCaret
                && caret <= chatMentionCaret + (state.mentionQuery || '').length;
            if (!inside) closeChatMentionPopup();
        }, 0);
        return false;
    }
    if (key === 'ArrowDown' || key === 'ArrowUp') {
        event.preventDefault();
        const buttons = mentionPopupButtons();
        if (buttons.length) {
            const count = buttons.length;
            state.mentionActiveIndex = (state.mentionActiveIndex + (key === 'ArrowDown' ? 1 : -1) + count) % count;
            highlightMentionActive();
        }
        return true;
    }
    if (isPlainEnter(event)) {
        // 弹窗打开时 Enter 是「选中」而不是「发送」：筛到一半误发会白扣算力
        event.preventDefault();
        const buttons = mentionPopupButtons();
        if (!buttons.length) {
            closeChatMentionPopup();
        } else {
            buttons[Math.min(state.mentionActiveIndex, buttons.length - 1)].click();
        }
        return true;
    }
    return false;
}

/**
 * 提及插入后同步输入框并恢复光标。
 * 直接写 DOM，不走 AGENT_PANEL 重绘：整段重建会把 textarea 换成无焦点的
 * 新元素，:focus-within 的高度（168px→72px）先瞬塌再过渡回弹，视觉抖动。
 */
function syncChatMentionInsert(inserted) {
    state.inputMessage = inserted.value;
    chatMentionCaret = inserted.caret;
    const ta = document.getElementById('chat-textarea');
    if (!ta) return;
    ta.value = inserted.value;
    ta.focus();
    const pos = Math.min(Math.max(chatMentionCaret, 0), ta.value.length);
    ta.setSelectionRange(pos, pos);
    syncChatMentionChips();
}

/** 参考模式点名首尾帧但缺图时，在创建任务之前拦住。返回 false 表示已提示。
 *  实现方选择（点名时走首帧参考混合模型）由服务端兼容探测决定，前端不再换绑。 */
function guardFrameMentions(promptText) {
    if (state.videoImageMode !== 'multi_reference') return true;
    const frames = submitVideoFrameUrls(promptText);
    const model = getSelectedVideoModel();
    const code = findFrameMentionError({
        imageMode: state.videoImageMode,
        prompt: promptText,
        firstUrl: frames.frame_first_url,
        lastUrl: frames.frame_last_url,
        model,
    });
    if (code) {
        notify(frameMentionErrorMessage(code, t));
        return false;
    }
    return true;
}

async function sendStoryboardAgentMessage(current) {
    const streamSceneId = current.id;
    if (!streamSceneId || isSceneAgentRunning(streamSceneId)) return;
    let message = (state.inputMessage || '').trim();
    if (!message) {
        notify(t('msg_enter_adjustment', '请输入要调整的内容'));
        return;
    }
    // 社区版下「AI生视频」（智能体）不可用：视频工具未注册到 Agent，调用必报未知工具
    const isCommunity = String(state.editionInfo?.mode || '').toLowerCase() === 'community';
    if (state.chatMode === 'aivideo' && isCommunity) {
        notify(t('msg_aivideo_pro_only', 'AI生视频为商业版特权，请切换到「视频生成」模式（直连生成，社区版可用）'));
        return;
    }
    // 对口型分镜生成视频：必须先有成片配音（MiniMax 口型跟音频走）
    const isDh = String(current?.videoType || current?.video_type || '').toLowerCase() === 'digital_human';
    if (state.chatMode === 'aivideo' && isDh) {
        const hasAudio = (current.dialogues || []).some(d => String(d.audioUrl || d.audio_url || '').trim());
        if (!hasAudio) {
            notify(t('msg_lipsync_need_voiceover', '对口型视频需先生成配音：请到「对话」Tab 生成角色配音后再试'));
            state.activeTab = 'dialogue';
            rerender([Region.LEFT_SIDEBAR]);
            return;
        }
    }
    const llm = resolveSelectedLlmModel();
    const model = typeof llm === 'string' ? llm : (llm?.model || llm?.name || '');
    const modelId = typeof llm === 'object' ? (llm.model_id || llm.id) : null;
    const vendorId = typeof llm === 'object' ? llm.vendor_id : null;
    if (!model || !modelId) {
        notify(t('msg_select_dialogue_model', '请先在模型配置中选择对话模型'));
        state.showModelConfigModal = true;
        state.currentConfigTab = 'dialogue';
        rerenderModals();
        return;
    }

    // AI生视频模式（界面）：必须已选页面齿轮视频模型，后端也会严格校验，不允许依赖 Agent 自选
    if (state.chatMode === 'aivideo') {
        const isDh = String(current?.videoType || current?.video_type || '').toLowerCase() === 'digital_human';
        if (!isDh && (state.selectedVideoTaskId == null || state.selectedVideoTaskId === '')) {
            notify(t('msg_select_video_model', '请先在模型配置中选择视频模型'));
            state.showModelConfigModal = true;
            state.currentConfigTab = 'video';
            rerenderModals();
            return;
        }
    }

    // 共享资产库 @资产:{id} token：仅发送给 API 的文本还原为 markdown 图片
    // （见 web/js/asset_library.js）；本地显示/存档保留原始 token（agent 消息
    // 面板为纯文本渲染，还原文本会显示一长串 markdown 原文）
    const displayMessage = message;
    if (window.AssetLibrary && message.indexOf(window.AssetLibrary.MENTION_PREFIX) >= 0) {
        message = await window.AssetLibrary.resolveMentionTokens(message);
    }

    if (!guardFrameMentions(activeFrameMentionPrompt(message, current))) return;
    startSceneAgentRun(streamSceneId);
    pushAgentMessageForScene(streamSceneId, 'user', displayMessage);
    state.inputMessage = '';
    // 清空输入 + running 态：只刷助手面板
    rerenderAgentPanel();

    try {
        // AI生视频模式：按首尾帧/全能参考组装有序槽位 URL + image_mode + 时长/分辨率/裁剪配置
        const isVideo = state.chatMode === 'aivideo';
        const referenceImageUrls = isVideo ? buildVideoSlotUrls() : [];
        const videoExtras = isVideo ? buildVideoGenerationPayloadExtras(current) : {};
        const thinking = getThinkingParams();
        const response = await api.startSceneAgentChat(streamSceneId, {
            message,
            model,
            model_id: modelId,
            vendor_id: vendorId,
            generation_target: isVideo ? 'video' : 'image',
            // 图片模式由后端按最终参考图清单判定，并从对应 Storyboard 槽位锁定模型。
            image_task_id: null,
            video_task_id: getSelectedVideoTaskId({
                hasInputs: referenceImageUrls.length > 0 || state.videoImageMode === 'multi_reference',
                imageMode: state.videoImageMode,
            }),
            language: localStorage.getItem('zjt_locale') || 'zh-CN',
            enable_thinking: thinking.enable_thinking,
            thinking_effort: thinking.thinking_effort,
            ...(isVideo ? { image_mode: state.videoImageMode || 'first_last_frame', ...videoExtras } : {}),
            ...(isVideo && state.videoImageMode === 'multi_reference' ? submitVideoFrameUrls(activeFrameMentionPrompt(message, current)) : {}),
            ...(referenceImageUrls.length ? { reference_image_urls: referenceImageUrls } : {}),
        });
        const streamTaskId = response.task_id;
        setSceneAgentTaskId(streamSceneId, streamTaskId);
        pushAgentMessageForScene(streamSceneId, 'status', isVideo ? t('msg_scene_video_agent_started', '分镜视频智能体已开始处理') : t('msg_scene_image_agent_started', '分镜图片智能体已开始处理'));
        rerenderAgentUiForScene(streamSceneId);

        api.streamStoryboardAgentTask(streamTaskId, {
            onMessage: async (data) => {
                if (data.type === 'connected' || data.type === 'heartbeat') return;
                if (data.type === 'status') {
                    pushAgentMessageForScene(streamSceneId, 'status', getAgentContent(data) || data.status || t('msg_task_status_updated', '任务状态已更新'));
                } else if (data.type === 'tool_call') {
                    const names = Array.isArray(data.tool_names) ? data.tool_names.join(', ') : '';
                    pushAgentMessageForScene(streamSceneId, 'status', names ? t('msg_calling_tools', '正在调用工具：{names}').replace('{names}', names) : t('msg_calling_gen_tools', '正在调用生成工具'));
                } else if (data.type === 'image_task_submitted') {
                    const ids = data.project_ids || data.projectIds || [];
                    pushAgentMessageForScene(streamSceneId, 'status', getAgentContent(data) || t('msg_image_task_submitted_binding', '图片生成任务已提交，正在绑定到当前分镜'));
                    recordPowerSpend(data, t('label_ai_image', 'AI生图'));
                    rerenderAgentPanelForScene(streamSceneId);
                    try {
                        await bindSubmittedAgentTasks(streamSceneId, ids, 'first_frame');
                        pushAgentMessageForScene(streamSceneId, 'status', t('msg_image_task_bound', '已绑定图片生成任务，右侧资产状态会自动刷新'));
                    } catch (error) {
                        pushAgentMessageForScene(streamSceneId, 'assistant', t('msg_image_task_bind_failed', '图片任务绑定失败：{msg}').replace('{msg}', String(error.message || error)));
                    }
                } else if (data.type === 'video_task_submitted') {
                    const ids = data.project_ids || data.projectIds || [];
                    pushAgentMessageForScene(streamSceneId, 'status', getAgentContent(data) || (data.already_bound
                        ? t('msg_dh_video_task_submitted', '数字人视频任务已提交，正在刷新当前分镜')
                        : t('msg_video_task_submitted_binding', '视频生成任务已提交，正在绑定到当前分镜')));
                    recordPowerSpend(data, t('label_ai_video', 'AI生视频'));
                    rerenderAgentPanelForScene(streamSceneId);
                    try {
                        if (data.already_bound) {
                            await loadSceneCandidates(streamSceneId);
                            pollSceneTaskStatus(streamSceneId);
                            pushAgentMessageForScene(streamSceneId, 'status', t('msg_dh_video_task_linked', '数字人视频任务已关联当前分镜，右侧资产状态会自动刷新'));
                        } else {
                            await bindSubmittedAgentTasks(streamSceneId, ids, 'video');
                            pushAgentMessageForScene(streamSceneId, 'status', t('msg_video_task_bound', '已绑定视频生成任务，右侧资产状态会自动刷新'));
                        }
                    } catch (error) {
                        pushAgentMessageForScene(streamSceneId, 'assistant', t('msg_video_task_bind_failed', '视频任务绑定失败：{msg}').replace('{msg}', String(error.message || error)));
                    }
                } else if (data.type === 'message') {
                    pushAgentMessageForScene(streamSceneId, data.role || 'assistant', getAgentContent(data));
                } else if (data.type === 'error') {
                    const errContent = getAgentContent(data) || (isVideo ? t('msg_scene_video_agent_failed', '分镜视频智能体执行失败') : t('msg_scene_image_agent_failed', '分镜图片智能体执行失败'));
                    pushAgentMessageForScene(streamSceneId, 'assistant', errContent);
                    finishSceneAgentRun(streamSceneId, streamTaskId);
                } else if (data.type === 'done') {
                    const content = getAgentContent(data);
                    if (content) pushAgentMessageForScene(streamSceneId, 'assistant', content);
                    finishSceneAgentRun(streamSceneId, streamTaskId);
                    pollSceneTaskStatus(streamSceneId);
                    loadSceneAgentMessages(streamSceneId, true).catch(() => {});
                }
                // 流式过程只刷对话区，禁止全量 renderApp 打断预览播放
                if (data.type === 'done' || data.type === 'error') {
                    rerenderAgentPanelForScene(streamSceneId);
                } else {
                    rerenderAgentUiForScene(streamSceneId);
                }
            },
            onError: () => {
                pushAgentMessageForScene(streamSceneId, 'assistant', t('msg_connection_lost', '任务连接中断，请稍后查看生成结果或重新发送'));
                finishSceneAgentRun(streamSceneId, streamTaskId);
                rerenderAgentPanelForScene(streamSceneId);
            },
            onClose: () => {
                finishSceneAgentRun(streamSceneId, streamTaskId);
                rerenderAgentPanelForScene(streamSceneId);
            },
        });
    } catch (error) {
        pushAgentMessageForScene(streamSceneId, 'assistant', t('msg_agent_start_failed', '启动智能体失败：{msg}').replace('{msg}', String(error.message || error)));
        finishSceneAgentRun(streamSceneId);
        rerenderAgentPanelForScene(streamSceneId);
    }
}

/**
 * 「视频生成」模式（直连）：完全绕过智能体，直接用选中首帧 + 文本框提示词调
 * POST /scene/{id}/generate-video（社区版可用）。文本框预填 scene.videoPrompt，
 * 用户可编辑；编辑值仅本次使用，不回写 scene.videoPrompt。
 * 提交反馈不走聊天区：底部 toast 就近确认「已提交」，右侧候选区立即插入
 * 「视频生成中」乐观占位卡，成功后由真实资产接管；消耗计入左下角算力提示行。
 * 提交后复用 pollSceneTaskStatus 轮询并回填候选区。
 */
async function sendDirectVideo(current) {
    const sceneId = current.id;
    if (!sceneId) return;
    if (isSceneAgentRunning(sceneId)) {
        showToast(t('msg_scene_task_busy', '当前分镜有任务正在处理中，请稍候'), 'info');
        return;
    }
    // 对口型分镜：提示词/模型由服务端规划（默认动作句、固定 MiniMax H3），
    // 前端不校验提示词与图生视频模型，点发送即一键提交；但必须先有成片配音
    const isDh = String(current?.videoType || current?.video_type || '').toLowerCase() === 'digital_human';
    const firstFrameUrl = current.firstFrameUrl || current.first_frame_url;
    const imageMode = state.videoImageMode || 'first_last_frame';
    // 提交前按当前分镜重建一次槽位：保留用户上传，同时让场景首/尾帧与界面一致。
    // 不能只检查 current.firstFrameUrl——用户刚上传到槽位的首帧尚未写回分镜资产。
    if (!isDh) syncVideoMediaFromScene(current, { resetUploads: false });
    const frameUrls = currentVideoFrameUrls();
    const firstFrameDismissed = state.videoFirstFrameDismissedSceneId != null
        && String(state.videoFirstFrameDismissedSceneId) === String(sceneId);
    const hasSelectedFirstFrameAsset = Boolean(
        current.selectedFirstFrameId || current.selected_first_frame_id
    );
    // 对口型 / 首尾帧必须有可用首帧；全能参考可直接用角色/场景/道具参考图。
    if (isDh && !firstFrameUrl) {
        notify(t('msg_select_first_frame_first', '请先生成并选中首帧图片后再生成视频'));
        return;
    }
    if (
        !isDh && imageMode === 'first_last_frame' && !frameUrls.frame_first_url
        && (firstFrameDismissed || (!firstFrameUrl && !hasSelectedFirstFrameAsset))
    ) {
        notify(t('msg_select_first_frame_first', '请先生成并选中首帧图片后再生成视频'));
        return;
    }
    let prompt = '';
    let videoTaskId = null;
    if (isDh) {
        const hasAudio = (current.dialogues || []).some(d => String(d.audioUrl || d.audio_url || '').trim());
        if (!hasAudio) {
            notify(t('msg_lipsync_need_voiceover', '对口型视频需先生成配音：请到「对话」Tab 生成角色配音后再试'));
            state.activeTab = 'dialogue';
            rerender([Region.LEFT_SIDEBAR]);
            return;
        }
    } else {
        // 视频提示词不能为空（文本框预填 scene.videoPrompt，用户可编辑）
        prompt = (state.inputMessage || '').trim();
        if (!prompt) {
            notify(t('msg_enter_video_prompt', '请输入视频提示词'));
            return;
        }
        // 必须已选视频模型
        videoTaskId = getSelectedVideoTaskId({ hasInputs: true, imageMode });
        if (videoTaskId == null || videoTaskId === '') {
            notify(t('msg_select_video_model', '请先在模型配置中选择视频模型'));
            state.showModelConfigModal = true;
            state.currentConfigTab = 'video';
            rerenderModals();
            return;
        }
    }

    // 共享资产库 @资产:{id} token 提交前还原为 markdown 图片（见 web/js/asset_library.js）
    if (window.AssetLibrary && prompt.indexOf(window.AssetLibrary.MENTION_PREFIX) >= 0) {
        prompt = await window.AssetLibrary.resolveMentionTokens(prompt);
    }
    if (!isDh && !guardFrameMentions(prompt)) return;

    // 占用 running 态（禁用发送按钮防重复提交）；toast 就近确认 + 候选区乐观占位卡即时反馈
    startSceneAgentRun(sceneId);
    const optimisticId = insertOptimisticGeneratingCandidate(sceneId, 'videos');
    showToast(
        isDh
            ? t('msg_lipsync_video_submitted', '对口型视频已提交，右侧候选区生成中')
            : (!firstFrameUrl && imageMode === 'multi_reference'
                ? t('msg_video_submitted_from_reference', '已按参考图提交视频，右侧候选区生成中')
                : t('msg_video_submitted_generating', '视频生成任务已提交，右侧候选区生成中')),
        'info',
    );
    if (!isDh) {
        // 编辑值仅本次使用：提交前先重置文本框回 scene.videoPrompt 基线
        state.inputMessage = current?.videoPrompt || '';
    }
    rerenderAgentPanel();

    try {
        const extras = buildVideoGenerationPayloadExtras(current);
        const config = {
            ratio: state.workflowRatio,
            duration: extras.duration,
            duration_mode: extras.duration_mode,
            resolution: extras.resolution,
            clip_to_audio_duration: extras.clip_to_audio_duration,
        };
        // 对口型：prompt/task_type 由服务端规划（固定 MiniMax H3），前端传 resolution
        if (!isDh) {
            config.task_type = videoTaskId;
            config.prompt = prompt;  // 用户编辑后的提示词（基于 scene.videoPrompt）；后端 data.get('prompt') 优先采用
            config.image_mode = imageMode;
            config.enable_face_mask = getEffectiveEnableFaceMask();
            const extraUrls = buildVideoSlotUrls();
            if (extraUrls.length) config.reference_image_urls = extraUrls;
            if (imageMode === 'first_last_frame') {
                // 有槽位 URL 时显式提交；用户主动移除时传空值，禁止历史资产兜底。
                // 两者都不是则省略字段，让后端按 selected_first_frame_id 解析。
                if (frameUrls.frame_first_url) {
                    config.frame_first_url = frameUrls.frame_first_url;
                } else if (firstFrameDismissed) {
                    config.frame_first_url = '';
                }
                const lastFrameDismissed = state.videoLastFrameDismissedSceneId != null
                    && String(state.videoLastFrameDismissedSceneId) === String(sceneId);
                if (frameUrls.frame_last_url) {
                    config.frame_last_url = frameUrls.frame_last_url;
                } else if (lastFrameDismissed) {
                    config.frame_last_url = '';
                }
            } else if (imageMode === 'multi_reference') {
                Object.assign(config, submitVideoFrameUrls(prompt));
            }
        }
        const result = await api.generateSceneVideo(sceneId, config);
        if (result && result.success === false) {
            throw new Error(result.error || t('msg_submit_failed', '提交失败'));
        }
        // 提交响应自带真实资产 id：乐观占位卡原地接管，后续轮询按同 id 去重不重复
        adoptOptimisticCandidate(sceneId, 'videos', optimisticId, result?.asset_id);
        recordPowerSpend(result, isDh ? t('label_digital_human_video', '数字人视频') : t('label_video', '视频'));
        // 后端已绑定资产（延迟选中：成功后由 task-status 自动切换），刷新候选区并轮询
        await loadSceneCandidates(sceneId).catch(() => {});
        pollSceneTaskStatus(sceneId);
    } catch (error) {
        // 提交阶段即被内容安全拒绝时，错误文案经 notify 直接展示（不弹违规弹窗）
        removeOptimisticCandidate(sceneId, 'videos', optimisticId);
        const submitMsg = (error && error.message != null && error.message !== '') ? String(error.message) : (error ? String(error) : '');
        notify(t('msg_video_gen_failed', '视频生成失败：{msg}').replace('{msg}', submitMsg));
    } finally {
        finishSceneAgentRun(sceneId);
        rerenderAgentPanelForScene(sceneId);
    }
}

/**
 * 提交成功后记录本次算力消耗：写入左下角提示行，并异步刷新右上角余额。
 * 生图路径的消耗字段在响应顶层（视频/智能体事件）或 submission 嵌套对象（生图）里，此处统一兜底。
 * 0/缺失不写（already_bound 等场景无新扣费，保留上次显示）。
 */
function recordPowerSpend(result, label) {
    const submission = result?.submission || {};
    const power = result?.computing_power ?? submission.computing_power_required ?? submission.computing_power_total;
    if (power == null || Number(power) <= 0) return;
    state.lastPowerSpend = { power, label };
    api.fetchComputingPower().then((powerInfo) => {
        state.computingPower = powerInfo?.computing_power ?? powerInfo?.balance ?? state.computingPower;
        patchHeaderPower();
    }).catch(() => {});
}

/**
 * 直连模式（直填生图/视频生成）乐观占位卡：点击发送后立即在候选区顶部插入
 * 「生成中/视频生成中」占位（url 为空即触发占位渲染，render 层零改动），
 * 不等提交接口返回。非数字临时 id 下占位卡天然不可点选、无删除按钮。
 * 提交成功用 adoptOptimisticCandidate 换成真实资产 id（轮询按 id 去重不重复），
 * 失败用 removeOptimisticCandidate 移除；整体覆盖式 loadSceneCandidates 兜底。
 */
function insertOptimisticGeneratingCandidate(sceneId, listKey) {
    if (!state.sceneCandidates) state.sceneCandidates = {};
    if (!state.sceneCandidates[sceneId]) state.sceneCandidates[sceneId] = { images: [], videos: [] };
    const list = state.sceneCandidates[sceneId][listKey] || [];
    const tempId = `optimistic-${Date.now()}`;
    list.unshift({ id: tempId, url: '', status: 0, selected: false, optimistic: true });
    state.sceneCandidates[sceneId][listKey] = list;
    rerender([Region.CANDIDATES]);
    return tempId;
}

function adoptOptimisticCandidate(sceneId, listKey, tempId, realAssetId) {
    if (realAssetId == null || realAssetId === '') return;
    const list = state.sceneCandidates?.[sceneId]?.[listKey] || [];
    const entry = list.find(item => item.id === tempId);
    if (entry) {
        entry.id = String(realAssetId);  // upsertGeneratingCandidate 按 String(id) 去重
        entry.optimistic = false;
    }
}

function removeOptimisticCandidate(sceneId, listKey, tempId) {
    const bucket = state.sceneCandidates?.[sceneId];
    if (!bucket || !Array.isArray(bucket[listKey])) return;
    const next = bucket[listKey].filter(item => item.id !== tempId);
    if (next.length === bucket[listKey].length) return;
    bucket[listKey] = next;
    rerender([Region.CANDIDATES]);
}

/**
 * 生成分镜图响应中带回了"参考图未生效"的角色名单（后端不再静默降级）：
 * - missing_characters：提示词标记了【【角色】】但角色库查不到（幽灵角色）
 * - characters_without_reference：角色在库但没有任何可用参考图
 * 提示用户处理，避免生成的画面缺少角色参考导致形象不一致。
 */
function notifyMissingCharacterReferences(result) {
    if (!result || typeof result !== 'object') return;
    const missing = Array.isArray(result.missing_characters)
        ? result.missing_characters.filter(Boolean) : [];
    const noRef = Array.isArray(result.characters_without_reference)
        ? result.characters_without_reference.filter(Boolean) : [];
    if (!missing.length && !noRef.length) return;
    const parts = [];
    if (missing.length) parts.push(t('msg_char_not_in_library', '「{names}」未在角色库中').replace('{names}', missing.join('、')));
    if (noRef.length) parts.push(t('msg_char_missing_reference', '「{names}」缺参考图').replace('{names}', noRef.join('、')));
    notify(t('msg_reference_not_applied', '部分角色参考未生效：{details}，本次生成已跳过，请到角色管理中处理').replace('{details}', parts.join('；')));
}

/**
 * 「直填生图」模式（直连）：完全绕过智能体，直接用文本框提示词调
 * POST /scene/{id}/generate-image（零 LLM 消耗）。mode='auto' 保留角色/场景参考图注入；
 * prompt 透传且后端优先采用（prompt or context['image_prompt']）。
 * 文本框预填当前分镜画面提示词（composeSceneImagePrompt，用户可编辑）。
 * 提交反馈不走聊天区：底部 toast 就近确认「已提交」，右侧候选区立即插入
 * 「生成中」乐观占位卡，成功后由真实资产接管；消耗计入左下角算力提示行。
 * 提交后复用 pollSceneTaskStatus 轮询并回填候选区。
 *
 * 防重复提交：running 锁（startSceneAgentRun，按 sceneId）必须在第一个
 * await 之前同步占用——mention 解析 / 3D 截图 / 快照 / 场景朝向图 ensure
 * 都是异步前置，若等前置完成才加锁，双击会在前置期间再次通过 running
 * 检查重复提交。mention 解析、前置、提交包在同一 try/catch/finally：
 * 模型缺失、前置异常、提交失败、内容违规都在 finally 解锁；重复点击走
 * 入口处的 running 检查直接返回（不持有锁，也就不会误解锁）。
 */
export async function sendDirectImage(current) {
    const sceneId = current.id;
    if (!sceneId) return;
    if (isSceneAgentRunning(sceneId)) {
        showToast(t('msg_scene_task_busy', '当前分镜有任务正在处理中，请稍候'), 'info');
        return;
    }
    // 生图提示词不能为空（文本框预填分镜画面提示词，预填为空时需手填）
    let prompt = (state.inputMessage || '').trim();
    if (!prompt) {
        notify(t('msg_enter_image_prompt', '请输入生图提示词'));
        return;
    }
    // 第一个 await 之前同步占用 running 态并刷新面板（禁用发送按钮防双击）
    startSceneAgentRun(sceneId);
    rerenderAgentPanel();
    let optimisticId = null;
    try {
        // 共享资产库 @资产:{id} token 提交前还原为 markdown 图片（见 web/js/asset_library.js）
        if (window.AssetLibrary && prompt.indexOf(window.AssetLibrary.MENTION_PREFIX) >= 0) {
            prompt = await window.AssetLibrary.resolveMentionTokens(prompt);
        }
        // 必须已选生图模型（mode='auto' 注入参考图，走图生图/编辑模型槽位）
        const imageTaskId = getSelectedImageTaskId(true);
        if (imageTaskId == null || imageTaskId === '') {
            notify(t('msg_select_image_model', '请先在模型配置中选择生图模型'));
            state.showModelConfigModal = true;
            state.currentConfigTab = 'image';
            rerenderModals();
            return;
        }

        // 3D 空间镜的构图参考图就绪（2026-11-03）：有 three_scene_code 且缺
        // three_shot_ref_image 时先离屏截图+上传+写回；失败 toast 但不阻断
        // （服务端对缺截图的 3D 镜降级纯文字）。
        try {
            const ensured = await ensureThreeShotRefImage(current, { refresh: true });
            if (ensured) showToast(t('msg_three_shot_ready', '已生成本镜 3D 构图参考图'), 'info');
        } catch (error) {
            console.warn('[three-shot] 单镜 3D 截图失败:', error);
        }

        // 3D 空间参考图保鲜：有 3D 空间的分镜先按机位重渲快照（失败不阻断生图）
        await ensureSpatialSnapshotsQuiet([sceneId]);
        // 场景朝向分桶缓存 ensure：机位与场景基准差异大的镜先生成/复用该朝向的
        // t2i 空场景图（桶已存在直接复用绝不重建）；失败静默降级默认照片。
        // 首次建桶需等 t2i 出图（约 1 分钟），提交后 toast 说明等待原因。
        // 2026-12-07 起本镜绿标鸟瞰改为全镜必传（内部已提到 not_needed 之前）。
        await ensureScenePlatesQuiet([sceneId], {
            onSubmitted: () => showToast(
                t('msg_scene_plate_building', '正在首次生成该机位方向的空场景图（约 1 分钟，之后同朝向直接复用）'),
                'info',
            ),
        });
        // 场景顶视图兜底 ensure：主路径是场景照片落库时的后台预生成，这里只处理
        // 「点生图时还没好」——短轮询最多 180s，超时放行，后端注入侧回退默认场景
        // 照片，绝不阻断生图。未就绪给出可见提示（不再静默降级）。
        const [photoTopView, sceneWide] = await Promise.all([
            ensurePhotoTopViewForScene(sceneId),
            ensureSceneWideForScene(sceneId),
        ]);
        if (photoTopView.status === 'generating' || photoTopView.status === 'skipped') {
            showToast(
                t('msg_photo_topview_not_ready_single', '场景顶视图尚未就绪，本次生图先回退场景默认照片；后台生成中，下次生图自动生效'),
                'info',
            );
        }
        // 场景宽幅环境图兜底 ensure：与顶视图并行短轮询（共享 180s 预算），
        // 超时/异常/disabled 一律放行，本次不加宽幅图照常生图。
        if (sceneWide.status === 'generating') {
            showToast(
                t('msg_scene_wide_not_ready_single', '场景宽幅环境图尚未就绪，本次生图暂不加宽幅图；后台生成中，下次生图自动生效'),
                'info',
            );
        }

        // 乐观占位卡/清输入的时机保持原语义：前置全部就绪、真正提交前才插入
        optimisticId = insertOptimisticGeneratingCandidate(sceneId, 'images');
        showToast(t('msg_image_submitted_generating', '生图任务已提交，右侧候选区生成中'), 'info');
        state.inputMessage = '';
        rerenderAgentPanel();

        const result = await api.generateSceneImage(sceneId, {
            asset_type: 'first_frame',
            prompt,  // 用户直填提示词；后端 data.get('prompt') 优先采用
            task_type: imageTaskId,
            ratio: state.workflowRatio,
            mode: 'auto',
        });
        if (result && result.success === false) {
            throw new Error(result.error || t('msg_submit_failed', '提交失败'));
        }
        // 提交响应自带真实资产 id：乐观占位卡原地接管，后续轮询按同 id 去重不重复
        adoptOptimisticCandidate(sceneId, 'images', optimisticId, result?.asset_ids?.[0]);
        recordPowerSpend(result, t('label_image_gen', '生图'));
        notifyMissingCharacterReferences(result);
        // 后端已绑定资产（延迟选中：成功后由 task-status 自动切换），刷新候选区并轮询
        await loadSceneCandidates(sceneId).catch(() => {});
        pollSceneTaskStatus(sceneId);
    } catch (error) {
        // 提交阶段即被内容安全拒绝时，弹「内容违规提醒」弹框（带冷却去重）
        if (optimisticId) removeOptimisticCandidate(sceneId, 'images', optimisticId);
        const submitMsg = (error && error.message != null && error.message !== '') ? String(error.message) : (error ? String(error) : '');
        const cv = typeof window !== 'undefined' ? window.ContentViolation : null;
        if (cv && typeof cv.notify === 'function') {
            try { cv.notify(`sb:${sceneId}:image-submit`, submitMsg); } catch (e) { /* 提醒异常不影响主流程 */ }
        }
        notify(t('msg_image_gen_failed', '生图失败：{msg}').replace('{msg}', submitMsg));
    } finally {
        // 只有锁拥有者（本次调用）走到这里：重复点击在入口处已直接返回
        finishSceneAgentRun(sceneId);
        rerenderAgentPanelForScene(sceneId);
    }
}

/**
 * 解析 checkbox 目标勾选值。
 * - 原生 input[type=checkbox]：走 change 时 checked 已是新值
 * - label / 其它：click 路径有 preventDefault，原生不会翻转，按当前 state 取反
 */
function nextCheckboxState(target, currentEnabled) {
    if (target && typeof target.matches === 'function' && target.matches('input[type="checkbox"]')) {
        return Boolean(target.checked);
    }
    return !currentEnabled;
}

async function handleAction(action, target) {
    const current = getCurrentScene();

    if (action === 'toggle-scene-duration-menu') {
        const combobox = target.closest('[data-scene-duration-combobox]');
        const menu = combobox?.querySelector('[data-scene-duration-menu]');
        if (!combobox || !menu) return;
        const open = menu.hidden;
        setSceneDurationMenuOpen(combobox, open);
        if (open) {
            const input = combobox.querySelector('[data-scene-duration-input]');
            input?.focus({ preventScroll: true });
        }
        return;
    }

    if (action === 'select-scene-duration') {
        const combobox = target.closest('[data-scene-duration-combobox]');
        const input = combobox?.querySelector('[data-scene-duration-input]');
        if (!input || input.disabled) return;
        input.value = formatSceneDurationInput(target.dataset.sceneDuration);
        closeSceneDurationMenus();
        await saveSceneDuration(input);
        if (input.isConnected) input.focus({ preventScroll: true });
        return;
    }

    if (action === 'snap-scene-duration-to-min') {
        // 低于模型最小档的一键吸附：档位由模型实时解析，不把秒数落到 DOM 属性上
        const input = target.closest('.assets-row')?.querySelector('[data-scene-duration-input]');
        if (!input || input.disabled) return;
        const scene = state.scenes.find(item => Number(item.id) === Number(input.dataset.sceneId));
        const minSeconds = scene ? getSceneDurationMin(getSceneDurationTiers(scene)) : null;
        if (!scene || minSeconds === null) return;
        input.value = formatSceneDurationInput(minSeconds);
        closeSceneDurationMenus();
        await saveSceneDuration(input);
        if (input.isConnected) input.focus({ preventScroll: true });
        return;
    }

    if (action === 'enter-batch-selection') {
        if (state.viewMode !== 'grid') return;
        stopPlayback();
        enterBatchSelection();
        rerender([Region.CENTER], { forcePreview: true });
        return;
    }

    if (action === 'exit-batch-selection') {
        exitBatchSelection();
        rerender([Region.CENTER], { forcePreview: true });
        return;
    }

    if (action === 'toggle-batch-scene') {
        const sceneId = Number(target.dataset.id);
        if (!Number.isFinite(sceneId)) return;
        setSceneSelected(sceneId, Boolean(target.checked));
        rerender([Region.CENTER], { forcePreview: true });
        return;
    }

    if (action === 'batch-select-all') {
        selectAllScenes();
        rerender([Region.CENTER], { forcePreview: true });
        return;
    }

    if (action === 'batch-invert-selection') {
        invertSceneSelection();
        rerender([Region.CENTER], { forcePreview: true });
        return;
    }

    if (action === 'batch-clear-selection') {
        clearSceneSelection();
        rerender([Region.CENTER], { forcePreview: true });
        return;
    }

    if (action === 'batch-generate-voiceovers' || action === 'batch-generate-videos' || action === 'batch-generate-images') {
        const sceneIds = getSelectedSceneIds();
        if (!sceneIds.length || state.batchSelection?.submittingAction) return;
        const actionLabel = action === 'batch-generate-voiceovers'
            ? t('label_kind_voiceover', '配音')
            : (action === 'batch-generate-videos' ? t('label_video', '视频') : t('label_scene_image', '分镜图'));
        let confirmMessage = t('confirm_batch_generate', '确定为已选择的 {n} 个分镜批量生成{kind}吗？\n不符合条件的分镜会自动跳过。')
            .replace('{n}', String(sceneIds.length))
            .replace('{kind}', actionLabel);
        if (action === 'batch-generate-images') {
            const summary = getBatchImageSelectionSummary(sceneIds);
            confirmMessage = t('confirm_batch_generate_images', '已选择 {total} 个分镜，其中 {existing} 个已有分镜图、{missing} 个尚未生成。\n继续后会为全部已选分镜生成新的候选图；原图片会保留，生成成功后自动选中新图。')
                .replace('{total}', String(summary.selectedCount))
                .replace('{existing}', String(summary.existingCount))
                .replace('{missing}', String(summary.missingCount));
        }
        if (!window.confirm(confirmMessage)) return;
        setBatchSubmittingAction(action);
        rerender([Region.CENTER], { forcePreview: true });
        try {
            let result;
            if (action === 'batch-generate-voiceovers') result = await batchGenerateVoiceovers(sceneIds);
            else if (action === 'batch-generate-videos') result = await batchGenerateVideos(sceneIds);
            else result = await batchGenerateFirstFrames(sceneIds);
            notify(generationResultMessage(actionLabel, result));
        } finally {
            setBatchSubmittingAction('');
            rerender([Region.CENTER], { forcePreview: true });
        }
        return;
    }

    if (action === 'batch-delete-scenes') {
        const sceneIds = getSelectedSceneIds();
        if (!sceneIds.length || state.batchSelection?.submittingAction) return;
        if (!window.confirm(t('confirm_batch_delete_scenes', '确定删除已选择的 {n} 个分镜吗？\n相关对话和素材也会被删除，此操作不可撤销。').replace('{n}', String(sceneIds.length)))) return;
        setBatchSubmittingAction(action);
        rerender([Region.CENTER], { forcePreview: true });
        try {
            stopPlayback();
            const result = await batchDeleteScenes(sceneIds);
            for (const sceneId of result.deleted_scene_ids || sceneIds) {
                removeSceneFromState(Number(sceneId));
            }
            pruneSceneSelection();
            if (!state.scenes.length) {
                exitBatchSelection();
                state.showGenerateFromScriptDialog = true;
                state.generateFromScriptError = '';
                rerender([...REGIONS_ON_SCENE_STRUCT, Region.MODAL], { forcePreview: true });
            } else {
                rerender(REGIONS_ON_SCENE_STRUCT, { forcePreview: true });
            }
            notify(t('msg_deleted_n_scenes', '已删除 {n} 个分镜').replace('{n}', String(Number(result.deleted_count || sceneIds.length))));
        } finally {
            setBatchSubmittingAction('');
            if (state.scenes.length) rerender([Region.CENTER], { forcePreview: true });
        }
        return;
    }

    if (action === 'request-video-type-switch' && current) {
        if (state.videoTypeSwitch.saving) return;
        const targetType = String(target.dataset.videoType || '');
        if (!['video', 'digital_human'].includes(targetType) || targetType === current.videoType) return;
        if (targetType === 'digital_human') {
            const availability = canSwitchToDigitalHuman(current);
            if (!availability.allowed) {
                notify(availability.reason);
                return;
            }
        }
        state.videoTypeSwitch.targetType = targetType;
        state.videoTypeSwitch.previousType = current.videoType || 'video';
        rerenderModals();
        return;
    }

    if (action === 'cancel-video-type-switch') {
        if (state.videoTypeSwitch.saving) return;
        state.videoTypeSwitch.targetType = null;
        state.videoTypeSwitch.previousType = null;
        rerenderModals();
        return;
    }

    if (action === 'confirm-video-type-switch' && current) {
        if (state.videoTypeSwitch.saving) return;
        const targetType = state.videoTypeSwitch.targetType;
        const previousType = state.videoTypeSwitch.previousType || current.videoType || 'video';
        if (!targetType) return;
        state.videoTypeSwitch.saving = true;
        rerender([Region.MODAL, Region.LEFT_TAB_BODY]);
        let switched = false;
        try {
            const response = await api.switchSceneVideoType(current.id, targetType, previousType);
            applyVideoTypeSwitchResult(current, response);
            await loadSceneCandidates(current.id);
            if (state.chatMode === 'video' || state.chatMode === 'aivideo') {
                ensureVideoImageModeSupported();
                syncVideoMediaFromScene(current, { resetUploads: false });
            }
            switched = true;
            notify(targetType === 'video' ? t('msg_switched_video_mode', '已切换为视频模式') : t('msg_switched_lipsync_mode', '已切换为对口型模式'));
        } catch (error) {
            notify(error?.status === 409
                ? t('msg_scene_modified_conflict', '分镜已被其他操作修改，请刷新后重试')
                : (error.message || t('msg_switch_failed_unchanged', '切换失败，当前模式未改变')));
        } finally {
            state.videoTypeSwitch.saving = false;
            if (switched) {
                state.videoTypeSwitch.targetType = null;
                state.videoTypeSwitch.previousType = null;
            }
            rerender([
                Region.MODAL,
                Region.LEFT_TAB_BODY,
                Region.PREVIEW,
                Region.CANDIDATES,
                Region.TIMELINE_LIST,
                Region.GRID,
                Region.AGENT_PANEL,
            ], { forcePreview: true });
        }
        return;
    }

    if (action === 'auto-complete-missing-frames') {
        if (target.dataset.batchLocked === 'true' || target.getAttribute('aria-disabled') === 'true') {
            const summary = getAutoCompleteSummary();
            const batch = summary.batch;
            // 排队中要说清楚排在第几位：批次创建即 running，只说「正在生成」
            // 会让高峰期的用户以为卡死（2026-12-06 批次 2903）。
            if (batch.queueState === 'waiting_session') {
                notify(t('msg_batch_waiting_session', '分镜图任务在等待重新登录，重新登录后会自动继续。'));
            } else if (batch.queueState === 'queued' && batch.queueAhead > 0) {
                notify(t('msg_batch_queued_ahead', '分镜图任务排队中，前面还有 {n} 个任务，请稍候。')
                    .replace('{n}', String(batch.queueAhead)));
            } else {
                const count = batch.totalCount || summary.missingCount || 0;
                notify(t('msg_scenes_queued_wait', '已有 {n} 个分镜正在排队或生成，请等待当前任务完成。').replace('{n}', String(count)));
            }
            return;
        }
        if (target.disabled) return;
        const result = await autoCompleteMissingFirstFrames();
        // 已有批次被接续时给出反馈，不再静默（区分排队中 / 生成中 / 等待重新登录）
        const takenOverMessage = autoImageBatchTakenOverMessage(result);
        if (takenOverMessage) showToast(takenOverMessage, 'info', 5000);
        return;
    }

    if (action === 'retry-image-batch-failures') {
        if (target.disabled) return;
        await retryFailedImageBatch();
        return;
    }

    if (action === 'auto-complete-missing-videos') {
        if (target.dataset.batchLocked === 'true' || target.getAttribute('aria-disabled') === 'true') {
            notify(t('msg_video_batch_in_progress', '视频批量任务进行中，请稍候。'));
            return;
        }
        if (target.disabled) return;
        // 先弹确认框并异步试算预计算力，用户确认后才真正提交批次
        state.videoBatchConfirm = {
            open: true,
            loading: true,
            estimate: null,
            error: '',
            submitting: false,
        };
        rerenderModals();
        try {
            const estimate = await api.estimateMissingVideosPower(state.storyboardId, {
                ratio: state.workflowRatio,
                task_type: getSelectedVideoTaskId({ hasInputs: true, imageMode: state.videoImageMode }),
                image_mode: state.videoImageMode || 'first_last_frame',
                enable_face_mask: getEffectiveEnableFaceMask(),
            });
            if (!state.videoBatchConfirm.open) return;
            state.videoBatchConfirm.estimate = estimate;
            state.videoBatchConfirm.loading = false;
        } catch (error) {
            if (!state.videoBatchConfirm.open) return;
            // 估价失败不阻断：弹窗降级为「以实际扣费为准」，仍可确认提交
            state.videoBatchConfirm.error = error && error.message ? String(error.message) : '';
            state.videoBatchConfirm.loading = false;
        }
        rerenderModals();
        return;
    }

    if (action === 'cancel-video-batch-submit') {
        if (state.videoBatchConfirm.submitting) return;
        state.videoBatchConfirm = { open: false, loading: false, estimate: null, error: '', submitting: false };
        rerenderModals();
        return;
    }

    if (action === 'confirm-video-batch-submit') {
        if (!state.videoBatchConfirm.open || state.videoBatchConfirm.loading || state.videoBatchConfirm.submitting) return;
        state.videoBatchConfirm.submitting = true;
        rerenderModals();
        try {
            await autoCompleteMissingVideos();
            state.videoBatchConfirm = { open: false, loading: false, estimate: null, error: '', submitting: false };
            rerenderModals();
        } catch (error) {
            state.videoBatchConfirm.submitting = false;
            rerenderModals();
            const errMsg = error && error.message ? String(error.message) : '';
            notify(errMsg || t('msg_batch_video_failed', '批量生成视频失败'));
        }
        return;
    }

    if (action === 'open-generate-from-script') {
        if (state.scenes && state.scenes.length) return;
        if (state.ratioGateActive) return;
        if (state.generateFromScriptTaskId || state.isGeneratingFromScript) {
            if (!reopenGenerateProgressDialog()) {
                state.showGenerateFromScriptDialog = true;
                rerender([Region.MODAL, Region.HEADER, Region.LEFT_TAB_BODY]);
            }
            return;
        }
        state.showGenerateFromScriptDialog = true;
        state.generateFromScriptError = '';
        rerender([Region.MODAL, Region.HEADER, Region.LEFT_TAB_BODY]);
        return;
    }

    if (action === 'set-media-track') {
        const track = target?.dataset?.track;
        const scene = target?.dataset?.scene || '';
        const mediaTarget = target?.dataset?.target || '';
        const typeMap = {
            textToImage: ['textToImageModels', 'selectedTextToImageTaskId', 'storyboard_lastSelectedImageTaskId'],
            imageEdit: ['imageEditModels', 'selectedImageEditTaskId', 'storyboard_lastSelectedImageEditTaskId_v2'],
            textToVideo: ['textToVideoModels', 'selectedTextToVideoTaskId', 'storyboard_lastSelectedTextToVideoTaskId'],
            imageToVideo: ['imageToVideoModels', 'selectedImageToVideoTaskId', 'storyboard_lastSelectedVideoTaskId'],
            referenceToVideo: ['imageToVideoModels', 'selectedReferenceToVideoTaskId', 'storyboard_lastSelectedReferenceToVideoTaskId'],
        };
        const spec = typeMap[mediaTarget];
        if (!spec || !window.ModelCatalog) return;
        const [listKey, field, storageKey] = spec;
        const hit = window.ModelCatalog.findTaskByTrack(state[listKey] || [], scene, state.modelCatalog, track);
        if (!hit || hit.task_id == null) return;
        state[field] = hit.task_id;
        // 档位切换等价于换模型：清实际消耗，左下角回到按新模型的预估显示
        state.lastPowerSpend = null;
        state.selectedImageTaskId = state.selectedTextToImageTaskId;
        state.selectedVideoTaskId = state.selectedImageToVideoTaskId;
        try { localStorage.setItem(storageKey, String(hit.task_id)); } catch {}
        if (state.storyboardId) persistUiConfig().catch(() => {});
        rerender([Region.MODAL, Region.AGENT_PANEL]);
        return;
    }

    if (action === 'set-model-track') {
        const track = target?.dataset?.track;
        const scene = target?.dataset?.scene || 'llm.chat';
        const llmTarget = target?.dataset?.target || 'dialogue';
        if (!window.ModelCatalog || !state.llmModels?.length) return;
        const collapsed = window.ModelCatalog.collapseLlmModels(state.llmModels, scene, state.llmCatalog);
        const hit = window.ModelCatalog.findCollapsedByTrack(collapsed, track);
        const route = hit?.defaultRoute;
        if (!route) return;
        const payload = {
            model: route.name || route.model,
            model_id: route.model_id || route.id,
            vendor_id: route.vendor_id || null,
        };
        if (llmTarget === 'scriptSplit') {
            state.selectedScriptSplitLlmModel = payload;
            resolveSelectedScriptSplitLlmModel();
            try {
                localStorage.setItem('storyboard_lastScriptSplitLlmModel', JSON.stringify(payload));
            } catch {}
        } else {
            state.selectedLlmModel = payload;
            resolveSelectedLlmModel();
            try {
                localStorage.setItem('storyboard_lastSelectedLlmModel', JSON.stringify(payload));
            } catch {}
        }
        applyThinkingDefaultsForModel(state.selectedScriptSplitLlmModel || state.selectedLlmModel);
        if (state.storyboardId) persistUiConfig().catch(() => {});
        rerenderModals();
        return;
    }

    if (action === 'toggle-script-split-t2i') {
        if (state.isGeneratingFromScript) return;
        state.scriptSplitTextToImageOpen = !state.scriptSplitTextToImageOpen;
        rerenderModals();
        return;
    }

    if (action === 'generate-from-script-cancel') {
        if (state.isGeneratingFromScript) return;
        state.showGenerateFromScriptDialog = false;
        state.generateFromScriptError = '';
        rerender([Region.MODAL, Region.HEADER, Region.LEFT_TAB_BODY]);
        return;
    }

    if (action === 'close-generate-progress') {
        // 进行中关闭 = 最小化：仅隐藏弹窗，**不停轮询、不清 taskId/isGeneratingFromScript**，
        // 任务在后端继续，轮询持续更新 Header 徽章进度；点击徽章可重开弹窗。
        // error/暂停态关闭：停止轮询并清理生成态（保留 taskId 供刷新恢复）。
        const wasGenerating = Boolean(state.isGeneratingFromScript);
        if (!wasGenerating) {
            // 非进行中（error/暂停态）：停轮询、清错误
            if (state.generateFromScriptTaskId) {
                stopScriptSplitTaskPolling(state.generateFromScriptTaskId);
            }
            if (generateProgressTimer) {
                clearInterval(generateProgressTimer);
                generateProgressTimer = null;
            }
            state.generateProgressError = '';
        }
        state.showGenerateProgressDialog = false;
        // 同步刷 Header（徽章出现/消失）+ 左栏空态「查看拆分进度」入口
        rerender([Region.MODAL, Region.HEADER, Region.LEFT_TAB_BODY]);
        return;
    }

    if (action === 'reopen-generate-progress') {
        if (!reopenGenerateProgressDialog()) {
            // 无本地 taskId：重新拉 active-task（与 bootstrap 刷新恢复一致）
            if (!state.storyboardId) return;
            api.getActiveScriptSplitTask('storyboard', state.storyboardId).then((activeTask) => {
                if (activeTask && activeTask.task_id) {
                    state.generateFromScriptTaskId = activeTask.task_id;
                    state.generateProgressError = '';
                    state.generateProgressSteps = createGenerateProgressSteps();
                    applyGenerateProgressStatus(activeTask);
                    reopenGenerateProgressDialog();
                    notify(t('msg_split_progress_restored', '已恢复拆分进度'));
                } else {
                    state.showGenerateFromScriptDialog = true;
                    rerenderModals();
                }
            }).catch(() => {
                state.showGenerateFromScriptDialog = true;
                rerenderModals();
            });
        }
        return;
    }

    if (action === 'retry-generate-progress') {
        if (state.generateFromScriptTaskId) {
            stopScriptSplitTaskPolling(state.generateFromScriptTaskId);
            // 清理本地轮询 ID；再次确认时，同配置由后端恢复原任务，配置变化则创建新任务
            state.generateFromScriptTaskId = null;
        }
        if (generateProgressTimer) {
            clearInterval(generateProgressTimer);
            generateProgressTimer = null;
        }
        state.showGenerateProgressDialog = false;
        state.generateProgressError = '';
        state.isGeneratingFromScript = false;
        state.showGenerateFromScriptDialog = true;
        rerenderModals();
        return;
    }

    if (action === 'set-auto-image-sequence-mode') {
        const mode = target.dataset.autoImageSequenceMode;
        if (!['speed', 'balanced', 'quality'].includes(mode) || state.isGeneratingFromScript) return;
        if (mode === 'quality' && state.editionInfo?.mode !== 'enterprise') {
            notify(t('msg_quality_mode_pro_only', '效果模式仅商业版支持，请购买商业版后使用'));
            return;
        }
        state.autoImageSequenceMode = mode;
        syncSequenceModeIntroCards();
        if (state.storyboardId) {
            persistUiConfig().catch(() => {});
        }
        return;
    }

    if (action === 'toggle-script-language-options') {
        if (state.isGeneratingFromScript) return;
        state.scriptLanguageOptionsOpen = !state.scriptLanguageOptionsOpen;
        rerenderModals();
        return;
    }

    if (action === 'generate-from-script-confirm') {
        if (state.isGeneratingFromScript || !state.storyboardId) return;
        const splitModel = resolveSelectedScriptSplitLlmModel();
        if (!splitModel || !splitModel.model || !splitModel.model_id) {
            state.generateFromScriptError = t('msg_select_split_model', '请先选择拆分剧本模型');
            rerenderModals();
            return;
        }
        state.isGeneratingFromScript = true;
        state.generateFromScriptError = '';
        state.showGenerateFromScriptDialog = false;
        state.showGenerateProgressDialog = true;
        state.generateProgressError = '';
        state.generateProgressPercent = 0;
        state.generateProgressMessage = t('msg_submitting_task', '正在提交任务');
        // 进度步骤对应后端真实阶段（见设计文档 §15 状态流程）。
        // 不再用固定 5 秒 setInterval 假进度，改由轮询真实状态驱动。
        state.generateProgressSteps = createGenerateProgressSteps();
        state.generateProgressStepIndex = -1;
        rerenderModals();

        try {
            const thinking = getThinkingParams();
            const submitResp = await api.generateFromScript(state.storyboardId, {
                max_group_duration: state.maxGroupDuration || 15,
                max_shot_duration: state.maxGroupDuration || 15,
                video_gen_mode: state.videoImageMode === 'multi_reference' ? 'multi_reference' : 'first_last_frame',
                total_duration_multiplier: Number(state.totalDurationMultiplier) || 0,
                force_medium_shot: state.forceMediumShot !== false,
                no_bg_music: state.noBgMusic !== false,
                split_multi_dialogue: state.splitMultiDialogue === true,
                dialogue_language: state.scriptDialogueLanguage || '',
                prompt_language: state.scriptPromptLanguage || '',
                model: splitModel.model,
                model_id: splitModel.model_id,
                vendor_id: splitModel.vendor_id,
                enable_thinking: thinking.enable_thinking,
                thinking_effort: thinking.thinking_effort,
                enable_script_split_qc: state.enableScriptSplitQc === true,
                script_split_qc_max_rounds: Number(state.scriptSplitQcMaxRounds) || 2,
                enable_character_variant: state.enableCharacterVariant !== false,
                enable_director_stage: state.enableDirectorStage === true,
                sequence_mode: state.autoImageSequenceMode,
            });
            // 后端返回 202 + { data: { task_id, status, status_url } }
            const taskId = (submitResp && submitResp.data && submitResp.data.task_id) || submitResp.task_id;
            if (!taskId) {
                throw new Error(t('msg_no_task_id', '未返回任务 ID'));
            }
            state.generateFromScriptTaskId = taskId;
            attachGenerateFromScriptPolling(taskId);
        } catch (error) {
            const steps = state.generateProgressSteps || [];
            const idx = state.generateProgressStepIndex;
            if (idx >= 0 && idx < steps.length) {
                steps[idx].status = 'failed';
            }
            state.generateProgressError = error.message || t('msg_generate_scenes_failed', '生成分镜失败');
            state.isGeneratingFromScript = false;
            rerenderModals();
        }
        return;
    }

    if (action === 'add-scene') {
        const response = await api.addScene(state.storyboardId, {
            title: `分镜${state.scenes.length + 1}`,
            duration: 5,
            prompt_json: {},
        });
        addSceneToState(response.scene);
        // 结构变化：只重建 timeline/grid list，不拆 preview
        rerender(REGIONS_ON_SCENE_STRUCT, { forcePreview: true });
        return;
    }

    if (action === 'insert-scene') {
        // in-flight 守卫：智能插入请求飞行中再次点击直接忽略，
        // 避免用户误以为无响应而连点，导致重复调用 LLM 生成多个分镜。
        if (state.isSmartInserting) return;
        // 插入前需弹框确认，用户确认后才真正发起请求（与 duplicate-scene 交互一致）；
        // 智能插入会调用 LLM 生成分镜内容，确认一次覆盖智能/普通两条路径
        if (!window.confirm(t('confirm_insert_scene', '确定在此处插入新分镜吗？（将调用 AI 生成分镜内容）'))) return;
        const prevId = target.dataset.prevId ? parseInt(target.dataset.prevId, 10) : null;
        const nextId = target.dataset.nextId ? parseInt(target.dataset.nextId, 10) : null;
        
        // 检查是否启用智能插入（默认启用，可通过配置关闭）
        const useSmartInsert = state.useSmartInsert !== false;
        
        if (useSmartInsert && (prevId || nextId)) {
            // 智能插入：调用 LLM 生成分镜内容
            try {
                // 显示加载状态
                state.isSmartInserting = true;
                rerender(REGIONS_ON_SCENE_STRUCT, { forcePreview: true });
                showToast(t('msg_ai_inserting_scene', 'AI 正在生成新分镜，请稍候…'), 'info', 6000);
                
                const smartResponse = await api.smartInsertScene(state.storyboardId, {
                    prev_scene_id: prevId,
                    next_scene_id: nextId,
                    world_id: state.worldId,
                });
                
                if (smartResponse.success && smartResponse.scene) {
                    // 后端已创建完整字段的分镜（幕/视角景别/场景/角色等从相邻分镜继承）
                    addSceneToState(smartResponse.scene);
                } else {
                    throw new Error(smartResponse.error || t('msg_smart_insert_failed', '智能插入失败'));
                }
            } catch (error) {
                console.error('智能插入失败:', error);
                // 降级到普通插入
                const response = await api.addScene(state.storyboardId, {
                    title: `分镜${state.scenes.length + 1}`,
                    duration: 5,
                    prompt_json: {},
                    prev_id: prevId,
                    next_id: nextId,
                });
                addSceneToState(response.scene);
            } finally {
                state.isSmartInserting = false;
            }
        } else {
            // 普通插入
            const response = await api.addScene(state.storyboardId, {
                title: `分镜${state.scenes.length + 1}`,
                duration: 5,
                prompt_json: {},
                prev_id: prevId,
                next_id: nextId,
            });
            addSceneToState(response.scene);
        }
        rerender(REGIONS_ON_SCENE_STRUCT, { forcePreview: true });
        return;
    }

    if (action === 'open-spatial-preview') {
        if (!isSpatialGenerationAvailable()) {
            showToast(t('msg_spatial_community_locked', '3D 空间为商业版功能，社区版/开源版暂不可用'), 'info');
            return;
        }
        // 3D 空间布局预览（效果模式 spatial_layout）：弹窗与渲染循环由
        // spatial_3d_preview.js 自管理，不进 rerenderModals，避免重建 canvas。
        const { openSpatial3dPreview } = await import('./spatial_3d_preview.js');
        await openSpatial3dPreview(parseInt(target.dataset.id, 10));
        return;
    }

    if (action === 'duplicate-scene') {
        const sceneId = parseInt(target.dataset.id, 10);
        // in-flight 守卫：复制请求飞行中再次点击（连点/鼠标抖动）直接忽略，
        // 避免后端无幂等保护下连点 N 次复制出 N 份重复分镜。
        if (state.duplicatingSceneId === sceneId) return;
        // 复制前需弹框确认，用户确认后才真正发起请求（与 delete-scene 交互一致）；
        // 确认文案带分镜标题，便于用户辨认要复制的是哪一个分镜
        const duplicatingScene = state.scenes.find((s) => s.id === sceneId);
        if (!window.confirm(duplicatingScene
            ? t('confirm_duplicate_scene_named', '确定复制分镜「{title}」吗？').replace('{title}', duplicatingScene.title)
            : t('confirm_duplicate_scene', '确定复制这个分镜吗？'))) return;
        state.duplicatingSceneId = sceneId;
        rerender(REGIONS_ON_SCENE_STRUCT, { forcePreview: true });
        try {
            const response = await api.duplicateScene(sceneId);
            addSceneToState(response.scene);
            rerender(REGIONS_ON_SCENE_STRUCT, { forcePreview: true });
        } finally {
            state.duplicatingSceneId = null;
            rerender(REGIONS_ON_SCENE_STRUCT, { forcePreview: true });
        }
        return;
    }

    if (action === 'delete-scene') {
        const sceneId = parseInt(target.dataset.id, 10);
        if (!window.confirm(t('msg_confirm_delete_scene', '确定删除这个分镜吗？'))) return;
        stopPlayback();
        await api.deleteScene(sceneId);
        removeSceneFromState(sceneId);
        if (state.scenes.length === 0) {
            state.showGenerateFromScriptDialog = true;
            state.generateFromScriptError = '';
            rerender([...REGIONS_ON_SCENE_STRUCT, Region.MODAL], { forcePreview: true });
            return;
        }
        rerender(REGIONS_ON_SCENE_STRUCT, { forcePreview: true });
        return;
    }

    if (action === 'toggle-view') {
        stopPlayback();
        if (state.viewMode === 'grid') exitBatchSelection();
        state.viewMode = state.viewMode === 'grid' ? 'timeline' : 'grid';
        rerender([Region.CENTER], { forcePreview: true });
        // Grid 返回时间轴后，中栏刚重建，需等布局稳定再将当前选中分镜滚入可见区。
        // 复用点击/键盘切镜的双 rAF，避免 26 等靠后分镜仍停留在时间轴右端。
        const targetSceneId = state.currentSceneId;
        if (state.viewMode === 'timeline' && targetSceneId != null) {
            requestAnimationFrame(() => {
                requestAnimationFrame(() => {
                    if (state.viewMode === 'timeline' && state.currentSceneId === targetSceneId) {
                        scrollTimelineToScene(targetSceneId);
                    }
                });
            });
        }
        await persistUiConfig();
        return;
    }

    if (action === 'toggle-play') {
        togglePlayback();
        return;
    }

    if (action === 'color-first-frame') {
        // 播放中先停播，避免与预览引擎抢 DOM
        if (state.isPlaying) {
            stopPlayback();
        }
        await openFirstFrameColoring(rerender);
        return;
    }

    if (action === 'add-scene-image-to-asset-library') {
        // 当前分镜预览图加入共享资产库（弹窗见 web/js/asset_library.js）
        const imageUrl = target.dataset.imageUrl || '';
        if (!imageUrl || !window.AssetLibrary) return;
        window.AssetLibrary.promptAdd({
            sourceUrl: imageUrl,
            name: (target.dataset.assetName || '').slice(0, 60)
        });
        return;
    }

    if (action === 'toggle-episode-picker') {
        state.showEpisodePicker = !state.showEpisodePicker;
        rerender([Region.HEADER]);
        if (state.showEpisodePicker) {
            ensureEpisodeFoldersLoaded().catch((e) => notify(e.message || t('msg_load_episodes_failed', '加载集列表失败')));
        }
        return;
    }

    if (action === 'switch-episode') {
        const ep = parseInt(target.dataset.episode, 10);
        if (!Number.isFinite(ep) || ep < 1) return;
        const scriptRaw = target.dataset.scriptId;
        const sbRaw = target.dataset.storyboardId;
        navigateToEpisode(ep, {
            scriptId: scriptRaw ? parseInt(scriptRaw, 10) : null,
            storyboardId: sbRaw ? parseInt(sbRaw, 10) : null,
        });
        return;
    }

    if (action === 'switch-episode-custom') {
        const input = document.querySelector('[data-episode-custom-input]');
        const ep = parseInt(input?.value, 10);
        if (!Number.isFinite(ep) || ep < 1) {
            notify(t('msg_invalid_episode', '请输入有效的集数（正整数）'));
            return;
        }
        // 自定义集：同一集有多位创建者时优先进入自己的故事板
        const matches = (state.episodeFolders || []).filter(f => Number(f.episode_number) === ep);
        const folder = matches.find(f => String(f.owner_user_id) === String(state.userId)) || matches[0];
        navigateToEpisode(ep, {
            scriptId: folder?.script_id ? Number(folder.script_id) : null,
            storyboardId: folder?.storyboard_id ? Number(folder.storyboard_id) : null,
        });
        return;
    }

    if (action === 'set-episode-owner-scope') {
        const nextScope = target?.dataset?.scope || 'mine';
        if (!state.isStoryboardAdmin) return;
        if (nextScope !== 'mine' && nextScope !== 'all' && nextScope !== 'user') return;
        state.episodeOwnerScope = nextScope;
        state.episodeOwnerHint = '';
        if (nextScope === 'user' && !String(state.episodeOwnerQuery || '').trim()) {
            state.episodeFolders = [];
            state.episodeFoldersLoaded = true;
            state.episodeOwnerHint = t('msg_owner_query_required', '请输入昵称或账号');
            rerender([Region.HEADER]);
            return;
        }
        state.episodeFoldersLoaded = false;
        state.episodeFoldersLoading = false;
        rerender([Region.HEADER]);
        ensureEpisodeFoldersLoaded(true).catch((e) => notify(e.message || t('msg_load_episodes_failed', '加载集列表失败')));
        return;
    }

    if (action === 'search-episode-owner') {
        if (!state.isStoryboardAdmin) return;
        const input = document.querySelector('[data-episode-owner-input]');
        state.episodeOwnerQuery = input ? input.value : state.episodeOwnerQuery;
        state.episodeOwnerScope = 'user';
        state.episodeOwnerHint = '';
        if (!String(state.episodeOwnerQuery || '').trim()) {
            state.episodeFolders = [];
            state.episodeFoldersLoaded = true;
            state.episodeOwnerHint = t('msg_owner_query_required', '请输入昵称或账号');
            rerender([Region.HEADER]);
            return;
        }
        state.episodeFoldersLoaded = false;
        state.episodeFoldersLoading = false;
        ensureEpisodeFoldersLoaded(true).catch((e) => notify(e.message || t('msg_load_episodes_failed', '加载集列表失败')));
        return;
    }

    if (action === 'toggle-subtitle') {
        // change 路径读 input.checked；label click 路径 preventDefault 后按 state 翻转
        state.subtitleEnabled = nextCheckboxState(target, state.subtitleEnabled);
        const cb = target?.matches?.('input[type="checkbox"]')
            ? target
            : document.querySelector(
                '.timeline-progress-row input[type="checkbox"][data-action="toggle-subtitle"]'
            );
        if (cb) cb.checked = Boolean(state.subtitleEnabled);
        // 播放中仅切换字幕层可见性，不 rerender
        const sub = document.querySelector('.preview-subtitle');
        if (sub) {
            if (!state.subtitleEnabled) {
                sub.hidden = true;
            } else {
                const inner = sub.querySelector('.preview-subtitle-text') || sub;
                if (state.playback?.audioDialogueId != null && inner.textContent) {
                    sub.hidden = false;
                }
            }
        }
        await persistUiConfig();
        return;
    }

    if (action === 'toggle-subtitle-settings') {
        state.showSubtitleSettings = !state.showSubtitleSettings;
        refresh('timelineChrome');
        if (state.showSubtitleSettings) showSubtitleSample();
        else clearSubtitleSample();
        return;
    }

    if (action === 'subtitle-mode') {
        // radio 由 change 委托处理（此处 click 只 preventDefault 防冒泡）
        return;
    }

    if (
        action === 'toggle-force-medium-shot'
        || action === 'toggle-no-bg-music'
        || action === 'toggle-split-multi-dialogue'
        || action === 'toggle-enable-character-variant'
        || action === 'toggle-enable-script-split-qc'
        || action === 'toggle-enable-director-stage'
    ) {
        if (state.isGeneratingFromScript) return;
        if (action === 'toggle-force-medium-shot') {
            state.forceMediumShot = nextCheckboxState(target, state.forceMediumShot);
        } else if (action === 'toggle-no-bg-music') {
            state.noBgMusic = nextCheckboxState(target, state.noBgMusic);
        } else if (action === 'toggle-split-multi-dialogue') {
            state.splitMultiDialogue = nextCheckboxState(target, state.splitMultiDialogue);
        } else if (action === 'toggle-enable-character-variant') {
            state.enableCharacterVariant = nextCheckboxState(target, state.enableCharacterVariant);
        } else if (action === 'toggle-enable-director-stage') {
            // 选项内嵌效果模式卡片：能力不可用时渲染期已禁用，这里兜底拦截程序化事件。
            if (!isSpatialGenerationAvailable()) {
                showToast(t('msg_spatial_community_locked', '3D 空间为商业版功能，社区版/开源版暂不可用'), 'info');
                return;
            }
            state.enableDirectorStage = nextCheckboxState(target, state.enableDirectorStage);
            if (state.enableDirectorStage && state.autoImageSequenceMode !== 'quality') {
                state.autoImageSequenceMode = 'quality';
                syncSequenceModeIntroCards();
            }
        } else {
            state.enableScriptSplitQc = nextCheckboxState(target, state.enableScriptSplitQc);
        }
        await persistUiConfig();
        rerenderModals();
        return;
    }

    if (action === 'toggle-ai') {
        state.aiOptimize = !state.aiOptimize;
        rerenderAgentPanel();
        await persistUiConfig();
        return;
    }

    if (action === 'close-model-config') {
        state.showModelConfigModal = false;
        rerenderModals();
        return;
    }

    if (action === 'save-prompt' && current) {
        const currentPrompt = current.promptJson || {};
        const sceneDescEl = document.querySelector('[data-edit-field="scene_desc"]');
        current.promptJson = {
            perspective: currentPrompt.perspective || '',
            style: currentPrompt.style || '',
            scene_desc: sceneDescEl ? sceneDescEl.value : (currentPrompt.scene_desc || ''),
            character_desc: currentPrompt.character_desc || '',
        };
        await api.updateScenePrompt(current.id, sceneToPromptPayload(current));
        notify(t('msg_prompt_saved', '画面提示词已保存'));
        // 数据已在表单中，无需拆左栏；标题可能影响预览 caption
        rerender([Region.PREVIEW, Region.TIMELINE_LIST]);
        return;
    }

    if (action === 'save-scene' && current) {
        const titleEl = document.querySelector('[data-scene-field="title"]');
        const videoPromptEl = document.querySelector('[data-scene-field="videoPrompt"]');
        if (titleEl) current.title = titleEl.value;
        if (videoPromptEl) current.videoPrompt = videoPromptEl.value;
        await api.updateScene(current.id, sceneToUpdatePayload(current));
        notify(t('msg_scene_saved', '分镜已保存'));
        rerender([Region.LEFT_TAB_BODY, Region.SCENE_CHROME, Region.PREVIEW, Region.TIMELINE_LIST, Region.GRID]);
        return;
    }

    if (action === 'select-character-reference' && current) {
        openReferenceVariantSelector({
            type: 'character',
            sceneId: current.id,
            characterId: target.dataset.characterId || '',
            characterName: target.dataset.characterName || target.textContent || '',
            anchor: target,
            notify,
        });
        return;
    }

    if (action === 'select-location-reference') {
        const sceneId = parseInt(target.dataset.sceneId || target.closest('[data-scene-id]')?.dataset.sceneId, 10);
        openReferenceVariantSelector({
            type: 'location',
            sceneId,
            locationId: target.dataset.locationId || '',
            anchor: target,
            notify,
            openLocationSwitcher: showLocationDropdown,
        });
        return;
    }

    if (action === 'switch-location' || action === 'add-prop' || action === 'remove-location' || action === 'remove-prop') {
        const sceneId = parseInt(target.dataset.sceneId || target.closest('[data-scene-id]')?.dataset.sceneId, 10);
        const sc = state.scenes.find(s => s.id === sceneId);
        if (!sc) return;

        if (action === 'remove-location') {
            sc.location = null;
            clearLocationReferenceSelection(sc);
            await persistSceneLocationProps(sc);
            return;
        }
        if (action === 'remove-prop') {
            const pid = parseInt(target.dataset.propId, 10);
            sc.props = (sc.props || []).filter(p => p.id !== pid);
            await persistSceneLocationProps(sc);
            return;
        }
        if (action === 'switch-location') {
            showLocationDropdown(sc, target);
            return;
        }
        if (action === 'add-prop') {
            showPropDropdown(sc, target);
            return;
        }
    }

    // ==================== 对话操作 ====================
    if (action === 'add-dialogue' && current) {
        const response = await api.addDialogue(current.id, {
            character_id: null, text: '', speed: 1.0, volume: 100,
        });
        addDialogueToState(current.id, response.dialogue);
        rerender([Region.LEFT_TAB_BODY]);
        return;
    }

    if (action === 'save-dialogue') {
        const row = target.closest('[data-dialogue-row]');
        await saveDialogueFromRow(row, { silent: false });
        return;
    }

    if (action === 'delete-dialogue') {
        const dialogueId = parseInt(target.dataset.dialogueId, 10);
        if (!window.confirm(t('confirm_delete_dialogue', '确定删除这句对话吗？'))) return;
        await api.deleteDialogue(dialogueId);
        removeDialogueFromState(dialogueId);
        rerender([Region.LEFT_TAB_BODY]);
        return;
    }

    if (action === 'generate-voiceover') {
        const row = target.closest('[data-dialogue-row]');
        await saveDialogueFromRow(row, { silent: true });
        const dialogueId = parseInt(target.dataset.dialogueId, 10);
        let emoVec = null;
        for (const scene of state.scenes) {
            const d = (scene.dialogues || []).find((item) => item.id === dialogueId);
            if (d) {
                emoVec = d.emoVec || null;
                break;
            }
        }
        // force_regenerate：允许改情感后覆盖已有选中配音
        const voiceConfig = emoVec
            ? { emo_control_method: 2, emo_vec: emoVec, force_regenerate: true }
            : { force_regenerate: true };
        const response = await api.generateDialogueVoiceover(dialogueId, voiceConfig);
        if (response.success) {
            const ownerScene = state.scenes.find(s => (s.dialogues || []).some(d => d.id === dialogueId));
            // 本地立即置为排队中并刷新单行（进度条 + 禁用按钮），不等首次轮询
            patchDialogueInState(dialogueId, { audioStatus: 0, audioError: '' });
            if (ownerScene) {
                updateDialogueRow(ownerScene, dialogueId);
                pollSceneTaskStatus(ownerScene.id);
            }
        }
        notify(response.error || t('msg_voiceover_submitted', '配音任务已提交'));
        return;
    }

    if (action === 'edit-dialogue-emo-vec') {
        const dialogueId = parseInt(target.dataset.dialogueId, 10);
        let dialogue = null;
        for (const scene of state.scenes) {
            dialogue = (scene.dialogues || []).find((item) => item.id === dialogueId) || null;
            if (dialogue) break;
        }
        if (!dialogue) {
            notify(t('msg_dialogue_not_found', '对话不存在'));
            return;
        }
        const { parseEmoVec } = await import('./utils.js');
        state.emoVecEditor = {
            open: true,
            dialogueId,
            values: parseEmoVec(dialogue.emoVec),
            saving: false,
            error: '',
        };
        rerenderModals();
        return;
    }

    if (action === 'close-emo-vec-editor') {
        state.emoVecEditor = {
            open: false,
            dialogueId: null,
            values: [0, 0, 0, 0, 0, 0, 0, 0],
            saving: false,
            error: '',
        };
        rerenderModals();
        return;
    }

    if (action === 'reset-emo-vec-editor') {
        if (!state.emoVecEditor?.open) return;
        state.emoVecEditor = {
            ...state.emoVecEditor,
            values: [0, 0, 0, 0, 0, 0, 0, 0],
            error: '',
        };
        rerenderModals();
        return;
    }

    if (action === 'save-emo-vec-editor') {
        const editor = state.emoVecEditor || {};
        const dialogueId = editor.dialogueId;
        if (!dialogueId) return;
        const { normalizeEmoVec, EMO_VEC_MAX_SUM } = await import('./utils.js');
        const sum = (editor.values || []).reduce((a, b) => a + Number(b || 0), 0);
        if (sum > EMO_VEC_MAX_SUM + 1e-6) {
            state.emoVecEditor = {
                ...editor,
                error: t('msg_emo_vec_sum_exceed', '情感向量总和不能超过') + ' ' + EMO_VEC_MAX_SUM,
            };
            rerenderModals();
            return;
        }
        const emoVec = normalizeEmoVec(editor.values);
        state.emoVecEditor = { ...editor, saving: true, error: '' };
        rerenderModals();
        try {
            await api.updateDialogue(dialogueId, { emo_vec: emoVec });
            // 情感变化且已有配音 → 标记旧配音，行内提示重新生成
            let editing = null;
            for (const scene of state.scenes) {
                editing = (scene.dialogues || []).find((item) => item.id === dialogueId) || null;
                if (editing) break;
            }
            const emoChanged = editing && editing.audioUrl && (editing.emoVec || null) !== (emoVec || null);
            patchDialogueInState(dialogueId, {
                emoVec: emoVec || null,
                ...(emoChanged ? { audioStale: true } : {}),
            });
            state.emoVecEditor = {
                open: false,
                dialogueId: null,
                values: [0, 0, 0, 0, 0, 0, 0, 0],
                saving: false,
                error: '',
            };
            rerenderModals();
            refresh([Region.LEFT_TAB_BODY, Region.MODAL]);
            notify(emoVec ? t('msg_emo_vec_saved', '情感向量已保存') : t('msg_emo_vec_cleared', '情感向量已清空'));
        } catch (e) {
            state.emoVecEditor = {
                ...state.emoVecEditor,
                saving: false,
                error: e.message || t('msg_save_failed', '保存失败'),
            };
            rerenderModals();
            notify(e.message || t('msg_save_failed', '保存失败'));
        }
        return;
    }

    if (action === 'mention') {
        const ta = document.getElementById('chat-textarea');
        if (state.showMentionPopup) {
            closeChatMentionPopup();
            return;
        }
        openChatMentionPopup(ta);
        return;
    }

    // add-reference-image 已在 bindEvents 顶部同步处理（保证文件选择器手势），此处兜底
    if (action === 'add-reference-image') {
        if (state.chatMode !== 'video') return;
        if (!canAddVideoMedia()) {
            notify(t('msg_max_images_for_mode', '当前模式最多 {n} 张图片').replace('{n}', String(getMaxVideoMediaCount())));
            return;
        }
        const fileInput = document.getElementById('reference-file-input');
        if (fileInput) fileInput.click();
        return;
    }

    if (action === 'remove-reference-image' || action === 'remove-video-media') {
        const refId = target.getAttribute('data-video-media-id') || target.getAttribute('data-reference-id');
        if (refId) {
            const removed = (state.videoMediaItems || []).find(r => String(r.id) === String(refId));
            state.videoMediaItems = (state.videoMediaItems || []).filter(r => String(r.id) !== String(refId));
            if (removed?.role === 'first_frame') {
                const scene = getCurrentScene();
                state.videoFirstFrameDismissedSceneId = scene?.id ?? null;
            }
            if (removed?.role === 'last_frame') {
                const scene = getCurrentScene();
                state.videoLastFrameDismissedSceneId = scene?.id ?? null;
            }
            syncReferenceImagesCompat();
            rerenderAgentPanel();
        }
        return;
    }

    if (action === 'restore-scene-first-frame') {
        const scene = getCurrentScene();
        if (!scene) return;
        state.videoFirstFrameDismissedSceneId = null;
        refreshSceneFirstFrameSlot(scene);
        if (!(state.videoMediaItems || []).some(item => item.role === 'first_frame')) {
            syncVideoMediaFromScene(scene, { resetUploads: false });
        }
        rerenderAgentPanel();
        return;
    }

    if (action === 'toggle-video-mode-panel') {
        if (isSceneAgentRunning(current?.id)) return;
        state.showVideoModePanel = !state.showVideoModePanel;
        rerenderAgentPanel();
        return;
    }

    if (action === 'toggle-agent-chat-history') {
        state.agentChatHistoryOpen = !(state.agentChatHistoryOpen !== false);
        rerenderAgentPanel();
        return;
    }

    if (action === 'agent-chat-font-up' || action === 'agent-chat-font-down') {
        const delta = action === 'agent-chat-font-up' ? 1 : -1;
        setAgentChatFontStep((state.agentChatFontStep || 0) + delta);
        // 固定展开态：避免局部刷新丢失 hover 后 textarea 缩回、按钮位置跳动
        state.agentChatLogPinned = true;
        rerenderAgentPanel();
        requestAnimationFrame(() => {
            const btn = document.querySelector(`.ai-chat-section [data-action="${action}"]:not([disabled])`)
                || document.querySelector(`.ai-chat-section [data-action="${action}"]`);
            if (btn && typeof btn.focus === 'function') btn.focus({ preventScroll: true });
        });
        return;
    }

    if (action === 'toggle-media-stack') {
        // 删除/上传按钮自带更具体的 data-action，closest 会优先命中它们，不会进入本分支
        state.mediaStackExpanded = !state.mediaStackExpanded;
        rerenderAgentPanel();
        return;
    }

    if (action === 'toggle-agent-message-expand') {
        const key = target.getAttribute('data-message-key');
        if (!key) return;
        const map = { ...(state.expandedAgentMessageIds || {}) };
        if (map[key]) {
            delete map[key];
        } else {
            map[key] = true;
        }
        // pin 住浮层，避免刷新后丢失 :hover
        state.agentChatLogPinned = true;
        state.expandedAgentMessageIds = map;
        rerenderAgentUi();
        requestAnimationFrame(() => {
            const log = document.querySelector('.agent-chat-log');
            if (!log) return;
            const safe = (window.CSS && typeof CSS.escape === 'function')
                ? CSS.escape(key)
                : String(key).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
            const row = log.querySelector(`[data-message-key="${safe}"]`);
            if (row) row.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
            if (map[key]) log.scrollTop = Math.min(log.scrollHeight, row ? row.offsetTop : log.scrollHeight);
        });
        return;
    }

    if (action === 'set-split-video-gen-mode') {
        if (state.isGeneratingFromScript) return;
        const mode = target.dataset.videoImageMode;
        if (mode !== 'first_last_frame' && mode !== 'multi_reference') return;
        state.videoImageMode = mode;
        clampMaxGroupDurationToSplitModel();
        persistUiConfig().catch(() => {});
        rerenderModals();
        return;
    }

    if (action === 'set-video-image-mode') {
        if (isSceneAgentRunning(current?.id)) return;
        const mode = target.dataset.videoImageMode;
        // 与 renderVideoModeSelector 同口径：按全部视频模型能力并集校验，
        // 不能用当前模式选中模型的能力（首帧模式下会错误拒绝参考生视频）
        const supported = getAvailableVideoImageModes();
        if (!supported.includes(mode)) return;
        state.videoImageMode = mode;
        state.showVideoModePanel = false;
        syncVideoMediaFromScene(getCurrentScene(), { resetUploads: false });
        await persistUiConfig();
        // 图模式决定分镜时长编辑器的管辖模型（首帧→图生视频模型 / 参考→参考视频模型），需同步刷新左栏
        rerender([Region.AGENT_PANEL, Region.LEFT_TAB_BODY]);
        return;
    }

    if (action === 'set-video-resolution') {
        const res = target.dataset.videoResolution;
        if (!res) return;
        state.videoResolution = res;
        // 分辨率影响修饰符倍率 → 清实际值回到预估（后端按新分辨率重算）
        state.lastPowerSpend = null;
        // 选中态位于 modal 内：先即时刷新弹窗，再异步持久化，避免点击后仍显示旧分辨率。
        rerender([Region.MODAL, Region.AGENT_PANEL]);
        await persistUiConfig();
        return;
    }

    if (action === 'toggle-clip-to-audio') {
        state.clipToAudioDuration = nextCheckboxState(target, state.clipToAudioDuration);
        await persistUiConfig();
        // 低于最小档的提示文案随裁剪开关变化（导出是否保留完整视频），同步刷新左栏
        rerender([Region.AGENT_PANEL, Region.LEFT_TAB_BODY]);
        return;
    }

    if (action === 'toggle-enable-face-mask') {
        // 社区版或非 Seedance 模型：不允许改
        if (!isEnterpriseEdition() || !modelNeedsFaceMask()) return;
        if (state.isGeneratingFromScript) return;
        state.enableFaceMask = nextCheckboxState(target, state.enableFaceMask);
        try {
            localStorage.setItem(
                'storyboard_lastEnableFaceMask',
                state.enableFaceMask ? '1' : '0',
            );
        } catch {}
        if (state.storyboardId && state.selectedImageToVideoTaskId != null) {
            try {
                await api.updateMediaPreference(
                    state.storyboardId,
                    'video',
                    'image_to_video',
                    {
                        task_id: state.selectedImageToVideoTaskId,
                        enable_face_mask: getEffectiveEnableFaceMask(),
                    },
                );
            } catch (error) {
                notify(t('msg_face_pref_save_failed', '人脸偏好保存失败: {msg}').replace('{msg}', String(error.message || error)));
            }
        }
        await persistUiConfig().catch(() => {});
        rerenderModals();
        return;
    }

    if (action === 'set-scene-audio-source') {
        // 分镜级音频来源：video=视频原声，tts=对话配音。
        const scene = getCurrentScene();
        if (!scene) return;
        const source = String(target.dataset.audioSource || '');
        if (!['video', 'tts'].includes(source)) return;
        const previous = Boolean(scene.audioEmbedded);
        const next = source === 'video';
        if (previous === next) return;
        stopPlayback();
        scene.audioEmbedded = next;
        try {
            await api.updateScene(scene.id, { audio_embedded: scene.audioEmbedded ? 1 : 0 });
        } catch (e) {
            scene.audioEmbedded = previous;
            rerender([Region.LEFT_TAB_BODY]);
            throw e;
        }
        rerender([Region.LEFT_TAB_BODY]);
        return;
    }

    if (action === 'replace-scene-voice') {
        const scene = getCurrentScene();
        if (!scene) return;
        if (isDigitalHumanScene(scene)) {
            showToast(t('msg_lipsync_no_voice_replace', '对口型分镜不需要替换音色'));
            return;
        }
        if (!String(scene.videoUrl || '').trim()) {
            showToast(t('msg_select_scene_video_first', '请先生成或选中分镜视频'));
            return;
        }
        const prev = state.voiceReplaceBySceneId?.[scene.id];
        const force = ['completed', 'failed', 'skipped', 'wait_confirm'].includes(String(prev?.status || ''));
        try {
            const data = await api.submitSceneVoiceReplace(scene.id, { force });
            if (data.job) {
                if (!state.voiceReplaceBySceneId) state.voiceReplaceBySceneId = {};
                state.voiceReplaceBySceneId[scene.id] = data.job;
            }
            if (!data.success) {
                showToast(data.message || t('msg_voice_replace_unavailable', '无法替换音色'));
                rerender([Region.LEFT_TAB_BODY]);
                return;
            }
            showToast(data.reused ? t('msg_voice_replace_in_progress', '已在替换中') : t('msg_voice_replace_started', '已开始替换音色'));
            rerender([Region.LEFT_TAB_BODY]);
            pollVoiceReplace(scene.id);
        } catch (error) {
            showToast(error.message || t('msg_voice_replace_failed', '替换音色失败'));
        }
        return;
    }

    if (action === 'open-model-config') {
        state.showModelConfigModal = true;
        // 默认根据当前助手模式
        const mode = state.chatMode;
        state.currentConfigTab = mode === 'video' ? 'video' : (mode === 'image' ? 'image' : 'dialogue');
        rerenderModals();
        return;
    }

    // 画风/构图全局编辑已移至 header .header-style-info 点击（data-action=edit-global-style）

    if (action === 'send-ai') {
        if (!current) return;
        // 「视频生成」/「直填生图」模式走直连（不走智能体，社区版可用）；「AI生视频」/「对话改图」走智能体
        if (state.chatMode === 'video') {
            await sendDirectVideo(current);
        } else if (state.chatMode === 'image') {
            await sendDirectImage(current);
        } else {
            await sendStoryboardAgentMessage(current);
        }
        // send 内部已 refresh agent 面板
        return;
    }

    if (action === 'open-power-logs') {
        // 兼容期双写：登录态以 localStorage.auth_token 为准
        if (!state.authToken && !localStorage.getItem('auth_token')) {
            notify(t('msg_login_to_view_power_logs', '请先登录后再查看算力日志'));
            return;
        }
        state.showPowerLogsModal = true;
        rerenderModals();
        return;
    }

    if (action === 'close-power-logs') {
        state.showPowerLogsModal = false;
        try {
            const power = await api.fetchComputingPower();
            state.computingPower = power.computing_power ?? power.balance ?? state.computingPower;
        } catch (_) { /* ignore */ }
        rerender([Region.MODAL, Region.HEADER_POWER]);
        return;
    }

    if (action === 'open-recharge') {
        await openRechargeModal();
        return;
    }

    if (action === 'close-recharge') {
        resetRechargeState();
        rerenderModals();
        return;
    }

    if (action === 'select-recharge-package') {
        const packageId = target.dataset.packageId;
        if (!packageId) return;
        const pkg = (state.rechargePackages || []).find(
            (item) => String(item.package_id) === String(packageId)
        ) || {
            package_id: packageId,
            description: target.dataset.packageDesc || '',
            computing_power: Number(target.dataset.packagePower) || 0,
            price: Number(target.dataset.packagePrice) || 0,
        };
        await selectRechargePackage(pkg);
        return;
    }

    if (action === 'back-to-recharge-packages' || action === 'retry-recharge-packages') {
        await loadRechargePackages();
        return;
    }

    if (action === 'toggle-enable-thinking' || action === 'toggle-enable-thinking-label') {
        state.enableThinking = nextCheckboxState(target, state.enableThinking);
        saveThinkingStateToStorage(true);
        rerenderModals();
        return;
    }

    if (action === 'export-full') {
        try {
            // 是否烧录字幕跟随预览区「字幕」勾选（所见即所得）；
            // 内置 CJK 字体已解决 Windows fontconfig 豆腐块问题。
            // 显示方式与左右边距来自字幕设置（预览所见即所得）。
            const response = await api.exportFullVideo(state.storyboardId, {
                include_subtitles: Boolean(state.subtitleEnabled),
                clip_to_audio_duration: state.clipToAudioDuration !== false,
                subtitle_mode: state.subtitleMode === 'block' ? 'block' : 'smart',
                subtitle_side_margin: normalizedSubtitleMarginRatio(),
            });
            if (!response.success && response.error) {
                notify(response.error);
                return;
            }
            const jobId = response.job_id;
            if (!jobId) {
                notify(response.error || t('msg_export_submit_failed', '导出任务提交失败'));
                return;
            }
            notify(t('msg_full_video_export_submitted', '完整视频导出任务已提交，正在合成并上传…'));
            // 轮询 job → 带 Authorization 取 CDN 重签名地址再原地下载
            const deadline = Date.now() + 30 * 60 * 1000;
            while (Date.now() < deadline) {
                await new Promise(r => setTimeout(r, 2000));
                const job = await api.getExportJob(jobId);
                if (job.status === 'completed' && job.download_url) {
                    await downloadAsAttachment(job.download_url, job.filename || 'storyboard_full.mp4');
                    notify(t('msg_full_video_ready_downloading', '完整视频已生成，已开始下载'));
                    return;
                }
                if (job.status === 'failed') {
                    notify(job.error || t('msg_full_video_export_failed', '完整视频导出失败'));
                    return;
                }
            }
            notify(t('msg_export_timeout', '导出超时，请稍后重试或联系管理员'));
        } catch (e) {
            notify(e.message || t('msg_full_video_export_failed', '完整视频导出失败'));
        }
        return;
    }

    if (action === 'export-scenes') {
        try {
            notify(t('msg_packaging_assets', '正在打包素材并上传图床…'));
            const response = await api.exportAllScenes(state.storyboardId);
            if (!response.success || !response.download_url) {
                notify(response.error || t('msg_asset_export_failed', '素材包导出失败'));
                return;
            }
            await downloadAsAttachment(response.download_url, response.filename || 'storyboard_assets.zip');
            notify(t('msg_asset_export_success', '素材包导出成功，已开始下载'));
        } catch (e) {
            notify(e.message || t('msg_asset_export_failed', '素材包导出失败'));
        }
        return;
    }

    if (action === 'placeholder') {
        notify(t('msg_feature_coming_soon', '该能力正在接入中'));
    }

    if (action === 'edit-global-style') {
        state.showGlobalStyleDialog = true;
        rerenderModals();
        return;
    }

    if (action === 'close-global-style') {
        state.showGlobalStyleDialog = false;
        rerenderModals();
        return;
    }

    if (action === 'save-global-style') {
        const styleEl = document.querySelector('[data-global-field="style"]');
        const newStyle = styleEl ? styleEl.value.trim() : (state.style || '');
        try {
            if (state.storyboardId) {
                await api.updateStoryboard(state.storyboardId, {
                    style: newStyle,
                });
            }
            state.style = newStyle;
            state.showGlobalStyleDialog = false;
            rerender([Region.MODAL, Region.HEADER]);
            notify(t('msg_style_updated', '画风已更新'));
        } catch (e) {
            notify(t('msg_update_failed', '更新失败: {msg}').replace('{msg}', String(e.message || e)));
        }
        return;
    }

    if (action === 'edit-scene') {
        state.sceneEditTargetId = parseInt(target.dataset.id, 10);
        state.sceneEditError = '';
        state.sceneEditSaving = false;
        state.showSceneEditDialog = true;
        rerenderModals();
        return;
    }

    if (action === 'close-scene-edit') {
        state.showSceneEditDialog = false;
        state.sceneEditTargetId = null;
        state.sceneEditError = '';
        state.sceneEditSaving = false;
        rerenderModals();
        return;
    }

    if (action === 'save-scene-edit') {
        const sceneId = state.sceneEditTargetId;
        const scene = state.scenes.find(s => s.id === sceneId);
        if (!scene) return;
        const titleEl = document.querySelector('[data-scene-edit-field="title"]');
        const diffEl = document.querySelector('[data-scene-edit-field="difficulty"]');
        const actEl = document.querySelector('[data-scene-edit-field="act_name"]');
        const newTitle = titleEl ? titleEl.value.trim() : (scene.title || '');
        const newDifficulty = diffEl ? diffEl.value : (scene.difficulty || '');
        const newActName = actEl ? actEl.value.trim() : (scene.actName || '');
        state.sceneEditSaving = true;
        rerenderModals(); // 禁用按钮并显示「保存中…」
        try {
            await api.updateScene(sceneId, {
                title: newTitle,
                difficulty: newDifficulty,
                act_name: newActName,
            });
            // 写回本地 state
            scene.title = newTitle;
            scene.difficulty = newDifficulty;
            scene.actName = newActName;
            // 关闭弹框 + 刷新 grid 卡片（CENTER 在 grid 视图含卡片网格）
            state.showSceneEditDialog = false;
            state.sceneEditTargetId = null;
            state.sceneEditError = '';
            rerender([Region.MODAL, Region.CENTER], { forcePreview: true });
            notify(t('msg_scene_updated', '分镜已更新'));
        } catch (e) {
            state.sceneEditSaving = false;
            state.sceneEditError = e.message || String(e);
            rerenderModals();
        } finally {
            state.sceneEditSaving = false;
        }
        return;
    }
}

/**
 * 加载当前世界下的集列表（剧本 + 故事板 folders）
 */
async function ensureStoryboardAdminKnown() {
    if (state.storyboardAdminKnown) return;
    state.storyboardAdminKnown = true;
    try {
        const role = await api.fetchCurrentUserRole();
        state.isStoryboardAdmin = role === 'admin';
    } catch {
        state.isStoryboardAdmin = false;
    }
}

async function ensureEpisodeFoldersLoaded(force = false) {
    if (!state.worldId) return;
    if (!force && state.episodeFoldersLoaded) return;
    if (state.episodeFoldersLoading) return;
    state.episodeFoldersLoading = true;
    try {
        await ensureStoryboardAdminKnown();
        const scope = state.isStoryboardAdmin ? (state.episodeOwnerScope || 'mine') : '';
        const owner = scope === 'user' ? String(state.episodeOwnerQuery || '').trim() : '';
        if (scope === 'user' && !owner) {
            state.episodeFolders = [];
            state.episodeOwnerHint = t('msg_owner_query_required', '请输入昵称或账号');
            state.episodeFoldersLoaded = true;
            return;
        }
        const result = await api.listStoryboardFolders(state.worldId, { scope, owner });
        const folders = result?.folders || [];
        // 只保留当前世界
        state.episodeFolders = folders.filter(
            f => !state.worldId || Number(f.world_id) === Number(state.worldId)
        );
        state.episodeOwnerHint = result?.message || '';
        state.episodeFoldersLoaded = true;
    } finally {
        state.episodeFoldersLoading = false;
        if (state.showEpisodePicker) rerender([Region.HEADER]);
    }
}

/**
 * 跳转到指定集。无故事板时不传 id，由 bootstrap create get-or-create 新建。
 */
function navigateToEpisode(episodeNumber, options = {}) {
    const ep = parseInt(episodeNumber, 10);
    if (!Number.isFinite(ep) || ep < 1) {
        notify(t('msg_episode_invalid', '集数无效'));
        return;
    }
    if (ep === Number(state.episodeNumber) && !options.force) {
        state.showEpisodePicker = false;
        rerender([Region.HEADER]);
        return;
    }
    if (!state.worldId) {
        notify(t('msg_missing_world_id_switch', '缺少 world_id，无法切换集数'));
        return;
    }

    stopPlayback();
    const params = new URLSearchParams();
    params.set('world_id', String(state.worldId));
    params.set('episode_number', String(ep));
    // 有故事板 id 时直接打开；没有则不传 id，进入页会 POST /create 幂等创建
    if (options.storyboardId) {
        params.set('id', String(options.storyboardId));
    }
    if (options.scriptId) {
        params.set('script_id', String(options.scriptId));
    }
    if (state.workflowId) {
        params.set('workflow_id', String(state.workflowId));
    }
    // 不拼 user_id：storyboard 页面身份只取 localStorage 登录态，URL 里的 user_id 转发后会触发身份一致性 401
    window.location.href = `/storyboard?${params.toString()}`;
}

function handleRoute(route) {
    if (route === 'storyboard-list') {
        window.location.href = '/storyboard-list';
        return;
    }
    if (route === 'script') {
        window.location.href = buildQuery('/script-writer', {
            world_id: state.worldId,
            user_id: state.userId,
        });
        return;
    }
    if (route === 'canvas') {
        const openWorkflowCanvas = (workflowId) => {
            window.location.href = buildQuery('/video-workflow', {
                id: workflowId,
                from_world_id: state.worldId,
                auto_load_script: 'true',
            });
        };
        // 统一走转换接口（幂等）：已关联画布仍存在 → 返回既有画布直接打开；
        // 关联画布已被删除 → 后端自动重建并回写 workflow_id，再打开新画布。
        // 不能只看 state.workflowId 直接跳转——画布被删后会落在「画布不存在」页。
        if (state.storyboardId) {
            // 防重复点击：创建路径进行中再点会产生第二个画布（首个成为孤儿）
            if (handleRoute._convertingCanvas) return;
            handleRoute._convertingCanvas = true;
            api.convertStoryboardToWorkflow(
                state.storyboardId, null, state.maxGroupDuration || 15,
            )
                .then((res) => {
                    state.workflowId = res.workflow_id;
                    // 已关联画布：后端附带增量资产包，暂存给画布页在
                    // loadWorkflow 后合并（storyboard_asset_sync.js）
                    if (res.sync_assets && window.StoryboardAssetSync) {
                        window.StoryboardAssetSync.stash({
                            workflow_id: res.workflow_id,
                            scenes: res.sync_assets.scenes || [],
                        });
                    }
                    openWorkflowCanvas(res.workflow_id);
                })
                .catch((err) => {
                    handleRoute._convertingCanvas = false;
                    showToast(err.message || t('msg_convert_to_workflow_failed', '转换画布失败'), 'error');
                });
            return;
        }
        if (state.workflowId) {
            // 无故事板 id（异常态）但有关联画布：退回直接跳转
            openWorkflowCanvas(state.workflowId);
            return;
        }
        window.location.href = '/video-workflow-list';
    }
}

const RATIO_GATE_ALLOWED_ACTIONS = new Set([
    'select-create-ratio',
    'confirm-create-ratio',
    'cancel-create-ratio',
]);

export function bindEvents() {
    // 悬停大图预览（@ 提及弹窗条目 + 输入框内标记胶囊共用）
    setupHoverPreview();

    // 资产库 @ 弹窗 mention-list 滚动翻页（捕获委托，scroll 不冒泡）
    bindMentionListScroll();

    // 视频预估（后端估价接口异步返回）回填后重渲助手面板的预估行
    onPowerEstimateUpdated(() => rerenderAgentPanel());

    // 鼠标离开分镜助手区：解除浮层 pin，恢复「移出渐隐」
    document.addEventListener('mouseout', (event) => {
        const section = event.target?.closest?.('.ai-chat-section');
        if (!section) return;
        const related = event.relatedTarget;
        // related 为 null 常见于 rerender 拆 DOM 或离开窗口，不能当成「移出助手区」
        if (!related || !(related instanceof Node)) return;
        if (section.contains(related)) return;
        if (!state.agentChatLogPinned) return;
        state.agentChatLogPinned = false;
        section.classList.remove('is-chat-log-pinned');
    });

    document.addEventListener('input', (event) => {
        const input = event.target?.closest?.('[data-episode-owner-input]');
        if (!input) return;
        state.episodeOwnerQuery = input.value;
    });

    document.addEventListener('focusin', (event) => {
        const combobox = event.target?.closest?.('[data-scene-duration-combobox]');
        if (!combobox) closeSceneDurationMenus();
    });

    document.addEventListener('click', async (event) => {
        closeSceneDurationMenus(event.target.closest('[data-scene-duration-combobox]'));
        // 比例门禁：仅放行比例确认相关操作，禁止拆分/生图等一切业务
        if (state.ratioGateActive) {
            const actionEl = event.target.closest('[data-action]');
            const action = actionEl?.dataset?.action || '';
            if (!RATIO_GATE_ALLOWED_ACTIONS.has(action)) {
                event.preventDefault();
                event.stopPropagation();
                return;
            }
            event.preventDefault();
            if (action === 'select-create-ratio') {
                const ratio = actionEl.dataset.ratio || '16:9';
                if (ratio === '16:9' || ratio === '9:16') {
                    state.pendingCreateRatio = ratio;
                    state.ratioConfirmError = '';
                    rerender('all');
                }
                return;
            }
            if (action === 'cancel-create-ratio') {
                if (state.isCreatingStoryboard) return;
                state.ratioConfirmError = t('msg_ratio_not_selected', '未选择视频比例，无法使用故事板');
                state.showRatioConfirmDialog = true;
                state.ratioGateActive = true;
                rerender('all');
                return;
            }
            if (action === 'confirm-create-ratio') {
                if (state.isCreatingStoryboard) return;
                // 通过 state 上注册的 handler 调用，避免动态 import('./bootstrap.js')
                // 触发模块重复求值（HTML 入口带 ?v=，动态 import 解析为无版本号 URL）。
                const continueFn = state.continueCreateWithRatio;
                if (typeof continueFn !== 'function') {
                    state.ratioConfirmError = t('msg_init_incomplete_refresh', '初始化未完成，请刷新页面后重试');
                    rerender('all');
                    return;
                }
                try {
                    await continueFn(state.pendingCreateRatio || '16:9');
                } catch (err) {
                    state.ratioConfirmError = err.message || t('msg_create_storyboard_failed', '创建故事板失败');
                    state.ratioGateActive = true;
                    state.showRatioConfirmDialog = true;
                    rerender('all');
                }
                return;
            }
            return;
        }

        // 集数切换面板：点外部关闭
        if (state.showEpisodePicker && !event.target.closest('[data-episode-switcher]')) {
            state.showEpisodePicker = false;
            rerender([Region.HEADER]);
            // 继续处理本次点击（例如点到分镜）
        }

        // 上传参考图：必须在同步用户手势内触发 fileInput.click()，
        // 且 stopPropagation，避免父级 toggle-media-stack + preventDefault 吞掉点击
        const addRefTarget = event.target.closest('[data-action="add-reference-image"]');
        if (addRefTarget) {
            event.preventDefault();
            event.stopPropagation();
            if (addRefTarget.disabled || addRefTarget.getAttribute('aria-disabled') === 'true') return;
            if (state.chatMode !== 'video') return;
            if (!canAddVideoMedia()) {
                notify(t('msg_max_images_for_mode', '当前模式最多 {n} 张图片').replace('{n}', String(getMaxVideoMediaCount())));
                return;
            }
            const fileInput = document.getElementById('reference-file-input');
            if (fileInput) fileInput.click();
            return;
        }

        // 文件选择器必须在同步用户手势中触发，否则部分浏览器会拦截。
        const candidateUploadTarget = event.target.closest('[data-action="upload-scene-candidate"]');
        if (candidateUploadTarget) {
            event.preventDefault();
            event.stopPropagation();
            if (candidateUploadTarget.disabled) return;
            const assetType = candidateUploadTarget.dataset.candidateUploadType;
            const fileInput = candidateUploadTarget.closest('.candidate-section')
                ?.querySelector(`[data-candidate-upload-input="${assetType}"]`);
            fileInput?.click();
            return;
        }

        const candidateDeleteTarget = event.target.closest('[data-action="delete-scene-candidate"]');
        if (candidateDeleteTarget) {
            event.preventDefault();
            event.stopPropagation();
            if (candidateDeleteTarget.disabled) return;
            await handleDeleteSceneCandidate(candidateDeleteTarget);
            return;
        }

        // 必须早于候选卡选中：取消按钮在 data-candidate-id 卡片内部。
        // 不用 .ai-task-cancel-btn：时间轴脚本的捕获监听会把非画布节点的点击吞掉。
        const candidateCancelTarget = event.target.closest('[data-action="cancel-scene-task"]');
        if (candidateCancelTarget) {
            event.preventDefault();
            event.stopPropagation();
            if (candidateCancelTarget.disabled) return;
            await handleCancelSceneTask(candidateCancelTarget);
            return;
        }

        const routeTarget = event.target.closest('[data-route]');
        if (routeTarget) {
            handleRoute(routeTarget.dataset.route);
            return;
        }

        const sceneTarget = event.target.closest('[data-scene]');
        const actionTarget = event.target.closest('[data-action]');
        const candidateTarget = event.target.closest('[data-candidate-id][data-candidate-type]');
        if (candidateTarget) {
            event.preventDefault();
            const candidatePlayTarget = event.target.closest('[data-candidate-play]');
            try {
                await selectSceneCandidate(candidateTarget, {
                    autoplay: Boolean(
                        candidatePlayTarget
                        && candidateTarget.dataset.candidateType === 'video'
                    ),
                });
            } catch (error) {
                notify(error.message || t('msg_select_candidate_failed', '选择候选图失败'));
            }
            return;
        }

        if (sceneTarget && !actionTarget) {
            const sceneId = parseInt(sceneTarget.dataset.scene, 10);
            if (isBatchSelectionActive()) {
                if (state.batchSelection?.submittingAction) return;
                toggleSceneSelected(sceneId);
                rerender([Region.CENTER], { forcePreview: true });
                return;
            }
            stopPlayback();
            state.currentSceneId = sceneId;
            // 选中 = 播放起点：对齐时间轴偏移，并清除 ended，避免再点播放从片头重来
            syncSelectionToTimeline(sceneId);
            activateSceneAgentMessages(sceneId);
            state.referenceImages = [];
            state.showVideoModePanel = false;
            state.mediaStackExpanded = false;
            state.expandedAgentMessageIds = {};
            const scene = state.scenes.find(s => s.id === sceneId) || null;
            if (state.chatMode === 'video' || state.chatMode === 'aivideo') {
                ensureVideoImageModeSupported();
                syncVideoMediaFromScene(scene, { resetUploads: true });
            } else {
                state.videoMediaItems = [];
                state.videoFirstFrameDismissedSceneId = null;
                state.videoLastFrameDismissedSceneId = null;
            }
            // 直连「视频生成」模式：切分镜后文本框同步为新分镜的视频提示词
            if (state.chatMode === 'video') {
                state.inputMessage = scene?.videoPrompt || '';
            } else if (state.chatMode === 'image') {
                // 直填生图：切分镜后文本框同步为新分镜的画面提示词
                state.inputMessage = composeSceneImagePrompt(scene);
            }
            // 切分镜（时长/模型上下文变化）→ 左下角提示行回到预估显示
            state.lastPowerSpend = null;
            // 分区刷新：左栏+预览+候选+时间轴，禁止整页 renderApp
            rerender(REGIONS_ON_SCENE_CHANGE, { forcePreview: true });
            hydrateVoiceReplace(sceneId);
            // 布局稳定后滚到当前缩略图（点击切镜与键盘一致）
            requestAnimationFrame(() => {
                requestAnimationFrame(() => scrollTimelineToScene(sceneId));
            });
            // 异步加载该 scene 的候选资产
            (async () => {
                try {
                    const historyPromise = loadSceneAgentMessages(sceneId, true).catch(() => {});
                    await loadSceneCandidates(sceneId);
                    await historyPromise;
                    if ((state.chatMode === 'video' || state.chatMode === 'aivideo') && state.currentSceneId === sceneId) {
                        refreshSceneFirstFrameSlot(getCurrentScene());
                    }
                    if (state.currentSceneId !== sceneId) return;
                    rerender([Region.CANDIDATES, Region.AGENT_PANEL, Region.PREVIEW], { forcePreview: true });
                } catch (e) {
                    // 静默失败，不影响主流程
                }
            })();
            return;
        }

        // 点击空白关闭视频模式面板
        if (state.showVideoModePanel && !event.target.closest('[data-video-mode-panel]') && !event.target.closest('[data-action="toggle-video-mode-panel"]')) {
            state.showVideoModePanel = false;
            if (!actionTarget && !sceneTarget) {
                rerenderAgentPanel();
                return;
            }
        }

        // 点击媒体栈外部时收起展开态
        if (state.mediaStackExpanded && !event.target.closest('.media-stack')) {
            state.mediaStackExpanded = false;
            if (!actionTarget && !sceneTarget) {
                rerenderAgentPanel();
                return;
            }
            // 有其它 action 时只改状态，后续 handler 会 refresh
        }

        // Handle model config tabs (must be before action guard since tabs have no data-action)
        const configTabTarget = event.target.closest('[data-config-tab]');
        if (configTabTarget) {
            const tab = configTabTarget.dataset.configTab;
            state.currentConfigTab = tab;
            rerenderModals();
            return;
        }

        if (!actionTarget) return;
        // checkbox：禁止 preventDefault，否则原生勾选被取消，再读 checked 会得到旧值导致无法撤销。
        // 改由下方 change 监听处理（target.checked 已是用户意图）。
        if (actionTarget.matches('input[type="checkbox"]')) {
            return;
        }
        event.preventDefault();
        try {
            await handleAction(actionTarget.dataset.action, actionTarget);
        } catch (error) {
            notify(error.message || t('msg_operation_failed', '操作失败'));
        }
    });

    // checkbox data-action：原生切换完成后同步 state（与 click preventDefault 解耦）
    document.addEventListener('change', async (event) => {
        const target = event.target;
        if (!target || typeof target.matches !== 'function') return;
        if (!target.matches('input[type="checkbox"][data-action]')) return;
        const action = target.dataset.action;
        if (!action) return;
        try {
            await handleAction(action, target);
        } catch (error) {
            notify(error.message || t('msg_operation_failed', '操作失败'));
        }
    });

    // 分镜时长：下拉选择或自定义输入变更后立即保存
    document.addEventListener('change', async (event) => {
        const target = event.target;
        if (!target?.matches?.('[data-scene-duration-input]')) return;
        await saveSceneDuration(target);
    });

    // 对话输入控件变更后自动保存，无需用户再点保存按钮
    document.addEventListener('change', async (event) => {
        const target = event.target;
        if (!target.matches('[data-dialogue-field]')) return;
        const row = target.closest('[data-dialogue-row]');
        if (!row) return;
        try {
            await saveDialogueFromRow(row, { silent: true });
        } catch (error) {
            notify(error.message || t('msg_autosave_failed', '自动保存失败'));
        }
    });

    // 字幕显示方式 radio（smart 逐句；block 整段已禁用，禁用态不触发 change，此处兜底防御）
    document.addEventListener('change', async (event) => {
        const target = event.target;
        if (!target || typeof target.matches !== 'function') return;
        if (!target.matches('input[type="radio"][data-action="subtitle-mode"]')) return;
        if (target.disabled || target.value === 'block') return;
        state.subtitleMode = 'smart';
        try {
            await persistUiConfig();
        } catch {
            // 持久化失败不阻塞交互
        }
    });

    // 字幕左右边距滑杆：拖动中实时应用预览并更新数值，松手后持久化
    document.addEventListener('change', async (event) => {
        const target = event.target;
        if (!target || typeof target.matches !== 'function') return;
        if (!target.matches('[data-subtitle-margin]')) return;
        try {
            await persistUiConfig();
        } catch {
            // 持久化失败不阻塞交互
        }
    });

    document.addEventListener('input', (event) => {
        const target = event.target;
        if (target.id === 'chat-textarea') {
            if (!event.isComposing && consumeChatMentionTrigger(target)) {
                syncChatMentionChips();
                return;
            }
            state.inputMessage = target.value;
            syncChatMentionChips();
            // 组词过程中的拼音不是最终文字：等提交（compositionend）再按筛选词过滤
            if (!event.isComposing) updateChatMentionFilter(target);
        } else if (target.matches && target.matches('[data-subtitle-margin]')) {
            // 字幕左右边距滑杆：实时应用预览（数值与持久化由 change/其它逻辑处理）
            const pct = Number(target.value) || 0;
            state.subtitleSideMarginRatio = Math.min(0.18, Math.max(0, pct / 100));
            const valueEl = document.querySelector('[data-subtitle-margin-value]');
            if (valueEl) valueEl.textContent = `${pct}%`;
            applySubtitleMargin();
            if (state.showSubtitleSettings) showSubtitleSample();
        } else if (target.dataset.scriptLanguageCustom === 'dialogue') {
            state.scriptDialogueLanguage = target.value;
        } else if (target.dataset.scriptLanguageCustom === 'prompt') {
            state.scriptPromptLanguage = target.value;
        } else if (target.matches && target.matches('[data-dialogue-field="speed"], [data-dialogue-field="volume"]')) {
            // 对话行语速/音量滑块：拖动中只更新旁边数值显示，松手后由 change 委托自动保存
            const field = target.getAttribute('data-dialogue-field');
            const valueEl = target.parentElement?.querySelector(`[data-field-display="${field}"]`);
            if (valueEl) {
                valueEl.textContent = field === 'speed'
                    ? Number(target.value).toFixed(1)
                    : String(Math.round(Number(target.value)));
            }
        } else if (target.matches && target.matches('[data-emo-slider]')) {
            // 情感向量滑块：只更新 state + 轻量 DOM，避免整弹窗重绘打断拖动
            const idx = parseInt(target.getAttribute('data-emo-slider'), 10);
            if (!Number.isFinite(idx) || !state.emoVecEditor?.open) return;
            const val = Number(target.value) || 0;
            const next = [...(state.emoVecEditor.values || [])];
            next[idx] = val;
            state.emoVecEditor = { ...state.emoVecEditor, values: next, error: '' };
            const valueEl = document.querySelector(`[data-emo-value="${idx}"]`);
            if (valueEl) valueEl.textContent = val.toFixed(2);
            const sum = next.reduce((a, b) => a + Number(b || 0), 0);
            const sumEl = document.querySelector('[data-emo-sum]');
            if (sumEl) sumEl.textContent = sum.toFixed(2);
            const sumWrap = sumEl?.closest('.emo-vec-sum');
            if (sumWrap) {
                const ok = sum <= 1.5 + 1e-6;
                sumWrap.classList.toggle('ok', ok);
                sumWrap.classList.toggle('bad', !ok);
                let warn = sumWrap.querySelector('.emo-vec-warn');
                if (!ok && !warn) {
                    warn = document.createElement('span');
                    warn.className = 'emo-vec-warn';
                    warn.textContent = t('msg_emo_sum_over_limit', ' 超出上限，请调低');
                    sumWrap.appendChild(warn);
                } else if (ok && warn) {
                    warn.remove();
                }
            }
            const saveBtn = document.querySelector('[data-action="save-emo-vec-editor"]');
            if (saveBtn) saveBtn.disabled = sum > 1.5 + 1e-6 || Boolean(state.emoVecEditor.saving);
        }
    });

    document.addEventListener('compositionend', (event) => {
        const target = event.target;
        if (!target || target.id !== 'chat-textarea') return;
        if (!consumeChatMentionTrigger(target)) {
            state.inputMessage = target.value;
        }
        syncChatMentionChips();
        updateChatMentionFilter(target);
    });

    // 提及弹窗按钮按下时不转移焦点（仅按钮，弹窗列表滚动条不受影响）：
    // textarea 全程保持 ：focus-within 展开态，高度不塌陷、光标选区不丢。
    // 工具栏 @ 按钮同理：输入框原本有焦点时保持住，弹窗打开后可以接着打字筛选。
    document.addEventListener('mousedown', (event) => {
        const target = event.target;
        if (target instanceof Element && target.closest('.mention-popup button, [data-action="mention"]')) {
            event.preventDefault();
        }
    });

    document.addEventListener('mouseenter', (event) => {
        if (event.target && typeof event.target.closest === 'function' && event.target.closest('.scene-timeline-list')) {
            isTimelineHovered = true;
        }
    }, true);

    document.addEventListener('mouseleave', (event) => {
        if (!event.target || typeof event.target.closest !== 'function') return;
        const list = event.target.closest('.scene-timeline-list');
        if (list && !list.contains(event.relatedTarget)) {
            isTimelineHovered = false;
        }
    }, true);

    document.addEventListener('keydown', async (event) => {
        // 涂鸦编辑弹窗打开期间让位（弹窗自身拦截快捷键），避免左右键切镜干扰
        if (window.imageDoodleEditor && typeof window.imageDoodleEditor.isOpen === 'function' && window.imageDoodleEditor.isOpen()) {
            return;
        }
        const target = event.target;
        const durationCombobox = target?.closest?.('[data-scene-duration-combobox]');
        if (durationCombobox) {
            const durationMenu = durationCombobox.querySelector('[data-scene-duration-menu]');
            const menuOpen = durationMenu && !durationMenu.hidden;
            if (event.key === 'Escape' && menuOpen) {
                event.preventDefault();
                setSceneDurationMenuOpen(durationCombobox, false);
                durationCombobox.querySelector('[data-scene-duration-input]')?.focus({ preventScroll: true });
                return;
            }
            if (target.matches('[data-scene-duration-input], [data-action="toggle-scene-duration-menu"]')
                && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
                event.preventDefault();
                setSceneDurationMenuOpen(durationCombobox, true);
                focusSceneDurationOption(durationCombobox, event.key === 'ArrowUp');
                return;
            }
            const durationOption = target.closest('[data-scene-duration]');
            if (durationOption && ['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
                event.preventDefault();
                const options = [...durationCombobox.querySelectorAll('[data-scene-duration]')];
                const index = options.indexOf(durationOption);
                let nextIndex = event.key === 'Home' ? 0 : options.length - 1;
                if (event.key === 'ArrowDown') nextIndex = (index + 1) % options.length;
                if (event.key === 'ArrowUp') nextIndex = (index - 1 + options.length) % options.length;
                options[nextIndex]?.focus();
                return;
            }
            if (durationOption && event.key === 'Tab') {
                setSceneDurationMenuOpen(durationCombobox, false);
                return;
            }
        }
        if (event.key === 'Enter' && target?.matches?.('[data-scene-duration-input]')) {
            event.preventDefault();
            await saveSceneDuration(target);
            if (target.isConnected) target.blur();
            return;
        }
        // @ 提及弹窗打开期间：Enter 选中高亮项（不发送）、↑↓ 移动高亮、Esc 关闭
        if (target.id === 'chat-textarea' && state.showMentionPopup && handleChatMentionKey(event, target)) return;
        if (target.id === 'chat-textarea' && (event.key === '@' || event.key === '＠') && !event.ctrlKey && !event.metaKey && !event.altKey) {
            event.preventDefault();
            openChatMentionPopup(target);
            return;
        }
        if (target.id === 'chat-textarea' && isPlainEnter(event)) {
            event.preventDefault();
            const btn = document.querySelector('[data-action="send-ai"]');
            if (btn) btn.click();
            return;
        }
        // 集数自定义输入：Enter 进入
        if (event.key === 'Enter' && target && target.matches && target.matches('[data-episode-custom-input]')) {
            event.preventDefault();
            const btn = document.querySelector('[data-action="switch-episode-custom"]');
            if (btn) btn.click();
            return;
        }
        if (event.key === 'Enter' && target && target.matches && target.matches('[data-episode-owner-input]')) {
            event.preventDefault();
            const btn = document.querySelector('[data-action="search-episode-owner"]');
            if (btn) btn.click();
            return;
        }
        if (event.key === 'Escape' && state.showEpisodePicker) {
            state.showEpisodePicker = false;
            rerender([Region.HEADER]);
            return;
        }
        // 在输入框/可编辑区时不抢左右键
        const tag = (event.target && event.target.tagName) ? String(event.target.tagName).toUpperCase() : '';
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || event.target?.isContentEditable) {
            return;
        }
        // 悬停时间轴，或焦点不在表单时允许全局左右切镜
        if (!isTimelineHovered && event.target?.closest?.('.left-sidebar, .right-sidebar, .modal-overlay, .ai-chat-section')) {
            return;
        }
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
        if (!state.scenes.length) return;

        const currentIndex = state.scenes.findIndex(s => s.id === state.currentSceneId);
        if (currentIndex === -1) return;

        let newIndex = currentIndex;
        if (event.key === 'ArrowLeft' && currentIndex > 0) {
            newIndex = currentIndex - 1;
        } else if (event.key === 'ArrowRight' && currentIndex < state.scenes.length - 1) {
            newIndex = currentIndex + 1;
        }
        if (newIndex === currentIndex) return;

        event.preventDefault();
        stopPlayback();
        const nextScene = state.scenes[newIndex];
        state.currentSceneId = nextScene.id;
        syncSelectionToTimeline(state.currentSceneId);
        activateSceneAgentMessages(nextScene.id);
        state.referenceImages = [];
        state.showVideoModePanel = false;
        state.mediaStackExpanded = false;
        state.expandedAgentMessageIds = {};
        if (state.chatMode === 'video' || state.chatMode === 'aivideo') {
            ensureVideoImageModeSupported();
            syncVideoMediaFromScene(nextScene, { resetUploads: true });
        } else {
            state.videoMediaItems = [];
            state.videoFirstFrameDismissedSceneId = null;
            state.videoLastFrameDismissedSceneId = null;
        }
        // 直连「视频生成」模式：切分镜后文本框同步为新分镜的视频提示词（对口型分镜无文本框，置空）
        if (state.chatMode === 'video') {
            const nextIsDh = String(nextScene?.videoType || nextScene?.video_type || '').toLowerCase() === 'digital_human';
            state.inputMessage = nextIsDh ? '' : (nextScene?.videoPrompt || '');
        } else if (state.chatMode === 'image') {
            // 直填生图：切分镜后文本框同步为新分镜的画面提示词
            state.inputMessage = composeSceneImagePrompt(nextScene);
        }
        // 切分镜（时长/模型上下文变化）→ 左下角提示行回到预估显示
        state.lastPowerSpend = null;
        rerender(REGIONS_ON_SCENE_CHANGE, { forcePreview: true });
        hydrateVoiceReplace(nextScene.id);

        // 双 rAF：等区域 patch 完成布局后再滚，避免 scrollLeft 算错 / 不滚动
        const targetId = nextScene.id;
        requestAnimationFrame(() => {
            requestAnimationFrame(() => {
                scrollTimelineToScene(targetId);
            });
        });
        loadSceneAgentMessages(targetId, true).then(() => {
            rerenderAgentPanelForScene(targetId);
        }).catch(() => {});
    });

    document.addEventListener('wheel', (event) => {
        const timelineList = event.target.closest('.scene-timeline-list');
        if (!timelineList) return;
        if (Math.abs(event.deltaY) > 0 && timelineList.scrollWidth > timelineList.clientWidth) {
            event.preventDefault();
            timelineList.scrollLeft += event.deltaY;
        }
    }, { passive: false });

    document.addEventListener('change', async (event) => {
        const target = event.target;
        if (target.dataset.candidateUploadInput) {
            await handleCandidateUploadFileChange(target);
            return;
        }
        if (target.id === 'chat-mode-select') {
            state.chatMode = target.value;
            state.showVideoModePanel = false;
            if (state.chatMode === 'video' || state.chatMode === 'aivideo') {
                ensureVideoImageModeSupported();
                syncVideoMediaFromScene(getCurrentScene(), { resetUploads: true });
            } else {
                state.videoMediaItems = [];
                state.videoFirstFrameDismissedSceneId = null;
                state.videoLastFrameDismissedSceneId = null;
                state.referenceImages = [];
            }
            // 直连「视频生成」模式：文本框预填当前分镜视频提示词（对口型分镜无文本框，置空）；
            // 直连「直填生图」模式：预填当前分镜画面提示词；其它模式清空，避免残留
            if (state.chatMode === 'video') {
                const modeScene = getCurrentScene();
                const modeIsDh = String(modeScene?.videoType || modeScene?.video_type || '').toLowerCase() === 'digital_human';
                state.inputMessage = modeIsDh ? '' : (modeScene?.videoPrompt || '');
            } else if (state.chatMode === 'image') {
                state.inputMessage = composeSceneImagePrompt(getCurrentScene());
            } else {
                state.inputMessage = '';
            }
            // 模式切换 → 左下角提示行按新模式回到预估显示
            state.lastPowerSpend = null;
            rerenderAgentPanel();
            await persistUiConfig();
            return;
        }

        if (target.id === 'reference-file-input') {
            await handleReferenceFileChange(target);
            return;
        }

        if (target.dataset.ratioSelect !== undefined) {
            state.workflowRatio = target.value;
            if (state.storyboardId) {
                api.updateStoryboard(state.storyboardId, { workflow_ratio: state.workflowRatio })
                    .then(() => notify(t('msg_ratio_updated', '画面比例已更新')))
                    .catch(err => notify(t('msg_ratio_update_failed', '比例更新失败: {msg}').replace('{msg}', String(err.message || err))));
            }
            // header 文案 + 主预览 stage + 时间轴拇指尺寸（CENTER 在结构未变时会保留旧 preview，故显式 PREVIEW）
            rerender([Region.HEADER, Region.PREVIEW, Region.TIMELINE_LIST], { forcePreview: true });
            return;
        }
        if (target.dataset.previewResolutionSelect !== undefined) {
            const next = String(target.value || '').trim().toLowerCase();
            if (!['480p', '720p', '1080p'].includes(next)) return;
            state.previewResolution = next;
            // header 选项含逻辑尺寸文案；预览框随档位变
            rerender([Region.HEADER, Region.PREVIEW], { forcePreview: true });
            persistUiConfig().catch(() => {});
            return;
        }
        if (event.key === 'Escape' && isBatchSelectionActive() && !state.batchSelection?.submittingAction) {
            exitBatchSelection();
            rerender([Region.CENTER], { forcePreview: true });
            return;
        }

        if (target.dataset.scriptLanguageCustom) {
            if (target.dataset.scriptLanguageCustom === 'dialogue') {
                state.scriptDialogueLanguage = target.value.trim();
            } else if (target.dataset.scriptLanguageCustom === 'prompt') {
                state.scriptPromptLanguage = target.value.trim();
            }
            if (state.storyboardId) {
                persistUiConfig().catch(() => {});
            }
            return;
        }

        // 工具栏的图片/视频模型 select 已移除，仅在弹框配置中选择（data-config-select）
        // 对话模型的 toolbar select 也已移除

        if (target.dataset.configSelect) {
            // 弹框内的模型选择，更新对应 state 并刷新
            const type = target.dataset.configSelect;
            const val = target.value;
            if (type === 'dialogue') {
                const selected = target.selectedOptions[0];
                const modelId = selected?.dataset?.modelId;
                const vendorId = selected?.dataset?.vendorId;
                state.selectedLlmModel = modelId ? {
                    model: val,
                    model_id: modelId,
                    vendor_id: vendorId ? parseInt(vendorId, 10) : null,
                } : val;
                resolveSelectedLlmModel();
                applyThinkingDefaultsForModel(state.selectedLlmModel);
                saveThinkingStateToStorage(false);
                try {
                    localStorage.setItem('storyboard_lastSelectedLlmModel', JSON.stringify(state.selectedLlmModel));
                } catch {}
            } else if (type === 'scriptSplit') {
                const selected = target.selectedOptions[0];
                const modelId = selected?.dataset?.modelId;
                const vendorId = selected?.dataset?.vendorId;
                state.selectedScriptSplitLlmModel = modelId ? {
                    model: val,
                    model_id: modelId,
                    vendor_id: vendorId ? parseInt(vendorId, 10) : null,
                } : val;
                resolveSelectedScriptSplitLlmModel();
                applyThinkingDefaultsForModel(state.selectedScriptSplitLlmModel || state.selectedLlmModel);
                saveThinkingStateToStorage(false);
                try {
                    localStorage.setItem('storyboard_lastScriptSplitLlmModel', JSON.stringify(state.selectedScriptSplitLlmModel));
                } catch {}
            } else if (type === 'thinkingEffort') {
                if (['low', 'medium', 'high'].includes(val)) {
                    state.thinkingEffort = val;
                    saveThinkingStateToStorage(false);
                }
            } else if (type === 'scriptSplitQcMaxRounds') {
                const n = parseInt(val, 10);
                if (Number.isFinite(n) && n >= 1 && n <= 5) {
                    state.scriptSplitQcMaxRounds = n;
                }
            } else if (['textToImage', 'imageEdit', 'textToVideo', 'imageToVideo', 'referenceToVideo'].includes(type)) {
                const [field, mediaType, mode, storageKey] = {
                    textToImage: ['selectedTextToImageTaskId', 'image', 'text_to_image', 'storyboard_lastSelectedImageTaskId'],
                    imageEdit: ['selectedImageEditTaskId', 'image', 'image_edit', 'storyboard_lastSelectedImageEditTaskId_v2'],
                    textToVideo: ['selectedTextToVideoTaskId', 'video', 'text_to_video', 'storyboard_lastSelectedTextToVideoTaskId'],
                    imageToVideo: ['selectedImageToVideoTaskId', 'video', 'image_to_video', 'storyboard_lastSelectedVideoTaskId'],
                    referenceToVideo: ['selectedReferenceToVideoTaskId', 'video', 'reference_to_video', 'storyboard_lastSelectedReferenceToVideoTaskId'],
                }[type];
                const taskId = parseInt(val, 10);
                if (Number.isFinite(taskId)) state[field] = taskId;
                // 模型变化 → 左下角提示行回到预估显示（按新模型单价/档位重算）
                state.lastPowerSpend = null;
                state.selectedImageTaskId = state.selectedTextToImageTaskId;
                state.selectedVideoTaskId = state.selectedImageToVideoTaskId;
                try {
                    localStorage.setItem(storageKey, String(state[field]));
                } catch {}
                if (state.storyboardId) {
                    try {
                        // 合并 enable_face_mask，避免 save_profile 全量覆盖丢弃人脸偏好
                        const profile = { task_id: state[field] };
                        if (type === 'imageToVideo') {
                            profile.enable_face_mask = getEffectiveEnableFaceMask(
                                getSelectedImageToVideoModel(),
                            );
                        }
                        await api.updateMediaPreference(
                            state.storyboardId, mediaType, mode, profile,
                        );
                    } catch (error) {
                        notify(t('msg_model_pref_save_failed', '模型偏好保存失败: {msg}').replace('{msg}', String(error.message || error)));
                    }
                    // 同步 config_json 中的模型选择与 enableFaceMask
                    if (type === 'imageToVideo') {
                        persistUiConfig().catch(() => {});
                    }
                }
                if (mediaType === 'video') {
                    ensureVideoImageModeSupported();
                    ensureVideoGenerationPrefsSupported();
                    if (state.chatMode === 'video' || state.chatMode === 'aivideo') {
                        syncVideoMediaFromScene(getCurrentScene(), { resetUploads: false });
                    }
                }
            } else if (type === 'videoDuration') {
                if (val === 'auto') {
                    state.videoDurationMode = 'auto';
                } else {
                    const n = parseInt(val, 10);
                    state.videoDurationMode = Number.isFinite(n) ? n : 'auto';
                }
                // 时长档变化影响按时长计费的预估，回到预估显示
                state.lastPowerSpend = null;
            } else if (type === 'maxGroupDuration') {
                const d = parseInt(val, 10);
                if (Number.isFinite(d) && d >= 1 && d <= 60) state.maxGroupDuration = d;
            } else if (type === 'totalDurationMultiplier') {
                const m = parseFloat(val);
                if ([0, 1, 2, 3].includes(m)) {
                    state.totalDurationMultiplier = m;
                    persistUiConfig().catch(() => {});
                    rerenderModals();
                }
            } else if (type === 'scriptDialogueLanguage') {
                const useCustom = val === '**custom**';
                state.scriptDialogueLanguageCustom = useCustom;
                if (!useCustom) {
                    state.scriptDialogueLanguage = val;
                } else if (['', 'English', 'Deutsch', 'Français', 'Русский'].includes(state.scriptDialogueLanguage)) {
                    state.scriptDialogueLanguage = '';
                }
            } else if (type === 'scriptPromptLanguage') {
                const useCustom = val === '**custom**';
                state.scriptPromptLanguageCustom = useCustom;
                if (!useCustom) {
                    state.scriptPromptLanguage = val;
                } else if (['', 'English', 'Deutsch', 'Français', 'Русский'].includes(state.scriptPromptLanguage)) {
                    state.scriptPromptLanguage = '';
                }
            }

            // 模型配置在弹层内：只刷 modal；视频/图片槽位与时长会影响助手左下角的预估算力行
            if (['textToImage', 'imageEdit', 'textToVideo', 'imageToVideo', 'referenceToVideo', 'videoDuration'].includes(type)) {
                const regions = [Region.MODAL, Region.AGENT_PANEL];
                // 视频模型决定分镜时长编辑器的档位与上限（renderScenePanel），需同步刷新左栏工作台
                if (['textToVideo', 'imageToVideo', 'referenceToVideo'].includes(type)) {
                    regions.push(Region.LEFT_TAB_BODY);
                }
                rerender(regions);
            } else {
                rerenderModals();
            }
            if (val === '**custom**' && (type === 'scriptDialogueLanguage' || type === 'scriptPromptLanguage')) {
                const customKind = type === 'scriptDialogueLanguage' ? 'dialogue' : 'prompt';
                requestAnimationFrame(() => {
                    document.querySelector(`[data-script-language-custom="${customKind}"]`)?.focus();
                });
            }
            if (state.storyboardId && !['textToImage', 'imageEdit', 'textToVideo', 'imageToVideo', 'referenceToVideo'].includes(type)) {
                persistUiConfig().catch(() => {});
            }
            return;
        }

        if (target.dataset.configTab) {
            const tab = target.dataset.configTab;
            state.currentConfigTab = tab;
            rerenderModals();
            return;
        }
        // 画风/构图编辑入口已改为 header 点击（data-action="edit-global-style"）
    });

    document.addEventListener('click', (event) => {
        const overlay = event.target.closest('.modal-overlay');
        if (overlay && event.target === overlay) {
            const modalKind = overlay.dataset.modal || '';

            // 拆分进行中：禁止点遮罩关闭进度弹窗，且绝不停轮询（否则空故事板无法再进弹窗）
            if (
                modalKind === 'generate-progress'
                || (state.showGenerateProgressDialog && !state.generateProgressError)
            ) {
                if (!state.generateProgressError) {
                    return;
                }
                // 错误/暂停态允许点遮罩关闭弹窗，但不取消后端任务
                state.showGenerateProgressDialog = false;
                state.isGeneratingFromScript = false;
                rerender([Region.MODAL, Region.LEFT_TAB_BODY]);
                return;
            }

            // 配置弹窗：生成中不允许关；未开始时点遮罩可关
            if (modalKind === 'generate-from-script' || state.showGenerateFromScriptDialog) {
                if (state.isGeneratingFromScript) return;
                state.showGenerateFromScriptDialog = false;
                state.generateFromScriptError = '';
                rerender([Region.MODAL, Region.HEADER, Region.LEFT_TAB_BODY]);
                return;
            }

            if (modalKind === 'video-type-switch') {
                if (state.videoTypeSwitch.saving) return;
                state.videoTypeSwitch.targetType = null;
                state.videoTypeSwitch.previousType = null;
                rerenderModals();
                return;
            }
            // 充值弹窗叠在日志上：点遮罩只关充值
            if (modalKind === 'recharge' || state.showRechargeModal) {
                resetRechargeState();
                rerenderModals();
                return;
            }
            if (modalKind === 'power-logs' || state.showPowerLogsModal) {
                state.showPowerLogsModal = false;
                api.fetchComputingPower().then((power) => {
                    state.computingPower = power.computing_power ?? power.balance ?? state.computingPower;
                    rerender([Region.MODAL, Region.HEADER_POWER]);
                }).catch(() => rerenderModals());
                return;
            }
            state.showModelConfigModal = false;
            state.showGlobalStyleDialog = false;
            state.showSceneEditDialog = false;
            state.sceneEditTargetId = null;
            state.sceneEditError = '';
            // 注意：不再因点遮罩停止剧本拆分轮询 / 清掉进度任务
            rerenderModals();
            return;
        }

        const tab = event.target.closest('[data-tab]');
        if (tab) {
            state.activeTab = tab.dataset.tab;
            // 只刷工作台 Tab 体，不碰助手与主预览
            rerender([Region.LEFT_TABS, Region.LEFT_TAB_BODY]);
            persistUiConfig();
        }

        // @ 角色/场景/道具选择框：点击框外自动隐藏（点 @ 按钮本身仍走 toggle）
        if (state.showMentionPopup) {
            const inPopup = event.target.closest('.mention-popup');
            const onMentionBtn = event.target.closest('[data-action="mention"]');
            if (!inPopup && !onMentionBtn) {
                closeChatMentionPopup();
                // 继续处理其它点击（如切分镜），不 return
            }
        }

        const mentionTab = event.target.closest('[data-mention-tab]');
        if (mentionTab) {
            state.mentionTab = mentionTab.dataset.mentionTab;
            state.mentionActiveIndex = 0;
            // 切到资产 tab 时若分组目录还没拉过（或组内首屏未拉）则补拉；带筛选词则走跨组搜索
            if (state.mentionTab === 'asset') {
                ensureAssetMentionData();
                syncAssetMentionQuery();
            }
            rerenderModals();
            return;
        }

        // 资产库目录两级：点击分组进入组内资产（抽屉式逐级展示）
        const mentionGroupBtn = event.target.closest('[data-mention-group]');
        if (mentionGroupBtn) {
            const rawId = mentionGroupBtn.dataset.mentionGroup || 'all';
            const groupId = rawId === 'all' ? null : rawId;
            enterAssetMentionGroup(groupId, mentionGroupBtn.dataset.mentionGroupName || '');
            return;
        }
        const mentionBackBtn = event.target.closest('[data-mention-back]');
        if (mentionBackBtn) {
            backToAssetMentionGroups();
            return;
        }

        const mentionItem = event.target.closest('[data-mention-item]');
        if (mentionItem && mentionItem.dataset.mentionItem) {
            const inserted = insertSelectedChatMention(mentionItem.dataset.mentionItem);
            closeChatMentionPopup();
            syncChatMentionInsert(inserted);
            return;
        }

        // 提示词框点击切换为编辑 (直接在左侧，角色图片以 <img>角色名 格式内联在内容中)
        // 参考 video_workflow.html 分镜节点 prompt 显示
        if (event.target.closest('[data-reference-variant]')) {
            return;
        }
        const promptDisplay = event.target.closest('.prompt-display');
        if (promptDisplay && !promptDisplay.querySelector('textarea, .prompt-edit-editor')) {
            closeAllDropdowns();
            closeReferenceVariantSelector();
            const type = promptDisplay.dataset.promptType;
            const scene = getCurrentScene();
            if (!scene) return;
            // 只读展示（3D 已生成的空间提示词等）不进编辑态
            if (type === 'spatial-readonly') return;
            let raw = '';
            if (type === 'scene') {
                raw = scene.promptJson ? scene.promptJson.scene_desc || '' : '';
            } else if (type === 'video') {
                raw = scene.videoPrompt || '';
            } else if (type === 'spatial') {
                // 空间提示词仅非 3D 镜可编辑（3D 镜是只读卡片，类型 spatial-readonly）
                raw = scene.promptJson ? scene.promptJson.spatial_prompt || '' : '';
            }
            const ta = createPromptRichEditor(raw, scene);
            promptDisplay.innerHTML = '';
            promptDisplay.appendChild(ta);
            // 编辑态外层不再出滚动条（编辑器自身可增高）：负 margin 铺满会贴住内容区边缘，
            // overflow:auto 会误判溢出弹出横向滚动条，导致外框比预览态凭空高一个滚动条高度。
            promptDisplay.style.overflow = 'hidden';
            ta.focus();
            // 光标落在末尾，避免点击下拉项时仍保持整段提示词被选中。
            ta.setSelectionRange(ta.value.length, ta.value.length);

            // Enter 直接换行（浏览器默认在 contenteditable 里插 <div>/<br> 不定，统一走 insertLineBreak 便于序列化）。
            // 这个监听最先注册：@ 下拉打开时的 Enter / ↑↓ / Esc 要抢在换行和「退出编辑」之前处理。
            ta.addEventListener('keydown', (e) => {
                if (handlePromptMentionKey(ta, e)) return;
                if (e.key === 'Enter' && !e.ctrlKey && !e.metaKey && !e.isComposing) {
                    e.preventDefault();
                    document.execCommand('insertLineBreak');
                }
            });

            // 粘贴和拖拽都只收纯文本：防止外部 HTML 破坏 chip 结构，或带入 onerror 节点。
            const insertPlainTextIntoPromptEditor = (text) => {
                const normalized = String(text || '').replace(/\r\n?/g, '\n');
                if (!normalized) return;
                const lines = normalized.split('\n');
                lines.forEach((line, i) => {
                    if (i > 0) document.execCommand('insertLineBreak');
                    if (line) document.execCommand('insertText', false, line);
                });
            };
            ta.addEventListener('paste', (e) => {
                e.preventDefault();
                const clip = e.clipboardData || window.clipboardData;
                const text = clip ? String(clip.getData('text/plain') || '') : '';
                insertPlainTextIntoPromptEditor(text);
            });
            ta.addEventListener('dragover', (e) => {
                e.preventDefault();
                if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
            });
            ta.addEventListener('drop', (e) => {
                e.preventDefault();
                const transfer = e.dataTransfer;
                const text = transfer ? String(transfer.getData('text/plain') || '') : '';
                insertPlainTextIntoPromptEditor(text);
            });

            // 支持输入 @ 弹出角色/道具选择；下拉打开后继续输入的文字是筛选词（见 mention_filter.js）
            ta.addEventListener('keydown', (e) => {
                if (e.key === '@') {
                    e.preventDefault();
                    showMentionDropdownForPrompt(ta, promptDisplay, type, scene);
                }
            });

            // 中文输入法提交 @ 时，keydown 的 key 可能是 Process，需从实际输入结果识别。
            // 先移除触发字符，保持与上面的 preventDefault 行为一致，再复用现有下拉逻辑。
            const handleMentionInput = () => {
                const cursor = ta.selectionStart ?? ta.value.length;
                if (cursor <= 0) return;
                const trigger = ta.value.slice(cursor - 1, cursor);
                if (trigger !== '@' && trigger !== '＠') return;
                ta.value = ta.value.slice(0, cursor - 1) + ta.value.slice(cursor);
                ta.setSelectionRange(cursor - 1, cursor - 1);
                showMentionDropdownForPrompt(ta, promptDisplay, type, scene);
            };
            // 组词过程中的拼音不是最终文字：等提交（compositionend）再按筛选词过滤
            ta.addEventListener('input', (e) => {
                if (e.isComposing) return;
                handleMentionInput();
                updatePromptMentionFilter(ta);
            });
            ta.addEventListener('compositionend', () => {
                handleMentionInput();
                updatePromptMentionFilter(ta);
            });

            // Do not use {once: true}. Dropdown clicks cause an early blur that we intentionally ignore
            // (to keep editing UI). A later real blur (click away or Esc) must still be able to save + rerender.
            const onFinish = async () => {
                if (!ta.parentNode) return;
                if (ta._skipPromptBlurRerender) {
                    ta._skipPromptBlurRerender = false;
                    return; // dropdown selection caused this blur; keep the textarea open
                }
                // 编辑器要退出编辑态：它的 @ 下拉一并收掉，别留在页面上
                if (promptMentionSession && promptMentionSession.textarea === ta) closePromptMention();
                const val = ta.value;
                await persistPromptValue(scene, type, val);
                // 退出编辑态：只刷工作台展示层，不碰助手/主预览
                rerender([Region.LEFT_TAB_BODY]);
            };
            ta.addEventListener('blur', () => {
                // tiny delay lets dropdown mousedown/insert run and set/clear skip flag first
                setTimeout(onFinish, 0);
            });
            ta.addEventListener('keydown', (ev) => {
                if (ev.key === 'Escape') {
                    ev.preventDefault();
                    ta._skipPromptBlurRerender = false;
                    ta.blur();
                }
                if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) {
                    ev.preventDefault();
                    ta._skipPromptBlurRerender = false;
                    ta.blur();
                }
            });
        }
    });
}

async function persistSceneLocationProps(sc) {
    const prompt = sceneToPromptPayload(sc);
    prompt.location = sc.location ? { id: sc.location.id, name: sc.location.name } : null;
    prompt.props = (sc.props || []).map(p => ({ id: p.id, name: p.name }));
    await api.updateScenePrompt(sc.id, prompt);
    sc.promptJson = prompt;
    sc.referenceSelections = prompt.reference_selections || sc.referenceSelections;
    sc._fullPrompt = prompt;
    if (sc.raw) sc.raw.prompt_json = prompt;
    rerender([Region.LEFT_TAB_BODY]);
}

function applyUneditedDirectInput(previous, next) {
    const ta = document.getElementById('chat-textarea');
    const current = ta ? ta.value : state.inputMessage;
    const updated = nextDirectInputIfUnedited(current, previous, next);
    if (updated == null) return;
    state.inputMessage = updated;
    rerenderAgentPanel();
}

// ===== 提示词富文本编辑器（contenteditable）=====
// 编辑态与预览态一样把 【【角色】】/〖〖道具〗〗 渲染成胶囊（chip contenteditable=false 原子编辑），
// 并包装出 textarea 兼容 API（value / selectionStart / selectionEnd / setSelectionRange），
// 让 @ 提及下拉、blur 保存、Esc/Ctrl+Enter 等既有逻辑无需感知编辑器类型差异。
// 序列化口径：文本节点原样、chip 还原为 token 标记、BR/DIV 归一为 '\n'。
function serializePromptEditorNode(node) {
    if (node.nodeType === Node.TEXT_NODE) return node.textContent;
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const el = node;
    if (el.dataset && el.dataset.promptToken) return el.dataset.promptToken;
    if (el.tagName === 'BR') return '\n';
    if (el.tagName === 'IMG') return '';
    const inner = Array.from(el.childNodes).map(serializePromptEditorNode).join('');
    if (el.tagName === 'DIV' || el.tagName === 'P') return '\n' + inner;
    return inner;
}

// 光标位置（container, offset）到纯文本偏移的换算：clone 前半段内容再按同一套序列化规则计长
function promptEditorOffsetAt(editor, container, offsetInContainer) {
    const range = document.createRange();
    range.selectNodeContents(editor);
    try {
        range.setEnd(container, offsetInContainer);
    } catch (e) {
        return 0;
    }
    const holder = document.createElement('div');
    holder.appendChild(range.cloneContents());
    return Array.from(holder.childNodes).map(serializePromptEditorNode).join('').length;
}

// 纯文本偏移 → 折叠光标的 Range（token/BR 是原子单位，落在其边界）
function promptEditorCaretRange(editor, target) {
    const range = document.createRange();
    let acc = 0;
    let placed = false;
    const visit = (node) => {
        if (placed) return;
        if (node.nodeType === Node.TEXT_NODE) {
            const len = node.textContent.length;
            if (target <= acc + len) {
                range.setStart(node, target - acc);
                placed = true;
                return;
            }
            acc += len;
            return;
        }
        if (node.nodeType !== Node.ELEMENT_NODE) return;
        const el = node;
        const token = el.dataset ? el.dataset.promptToken : null;
        if (token) {
            const len = token.length;
            if (target < acc + len) {
                range.setStartBefore(el);
                placed = true;
            } else if (target === acc + len) {
                range.setStartAfter(el); // 恰好落在段末：放到段后（下一段开头），避免错位到段前
                placed = true;
            }
            if (placed) return;
            acc += len;
            return;
        }
        if (el.tagName === 'BR') {
            if (target < acc + 1) {
                range.setStartBefore(el);
                placed = true;
            } else if (target === acc + 1) {
                range.setStartAfter(el);
                placed = true;
            }
            if (placed) return;
            acc += 1;
            return;
        }
        if (el.tagName === 'DIV' || el.tagName === 'P') {
            if (target < acc + 1) {
                range.setStartBefore(el);
                placed = true;
                return;
            }
            if (target === acc + 1) {
                range.setStart(el, 0); // 前置换行之后 = 块内容开头
                placed = true;
                return;
            }
            acc += 1;
        }
        Array.from(el.childNodes).forEach(visit);
    };
    Array.from(editor.childNodes).forEach(visit);
    if (!placed) {
        range.selectNodeContents(editor);
        range.collapse(false); // 空/末尾：光标放最后
    } else {
        range.collapse(true);
    }
    return range;
}

// 纯文本偏移 → 放置光标
function promptEditorPlaceCaret(editor, target) {
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(promptEditorCaretRange(editor, target));
}

// 选中纯文本区间 [start, end)：@ 下拉选中条目时用它圈住已输入的筛选词，整段替换
function promptEditorSelectRange(editor, start, end) {
    editor.focus();
    const range = promptEditorCaretRange(editor, start);
    const endCaret = promptEditorCaretRange(editor, end);
    range.setEnd(endCaret.startContainer, endCaret.startOffset);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
}

// 编辑态胶囊只作展示：原子删除、不可改写内部文字；移除预览态的选参考图交互标记，
// 避免编辑中点击胶囊触发参考图弹层；并写入 promptToken 供序列化还原。
function decoratePromptEditorChips(editor) {
    editor.querySelectorAll('.role-chip, .prop-chip').forEach((chip) => {
        chip.contentEditable = 'false';
        const img = chip.querySelector('img');
        if (img) img.draggable = false;
        delete chip.dataset.action;
        delete chip.dataset.referenceVariant;
        let name = chip.dataset.characterName;
        if (!name && chip.classList.contains('prop-chip')) {
            name = chip.textContent.trim();
        }
        if (name) {
            chip.dataset.promptToken = chip.classList.contains('prop-chip')
                ? `〖〖${name}〗〗`
                : `【【${name}】】`;
        }
    });
}

function createPromptRichEditor(rawValue, scene) {
    const editor = document.createElement('div');
    editor.className = 'prompt-edit-editor';
    editor.contentEditable = 'true';
    editor.spellcheck = false;
    editor.dataset.placeholder = t('hint_prompt_edit_placeholder', '输入提示词，@ 可插入角色或道具');
    const renderValue = (text) => {
        if (!String(text || '').trim()) {
            editor.innerHTML = ''; // 空内容交给 CSS :empty placeholder
            return;
        }
        // 复用预览态渲染（含幽灵角色警示、已选参考角标），保证两态视觉一致
        editor.innerHTML = renderPromptWithInlineRoles(text, state.characters || [], state.props || [], scene);
        decoratePromptEditorChips(editor);
    };
    Object.defineProperties(editor, {
        value: {
            get() {
                return Array.from(editor.childNodes).map(serializePromptEditorNode).join('');
            },
            set(v) {
                renderValue(v);
            },
        },
        selectionStart: {
            get() {
                const sel = window.getSelection();
                if (!sel || !sel.rangeCount || !editor.contains(sel.getRangeAt(0).startContainer)) return editor.value.length;
                const r = sel.getRangeAt(0);
                return promptEditorOffsetAt(editor, r.startContainer, r.startOffset);
            },
        },
        selectionEnd: {
            get() {
                const sel = window.getSelection();
                if (!sel || !sel.rangeCount || !editor.contains(sel.getRangeAt(0).endContainer)) return editor.value.length;
                const r = sel.getRangeAt(0);
                return promptEditorOffsetAt(editor, r.endContainer, r.endOffset);
            },
        },
    });
    editor.setSelectionRange = (start) => {
        editor.focus();
        promptEditorPlaceCaret(editor, start);
    };
    renderValue(rawValue);
    return editor;
}

async function persistPromptValue(scene, type, value) {
    try {
        if (type === 'scene') {
            const previousImagePrompt = composeSceneImagePrompt(scene);
            if (!scene.promptJson) scene.promptJson = {};
            scene.promptJson.scene_desc = value;
            const payload = sceneToPromptPayload(scene);
            await api.updateScenePrompt(scene.id, payload);
            scene.promptJson = payload;
            scene._fullPrompt = payload;
            if (scene.raw) scene.raw.prompt_json = payload;
            // 直填生图：底部文本框还停在旧画面提示词时，跟着改成新的组合结果。
            if (state.chatMode === 'image') {
                applyUneditedDirectInput(previousImagePrompt, composeSceneImagePrompt(scene));
            }
        } else if (type === 'video') {
            const previous = scene.videoPrompt || '';
            scene.videoPrompt = value;
            await api.updateScene(scene.id, sceneToUpdatePayload(scene));
            // 视频生成：底部文本框还停在旧视频提示词时跟着更新。用户改过则不动。
            if (state.chatMode === 'video' && !isDigitalHumanScene(scene)) {
                applyUneditedDirectInput(previous, scene.videoPrompt || '');
            }
        } else if (type === 'spatial') {
            // 空间提示词（storyboard_spatial_prompt_plan.md P4）：仅非 3D 镜
            // 可编辑（3D 镜渲染为只读卡片，服务端也有 409 冻结保护兜底）。
            if (!scene.promptJson) scene.promptJson = {};
            scene.promptJson.spatial_prompt = value;
            const payload = sceneToPromptPayload(scene);
            await api.updateScenePrompt(scene.id, payload);
            scene.promptJson = payload;
            scene._fullPrompt = payload;
            if (scene.raw) scene.raw.prompt_json = payload;
        }
    } catch (e) {
        // 409 spatial_prompt_frozen（3D 生成后字段冻结）：提示用户去 3D 编辑器
        if (String(e && e.message || '').includes('409') || (e && e.code === 'spatial_prompt_frozen')) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_4959f01b058c") : "空间由 3D 决定，请到 3D 编辑器调整"), 'error');
        } else {
            console.error(e);
            showToast(e && e.message ? e.message : (typeof window !== 'undefined' && window.t ? window.t("legacy_6309a3bb5ba4") : "保存失败"), 'error');
        }
    }
}

function showLocationDropdown(sc, anchorEl) {
    closeAllDropdowns();
    const dropdown = document.createElement('div');
    dropdown.className = 'asset-dropdown';
    dropdown.style.cssText = 'position:absolute; background:#fff; border:1px solid #ccc; border-radius:4px; max-height:200px; overflow:auto; z-index:10000; font-size:12px; box-shadow:0 2px 8px rgba(0,0,0,0.15);';

    const locs = state.locations || [];
    if (locs.length === 0) {
        dropdown.innerHTML = `<div style="padding:8px;">${t('msg_no_locations', '暂无场景')}</div>`;
    } else {
        locs.forEach(loc => {
            const isSel = sc.location && sc.location.id === loc.id;
            const item = document.createElement('div');
            item.className = 'asset-dropdown-item' + (isSel ? ' selected' : '');
            const img = loc.avatar || loc.reference_image ? `<img src="${getThumbnailUrl(loc.avatar || loc.reference_image, 20)}" style="width:20px;height:20px;border-radius:3px;margin-right:6px;">` : '';
            item.innerHTML = `${img}<span>${escapeHtml(loc.name)}</span>`;
            item.onclick = async (e) => {
                e.stopPropagation();
                sc.location = {
                    id: loc.id,
                    name: loc.name,
                    avatar: loc.avatar || loc.reference_image,
                    reference_image: loc.reference_image || loc.avatar
                };
                clearLocationReferenceSelection(sc);
                await persistSceneLocationProps(sc);
                dropdown.remove();
            };
            dropdown.appendChild(item);
        });
    }

    positionDropdown(dropdown, anchorEl);
    document.body.appendChild(dropdown);

    const closeH = (e) => {
        if (!dropdown.contains(e.target)) {
            dropdown.remove();
            document.removeEventListener('click', closeH, true);
        }
    };
    setTimeout(() => document.addEventListener('click', closeH, true), 0);
}

function showPropDropdown(sc, anchorEl) {
    closeAllDropdowns();
    const dropdown = document.createElement('div');
    dropdown.className = 'asset-dropdown';
    dropdown.style.cssText = 'position:absolute; background:#fff; border:1px solid #ccc; border-radius:4px; max-height:200px; overflow:auto; z-index:10000; font-size:12px; box-shadow:0 2px 8px rgba(0,0,0,0.15);';

    const allProps = state.props || [];
    const selectedIds = (sc.props || []).map(p => p.id);
    if (allProps.length === 0) {
        dropdown.innerHTML = `<div style="padding:8px;">${t('msg_no_props', '暂无道具')}</div>`;
    } else {
        allProps.forEach(prop => {
            const isSel = selectedIds.includes(prop.id);
            const item = document.createElement('div');
            item.className = 'asset-dropdown-item' + (isSel ? ' selected' : '');
            const img = prop.avatar || prop.reference_image ? `<img src="${getThumbnailUrl(prop.avatar || prop.reference_image, 20)}" style="width:20px;height:20px;border-radius:3px;margin-right:6px;">` : '';
            item.innerHTML = `${isSel ? '✓ ' : ''}${img}<span>${escapeHtml(prop.name)}</span>`;
            item.onclick = async (e) => {
                e.stopPropagation();
                sc.props = sc.props || [];
                if (isSel) {
                    sc.props = sc.props.filter(p => p.id !== prop.id);
                } else {
                    sc.props.push({
                        id: prop.id,
                        name: prop.name,
                        avatar: prop.avatar || prop.reference_image,
                        reference_image: prop.reference_image || prop.avatar
                    });
                }
                await persistSceneLocationProps(sc);
                dropdown.remove();
            };
            dropdown.appendChild(item);
        });
    }

    positionDropdown(dropdown, anchorEl);
    document.body.appendChild(dropdown);

    const closeH = (e) => {
        if (!dropdown.contains(e.target)) {
            dropdown.remove();
            document.removeEventListener('click', closeH, true);
        }
    };
    setTimeout(() => document.addEventListener('click', closeH, true), 0);
}

function positionDropdown(dropdown, anchor) {
    const rect = anchor.getBoundingClientRect();
    dropdown.style.position = 'fixed';
    let top = rect.bottom + 2;
    // 避免被固定高度的 .info-card / .sidebar-content 裁剪，确保完整可见（必要时上翻）
    const estHeight = 200;
    if (top + estHeight > window.innerHeight - 8) {
        top = Math.max(4, rect.top - 4 - 180);
    }
    dropdown.style.top = `${top}px`;
    dropdown.style.left = `${rect.left}px`;
    dropdown.style.minWidth = `${Math.max(140, rect.width)}px`;
    // 允许下拉框横向溢出左侧栏，完整显示
    dropdown.style.maxWidth = '360px';
}

function closeAllDropdowns() {
    document.querySelectorAll('.asset-dropdown').forEach(d => d.remove());
}

// 转义统一收敛到 web/js/escape.js（window.escapeHtml，经典 script 先于本 module 执行）。
// Node/Vitest 直接 import 本模块时降级为等价实现。
const escapeHtml = (typeof window !== 'undefined' && typeof window.escapeHtml === 'function')
    ? window.escapeHtml
    : (s) => String(s ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');

function insertLiteralMention(textarea, token) {
    const start = textarea.selectionStart || 0;
    const end = textarea.selectionEnd || 0;
    const spliced = spliceMention(textarea.value, start, end, token);
    textarea.value = spliced.value;
    textarea.setSelectionRange(spliced.caret, spliced.caret);
    textarea.focus();
}

function insertAssetTag(textarea, name, kind) {
    const start = textarea.selectionStart || 0;
    const end = textarea.selectionEnd || 0;
    const value = textarea.value;
    const insert = kind === 'prop'
        ? '〖〖' + name + '〗〗'
        : '【【' + name + '】】';
    textarea.value = value.substring(0, start) + insert + value.substring(end);
    const pos = start + insert.length;
    textarea.setSelectionRange(pos, pos);
    textarea.focus();
}

// 当前提示词 @ 下拉的会话（同一时刻最多一个）。anchor 是触发点在纯文本里的偏移，
// 之后输入到光标的文字即筛选词 query；选中条目时 [anchor, anchor + query.length) 整体替换
// （见 mention_filter.js）。下拉被移除（选中 / 点外关闭 / closeAllDropdowns）后会话即失效。
let promptMentionSession = null;

function activePromptMention(textarea) {
    const session = promptMentionSession;
    if (!session) return null;
    if (!session.dropdown.isConnected) {
        promptMentionSession = null; // 已被 closeAllDropdowns 等直接移除
        return null;
    }
    return session.textarea === textarea ? session : null;
}

function closePromptMention(session = promptMentionSession) {
    // 只关自己的会话：下拉已被移除、或另开了一个时，不误伤新会话
    if (!session || promptMentionSession !== session) return;
    promptMentionSession = null;
    session.dropdown.remove();
    document.removeEventListener('click', session.closeH, true);
}

/** @ 下拉打开期间，之后输入到光标的文字即筛选词；输入空白 / 光标退回触发点之前则关闭。 */
function updatePromptMentionFilter(textarea) {
    const session = activePromptMention(textarea);
    if (!session) return;
    const read = readMentionQuery({
        value: textarea.value,
        caret: textarea.selectionStart,
        anchor: session.anchor,
    });
    if (!read) {
        closePromptMention(session);
        return;
    }
    if (read.query === session.query) return;
    session.query = read.query;
    session.activeIndex = 0;
    session.renderList();
}

/** 提示词 @ 下拉打开期间的按键处理；返回 true 表示已消费。 */
function handlePromptMentionKey(textarea, event) {
    const session = activePromptMention(textarea);
    if (!session) return false;
    const consume = () => {
        // 同一编辑器上还挂着「Esc / Ctrl+Enter 退出编辑」的监听，一并拦下
        event.preventDefault();
        event.stopImmediatePropagation();
        return true;
    };
    if (event.key === 'Escape') {
        closePromptMention(session); // 只关下拉，不退出编辑
        return consume();
    }
    // 输入法组词中的按键（选字的 Enter / 方向键、删拼音的退格）是给输入法的，不拦
    if (isImeComposingKey(event)) return false;
    // 筛选词已删空再退格：视为取消提及，吃掉这次退格（@ 本就没写进正文，没东西可删）
    if (event.key === 'Backspace' && !session.query) {
        closePromptMention(session);
        return consume();
    }
    // 方向键 / Home / End 移动光标：离开筛选词范围就关闭（默认动作完成后才读得到新光标）
    if (MENTION_CARET_MOVE_KEYS.has(event.key)) {
        setTimeout(() => {
            if (!activePromptMention(textarea)) return;
            const caret = textarea.selectionStart;
            if (caret < session.anchor || caret > session.anchor + session.query.length) closePromptMention(session);
        }, 0);
        return false;
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        session.moveActive(event.key === 'ArrowDown' ? 1 : -1);
        return consume();
    }
    if (isPlainEnter(event)) {
        if (session.visible.length) {
            session.pick(session.visible[Math.min(session.activeIndex, session.visible.length - 1)]);
        } else {
            closePromptMention(session);
        }
        return consume();
    }
    return false;
}

/** 下拉条目的匹配文本：首尾帧按展示名（图1）和标记名（首帧图）都能命中 */
function promptMentionTextOf(candidate) {
    return candidate.kind === 'frame' ? [candidate.label, candidate.name] : candidate.name;
}

/**
 * 画面/视频提示词编辑器的 @ 下拉：角色 / 道具，视频提示词全能参考模式另有首尾帧。
 * 选中后插入 【【角色】】 / 〖〖道具〗〗 / @首帧图:xxxx，并连同 @ 之后已输入的筛选词
 * 一起替换；筛选与键盘操作见 mention_filter.js / handlePromptMentionKey。
 */
function showMentionDropdownForPrompt(textarea, container, promptType, scene) {
    closeAllDropdowns();
    const dropdown = document.createElement('div');
    dropdown.className = 'asset-dropdown mention-dropdown';
    dropdown.style.cssText = 'position:absolute; background:#fff; border:1px solid #ccc; border-radius:4px; max-height:240px; overflow:hidden; z-index:10000; font-size:12px; box-shadow:0 2px 8px rgba(0,0,0,0.15); display:flex; flex-direction:column;';

    const session = {
        dropdown,
        textarea,
        anchor: textarea.selectionStart ?? textarea.value.length, // @ 的触发点
        query: '',     // 之后输入到光标的筛选词
        tab: 'character',
        activeIndex: 0,
        visible: [],   // 当前可选项，键盘 ↑↓/Enter 与鼠标共用同一顺序
        rows: [],      // visible 对应的行元素
        closeH: null,
    };
    promptMentionSession = session;

    const buildTabs = () => {
        const tabsDiv = document.createElement('div');
        tabsDiv.className = 'asset-dropdown-tabs';
        tabsDiv.style.cssText = 'display:flex; gap:2px; padding:4px; border-bottom:1px solid #eee; background:#f8f9fa;';
        const tabs = [
            { key: 'character', label: t('label_character', '角色') },
            { key: 'prop', label: t('label_prop', '道具') },
        ];
        tabs.forEach(tab => {
            const btn = document.createElement('button');
            btn.textContent = tab.label;
            btn.style.cssText = `flex:1; padding:5px 4px; border:none; border-radius:3px; background:${session.tab === tab.key ? 'var(--primary)' : 'transparent'}; color:${session.tab === tab.key ? '#fff' : 'var(--muted)'}; cursor:pointer; font-size:12px;`;
            btn.onmousedown = (e) => {
                e.preventDefault();
                e.stopPropagation();
                session.tab = tab.key;
                session.activeIndex = 0;
                renderList();
            };
            tabsDiv.appendChild(btn);
        });
        return tabsDiv;
    };

    const pick = (candidate) => {
        // 连同 @ 之后已输入的筛选词一起替换：先选中 [触发点, 筛选词末尾) 再插入
        if (session.query) promptEditorSelectRange(textarea, session.anchor, session.anchor + session.query.length);
        if (candidate.kind === 'frame') insertLiteralMention(textarea, candidate.token);
        else insertAssetTag(textarea, candidate.name, session.tab);
        closePromptMention(session);
        persistPromptValue(scene, promptType, textarea.value).catch(console.error);
        textarea._skipPromptBlurRerender = true;
        setTimeout(() => {
            if (textarea) textarea._skipPromptBlurRerender = false;
        }, 120);
    };

    /** 当前 tab 的全部候选：首尾帧（仅视频提示词全能参考）在前，角色/道具在后 */
    const collectCandidates = () => {
        const candidates = [];
        if (promptType === 'video' && state.videoImageMode === 'multi_reference') {
            const frames = mentionableVideoFrameUrls();
            const labels = frameMentionRowLabels();
            if (frames.frame_first_url) candidates.push({ kind: 'frame', token: `首帧图:${shortImageId(frames.frame_first_url)}`, url: frames.frame_first_url, label: labels.first, name: '首帧图' });
            if (frames.frame_last_url) candidates.push({ kind: 'frame', token: `尾帧图:${shortImageId(frames.frame_last_url)}`, url: frames.frame_last_url, label: labels.last, name: '尾帧图' });
        }
        const items = session.tab === 'character' ? (state.characters || []) : (state.props || []);
        items.forEach((item) => candidates.push({ ...item, kind: 'asset' }));
        return candidates;
    };

    // mousedown 选中：阻止焦点转移，编辑器不丢光标、不触发 blur 保存
    const onRowMouseDown = (candidate) => (e) => {
        e.preventDefault();
        e.stopPropagation();
        pick(candidate);
    };

    const renderFrameRow = (frame) => {
        const row = document.createElement('div');
        row.className = 'asset-dropdown-item';
        row.dataset.hoverPreview = frame.url;
        const img = document.createElement('img');
        img.src = getThumbnailUrl(frame.url, 20);
        img.alt = '';
        img.style.cssText = 'width:20px;height:20px;border-radius:3px;margin-right:6px;object-fit:cover;';
        const span = document.createElement('span');
        span.textContent = frame.label;
        row.appendChild(img);
        row.appendChild(span);
        row.onmousedown = onRowMouseDown(frame);
        return row;
    };

    const renderAssetRow = (item) => {
        const row = document.createElement('div');
        row.className = 'asset-dropdown-item';
        const aurl = item.avatar || item.reference_image;
        if (aurl) row.dataset.hoverPreview = aurl;
        const img = aurl ? `<img src="${escapeHtml(getThumbnailUrl(aurl, 20))}" style="width:20px;height:20px;border-radius:3px;margin-right:6px;object-fit:cover;">` : '';
        row.innerHTML = `${img}<span>${escapeHtml(item.name)}</span>`;
        row.onmousedown = onRowMouseDown(item);
        return row;
    };

    /** 键盘高亮 activeIndex 对应的行并滚入视野 */
    const highlightActive = () => {
        session.rows.forEach((row, idx) => row.classList.toggle('selected', idx === session.activeIndex));
        const current = session.rows[session.activeIndex];
        if (current) scrollMentionRowIntoView(current);
    };

    const renderList = () => {
        const oldList = dropdown.querySelector('.mention-list');
        if (oldList) oldList.remove();

        const listDiv = document.createElement('div');
        listDiv.className = 'mention-list';
        listDiv.style.cssText = 'overflow:auto; max-height:180px; padding:4px;';

        // @ 之后输入到光标的文字是筛选词：只留名称命中的候选（见 mention_filter.js）
        session.visible = filterMentionItems(collectCandidates(), session.query, promptMentionTextOf);
        session.rows = session.visible.map((candidate) => (
            candidate.kind === 'frame' ? renderFrameRow(candidate) : renderAssetRow(candidate)
        ));

        if (!session.rows.length) {
            const emptyKind = session.tab === 'character' ? t('label_character', '角色') : t('label_prop', '道具');
            // 筛选词是用户输入，拼进 HTML 前必须转义
            const note = session.query
                ? escapeHtml(t('msg_mention_no_match', '没有匹配「{q}」的{kind}').replace('{q}', session.query).replace('{kind}', emptyKind))
                : t('msg_no_items_yet', '暂无{kind}').replace('{kind}', emptyKind);
            listDiv.innerHTML = `<div style="padding:8px; color:var(--muted);">${note}</div>`;
        } else {
            session.rows.forEach((row) => listDiv.appendChild(row));
        }

        // 更新 tabs 按钮颜色
        const tabBtns = dropdown.querySelectorAll('.asset-dropdown-tabs button');
        tabBtns.forEach((btn, idx) => {
            const tabKey = idx === 0 ? 'character' : 'prop';
            btn.style.background = session.tab === tabKey ? 'var(--primary)' : 'transparent';
            btn.style.color = session.tab === tabKey ? '#fff' : 'var(--muted)';
        });

        dropdown.appendChild(listDiv);
        highlightActive();
    };

    session.renderList = renderList;
    session.pick = pick;
    session.moveActive = (delta) => {
        const count = session.rows.length;
        if (!count) return;
        session.activeIndex = (session.activeIndex + delta + count) % count;
        highlightActive();
    };

    dropdown.appendChild(buildTabs());
    renderList();

    positionDropdown(dropdown, textarea);
    document.body.appendChild(dropdown);

    session.closeH = (e) => {
        // 点外关闭只作用于自己的会话，且只触发一次：下拉可能已被移除、或已另开一个
        document.removeEventListener('click', session.closeH, true);
        if (!dropdown.contains(e.target)) closePromptMention(session);
    };
    setTimeout(() => document.addEventListener('click', session.closeH, true), 0);
}
