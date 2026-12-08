/**
 * 对面空场景图（Scene Plate Angle Cache）ensure 模块。
 *
 * 机位偏角 |Δ| ≥ 90° 的分镜，生成分镜图前用一张空场景图替换场景库照片。
 * 这一张覆盖整个对面半圈（90°～180° 与 -180°～-90°），不再按 60° 分格。
 * 标签固定为「对面」。生成带 opposite 平视 3D 截图 + 俯视鸟瞰 + 默认照片
 * （前端渲染上传，服务端按实际可用项 image_edit），缺图或失败单项降级。复用优先：对面图存
 * location 级 reference_images，每场景 (location × 画幅) 只保留这一张，
 * 已有则直接复用，绝不另建（多图没有共同视觉锚，必然互相矛盾）。
 * 画幅固定 16:9（2026-11-22 用户二次拍板，场景库口径）：对面图是场景级
 * 资产，与照片/角色图同为横屏展示；分镜生图输出画幅由请求 workflow_ratio
 * 锁定，16:9 参考注入 9:16 生图的画幅差由机位隔离指令「严禁照抄视角构图」
 * 与请求画幅参数兜底（2026-11-22 上午试行的「跟 workflow_ratio」口径作废——
 * 真机产出竖屏对面图与用户预期不符）。
 *
 * 分工：偏角判定/方位清单/提交/落库全部在服务端（方位清单程序化生成，
 * 不经 LLM）；前端只做编排——生图前渲染鸟瞰 + 调 ensure、轮询出图终态、
 * 把对面图写回 prompt_json.scene_plate 分镜级缓存（后端
 * _collect_reference_image_items 据此把场景项替换为对面图）；命中对面图的
 * 镜再渲染本镜绿标鸟瞰写回 prompt_json.shot_top_view_image（后端注入图2位
 * + 机位隔离指令，路线A三件套）。任何失败静默降级默认照片，不阻断生图。
 *
 * 2026-12-07 变更：
 * 1. 本镜绿标鸟瞰改为**全镜必传**（不再只在对面图镜渲染）——旧实现把
 *    ensureShotTopViewUrl 放在服务端 not_needed 判定的 else 分支里，同向机位
 *    （|Δ|<90°）的分镜永远拿不到鸟瞰（真机：任务 14926 无鸟瞰、14925 有）。
 * 2. 对面图注入侧默认停用（后端 SCENE_PLATE_INJECTION_ENABLED=False），场景项
 *    改传「场景顶视图」（由场景默认照片 AI 生成，见 photo_topview_cache.js）。
 *    ensure/轮询链路保留，随时可回滚。
 *
 * 分镜级缓存的新鲜度由服务端保证（每次 ensure 都按当前机位重算偏角，
 * 机位改过或对面图被清时服务端返回 not_needed 或重新提交），前端不做本地
 * 保鲜判定。判定真源（reference_yaw + 场景代码）只有服务端齐全。
 */
import state from './state.js';
import { ensureScenePlate, getScenePlateStatus, updateScenePrompt } from './api.js';
import { isSpatialGenerationAvailable } from './state.js';
import { showToast, t } from './utils.js';
import { ensureTopViewUrl, ensureOppositeViewUrl, ensureShotTopViewUrl } from './three_topview_capture.js';

// t2i 出图轮询节奏与预算（与后端 SCENE_PLATE_T2I_WAIT_TIMEOUT_SECONDS 对齐）
export const SCENE_PLATE_POLL_INTERVAL_MS = 3000;
export const SCENE_PLATE_POLL_TIMEOUT_MS = 5 * 60 * 1000;

function promptOf(sceneId) {
    const scene = state.scenes.find((item) => item.id === sceneId);
    const prompt = scene && scene._fullPrompt;
    if (!prompt || typeof prompt.three_scene_code !== 'string' || !prompt.three_scene_code.trim()) {
        return null;
    }
    return prompt;
}

/** 把对面图写回分镜级缓存（幂等：url/ratio 全同则不写库）。返回是否落库。 */
export async function saveScenePlateRecord(sceneId, plate) {
    const scene = state.scenes.find((item) => item.id === sceneId);
    const prompt = scene && scene._fullPrompt;
    if (!prompt || typeof prompt !== 'object' || !plate || !plate.url) return false;
    const current = prompt.scene_plate;
    if (
        current && typeof current === 'object'
        && current.url === plate.url
        && String(current.ratio || '') === String(plate.ratio || '')
    ) {
        return false;
    }
    const payload = {
        ...prompt,
        scene_plate: {
            url: plate.url,
            ratio: String(plate.ratio || ''),
            generated_at: new Date().toISOString(),
        },
    };
    await updateScenePrompt(sceneId, payload);
    scene._fullPrompt = payload;
    return true;
}

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

// 同一镜的进行中 ensure 守卫：单镜生图与批量预热可能并发触发，避免重复
// 提交 t2i / 重复轮询。Map<sceneId, Promise>——并发调用共享同一个 Promise，
// 拿到与创建者一致的结果（旧实现直接按 not_needed 返回，并发调用方会带着
// 默认照片抢跑提交，绕过仍在构建中的对面图）。
const inFlightScenes = new Map();

/**
 * 单镜 ensure 全链路：ensure → （submitted 时）轮询终态 → 写分镜级缓存。
 * options.onSubmitted：首次提交 t2i 后回调（用于提示「首次约 1 分钟」；
 * 并发共享时只有创建者的回调生效）。
 * 返回 {status:'applied'|'not_needed'|'failed', url?}；网络异常按 failed 处理，
 * 绝不抛错（生图主流程不因前置缓存中断）。
 */
export async function ensureScenePlateForScene(sceneId, { onSubmitted = null } = {}) {
    // 3D 底图是商业能力：能力位关闭时不发请求（后端同口径返回 403）。
    if (!isSpatialGenerationAvailable()) return null;
    const existing = inFlightScenes.get(sceneId);
    if (existing) return existing;
    const promise = runScenePlateEnsure(sceneId, onSubmitted);
    inFlightScenes.set(sceneId, promise);
    try {
        return await promise;
    } finally {
        // 仅创建者清理，且校验 Map 里仍是同一个 Promise（防误删后来者的条目）
        if (inFlightScenes.get(sceneId) === promise) inFlightScenes.delete(sceneId);
    }
}

/** ensure 全链路主体（由 ensureScenePlateForScene 包防重入 Promise）。 */
async function runScenePlateEnsure(sceneId, onSubmitted) {
    try {
        const prompt = promptOf(sceneId);
        if (!prompt) return { status: 'not_needed' };
        // 对面图画幅固定 16:9（场景库口径，2026-11-22 用户二次拍板，见文件头）。
        // 桶按 ratio 分键：旧画幅图（如 9:16 竖图）在下次 16:9 建桶写回时
        // 被 merge_bucket_plate 一并清掉，资产库不会一竖一横两条「对面」并存。
        const ratioText = '16:9';
        // 本镜带绿标机位的鸟瞰（分镜生图注入图2位）：2026-12-07 起**全镜必传**，
        // 必须在服务端 not_needed 判定之前渲染——旧实现把它放在 not_needed 的
        // else 分支里，导致同向机位（|Δ|<90°）的分镜永远拿不到鸟瞰
        // （真机：任务 14926 / scene 2825 无鸟瞰，14925 / scene 2827 有）。
        // 失败返回空串不阻断——后端无鸟瞰时跳过注入，不误导生图模型。
        const topviewUrl = await ensureShotTopViewUrl(sceneId);
        // opposite 平视 3D 与俯视鸟瞰独立 fail-open：任一为空不阻断另一图和 ensure。
        const oppositeViewUrl = await ensureOppositeViewUrl(sceneId);
        const locationTopViewUrl = await ensureTopViewUrl(sceneId);
        const ensureConfig = { ratio: ratioText };
        if (oppositeViewUrl) ensureConfig.opposite_view_url = oppositeViewUrl;
        if (locationTopViewUrl) ensureConfig.top_view_url = locationTopViewUrl;
        const ensured = await ensureScenePlate(sceneId, ensureConfig);
        if (!ensured || typeof ensured !== 'object') return { status: 'failed', topviewUrl };

        if (ensured.status === 'not_needed') return { status: 'not_needed', topviewUrl };

        if (ensured.status === 'ready') {
            await saveScenePlateRecord(sceneId, {
                url: ensured.url,
                ratio: ensured.ratio || ratioText,
            });
            return {
                status: 'applied',
                url: ensured.url,
                reused: ensured.reused === true,
                topviewUrl,
            };
        }

        if (ensured.status !== 'submitted') return { status: 'failed', topviewUrl };

        if (typeof onSubmitted === 'function') {
            try { onSubmitted(sceneId); } catch (_) { /* 提示回调不阻断 */ }
        }

        // t2i 提交成功，轮询出图终态（服务端完成时自动落盘+写回 location）。
        // 手性 FAIL 会重提交并返回新 project_id，必须跟过去，否则页面一直轮询旧任务。
        const deadline = Date.now() + SCENE_PLATE_POLL_TIMEOUT_MS;
        let projectId = ensured.project_id;
        while (Date.now() < deadline) {
            await sleep(SCENE_PLATE_POLL_INTERVAL_MS);
            const status = await getScenePlateStatus(sceneId, {
                projectId,
                ratio: ensured.ratio || ratioText,
            });
            if (status && status.status === 'submitted' && status.project_id) {
                projectId = status.project_id;
                continue;
            }
            if (status && status.status === 'ready') {
                await saveScenePlateRecord(sceneId, {
                    url: status.url,
                    ratio: status.ratio || ensured.ratio || ratioText,
                });
                return { status: 'applied', url: status.url, topviewUrl };
            }
            if (status && status.status === 'failed') {
                return { status: 'failed', topviewUrl };
            }
        }
        return { status: 'failed', topviewUrl };
    } catch (error) {
        console.warn(`[scene-plate] scene=${sceneId} ensure 失败:`, error);
        return { status: 'failed' };
    }
}

/**
 * 生图前的静默 ensure 入口：逐镜串行（同场景同画幅的后续镜直接命中复用，
 * 不会重复提交 t2i）。单镜失败只计数汇总，不阻断生图提交。
 * options.onSubmitted：某镜首次提交 t2i 时的回调（单镜生图路径用来提示等待原因）。
 *
 * 2026-12-07 起「3D 俯视鸟瞰图」改为全镜必传：每个带 three_scene_code 的分镜
 * 都会跑一次 ensureShotTopViewUrl，无论服务端 scene-plate 判定是否 not_needed。
 */
export async function ensureScenePlatesQuiet(sceneIds, { onProgress = null, onSubmitted = null } = {}) {
    const stats = { applied: 0, reused: 0, skipped: 0, failed: 0, total: 0, topview: 0 };
    const targets = (sceneIds || []).filter((sceneId) => promptOf(sceneId));
    stats.total = targets.length;
    let index = 0;
    for (const sceneId of targets) {
        index += 1;
        const result = await ensureScenePlateForScene(sceneId, { onSubmitted });
        if (result.status === 'applied') {
            stats.applied += 1;
            if (result.reused) stats.reused += 1;
        } else if (result.status === 'not_needed') stats.skipped += 1;
        else stats.failed += 1;
        // 鸟瞰是否成功上传（失败静默降级：后端无鸟瞰时跳过注入，不阻断生图）
        if (result.topviewUrl) stats.topview += 1;
        if (typeof onProgress === 'function') {
            try { onProgress(index, stats.total, sceneId, result); } catch (_) { /* 进度回调不阻断 */ }
        }
    }
    if (stats.failed) {
        showToast(
            t('msg_scene_plate_failed', '场景朝向参考图 {count} 张生成失败（已按默认场景图生成）')
                .replace('{count}', String(stats.failed)),
            'error',
        );
    }
    return stats;
}
