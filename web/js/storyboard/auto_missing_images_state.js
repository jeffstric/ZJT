import state from './state.js';

export const AUTO_IMAGE_BATCH_ACTIVE_STATUSES = new Set(['submitting', 'pending', 'running']);
const AUTO_IMAGE_BATCH_TERMINAL_STATUSES = new Set(['completed', 'partial', 'failed']);
const TARGET_PLAN_STATUSES = new Set(['pending', 'regenerate_pending', 'already_running']);
const RUNNING_ITEM_STATUSES = new Set(['submitted', 'running']);
const PENDING_ITEM_STATUSES = new Set(['pending']);

/**
 * 与 web/js/storyboard/utils.js 的 t(key, fallback) 行为一致的本地实现。
 * 本模块被 tests/js/test_storyboard_batch_image_regenerate.js 以 new Function 沙箱
 * 执行源码(仅剥离 state.js 的 import),静态 import 会导致 SyntaxError,故内置等价实现。
 */
function t(key, fallback) {
    if (typeof window !== 'undefined' && window.ZJTi18n && window.ZJTi18n.t) {
        const translated = window.ZJTi18n.t(key);
        if (translated !== key) return translated;
    }
    return fallback || key;
}

function emptyBatchState() {
    return {
        batchId: null,
        status: 'idle',
        totalCount: 0,
        completedCount: 0,
        runningCount: 0,
        pendingCount: 0,
        failedCount: 0,
        skippedCount: 0,
        existingPolicy: 'skip',
        itemsBySceneId: {},
        message: '',
        submitting: false,
        // 后端 queue_state：queued（已创建，尚未拿到调度名额）/ waiting_session
        // （等待用户重新登录）/ running。批次创建即 running，单看 status 分不清
        // 「还没排到」和「已在生成」，界面展示以 queueState 为准。
        queueState: '',
        // queued 时排在前面的批次数（后端 queue_ahead），其余为 null。
        queueAhead: null,
    };
}

function emptyLocationGateState() {
    return {
        status: 'idle',
        errorCode: '',
        message: '',
        blockers: [],
        affectedSceneIds: [],
        retryAfterMs: 0,
    };
}

function getStorageKey(storyboardId = state.storyboardId) {
    return storyboardId ? `storyboard_auto_missing_images_${storyboardId}` : '';
}

function numericId(value) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
}

function normalizeItem(item = {}) {
    const sceneId = numericId(item.scene_id ?? item.sceneId);
    const extra = item.extra_json || item.extraJson || {};
    return {
        id: item.id,
        sceneId,
        status: String(item.status || '').toLowerCase(),
        planStatus: String(item.plan_status || item.planStatus || extra.plan_status || '').toLowerCase(),
        existingPolicy: String(item.existing_policy || item.existingPolicy || extra.existing_policy || 'skip').toLowerCase(),
        baseAssetId: item.base_asset_id ?? item.baseAssetId ?? extra.base_asset_id ?? null,
        waiting: String(item.waiting || extra.waiting || '').toLowerCase(),
        assetId: item.asset_id ?? item.assetId ?? null,
        resultUrl: item.result_url || item.resultUrl || '',
        errorCode: item.error_code || item.errorCode || '',
        errorMessage: item.error_message || item.errorMessage || '',
    };
}

function isTargetItem(item) {
    if (TARGET_PLAN_STATUSES.has(item.planStatus)) return true;
    return !item.planStatus && item.status && item.status !== 'skipped';
}

function isFirstFrameRunning(scene) {
    const status = scene?.taskStatus?.first_frame;
    return status === 0 || status === 1;
}

export function resetAutoImageBatchState() {
    state.autoImageBatch = emptyBatchState();
    state.autoImageLocationGate = emptyLocationGateState();
}

export function clearLocationReferencePreflight() {
    state.autoImageLocationGate = emptyLocationGateState();
}

export function applyLocationReferencePreflight(payload = {}) {
    const errorCode = String(payload.error_code || payload.errorCode || payload.code || '');
    const blockers = Array.isArray(payload.blockers) ? payload.blockers : [];
    const sources = [
        ...blockers,
        ...(Array.isArray(payload.failures) ? payload.failures : []),
        ...(Array.isArray(payload.running_tasks) ? payload.running_tasks : []),
    ];
    const affected = new Set(
        (payload.affected_scene_ids || payload.affectedSceneIds || []).map(numericId).filter(Boolean),
    );
    for (const source of sources) {
        for (const sceneId of source?.affected_scene_ids || source?.affectedSceneIds || []) {
            const normalized = numericId(sceneId);
            if (normalized) affected.add(normalized);
        }
    }
    const status = errorCode === 'waiting_location_references'
        ? 'waiting'
        : (errorCode === 'location_reference_generation_failed' ? 'failed' : 'blocked');
    state.autoImageLocationGate = {
        status,
        errorCode,
        message: payload.message || payload.error || t('msg_location_refs_not_ready', '场景参考图尚未就绪'),
        blockers,
        affectedSceneIds: [...affected],
        retryAfterMs: Number(payload.retry_after_ms || payload.retryAfterMs || 0),
    };
    return state.autoImageLocationGate;
}

export function setAutoImageBatchSubmitting(submitting, existingPolicy = 'skip', stageMessage = '') {
    state.autoImageBatch = {
        ...emptyBatchState(),
        ...state.autoImageBatch,
        status: submitting ? 'submitting' : 'idle',
        submitting: Boolean(submitting),
        existingPolicy,
        // 提交前置阶段（3D 场景覆盖检测与补建）的进度文案；空串表示无阶段
        // 信息，按钮回退到默认「正在提交…」文案。
        message: submitting ? String(stageMessage || '') : '',
    };
}

export function isAutoImageBatchActive() {
    return AUTO_IMAGE_BATCH_ACTIVE_STATUSES.has(state.autoImageBatch?.status);
}

export function isAutoImageBatchTerminal(status = state.autoImageBatch?.status) {
    return AUTO_IMAGE_BATCH_TERMINAL_STATUSES.has(status);
}

/**
 * 是否允许 batch 轮询结果写回场景首帧。
 * 用户涂色/手动选候选后 selectedFirstFrameId 会指向新资产；batch item 仍挂着生成时的旧 asset，
 * 若无条件覆盖会出现「涂色后隔一会又变回原图」。
 */
export function shouldApplyBatchFirstFrameToScene(scene, item = {}) {
    if (!scene) return false;
    const curSel = scene.selectedFirstFrameId;
    const hasSelection = !(curSel === null || curSel === undefined || curSel === '');
    const batchAssetId = item.assetId;
    const hasBatchAsset = !(batchAssetId === null || batchAssetId === undefined || batchAssetId === '');
    const isRegeneration = item.planStatus === 'regenerate_pending';

    // 重生成成功前保留旧选中；仅当用户仍停留在发起任务时的旧资产上，才允许新结果接管。
    if (isRegeneration && item.baseAssetId != null && String(curSel) === String(item.baseAssetId)) {
        return true;
    }

    // 尚无选中：允许用 batch 结果补全缺失首帧
    if (!hasSelection) return true;
    // batch 还没落到 asset：仅当场景仍无图时可写 URL（不改 selected）
    if (!hasBatchAsset) return !String(scene.firstFrameUrl || '').trim();
    // 仅当当前选中仍是 batch 对应资产时才同步（URL 更新 / 宫格拆分回写）
    return String(curSel) === String(batchAssetId);
}

export function applyImageBatchStatus(batchStatus = {}) {
    const itemsBySceneId = {};
    const targetItems = [];

    for (const rawItem of batchStatus.items || []) {
        const item = normalizeItem(rawItem);
        if (!item.sceneId) continue;
        itemsBySceneId[item.sceneId] = item;
        if (isTargetItem(item)) targetItems.push(item);

        const scene = state.scenes.find(entry => String(entry.id) === String(item.sceneId));
        if (!scene) continue;

        // 用户已选其它候选（含涂色上传）时，禁止 batch 用旧 asset 覆盖
        if (!shouldApplyBatchFirstFrameToScene(scene, item)) {
            continue;
        }

        // 仅 completed/ready 写 URL；禁止用宫格整图覆盖已有单格首帧（避免缩略图/主预览闪烁）
        if (item.resultUrl) {
            const next = String(item.resultUrl).trim();
            const cur = String(scene.firstFrameUrl || '').trim();
            const nextIsGrid = /\/storyboard\/temp\//i.test(next) || /grid/i.test(next);
            const curIsGrid = /\/storyboard\/temp\//i.test(cur) || /grid/i.test(cur);
            const statusOk = !item.status || item.status === 'completed' || item.status === 'already_ready'
                || item.status === 'running' || item.status === 'submitted';
            if (statusOk && next && !(nextIsGrid && cur && !curIsGrid)) {
                scene.firstFrameUrl = next;
            }
        }
        const isRegeneration = item.planStatus === 'regenerate_pending';
        if (item.assetId && (!isRegeneration || item.status === 'completed')) {
            scene.selectedFirstFrameId = item.assetId;
        }
    }

    const completedCount = targetItems.filter(item => item.status === 'completed').length;
    const runningCount = targetItems.filter(item => RUNNING_ITEM_STATUSES.has(item.status)).length;
    const pendingCount = targetItems.filter(item => PENDING_ITEM_STATUSES.has(item.status)).length;
    const failedCount = targetItems.filter(item => item.status === 'failed').length;
    const skippedCount = targetItems.filter(item => item.status === 'skipped').length;

    state.autoImageBatch = {
        batchId: batchStatus.batch_id ?? batchStatus.batchId ?? state.autoImageBatch?.batchId ?? null,
        status: String(batchStatus.status || 'running').toLowerCase(),
        totalCount: targetItems.length,
        completedCount,
        runningCount,
        pendingCount,
        failedCount,
        skippedCount,
        existingPolicy: String(
            batchStatus.existing_policy
            || batchStatus.existingPolicy
            || state.autoImageBatch?.existingPolicy
            || 'skip',
        ).toLowerCase(),
        itemsBySceneId,
        message: batchStatus.message || '',
        submitting: false,
        queueState: String(batchStatus.queue_state || ''),
        queueAhead: toQueueAhead(batchStatus.queue_ahead),
    };
    return state.autoImageBatch;
}

/** 后端 queue_ahead → 数字；缺省 / null / 非数字统一为 null（不要把 null 变成 0）。 */
function toQueueAhead(value) {
    if (value === null || value === undefined || value === '') return null;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
}

const BATCH_ITEM_COMPLETED_STATUSES = new Set(['completed', 'already_ready']);

/** batch item 是否处于「已完成」口径（与 applyImageBatchStatus 的写回条件一致） */
export function isBatchItemCompleted(item) {
    return Boolean(item) && BATCH_ITEM_COMPLETED_STATUSES.has(String(item.status || ''));
}

/**
 * 批量轮询 diff：找出本轮新完成的分镜（prev 未完成 → now completed）。
 * 场景轮询的收尾候选刷新只在轮询恰好覆盖「生成中→完成」迁移时执行；批量轮询
 * 先于场景轮询看到完成时，右侧候选面板会停留在旧的失败占位卡，新图不显示为
 * 选中候选。调用方据此对每个新完成分镜补一次候选同步（含服务端延迟选中绑定）。
 */
export function pickNewlyCompletedSceneIds(prevItemsBySceneId = {}, nextItemsBySceneId = {}) {
    const newlyCompleted = [];
    for (const item of Object.values(nextItemsBySceneId || {})) {
        if (!item?.sceneId || !isBatchItemCompleted(item)) continue;
        if (isBatchItemCompleted(prevItemsBySceneId[item.sceneId])) continue;
        newlyCompleted.push(item.sceneId);
    }
    return newlyCompleted;
}

export function getFirstFrameDisplayStatus(scene) {
    const item = state.autoImageBatch?.itemsBySceneId?.[scene?.id];
    if (item?.planStatus === 'regenerate_pending') {
        if (RUNNING_ITEM_STATUSES.has(item.status)) return 'regenerating';
        if (PENDING_ITEM_STATUSES.has(item.status)) return 'regenerate_pending';
        if (item.status === 'failed') return 'regenerate_failed';
    }
    if (scene?.firstFrameUrl) return 'ready';
    const gate = state.autoImageLocationGate || emptyLocationGateState();
    const affected = (gate.affectedSceneIds || []).some(
        sceneId => String(sceneId) === String(scene?.id),
    );
    if (affected) {
        return gate.status === 'waiting' ? 'waiting_location' : 'blocked_location';
    }
    if (item) {
        if (RUNNING_ITEM_STATUSES.has(item.status)) return 'running';
        if (item.status === 'failed') return 'failed';
        if (PENDING_ITEM_STATUSES.has(item.status)) {
            if (item.waiting === 'location_grid_reference') return 'waiting_location';
            if (item.waiting === 'previous_group_first_frame') return 'waiting_prev';
            if (item.waiting === 'user_session') return 'waiting_session';
            return 'pending';
        }
    }
    if (isFirstFrameRunning(scene)) return 'running';
    return 'missing';
}

export function getMissingFirstFrameScenes() {
    return (state.scenes || []).filter(scene => {
        if (scene.firstFrameUrl) return false;
        const displayStatus = getFirstFrameDisplayStatus(scene);
        return displayStatus !== 'pending' && displayStatus !== 'running';
    });
}

export function getAutoCompleteSummary() {
    const totalScenes = (state.scenes || []).length;
    const missingScenes = getMissingFirstFrameScenes();
    const batch = state.autoImageBatch || emptyBatchState();
    return {
        totalScenes,
        missingCount: missingScenes.length,
        missingSceneIds: missingScenes.map(scene => scene.id),
        batch,
        active: AUTO_IMAGE_BATCH_ACTIVE_STATUSES.has(batch.status),
        terminal: AUTO_IMAGE_BATCH_TERMINAL_STATUSES.has(batch.status),
    };
}

export function getAutoCompleteButtonViewModel() {
    const summary = getAutoCompleteSummary();
    const batch = summary.batch;
    if (batch.submitting || batch.status === 'submitting') {
        const regenerating = batch.existingPolicy === 'regenerate';
        const fallbackLabel = regenerating
            ? t('status_submitting_regeneration', '正在提交重新生成任务')
            : t('status_submitting_autofill', '正在提交补全任务');
        return {
            icon: 'loading',
            // 前置阶段有进度文案时直接展示（如「正在准备 3D 构图参考图 3/25」）
            label: batch.message ? batch.message : fallbackLabel,
            locked: true,
            disabled: false,
            busy: true,
            className: 'auto-complete-button is-running',
        };
    }
    if (summary.active) {
        const regenerating = batch.existingPolicy === 'regenerate';
        const baseLabel = regenerating ? t('status_regenerating', '重新生成中') : t('status_autofilling', '补全中');
        // 排队中 / 等待重新登录必须与「已在生成」区分开：批次创建即 running，
        // 否则高峰期用户只会看到「补全中 0/N」却迟迟不出图（2026-12-06 批次 2903）。
        const queuedLabel = batch.queueState === 'queued'
            ? (batch.queueAhead > 0
                ? t('status_batch_queued_ahead', '排队中（前面还有 {n} 个任务）').replace('{n}', String(batch.queueAhead))
                : t('status_batch_queued', '排队中，等待调度'))
            : '';
        const waitingSessionLabel = batch.queueState === 'waiting_session'
            ? t('status_batch_waiting_session', '登录已失效，重新登录后自动继续')
            : '';
        return {
            icon: 'loading',
            label: queuedLabel || waitingSessionLabel
                || `${baseLabel} ${batch.completedCount}/${batch.totalCount || summary.missingCount}`,
            locked: true,
            disabled: false,
            busy: true,
            className: 'auto-complete-button is-running',
        };
    }
    if (!summary.active && batch.failedCount > 0) {
        const firstError = Object.values(batch.itemsBySceneId || {})
            .find(item => item.status === 'failed' && item.errorMessage)?.errorMessage || '';
        return {
            icon: 'wand',
            label: t('btn_retry_failed_image_items', '重试失败图片 {n} 项')
                .replace('{n}', String(batch.failedCount)),
            locked: false,
            disabled: false,
            busy: false,
            retryFailed: true,
            className: 'auto-complete-button has-failures',
            title: firstError || t('msg_batch_failed_items', '部分分镜图片生成失败'),
        };
    }
    const gate = state.autoImageLocationGate || emptyLocationGateState();
    if (gate.status === 'waiting') {
        return {
            icon: 'loading',
            label: t('status_waiting_location_refs', '等待场景参考图'),
            locked: true,
            disabled: false,
            busy: true,
            className: 'auto-complete-button is-running',
        };
    }
    if (gate.status === 'blocked' || gate.status === 'failed') {
        return {
            icon: 'wand',
            label: t('btn_recheck_and_generate', '重新检查并生成'),
            locked: false,
            disabled: false,
            busy: false,
            className: 'auto-complete-button is-location-blocked',
        };
    }
    if (summary.missingCount > 0) {
        // 参考生视频模式下分镜图非必需，补全仅为可选增强（有图会作为主参考）
        const isRefVideoMode = state.videoImageMode === 'multi_reference';
        return {
            icon: 'wand',
            label: isRefVideoMode ? t('label_complete_scene_images_optional', '补全分镜图（可选）') : t('btn_auto_fill_missing_scenes', '自动补全未生成分镜'),
            locked: false,
            disabled: false,
            busy: false,
            className: 'auto-complete-button',
        };
    }
    return {
        icon: 'success',
        label: t('status_all_scenes_generated', '分镜已全部生成'),
        locked: false,
        disabled: true,
        busy: false,
        className: 'auto-complete-button is-complete',
    };
}

export function getFirstFrameStatusLabel(status) {
    // 参考生视频模式下分镜图非必需：缺失不视为「待生成」，避免误导用户必须补图
    if (status === 'missing' && state.videoImageMode === 'multi_reference') {
        return t('status_scene_image_exempt', '免分镜图');
    }
    return {
        missing: t('status_first_frame_pending', '待生成'),
        pending: t('status_queued', '排队中'),
        waiting_location: t('status_waiting_location', '等场景参考'),
        blocked_location: t('status_blocked_by_location_missing', '依赖场景缺图'),
        waiting_prev: t('status_waiting_previous_scene', '等前置分镜'),
        waiting_session: t('status_scene_waiting_session', '等待重新登录'),
        running: t('status_generating', '生成中'),
        regenerating: t('status_regenerating', '重新生成中'),
        regenerate_pending: t('status_regenerate_queued', '重新生成排队中'),
        regenerate_failed: t('status_regenerate_failed', '重新生成失败'),
        failed: t('msg_generate_failed', '生成失败'),
        ready: '',
    }[status] || t('status_first_frame_pending', '待生成');
}

function getAvailableStorages() {
    const storages = [];
    try {
        if (typeof sessionStorage !== 'undefined') storages.push(sessionStorage);
    } catch {}
    try {
        if (typeof localStorage !== 'undefined') storages.push(localStorage);
    } catch {}
    return storages;
}

function getCurrentUserId() {
    try {
        return String(localStorage.getItem('user_id') || '');
    } catch {
        return '';
    }
}

export function readAutoImageBatchSession(storyboardId = state.storyboardId) {
    const storageKey = getStorageKey(storyboardId);
    if (!storageKey) return null;
    const currentUserId = getCurrentUserId();

    for (const storage of getAvailableStorages()) {
        let raw = null;
        try {
            raw = storage.getItem(storageKey);
        } catch {
            continue;
        }
        if (!raw) continue;
        try {
            if (raw === '1') {
                storage.removeItem(storageKey);
                continue;
            }
            const parsed = JSON.parse(raw);
            if (parsed?.version !== 2
                || Number(parsed.storyboardId) !== Number(storyboardId)
                || !parsed.batchId) {
                storage.removeItem(storageKey);
                continue;
            }
            // 换账号后不能复用旧账号 batchId，否则 status 会因归属校验失败。
            if (parsed.userId && currentUserId && String(parsed.userId) !== currentUserId) {
                clearAutoImageBatchSession(storyboardId);
                return null;
            }
            return parsed;
        } catch {
            try {
                storage.removeItem(storageKey);
            } catch {}
        }
    }
    return null;
}

export function persistAutoImageBatchSession(batchId, targetSceneIds = [], storyboardId = state.storyboardId) {
    const storageKey = getStorageKey(storyboardId);
    if (!storageKey || !batchId) return;
    const payload = JSON.stringify({
        version: 2,
        storyboardId,
        userId: getCurrentUserId(),
        batchId,
        targetSceneIds,
        updatedAt: new Date().toISOString(),
    });
    // sessionStorage 覆盖同标签页刷新；localStorage 让关闭标签页/新标签页也能
    // 恢复仍在运行的批次。终态时两者都会清除。
    for (const storage of getAvailableStorages()) {
        try {
            storage.setItem(storageKey, payload);
        } catch {}
    }
}

export function clearAutoImageBatchSession(storyboardId = state.storyboardId) {
    const storageKey = getStorageKey(storyboardId);
    if (!storageKey) return;
    for (const storage of getAvailableStorages()) {
        try {
            storage.removeItem(storageKey);
        } catch {}
    }
}
