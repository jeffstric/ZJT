import state, { getSelectedImageTaskId, refreshSceneFirstFrameSlot, isSpatialGenerationAvailable } from './state.js';
import * as api from './api.js';
import { showToast, t } from './utils.js';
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
import { hasThreeSceneCode, invalidateSpatialPreviewCache } from './spatial_3d_preview.js';
import { ensureThreeShotRefImages } from './three_shot_capture.js';
import { ensureShotTopViewUrls } from './three_topview_capture.js';
import { ensurePhotoTopViewsQuiet, sceneLocationId } from './photo_topview_cache.js';
// [shot-conformity] 独立模块挂点：批次补图完成后守望后台的「成图 3D 一致性审查」结果
import { watchShotConformity, mountShotConformityBadge } from './shot_conformity.js';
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
    // [shot-conformity] 独立模块挂点：批次新首帧就绪，先补建角标节点（结论未到是
    // 隐藏占位），再守望后台审查结果（两者自带容错）。
    // 补建不能省：updateSceneThumb 对时间轴只换 .scene-timeline-thumb 的 innerHTML，
    // 角标是它的兄弟节点，不会被带着重渲。
    mountShotConformityBadge(sceneId);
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

    // 先置 submitting 再跑提交前置（3D 场景覆盖检测与补建）：头部按钮立即转 busy
    // 并锁定（点击处理器按 data-batch-locked 拦截重复发起），进度写入 message 展示，
    // 避免「后端已在生成、前端毫无显示」。
    const stage = (stageMessage) => {
        setAutoImageBatchSubmitting(true, existingPolicy, stageMessage);
        updateAutoCompleteHeader();
    };
    stage('');

    // 3D 场景覆盖检测（2026-12-01 优化）：生成分镜图前检测各分镜是否有对应 3D 场景
    // （three_scene_code）。效果模式拆分「生成3D空间」已为每镜产出 3D 场景；拆分漏写
    // 的镜先补建 3D 场景再生成，全部已覆盖则直接生成——不再做场景朝向参考图预热
    // （LLM 生成，与拆分「生成3D空间」功能重复，且阻塞提交数分钟）。
    // 仅 3D 故事板（任一分镜带代码）需要检测；逐镜串行补建（后端按当前库内链式上下文
    // 生成，按 sortOrder 排序保证前一镜先补、后一镜可继承）；单镜失败不阻断批次
    // （该镜按无 3D 空间降级生成，与既有缺代码行为一致）。
    // 3D 补建与截图供生图是商业自动操作：能力位关闭（社区版/旧商业包/
    // 授权失效）时整段跳过，存量 3D 字段分镜按普通参考图路径生成。
    if (isSpatialGenerationAvailable() && state.scenes.some(hasThreeSceneCode)) {
        const missingCodeScenes = missing
            .filter(scene => !hasThreeSceneCode(scene))
            .sort((a, b) => (a.sortOrder || 0) - (b.sortOrder || 0));
        let supplemented = 0;
        for (let index = 0; index < missingCodeScenes.length; index += 1) {
            const scene = missingCodeScenes[index];
            stage(t('status_supplementing_three_scenes', '正在为 {done}/{total} 个分镜补充 3D 场景')
                .replace('{done}', String(index + 1))
                .replace('{total}', String(missingCodeScenes.length)));
            try {
                const resp = await api.supplementThreeScene(scene.id);
                if (resp && resp.success && resp.prompt_json) {
                    scene._fullPrompt = resp.prompt_json;
                    supplemented += 1;
                }
            } catch (error) {
                console.warn('[three-supplement] 分镜 %s 3D 场景补建失败:', scene.id, error);
            }
        }
        if (missingCodeScenes.length && supplemented < missingCodeScenes.length) {
            showToast(
                t('msg_three_supplement_partial', '部分分镜 3D 场景补建失败（已按无 3D 空间生成）'),
                'error',
            );
        }
        // 补建改写了 three_scene_code：失效预览缓存，否则下方截图仍按旧缓存
        // 查找 preview，新补建的镜会截不到图。
        if (supplemented) invalidateSpatialPreviewCache();

        // 3D 机位截图就绪（2026-12-01 恢复）：截图是本地离屏渲染（无 LLM、无算力，
        // 每镜亚秒级），不与拆分「生成3D空间」重复——它是生图的最强空间参考，缺失时
        // 服务端降级纯文字生图（成图易与 3D 空间大幅偏差），审查也只能降级为文字事实
        // 判断（明显矛盾不敢判 fail，见 305室内 分镜2 便签墙方位颠倒误判有瑕疵案）。
        // refresh:false 只拍缺截图的镜（含上方补建成功的镜），已有截图复用不重拍。
        const shotRefTargets = missing.filter(hasThreeSceneCode);
        if (shotRefTargets.length) {
            stage(t('status_preparing_three_shot_refs', '正在准备 {total} 个分镜的 3D 构图参考图')
                .replace('{total}', String(shotRefTargets.length)));
            try {
                const ensured = await ensureThreeShotRefImages(shotRefTargets, { refresh: false });
                if (ensured) console.info('[three-shot] 已为 %d 镜生成 3D 构图参考图', ensured);
            } catch (error) {
                console.warn('[three-shot] 3D 构图参考图批量生成异常:', error);
            }
            // 3D 俯视鸟瞰（2026-12-07 起全镜必传）：批量路径原本只跑上面的
            // ensureThreeShotRefImages，从不进 scene_plate_cache 的 ensure 链，
            // 导致 prompt_json.shot_top_view_image 永远不存在、后端不注入鸟瞰
            // （真机：任务 15012 / scene 2888 只传了 3 张参考图）。
            // 3D 鸟瞰只能前端 WebGL 渲染，后端无法生成、无法自愈，必须在此补齐。
            // 必须在 api.autoGenerateMissingImages 提交之前 await 完成：后端 job
            // 由 scheduler 异步处理，读的是提交时刻的 prompt_json。
            stage(t('status_preparing_shot_top_views', '正在准备 {total} 个分镜的 3D 俯视鸟瞰图')
                .replace('{total}', String(shotRefTargets.length)));
            try {
                const topviews = await ensureShotTopViewUrls(shotRefTargets);
                console.info('[shot-topview] 已为 %d 镜生成 3D 俯视鸟瞰图', topviews);
            } catch (error) {
                // fail-open：单镜/整批失败都不阻断补图，后端无鸟瞰时跳过注入
                console.warn('[shot-topview] 3D 俯视鸟瞰图批量生成异常:', error);
            }
        }

        // 场景顶视图（由场景默认照片 AI 生成，替代默认照片作场景项参考）。
        // 后端生成是异步的（edit_image 30~60s），且**未就绪时会完全没有场景参考图**
        // （门状态剪枝会把默认照片摘掉）→ 各分镜纹理不一致。批量路径此前完全没有
        // 这一步（真机 20:19-20:21 批次：5 个场景的顶视图 20:22 才落库，整批走回退）。
        // 这里按 location 去重串行 ensure，提交前等就绪（每场景最多 60s，超时放行）。
        const topviewTargets = missing.filter((scene) => sceneLocationId(scene.id));
        if (topviewTargets.length) {
            stage(t('status_preparing_photo_top_views', '正在准备场景顶视图（每个场景首次约 3 分钟，之后直接复用）'));
            try {
                const stats = await ensurePhotoTopViewsQuiet(topviewTargets);
                console.info('[photo-topview] 场景顶视图就绪 %d/%d', stats.ready, stats.total);
            } catch (error) {
                console.warn('[photo-topview] 场景顶视图批量 ensure 异常:', error);
            }
        }
    }

    // 前置完成，恢复默认提交文案后调用提交接口
    stage('');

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
