import state, { getSelectedImageTaskId, refreshSceneFirstFrameSlot } from './state.js';
import * as api from './api.js';
import { showToast } from './utils.js';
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
import { ensureThreeShotRefImages } from './three_shot_capture.js';
// [shot-conformity] 独立模块挂点：批次补图完成后守望后台的「成图 3D 一致性审查」结果
import { watchShotConformity } from './shot_conformity.js';
import { ensureScenePlatesQuiet } from './scene_plate_cache.js';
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
    // [shot-conformity] 独立模块挂点：批次新首帧就绪，守望后台审查结果（自带容错）
    watchShotConformity(sceneId);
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

function handleBatchTerminal(batchStatus) {
    handleBatchUpdate(batchStatus);
    clearAutoImageBatchSession();
    if (isAutoImageBatchTerminal(batchStatus?.status)) {
        state.autoImageBatch.status = batchStatus.status;
    }
}

function pollBatch(batchId) {
    pollImageBatchStatus(batchId, {
        onUpdate: handleBatchUpdate,
        onTerminal: handleBatchTerminal,
        onRecoverableError: updateAutoCompleteHeader,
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

    // 3D 空间镜的构图参考图就绪（效果模式按镜分流依赖它，2026-11-03）：
    // 有 three_scene_code 且缺 three_shot_ref_image 的镜先离屏截图+上传+写回。
    // 单镜失败不阻断批次（服务端对缺截图的 3D 镜降级纯文字并打日志）。
    // 不在这里再写 spatial_reference_image。已有机位截图或空镜底图时，
    // 服务端不再附上那张旧快照。
    try {
        const ensured = await ensureThreeShotRefImages(missing, { refresh: true });
        if (ensured) console.info('[three-shot] 已为 %d 镜生成 3D 构图参考图', ensured);
    } catch (error) {
        console.warn('[three-shot] 3D 构图参考图批量生成异常:', error);
    }

    // 场景朝向对面图预热（2026-11-21 改为同步等待）：原先 fire-and-forget 的
    // 前提「调度器逐镜推进需数分钟」已被打破——批次每镜约 10 秒就提交完，
    // 而对面图出图约 85 秒，后台预热一张都赶不上（真机 job=121：8 镜 0 张
    // 用上，全部降级默认照片）。这里 await 等预热完成再提交批次：首个
    // need_build 的镜等出图落库（约 1 分钟/张，location 级复用，同场景只建
    // 一张），其余镜 ready/not_needed 立即返回；预热失败不阻断批次
    // （catch 后继续，降级路径与原行为一致）。
    try {
        await ensureScenePlatesQuiet(missing.map(scene => scene.id));
    } catch (error) {
        console.warn('[scene-plate] 批量预热异常:', error);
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
            return null;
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
    if (state.videoImageMode === 'multi_reference') return;
    if (!state.storyboardId || !state.authToken || !state.scenes.length) return;
    const recoverable = readAutoImageBatchSession(state.storyboardId);
    if (recoverable?.batchId) {
        const recovered = await recoverBatch(recoverable.batchId);
        if (recovered) return;
    }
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
