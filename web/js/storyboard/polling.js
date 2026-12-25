// 任务状态轮询：生成后轮询 GET /scene/{id}/task-status，更新选中资产 url/状态并刷新画面。
// ai_tools/ai_audio 状态：0=PENDING, 1=PROCESSING, 2=COMPLETED, -1=FAILED（进行中=0或1）。
// 渲染策略：某分镜产出/状态变化时，只局部更新该分镜相关的 UI（缩略图、主预览、候选、单条对话行），
//          不再全量 renderApp()——避免对话框焦点被销毁、DevTools 选中节点失效。
// 轮询调度（f1096）：四个轮询入口全部改走 poll_scheduler——渐进退避（无进展 2s→15s）、
//          页面隐藏暂停、连续错误放弃、无进展 30 分钟软超时；终态停止语义与原实现一致。
//          script-split 维持固定节奏，服务端 poll_after_ms 仍优先。
import state, { refreshSceneFirstFrameSlot } from './state.js';
import * as api from './api.js';
import { applySceneDuration } from './scene_duration.js';
import { t } from './utils.js';
import { loadSceneCandidates } from './scene_candidates.js';
import {
    captureAssetSelection,
    isPollAssetSelectionCurrent,
} from './candidate_selection_state.js';
import {
    updateAutoCompleteHeader,
    updateSceneThumb,
    updateCurrentSceneDetail,
    updateDigitalHumanAudioHint,
    updateDialogueRow,
    updateDialogueAudioSourcePanel,
    updateSceneDurationInput,
    updateTimelineProgress,
    refresh,
    Region,
} from './render.js';
import scheduler from '../poll_scheduler.js';
// [shot-conformity] 独立模块挂点：图就绪后守望后台的「成图 3D 一致性审查」结果
import { watchShotConformity, mountShotConformityBadge } from './shot_conformity.js';

const POLL_INTERVAL = 4000;
// 场景/批量/配音轮询共用节拍：首轮 2s 保留生成初期的响应感，无进展逐步放大到 15s，
// 任务分钟级生成期间平均间隔 ~10s（原固定 4s），全站 task-status 请求量预期降 ~60%+。
const SCHEDULER_OPTS = {
    initial: 2000,
    growth: 1.5,
    max: 15000,
    onDeadline: () => console.warn('[polling] 任务长时间无进展，已暂停轮询（刷新页面或重新触发生成可恢复）'),
    onGiveUp: () => console.warn('[polling] 连续轮询失败，已暂停轮询（网络恢复后刷新页面或重新触发生成可恢复）'),
};
// 记录「本轮轮询见过进行中任务」：收尾时刷新候选区，把 generating 占位卡修正为最终状态
const pollHadActivity = {};

function isRenderableCandidateUrl(url) {
    if (url == null) return false;
    const value = String(url).trim();
    if (!value) return false;
    // 逗号拼接多图是输入参考图，不是单张结果图
    if (value.includes(',')) return false;
    return true;
}

/**
 * 本地已点取消时，进行中的旧轮询不能把占位卡写回「生成中」。
 * 已经有可播放结果时说明取消没赶上，清掉标记并保留服务端状态。
 * 只见到 -2 时不删标记，否则下一轮过期的 status=1 又会把卡片救活。
 */
function applySceneTaskCancelGuard(aiToolId, status, hasResultUrl) {
    const key = aiToolId == null || aiToolId === '' ? '' : String(aiToolId);
    if (!key || !state.sceneTaskCancelByToolId) return status;
    const phase = state.sceneTaskCancelByToolId[key];
    if (phase !== 'cancelled' && phase !== 'cancelling' && phase !== 'busy') return status;
    if (hasResultUrl) {
        delete state.sceneTaskCancelByToolId[key];
        return status;
    }
    const numeric = Number(status);
    if (numeric === -2 || status === 'cancelled' || status === 'CANCELLED') {
        state.sceneTaskCancelByToolId[key] = 'cancelled';
        return -2;
    }
    if (phase === 'cancelled') return -2;
    return status;
}

/** 轮询收尾兜底：图片与视频候选、taskStatus 里的取消标记统一纠正。 */
function applySceneTaskCancelGuardToScene(sceneId) {
    const bucket = state.sceneCandidates?.[sceneId] || {};
    ['videos', 'images'].forEach((listKey) => {
        (bucket[listKey] || []).forEach((item) => {
            item.status = applySceneTaskCancelGuard(
                item.aiToolId,
                item.status,
                isRenderableCandidateUrl(item.url),
            );
        });
    });
    const scene = state.scenes.find(item => String(item.id) === String(sceneId));
    if (!scene?.taskStatus) return;
    const videoToolId = scene.taskStatus.video_ai_tool_id;
    if (videoToolId != null && videoToolId !== '') {
        const matched = (bucket.videos || []).find(item => String(item.aiToolId || '') === String(videoToolId));
        scene.taskStatus.video = applySceneTaskCancelGuard(
            videoToolId,
            scene.taskStatus.video,
            Boolean(matched && isRenderableCandidateUrl(matched.url)),
        );
    }
    const frameToolId = scene.taskStatus.first_frame_ai_tool_id;
    if (frameToolId != null && frameToolId !== '') {
        const matched = (bucket.images || []).find(item => String(item.aiToolId || '') === String(frameToolId));
        scene.taskStatus.first_frame = applySceneTaskCancelGuard(
            frameToolId,
            scene.taskStatus.first_frame,
            Boolean(matched && isRenderableCandidateUrl(matched.url)),
        );
    }
}

/**
 * 宫格整图（quality 模式未拆分前）路径特征。
 * 拆分后的单格首帧在 first_frame/ 下；若用宫格整图覆盖单格 URL，缩略图会在「整图/单格」间闪烁。
 */
function isStoryboardGridCompositeUrl(url) {
    const value = String(url || '').toLowerCase();
    if (!value) return false;
    if (value.includes('/storyboard/temp/')) return true;
    if (value.includes('/grid/') || value.includes('grid_result') || value.includes('grid-image')) return true;
    return false;
}

/** 合并首帧/视频 URL：禁止用宫格整图覆盖已有单格结果 */
function preferSceneMediaUrl(current, next) {
    if (!isRenderableCandidateUrl(next)) return current || '';
    const nextUrl = String(next).trim();
    const curUrl = current ? String(current).trim() : '';
    if (!curUrl) return nextUrl;
    if (curUrl === nextUrl) return curUrl;
    if (isStoryboardGridCompositeUrl(nextUrl) && !isStoryboardGridCompositeUrl(curUrl)) {
        return curUrl;
    }
    return nextUrl;
}

function upsertSceneCandidateFromTask(sceneId, assetType, taskInfo) {
    if (!taskInfo || !taskInfo.asset_id) return;
    if (!state.sceneCandidates) state.sceneCandidates = {};
    if (!state.sceneCandidates[sceneId]) state.sceneCandidates[sceneId] = { images: [], videos: [] };
    const listKey = assetType === 'video' ? 'videos' : 'images';
    const list = state.sceneCandidates[sceneId][listKey] || [];
    const assetId = taskInfo.asset_id;
    let candidate = list.find(item => String(item.id) === String(assetId));
    if (!candidate) {
        candidate = { id: assetId, url: '', status: null, selected: true };
        list.unshift(candidate);
    }
    const nextUrl = taskInfo.result_url;
    if (isRenderableCandidateUrl(nextUrl)) {
        candidate.url = String(nextUrl).trim();
    } else if (nextUrl === '' || nextUrl == null) {
        // 任务尚未产出：保留已有合法 URL；非法多图 URL 清空为 loading
        if (!isRenderableCandidateUrl(candidate.url)) candidate.url = '';
    } else if (!isRenderableCandidateUrl(candidate.url)) {
        candidate.url = '';
    }
    if (taskInfo.status !== undefined && taskInfo.status !== null) {
        candidate.status = taskInfo.status;
    }
    // 关联任务 ID：候选卡「查看生成状态时间轴」
    if (taskInfo.ai_tool_id) {
        candidate.aiToolId = taskInfo.ai_tool_id;
    }
    if (Number(taskInfo.cancel_requested) === 1) {
        candidate.cancelRequested = true;
        const key = candidate.aiToolId == null || candidate.aiToolId === '' ? '' : String(candidate.aiToolId);
        if (key) {
            if (!state.sceneTaskCancelByToolId) state.sceneTaskCancelByToolId = {};
            if (state.sceneTaskCancelByToolId[key] !== 'cancelled') {
                state.sceneTaskCancelByToolId[key] = 'cancelling';
            }
        }
    }
    candidate.status = applySceneTaskCancelGuard(
        candidate.aiToolId,
        candidate.status,
        isRenderableCandidateUrl(candidate.url),
    );
    // 失败原因（如内容违规）随候选保留，供占位符展示违规变体
    if (taskInfo.error) {
        candidate.error = taskInfo.error;
    }
    list.forEach(item => {
        item.selected = String(item.id) === String(assetId);
    });
    state.sceneCandidates[sceneId][listKey] = list;
}

// 记录 dialogue 的 audio 签名快照，用于 applyTaskStatus 后对比哪些行的 audio 变化、需单独刷新。
function snapshotDialogueAudio(scene) {
    const map = {};
    (scene?.dialogues || []).forEach(d => {
        map[d.id] = `${d.audioUrl || ''}|${d.audioStatus ?? ''}`;
    });
    return map;
}

function applyTaskStatus(scene, data, requestSelection) {
    if (!scene) return;
    // 延迟选中：生成中任务先 upsert 占位卡（不触碰选中态与画面 URL；
    // 成功后后端自动切换选中，走下方既有 selected 路径完成画面替换）
    ['first_frame', 'video'].forEach((key) => {
        const gen = data.generating?.[key];
        if (gen) upsertGeneratingCandidate(scene.id, key, gen);
    });
    const firstFrameCurrent = isPollAssetSelectionCurrent(scene, 'first_frame', requestSelection);
    const videoCurrent = isPollAssetSelectionCurrent(scene, 'video', requestSelection);
    if (firstFrameCurrent && data.first_frame && data.first_frame.asset_id) scene.selectedFirstFrameId = data.first_frame.asset_id;
    if (firstFrameCurrent && data.first_frame && isRenderableCandidateUrl(data.first_frame.result_url)) {
        scene.firstFrameUrl = preferSceneMediaUrl(scene.firstFrameUrl, data.first_frame.result_url);
    }
    if (data.last_frame && isRenderableCandidateUrl(data.last_frame.result_url)) {
        scene.lastFrameUrl = preferSceneMediaUrl(scene.lastFrameUrl, data.last_frame.result_url);
    }
    if (videoCurrent && data.video && data.video.asset_id) scene.selectedVideoId = data.video.asset_id;
    if (videoCurrent && data.video && isRenderableCandidateUrl(data.video.result_url)) {
        scene.videoUrl = preferSceneMediaUrl(scene.videoUrl, data.video.result_url);
    }
    if (firstFrameCurrent) upsertSceneCandidateFromTask(scene.id, 'first_frame', data.first_frame);
    if (videoCurrent) upsertSceneCandidateFromTask(scene.id, 'video', data.video);
    // 记录各资产失败原因（内容违规时供候选占位符展示违规变体，不弹窗）
    if (data.first_frame && data.first_frame.error) {
        scene.firstFrameError = data.first_frame.error;
    }
    if (data.last_frame && data.last_frame.error) {
        scene.lastFrameError = data.last_frame.error;
    }
    if (data.video && data.video.error) {
        scene.videoError = data.video.error;
    }
    // 视频助手模式下，首帧生成完成后同步到输入区首帧槽
    if ((state.chatMode === 'video' || state.chatMode === 'aivideo') && state.currentSceneId === scene.id) {
        refreshSceneFirstFrameSlot(scene);
    }
    (data.dialogues || []).forEach(d => {
        const dialogue = (scene.dialogues || []).find(item => item.id === d.dialogue_id);
        if (dialogue) {
            // 仅当新音频 URL 落地时才清除「旧配音」标记；单纯状态流转不清除
            if (d.audio_url) {
                if (d.audio_url !== dialogue.audioUrl) dialogue.audioStale = false;
                dialogue.audioUrl = d.audio_url;
            }
            dialogue.audioStatus = d.status;
            dialogue.audioError = d.error || '';
        }
    });
    // 音源口径同步：首条配音落地时后端会把 audio_embedded 锁定为 1（视频原声，不自动切 TTS）。
    // 播放引擎与「音频来源」面板据此保持一致（无配音时前端禁选 TTS）。
    if (data.audio_embedded != null) {
        scene.audioEmbedded = Boolean(data.audio_embedded);
    }
    const videoToolId = data.video?.ai_tool_id ?? scene.taskStatus?.video_ai_tool_id ?? null;
    let videoStatus = videoCurrent && data.video ? data.video.status : scene.taskStatus?.video ?? null;
    videoStatus = applySceneTaskCancelGuard(
        videoToolId,
        videoStatus,
        Boolean(videoCurrent && data.video && isRenderableCandidateUrl(data.video.result_url)),
    );
    // 图片任务同样过取消标记防护，取消后旧轮询不能把首帧写回「生成中」
    const frameToolId = data.first_frame?.ai_tool_id ?? scene.taskStatus?.first_frame_ai_tool_id ?? null;
    let frameStatus = firstFrameCurrent && data.first_frame ? data.first_frame.status : scene.taskStatus?.first_frame ?? null;
    frameStatus = applySceneTaskCancelGuard(
        frameToolId,
        frameStatus,
        Boolean(firstFrameCurrent && data.first_frame && isRenderableCandidateUrl(data.first_frame.result_url)),
    );
    scene.taskStatus = {
        first_frame: frameStatus,
        last_frame: data.last_frame ? data.last_frame.status : null,
        video: videoStatus,
        // 关联任务 ID：候选列表未加载时的回退占位卡也要能查看生成状态时间轴
        first_frame_ai_tool_id: data.first_frame?.ai_tool_id ?? scene.taskStatus?.first_frame_ai_tool_id ?? null,
        video_ai_tool_id: videoToolId,
    };
    // 后端在分镜下所有配音完成后，会把 scene.duration 同步为音频求和（浮点秒），
    // 此处即时同步到本地 state，并标记 _durationChanged 供 applySceneUpdate 刷新进度行。
    if (data.scene_duration != null) {
        const newDuration = Number(data.scene_duration);
        if (Number.isFinite(newDuration) && Math.abs(newDuration - (scene.duration || 0)) > 1e-9) {
            applySceneDuration(scene, newDuration);
            scene._durationChanged = true;
        }
    }
}

function hasRunning(data) {
    const vals = [
        data.first_frame ? data.first_frame.status : null,
        data.last_frame ? data.last_frame.status : null,
        data.video ? data.video.status : null,
        ...(data.dialogues || []).map(d => d.status),
    ];
    // 延迟选中：生成中任务不占据选中指针，进度由 generating 字段驱动（含排队/下载等非终态）
    const generatingVals = ['first_frame', 'last_frame', 'video']
        .map(key => data.generating?.[key]?.status ?? null);
    // 选中资产口径与 generating 对齐：DOWNLOADING(6) 仍在跑（如手动点选了下载中候选），不提前停轮询
    return vals.some(v => v === 0 || v === 1 || v === 6)
        || generatingVals.some(v => [0, 1, 3, 4, 5, 6].includes(v));
}

/**
 * 轮询签名：任一字段变化视为「有进展」，调度器据此重置退避与软超时计时。
 * 取状态 + 产物 URL + 配音状态——下载类任务靠 URL 落地驱动签名变化。
 */
function sceneTaskSignature(data) {
    return JSON.stringify([
        data.first_frame?.status ?? null,
        data.first_frame?.result_url ?? null,
        data.last_frame?.status ?? null,
        data.last_frame?.result_url ?? null,
        data.video?.status ?? null,
        data.video?.result_url ?? null,
        ['first_frame', 'last_frame', 'video'].map(key => data.generating?.[key]?.status ?? null),
        (data.dialogues || []).map(d => [d.dialogue_id ?? null, d.status ?? null, d.audio_url ?? null]),
        data.audio_embedded ?? null,
        data.scene_duration ?? null,
    ]);
}

/**
 * 延迟选中：用 generating 信息 upsert 候选占位卡（url 空 → 渲染「生成中」占位）。
 * 不改 selected 标记——旧资产保持选中展示，新任务成功后由后端切换选中、
 * 下一轮 selected info 走 upsertSceneCandidateFromTask 完成替换。
 */
function upsertGeneratingCandidate(sceneId, assetType, genInfo) {
    if (!genInfo || !genInfo.asset_id) return;
    if (assetType !== 'first_frame' && assetType !== 'video') return; // last_frame 无候选区，不展示
    if (!state.sceneCandidates) state.sceneCandidates = {};
    if (!state.sceneCandidates[sceneId]) state.sceneCandidates[sceneId] = { images: [], videos: [] };
    const listKey = assetType === 'video' ? 'videos' : 'images';
    const list = state.sceneCandidates[sceneId][listKey] || [];
    const assetId = genInfo.asset_id;
    let candidate = list.find(item => String(item.id) === String(assetId));
    if (!candidate) {
        candidate = { id: assetId, url: '', status: genInfo.status ?? null, selected: false };
        list.unshift(candidate);
    } else if (genInfo.status !== undefined && genInfo.status !== null) {
        candidate.status = genInfo.status;
    }
    // 关联任务 ID：生成中占位卡「查看生成状态时间轴」
    if (genInfo.ai_tool_id) {
        candidate.aiToolId = genInfo.ai_tool_id;
    }
    if (Number(genInfo.cancel_requested) === 1) {
        candidate.cancelRequested = true;
        const key = String(candidate.aiToolId || '');
        if (key) {
            if (!state.sceneTaskCancelByToolId) state.sceneTaskCancelByToolId = {};
            if (state.sceneTaskCancelByToolId[key] !== 'cancelled') {
                state.sceneTaskCancelByToolId[key] = 'cancelling';
            }
        }
    }
    // generating 行带可播 URL 时填入候选卡（防御性：当前后端在生成/下载阶段不写
    // result_url，此路径正常不触发，占位卡仍显示「生成中」）；仅可渲染才写，
    // 已有合法 URL 不被空值清掉
    if (isRenderableCandidateUrl(genInfo.result_url)) {
        candidate.url = String(genInfo.result_url).trim();
    }
    candidate.status = applySceneTaskCancelGuard(
        candidate.aiToolId,
        candidate.status,
        isRenderableCandidateUrl(candidate.url),
    );
    state.sceneCandidates[sceneId][listKey] = list;
}

// 局部更新某分镜变化波及的 UI 区域，替代全量 renderApp。
function applySceneUpdate(scene, changedDialogueIds) {
    if (!scene) return;
    // 1. 时间线/grid 中该分镜的缩略图（durationLabel 变化会随此重渲）
    updateSceneThumb(scene);
    updateAutoCompleteHeader();
    // 2 & 3. 当前选中分镜的主预览 + 右侧候选网格（预览 caption 含 durationLabel）
    updateCurrentSceneDetail(scene);
    updateDigitalHumanAudioHint(scene);
    // 4. audio 发生变化的单条对话行（按行粒度，避免触碰正在编辑的其他行）
    (changedDialogueIds || []).forEach(did => updateDialogueRow(scene, did));
    // 5. 「音频来源」面板：配音落地（TTS 按钮 禁用→可选）、后端音源锁定翻转、
    //    音色替换收尾都会改变其状态；签名防抖，输入未变时不重建
    updateDialogueAudioSourcePanel(scene);
    // 6. 若本分镜 duration 被音频同步刷新过，工作台输入框与进度行总时长需单独更新
    if (scene._durationChanged) {
        updateSceneDurationInput(scene);
        updateTimelineProgress();
        scene._durationChanged = false;
    }
}

/**
 * 生成收尾：刷新候选列表并重绘，把「生成中」占位卡修正为最终状态（成功/失败占位），
 * 同时用选中候选的最新 URL 回写主预览（最后一轮轮询可能尚未拿到，如用户改选/失败收尾场景）。
 * 整段自捕获异常：抛出会走调度器错误重试路径，导致已停轮询复活。
 */
async function finishScenePolling(sceneId) {
    // [shot-conformity] 独立模块挂点：角标节点补建 + 守望后台审查结果（自带容错）。
    // ⚠️ 必须放在 pollHadActivity 门控**之前**：首轮轮询（initial=2000ms）就已终态
    // 时 pollHadActivity 为空，早退会让守望根本不启动，角标要等刷新页面才出现。
    // 两者对「无图 / 无 3D 代码」都自行跳过，调用方无需预检。
    mountShotConformityBadge(sceneId);
    watchShotConformity(sceneId);
    if (!pollHadActivity[sceneId]) return;
    delete pollHadActivity[sceneId];
    try {
        await loadSceneCandidates(sceneId);
        applySceneTaskCancelGuardToScene(sceneId);
        const scene = state.scenes.find(item => item.id === sceneId);
        if (scene) {
            const selVideo = (state.sceneCandidates[sceneId]?.videos || []).find(item => item.selected);
            if (selVideo?.url) {
                scene.videoUrl = preferSceneMediaUrl(scene.videoUrl, selVideo.url);
                if (selVideo.id) scene.selectedVideoId = selVideo.id;
            }
            const selImage = (state.sceneCandidates[sceneId]?.images || []).find(item => item.selected);
            if (selImage?.url) {
                scene.firstFrameUrl = preferSceneMediaUrl(scene.firstFrameUrl, selImage.url);
                if (selImage.id) scene.selectedFirstFrameId = selImage.id;
            }
            applySceneUpdate(scene, []);
            // 候选区回写可能刚补上 firstFrameUrl：再补建一次角标节点
            // （结论未到时是隐藏占位，随后由守望轮询原位替换）。
            mountShotConformityBadge(sceneId);
        }
    } catch (e) { /* 收尾失败不影响主流程 */ }
}

export function pollSceneTaskStatus(sceneId) {
    const key = `scene:${sceneId}`;
    if (scheduler.isActive(key)) return;
    scheduler.schedule(key, async () => {
        const sceneAtRequest = state.scenes.find(item => item.id === sceneId);
        const requestSelection = captureAssetSelection(sceneAtRequest);
        const data = await api.getSceneTaskStatus(sceneId);
        const scene = state.scenes.find(item => item.id === sceneId);
        if (!scene) return { done: true };
        // apply 前记录 dialogue audio 快照，apply 后对比出变化的行（仅这些行需局部刷新）
        const beforeAudio = snapshotDialogueAudio(scene);
        applyTaskStatus(scene, data, requestSelection);
        const changedDialogueIds = (scene.dialogues || [])
            .filter(d => beforeAudio[d.id] !== `${d.audioUrl || ''}|${d.audioStatus ?? ''}`)
            .map(d => d.id);
        // 局部更新该分镜相关 UI，不再全量重建
        applySceneUpdate(scene, changedDialogueIds);
        if (hasRunning(data)) {
            pollHadActivity[sceneId] = true;
            return { done: false, signature: sceneTaskSignature(data) };
        }
        await finishScenePolling(sceneId);
        return { done: true };
    }, SCHEDULER_OPTS);
}

export function pollImageBatchStatus(batchId, callbacks = {}) {
    if (!batchId) return;
    const key = `batch:${batchId}`;
    if (scheduler.isActive(key)) return;
    scheduler.schedule(key, async () => {
        const data = await api.getStoryboardImageBatchStatus(batchId);
        if (callbacks.onUpdate) callbacks.onUpdate(data);
        for (const item of data.items || []) {
            if (item.scene_id && (item.status === 'running' || item.status === 'completed')) {
                pollSceneTaskStatus(item.scene_id);
            }
        }
        if (data.status === 'pending' || data.status === 'running') {
            return {
                done: false,
                signature: JSON.stringify([
                    data.status,
                    (data.items || []).map(item => [item.scene_id ?? null, item.status ?? null]),
                ]),
            };
        }
        if (callbacks.onTerminal) callbacks.onTerminal(data);
        return { done: true };
    }, {
        ...SCHEDULER_OPTS,
        onError: e => { if (callbacks.onRecoverableError) callbacks.onRecoverableError(e); },
        onGiveUp: e => {
            SCHEDULER_OPTS.onGiveUp();
            if (callbacks.onGiveUp) callbacks.onGiveUp(e);
        },
        onDeadline: () => {
            SCHEDULER_OPTS.onDeadline();
            if (callbacks.onGiveUp) callbacks.onGiveUp(new Error('batch polling deadline'));
        },
    });
}

export function resumePollingTasks() {
    for (const scene of state.scenes) {
        pollSceneTaskStatus(scene.id);
    }
    if (state.currentSceneId) {
        hydrateVoiceReplace(state.currentSceneId);
    }
}

const VOICE_REPLACE_IN_FLIGHT = ['queued', 'asr', 'matching', 'converting', 'muxing'];

export function isVoiceReplaceInFlight(job) {
    return !!(job && VOICE_REPLACE_IN_FLIGHT.includes(String(job.status || '')));
}

export function setVoiceReplaceJob(sceneId, job) {
    if (!state.voiceReplaceBySceneId) state.voiceReplaceBySceneId = {};
    state.voiceReplaceBySceneId[sceneId] = job || null;
}

export async function hydrateVoiceReplace(sceneId) {
    if (!sceneId) return;
    try {
        const data = await api.getSceneVoiceReplace(sceneId);
        setVoiceReplaceJob(sceneId, data.job || null);
        if (state.currentSceneId === sceneId) {
            refresh([Region.LEFT_TAB_BODY]);
        }
        if (isVoiceReplaceInFlight(data.job)) {
            pollVoiceReplace(sceneId);
        }
    } catch (_) { /* 音色替换状态失败不阻断主流程 */ }
}

export function pollVoiceReplace(sceneId) {
    if (!sceneId) return;
    const key = `voiceReplace:${sceneId}`;
    if (scheduler.isActive(key)) return;
    scheduler.schedule(key, async () => {
        const data = await api.getSceneVoiceReplace(sceneId);
        const job = data.job || null;
        const prev = state.voiceReplaceBySceneId?.[sceneId] || null;
        setVoiceReplaceJob(sceneId, job);
        if (state.currentSceneId === sceneId) {
            refresh([Region.LEFT_TAB_BODY]);
        }
        if (isVoiceReplaceInFlight(job)) {
            return { done: false, signature: JSON.stringify([job?.status ?? null]) };
        }
        if (job && job.status === 'completed' && prev && prev.status !== 'completed') {
            await loadSceneCandidates(sceneId);
            const scene = state.scenes.find(item => item.id === sceneId);
            const selected = (state.sceneCandidates[sceneId]?.videos || []).find(item => item.selected);
            if (scene && selected?.url) {
                scene.videoUrl = selected.url;
                scene.audioEmbedded = true;
                if (selected.id) scene.selectedVideoId = selected.id;
            }
            if (scene) applySceneUpdate(scene);
        }
        return { done: true };
    }, SCHEDULER_OPTS);
}

// 剧本分段拆分任务轮询：见 docs/script/script_parser_incremental_split_design.md §13.3 §15。
// 维持固定节奏（growth=1），服务端 poll_after_ms 优先——拆分是用户正盯着的交互任务，
// 不做本地退避；错误路径维持原实现指数曲线（首错 8s→16s→20s 封顶），新增连续失败放弃。
// 放弃/超时必须走 onError 终态：调用方（events.js/bootstrap.js）只在回调里清
// isGeneratingFromScript，静默放弃会让进度弹窗永久停在 running。
const SPLIT_TERMINAL_STATUSES = ['completed', 'failed', 'cancelled'];
const SPLIT_INTERACTIVE_STATUSES = ['paused', 'waiting_auth'];

export function pollScriptSplitTask(taskId, callbacks = {}) {
    if (!taskId) return;
    const key = `split:${taskId}`;
    if (scheduler.isActive(key)) return;
    scheduler.schedule(key, async () => {
        const data = await api.getScriptSplitTaskStatus(taskId);
        if (callbacks.onUpdate) callbacks.onUpdate(data);
        if (SPLIT_TERMINAL_STATUSES.indexOf(data.status) >= 0) {
            if (data.status === 'completed') {
                try {
                    const result = await api.getScriptSplitTaskResult(taskId);
                    if (callbacks.onComplete) callbacks.onComplete(result, data);
                } catch (e) {
                    if (callbacks.onError) callbacks.onError(e);
                }
            } else {
                if (callbacks.onError) callbacks.onError(new Error(data.message || `${t('label_task', '任务')} ${data.status}`));
            }
            return { done: true };
        }
        if (SPLIT_INTERACTIVE_STATUSES.indexOf(data.status) >= 0) {
            if (callbacks.onPaused) callbacks.onPaused(data);
            return { done: true };
        }
        return {
            done: false,
            pollAfterMs: data.poll_after_ms || undefined,
            signature: JSON.stringify([data.status ?? null, data.progress ?? null]),
        };
    }, {
        initial: POLL_INTERVAL,
        growth: 1,
        max: POLL_INTERVAL,
        // 原实现首错即 POLL_INTERVAL*2（errorBackoff 初始 1、失败 ×2），保持一致，
        // 避免服务端故障时海量客户端比旧版更早重试
        errorInitial: POLL_INTERVAL * 2,
        errorMax: POLL_INTERVAL * 5,
        onError: e => { if (callbacks.onRecoverableError) callbacks.onRecoverableError(e); },
        onGiveUp: () => {
            if (callbacks.onError) {
                callbacks.onError(new Error('网络持续异常，已停止查询拆分进度；请检查网络后刷新页面查看结果'));
            }
        },
        onDeadline: () => {
            if (callbacks.onError) {
                callbacks.onError(new Error('拆分任务长时间无进展，已停止查询；请刷新页面查看最新状态'));
            }
        },
    });
}

export function stopScriptSplitTaskPolling(taskId) {
    scheduler.cancel(`split:${taskId}`);
}
