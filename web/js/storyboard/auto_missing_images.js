import state, { getSelectedImageTaskId, refreshSceneFirstFrameSlot } from './state.js';
import * as api from './api.js';
import {
    patchHeaderPower,
    updateAutoCompleteHeader,
    updateCurrentSceneDetail,
    updateSceneThumb,
    refresh,
    Region,
} from './render.js';
import { loadSceneCandidates } from './scene_candidates.js';
import { pollImageBatchStatus, pollSceneTaskStatus } from './polling.js';
import { showToast, t } from './utils.js';
import {
    applyLocationReferencePreflight,
    applyImageBatchStatus,
    clearLocationReferencePreflight,
    clearAutoImageBatchSession,
    getMissingFirstFrameScenes,
    isAutoImageBatchActive,
    isAutoImageBatchTerminal,
    persistAutoImageBatchSession,
    pickNewlyCompletedSceneIds,
    readAutoImageBatchSession,
    resetAutoImageBatchState,
    setAutoImageBatchSubmitting,
} from './auto_missing_images_state.js';

const LOCATION_REFERENCE_GATE_CODES = new Set([
    'waiting_location_references',
    'quality_parent_reference_missing',
    'location_reference_generation_failed',
]);
let locationReferenceRetryTimer = null;
let locationReferenceRetryOptions = null;

function cancelLocationReferenceRetry() {
    if (locationReferenceRetryTimer !== null) {
        clearTimeout(locationReferenceRetryTimer);
        locationReferenceRetryTimer = null;
    }
    locationReferenceRetryOptions = null;
}

function scheduleLocationReferenceRetry(delay = 3000, options = null) {
    if (locationReferenceRetryTimer !== null) clearTimeout(locationReferenceRetryTimer);
    locationReferenceRetryOptions = options;
    locationReferenceRetryTimer = setTimeout(() => {
        locationReferenceRetryTimer = null;
        const retryOptions = locationReferenceRetryOptions || { manual: false };
        locationReferenceRetryOptions = null;
        submitMissingFirstFrameBatch(retryOptions);
    }, Math.max(1000, Number(delay || 3000)));
}

function refreshLocationGateScenes(payload = {}) {
    const ids = new Set(payload.affected_scene_ids || []);
    for (const collection of [payload.blockers, payload.failures, payload.running_tasks]) {
        for (const item of collection || []) {
            for (const sceneId of item.affected_scene_ids || []) ids.add(sceneId);
        }
    }
    const targets = ids.size
        ? state.scenes.filter(scene => [...ids].some(id => String(id) === String(scene.id)))
        : state.scenes;
    targets.forEach(scene => updateSceneThumb(scene));
    if (targets.some(scene => String(scene.id) === String(state.currentSceneId))) {
        const current = targets.find(scene => String(scene.id) === String(state.currentSceneId));
        if (current) updateCurrentSceneDetail(current);
    }
    updateAutoCompleteHeader();
}

function handleLocationReferencePreflight(payload = {}, retryOptions = null) {
    setAutoImageBatchSubmitting(false);
    clearAutoImageBatchSession();
    applyLocationReferencePreflight(payload);
    refreshLocationGateScenes(payload);
    cancelLocationReferenceRetry();
    if ((payload.error_code || payload.code) === 'waiting_location_references') {
        scheduleLocationReferenceRetry(payload.retry_after_ms, retryOptions);
    }
}

function refreshBatchAffectedScenes(batchStatus) {
    const sceneIds = new Set((batchStatus?.items || []).map(item => item.scene_id).filter(Boolean));
    sceneIds.forEach(sceneId => {
        const scene = state.scenes.find(item => String(item.id) === String(sceneId));
        if (!scene) return;
        updateSceneThumb(scene);
        if (String(state.currentSceneId) === String(scene.id)) {
            updateCurrentSceneDetail(scene);
        }
    });
    updateAutoCompleteHeader();
}

/**
 * 批量补图单项完成后的候选区同步。
 * 场景轮询的收尾候选刷新（finishScenePolling → loadSceneCandidates）只在场景轮询
 * 恰好覆盖到「生成中→完成」迁移时执行；批量轮询先于场景轮询看到完成时，右侧
 * 候选面板会停留在旧的失败占位卡，新图不会显示为选中候选（首帧/参考生两种模式
 * 同链路，参考生模式手动补图最易触发）。这里在 item 迁移到 completed 时补一次：
 * 先调 task-status 触发服务端延迟选中绑定（resolve_scene_generation_bindings），
 * 再拉最新候选并局部重绘缩略图 / 候选区 / 助手面板媒体槽。
 */
async function refreshSceneCandidatesAfterBatchComplete(sceneId) {
    try {
        await api.getSceneTaskStatus(sceneId);
    } catch { /* 服务端绑定失败不阻塞候选刷新 */ }
    let candidates = null;
    try {
        await loadSceneCandidates(sceneId);
        candidates = state.sceneCandidates?.[sceneId];
    } catch {
        return;
    }
    const scene = state.scenes.find(item => String(item.id) === String(sceneId));
    if (!scene) return;
    const selImage = (candidates?.images || []).find(item => item.selected);
    if (selImage?.url && selImage.id) {
        scene.selectedFirstFrameId = selImage.id;
    }
    if (String(state.currentSceneId) === String(sceneId)) {
        if (state.chatMode === 'video' || state.chatMode === 'aivideo') {
            refreshSceneFirstFrameSlot(scene);
            refresh([Region.AGENT_PANEL]);
        }
        updateCurrentSceneDetail(scene);
    }
    updateSceneThumb(scene);
}

function handleBatchUpdate(batchStatus) {
    const prevItemsBySceneId = { ...(state.autoImageBatch?.itemsBySceneId || {}) };
    applyImageBatchStatus(batchStatus);
    // 本轮新完成的分镜（prev 未完成 → now completed）：立即同步候选区与选中展示，
    // 不等场景轮询收尾（其可能早已停止，见 refreshSceneCandidatesAfterBatchComplete 注释）
    const newlyCompletedSceneIds = pickNewlyCompletedSceneIds(
        prevItemsBySceneId,
        state.autoImageBatch?.itemsBySceneId || {},
    );
    refreshBatchAffectedScenes(batchStatus);
    newlyCompletedSceneIds.forEach(sceneId => {
        refreshSceneCandidatesAfterBatchComplete(sceneId);
    });
    const batchId = batchStatus?.batch_id || batchStatus?.batchId;
    if (batchId && !isAutoImageBatchTerminal(batchStatus.status)) {
        persistAutoImageBatchSession(batchId, state.autoImageBatch?.itemsBySceneId
            ? Object.keys(state.autoImageBatch.itemsBySceneId)
            : []);
    }
}

// 级联类失败码：只说明「前一幕失败」而不是根因，提示时跳过它们去找真正的失败项。
const BATCH_CASCADE_ERROR_CODES = new Set(['previous_group_failed', 'dependency_failed']);
// 失败码 → 短标签。未列出的码直接透出后端 error_message（多为可读文案）。
const BATCH_FAILURE_LABELS = {
    batch_item_running_timeout: { key: 'reason_batch_item_running_timeout', fallback: '生成超时' },
    grid_first_frame_failed: { key: 'reason_grid_first_frame_failed', fallback: '宫格图生成失败' },
    location_reference_generation_failed: { key: 'reason_location_reference_generation_failed', fallback: '场景参考图未生成' },
    quality_parent_reference_missing: { key: 'reason_quality_parent_reference_missing', fallback: '场景参考图缺失' },
};
const BATCH_FAILURE_MESSAGE_MAX_LENGTH = 80;

function pickBatchFailure(batchStatus) {
    const failed = (batchStatus?.items || []).filter(item => item.status === 'failed');
    if (!failed.length) return null;
    return failed.find(item => !BATCH_CASCADE_ERROR_CODES.has(item.error_code)) || failed[0];
}

/** 提示用的失败原因：已知失败码给短标签，其余剥掉包装前缀后透出 message。 */
function batchFailureReason(item) {
    const label = item && BATCH_FAILURE_LABELS[item.error_code];
    if (label) return t(label.key, label.fallback);
    let message = String((item && item.error_message) || '').trim()
        .replace(/^grid fallback submit failed:\s*/i, '')
        .replace(/^宫格生图失败:\s*/, '');
    if (!message) message = t('msg_generate_failed', '生成失败');
    return message.length > BATCH_FAILURE_MESSAGE_MAX_LENGTH
        ? `${message.slice(0, BATCH_FAILURE_MESSAGE_MAX_LENGTH)}…`
        : message;
}

/** 批次进入终态时的提示文案；成功或没有可读原因时返回空串（不提示）。 */
function batchTerminalNotice(batchStatus) {
    const status = String(batchStatus?.status || '');
    if (status !== 'failed' && status !== 'partial') return '';
    const reason = batchFailureReason(pickBatchFailure(batchStatus));
    if (status === 'failed') {
        return t('msg_batch_failed_with_reason', '分镜图批量生成失败：{reason}').replace('{reason}', reason);
    }
    return t('msg_batch_partial_with_reason', '分镜图批量生成 {done}/{total}，{failed} 个失败：{reason}')
        .replace('{done}', String(batchStatus.completed ?? 0))
        .replace('{total}', String(batchStatus.total ?? 0))
        .replace('{failed}', String(batchStatus.failed ?? 0))
        .replace('{reason}', reason);
}

/**
 * 「已有批次被接续」时给用户的提示文案；与接续无关的返回值返回空串。
 *
 * 同一故事板已有活跃批次时，后端返回 409 active_batch_exists（或幂等复用已有批次），
 * 前端会接管它的轮询。此前这一步完全静默：用户点了按钮却没有任何反馈，也看不到
 * 已有批次其实还在排队（2026-12-06 批次 2903）。排队态来自后端 queue_state。
 */
export function autoImageBatchTakenOverMessage(result) {
    if (!result) return '';
    if ((result.code || result.error_code) === 'active_batch_exists') {
        const queueState = String(result.queue_state || '');
        if (queueState === 'waiting_session') {
            return t('msg_batch_taken_over_waiting_session', '当前故事板有一个分镜图任务在等待重新登录，已为你接续显示进度');
        }
        if (queueState === 'queued') {
            const ahead = result.queue_ahead;
            return ahead !== null && ahead !== undefined && ahead !== '' && Number(ahead) > 0
                ? t('msg_batch_taken_over_queued', '当前故事板已有分镜图任务在排队（前面还有 {n} 个），已为你接续显示进度')
                    .replace('{n}', String(ahead))
                : t('msg_batch_taken_over_queued_first', '当前故事板已有分镜图任务在排队，已为你接续显示进度');
        }
        return t('msg_batch_taken_over', '当前故事板已有分镜图任务在进行，已为你接续显示进度');
    }
    if (result.idempotent_reuse) {
        return t('msg_batch_rejoined', '已接续当前故事板的分镜图任务进度');
    }
    return '';
}

function handleBatchTerminal(batchStatus) {
    handleBatchUpdate(batchStatus);
    clearAutoImageBatchSession();
    if (isAutoImageBatchTerminal(batchStatus?.status)) {
        state.autoImageBatch.status = batchStatus.status;
    }
    // 失败/部分失败必须给出原因：此前只刷新状态，用户等了半天只看到进度条消失。
    const notice = batchTerminalNotice(batchStatus);
    if (notice) showToast(notice, batchStatus?.status === 'partial' ? 'info' : 'error', 6000);
}

function pollBatch(batchId) {
    pollImageBatchStatus(batchId, {
        onUpdate: handleBatchUpdate,
        onTerminal: handleBatchTerminal,
        onRecoverableError: updateAutoCompleteHeader,
        onGiveUp: () => showToast(
            t('msg_batch_polling_stopped', '批量生图状态更新已暂停，请刷新页面恢复'),
            'warning',
            6000,
        ),
    });
}

async function refreshComputingPower() {
    try {
        const power = await api.fetchComputingPower();
        state.computingPower = power.computing_power ?? power.balance ?? state.computingPower;
        // 禁止 renderApp：批量生成时若用户正在预览，全量重建会打断视频
        patchHeaderPower();
    } catch {}
}

async function recoverBatch(batchId) {
    if (!batchId) return false;
    try {
        const status = await api.getStoryboardImageBatchStatus(batchId);
        applyImageBatchStatus(status);
        refreshBatchAffectedScenes(status);
        if (status.status === 'pending' || status.status === 'running') {
            persistAutoImageBatchSession(batchId, Object.keys(state.autoImageBatch.itemsBySceneId || {}));
            pollBatch(batchId);
            return true;
        }
        clearAutoImageBatchSession();
        return true;
    } catch (error) {
        if (error.status === 404 || error.code === 'not_found') {
            clearAutoImageBatchSession();
            resetAutoImageBatchState();
            updateAutoCompleteHeader();
            return false;
        }
        throw error;
    }
}

async function submitMissingFirstFrameBatch({
    manual = false,
    sceneIds = null,
    sequenceMode = null,
    existingPolicy = 'skip',
} = {}) {
    if (!state.storyboardId || !state.authToken || !state.scenes.length) return null;
    if (isAutoImageBatchActive()) {
        return manual ? {
            success: false,
            code: 'active_batch_exists',
            active_batch_id: state.autoImageBatch?.batchId || null,
        } : null;
    }

    const requested = Array.isArray(sceneIds) ? new Set(sceneIds.map(String)) : null;
    const missing = requested
        ? state.scenes.filter(scene => requested.has(String(scene.id)))
        : getMissingFirstFrameScenes();
    if (!missing.length) {
        if (!requested) {
            resetAutoImageBatchState();
            updateAutoCompleteHeader();
        }
        return null;
    }

    setAutoImageBatchSubmitting(true, existingPolicy);
    updateAutoCompleteHeader();

    try {
        const result = await api.autoGenerateMissingImages(state.storyboardId, {
            asset_type: 'first_frame',
            mode: 'auto',
            ratio: state.workflowRatio,
            task_type: getSelectedImageTaskId(state.autoImageSequenceMode !== 'speed'),
            sequence_mode: state.autoImageSequenceMode,
            ...(requested ? { scene_ids: missing.map(scene => scene.id) } : {}),
            ...(sequenceMode ? { sequence_mode: sequenceMode } : {}),
            existing_policy: existingPolicy,
        });
        if (LOCATION_REFERENCE_GATE_CODES.has(result?.error_code || result?.code)) {
            handleLocationReferencePreflight(result, {
                manual: false,
                sceneIds,
                sequenceMode,
                existingPolicy,
            });
            return result;
        }
        cancelLocationReferenceRetry();
        clearLocationReferencePreflight();
        applyImageBatchStatus(result);
        refreshBatchAffectedScenes(result);
        for (const item of result.items || []) {
            if (item.status === 'submitted' || item.status === 'already_running' || item.status === 'running') {
                pollSceneTaskStatus(item.scene_id);
            }
        }
        if (result.batch_id) {
            persistAutoImageBatchSession(result.batch_id, missing.map(scene => scene.id));
            pollBatch(result.batch_id);
        }
        refreshComputingPower();
        return result;
    } catch (error) {
        if (error.status === 409 && error.code === 'active_batch_exists' && error.payload?.active_batch_id) {
            const activeBatchId = error.payload.active_batch_id;
            setAutoImageBatchSubmitting(false);
            state.autoImageBatch.status = 'running';
            state.autoImageBatch.batchId = activeBatchId;
            updateAutoCompleteHeader();
            await recoverBatch(activeBatchId);
            // 接管已有批次的轮询，但不再静默：把排队态交回调用方，由界面给出提示
            // （见 autoImageBatchTakenOverMessage）。
            return {
                success: false,
                code: 'active_batch_exists',
                active_batch_id: activeBatchId,
                taken_over: true,
                queue_state: error.payload.active_queue_state || '',
                queue_ahead: error.payload.active_queue_ahead ?? null,
            };
        }
        if (LOCATION_REFERENCE_GATE_CODES.has(error.code)) {
            handleLocationReferencePreflight(error.payload || error.response || {
                error_code: error.code,
                error: error.message,
            }, {
                manual: false,
                sceneIds,
                sequenceMode,
                existingPolicy,
            });
            return null;
        }
        setAutoImageBatchSubmitting(false);
        clearAutoImageBatchSession();
        updateAutoCompleteHeader();
        if (manual) throw error;
        // 场景宫格仍在生成时，单次网络/服务异常不应永久终止自动推进。
        if (state.autoImageLocationGate?.status === 'waiting') {
            scheduleLocationReferenceRetry(
                state.autoImageLocationGate.retryAfterMs,
                { manual: false, sceneIds, sequenceMode, existingPolicy },
            );
        }
        console.warn('auto generate missing storyboard images failed', error);
        return null;
    }
}

/**
 * 清除「自动生成缺失首帧」的一次性去重标志位。
 *
 * 场景：用户删除所有分镜后重新拆分，storyboardId 不变，但场景集合已重建，
 * 应当允许新一轮自动生成重新触发一次。因此拆分成功后需主动调用本函数。
 */
export function resetAutoMissingImagesFlag(storyboardId = state.storyboardId) {
    if (!storyboardId) return;
    clearAutoImageBatchSession(storyboardId);
    cancelLocationReferenceRetry();
    resetAutoImageBatchState();
    updateAutoCompleteHeader();
}

export async function autoGenerateMissingFirstFrames() {
    if (!state.storyboardId || !state.authToken || !state.scenes.length) return;
    const recoverable = readAutoImageBatchSession(state.storyboardId);
    if (recoverable?.batchId) {
        try {
            const recovered = await recoverBatch(recoverable.batchId);
            if (recovered) return;
        } catch (error) {
            console.error('[image-batch] recover failed', error);
            showToast(
                t('msg_batch_recover_failed', '恢复批量生图状态失败：{message}')
                    .replace('{message}', String(error?.message || error || 'unknown')),
                'warning',
                7000,
            );
        }
    }
    // multi_reference 只限制“自动提交缺失首帧”，不能阻止已有批次的状态/失败恢复。
    if (state.videoImageMode === 'multi_reference') return;
    await submitMissingFirstFrameBatch({ manual: false });
}

export async function autoCompleteMissingFirstFrames(sceneIds = null, options = {}) {
    return submitMissingFirstFrameBatch({
        manual: true,
        sceneIds,
        sequenceMode: options.sequenceMode || null,
        existingPolicy: options.existingPolicy || 'skip',
    });
}

/** 使用当前登录会话重试失败 item，并清除后端 session_waiting 暂停标记。 */
export async function retryFailedImageBatch() {
    const batch = state.autoImageBatch || {};
    const batchId = batch.batchId;
    if (!batchId) {
        showToast(t('msg_batch_retry_missing_id', '未找到可重试的批次，请重新发起生成'), 'warning');
        return false;
    }
    try {
        const result = await api.retryStoryboardImageBatch(batchId);
        applyImageBatchStatus(result);
        refreshBatchAffectedScenes(result);
        const retriedCount = Number(result.retried_count || 0);
        if (result.status === 'pending' || result.status === 'running') {
            persistAutoImageBatchSession(
                batchId,
                Object.keys(state.autoImageBatch.itemsBySceneId || {}),
            );
            pollBatch(batchId);
        }
        if (retriedCount > 0) {
            showToast(
                t('msg_batch_retry_started', '已重新提交 {n} 个失败项')
                    .replace('{n}', String(retriedCount)),
                'success',
            );
        } else {
            showToast(
                t('msg_batch_auth_recovered', '批次调度已恢复；没有需要重置的失败项'),
                'info',
            );
        }
        return true;
    } catch (error) {
        showToast(
            error?.message || t('msg_batch_retry_failed', '重试失败，请稍后再试'),
            'error',
            8000,
        );
        return false;
    }
}
