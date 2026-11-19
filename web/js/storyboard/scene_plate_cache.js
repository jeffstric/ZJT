/**
 * 场景朝向分桶缓存（Scene Plate Angle Cache）ensure 模块。
 *
 * 机位朝向与场景基准差异 ≥ 阈值（90°，2026-11-19 起）的分镜，生成分镜图前
 * 用空场景图替换场景库照片。生成带 3D 俯视鸟瞰图做参考（前端渲染上传，
 * 服务端 image_edit 锚定空间结构；铁律仍禁止场景照片进链路），无鸟瞰或
 * 失败降级纯 t2i。复用优先：桶图存 location 级 reference_images，每场景
 * (location × 画幅) 只保留一张——已有任意桶图直接复用（优先桶3/180°），
 * 绝不重建（桶图间无共同视觉锚，多图必然互相矛盾）。
 *
 * 分工：桶判定/方位清单/提交/落库全部在服务端（方位清单程序化生成，
 * 不经 LLM）；前端只做编排——生图前渲染鸟瞰 + 调 ensure、轮询出图终态、
 * 把桶图写回 prompt_json.scene_plate 分镜级缓存（后端
 * _collect_reference_image_items 据此把场景项替换为桶图）。
 * 任何失败静默降级默认照片，不阻断生图。
 *
 * 分镜级缓存的新鲜度由服务端保证（每次 ensure 都按当前机位重算偏角，
 * 机位改过/桶图被清时服务端返回 not_needed 或重新提交），前端不做本地
 * 保鲜判定——与 spatial_snapshot 的「本地比对机位」不同，这里判定真源
 * （reference_yaw + 场景代码）只有服务端齐全。
 */
import state from './state.js';
import { ensureScenePlate, getScenePlateStatus, updateScenePrompt } from './api.js';
import { showToast, t } from './utils.js';
import { ensureTopViewUrl } from './three_topview_capture.js';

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

/** 把桶图写回分镜级缓存（幂等：url/bucket/ratio 全同则不写库）。返回是否落库。 */
export async function saveScenePlateRecord(sceneId, plate) {
    const scene = state.scenes.find((item) => item.id === sceneId);
    const prompt = scene && scene._fullPrompt;
    if (!prompt || typeof prompt !== 'object' || !plate || !plate.url) return false;
    const current = prompt.scene_plate;
    if (
        current && typeof current === 'object'
        && current.url === plate.url
        && Number(current.bucket) === Number(plate.bucket)
        && String(current.ratio || '') === String(plate.ratio || '')
    ) {
        return false;
    }
    const payload = {
        ...prompt,
        scene_plate: {
            url: plate.url,
            bucket: Number(plate.bucket),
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
// 提交 t2i / 重复轮询。进行中直接按 not_needed 返回（调用方走默认照片路径）。
const inFlightScenes = new Set();

/**
 * 单镜 ensure 全链路：ensure → （submitted 时）轮询终态 → 写分镜级缓存。
 * options.onSubmitted：首次提交 t2i 后回调（用于提示「首次约 1 分钟」）。
 * 返回 {status:'applied'|'not_needed'|'failed', url?}；网络异常按 failed 处理，
 * 绝不抛错（生图主流程不因前置缓存中断）。
 */
export async function ensureScenePlateForScene(sceneId, { ratio = '', onSubmitted = null } = {}) {
    if (inFlightScenes.has(sceneId)) {
        return { status: 'not_needed' };
    }
    inFlightScenes.add(sceneId);
    try {
        const prompt = promptOf(sceneId);
        if (!prompt) return { status: 'not_needed' };
        const ratioText = String(ratio || state.workflowRatio || '').trim() || '16:9';
        // 鸟瞰参考图（location 级会话缓存，仅无桶图需要新建时才真正渲染上传）；
        // 失败返回空串 → 不带字段 → 服务端降级纯 t2i
        const topViewUrl = await ensureTopViewUrl(sceneId);
        const ensureConfig = { ratio: ratioText };
        if (topViewUrl) ensureConfig.top_view_url = topViewUrl;
        const ensured = await ensureScenePlate(sceneId, ensureConfig);
        if (!ensured || typeof ensured !== 'object') return { status: 'failed' };

        if (ensured.status === 'not_needed') return { status: 'not_needed' };

        if (ensured.status === 'ready') {
            await saveScenePlateRecord(sceneId, {
                url: ensured.url,
                bucket: ensured.bucket,
                ratio: ensured.ratio || ratioText,
            });
            return { status: 'applied', url: ensured.url, reused: ensured.reused === true };
        }

        if (ensured.status !== 'submitted') return { status: 'failed' };

        if (typeof onSubmitted === 'function') {
            try { onSubmitted(sceneId); } catch (_) { /* 提示回调不阻断 */ }
        }

        // t2i 提交成功，轮询出图终态（服务端完成时自动落盘+写回 location）
        const deadline = Date.now() + SCENE_PLATE_POLL_TIMEOUT_MS;
        while (Date.now() < deadline) {
            await sleep(SCENE_PLATE_POLL_INTERVAL_MS);
            const status = await getScenePlateStatus(sceneId, {
                projectId: ensured.project_id,
                ratio: ensured.ratio || ratioText,
                bucket: ensured.bucket,
            });
            if (status && status.status === 'ready') {
                await saveScenePlateRecord(sceneId, {
                    url: status.url,
                    bucket: status.bucket,
                    ratio: status.ratio || ensured.ratio || ratioText,
                });
                return { status: 'applied', url: status.url };
            }
            if (status && status.status === 'failed') {
                return { status: 'failed' };
            }
        }
        return { status: 'failed' };
    } catch (error) {
        console.warn(`[scene-plate] scene=${sceneId} ensure 失败:`, error);
        return { status: 'failed' };
    } finally {
        inFlightScenes.delete(sceneId);
    }
}

/**
 * 生图前的静默 ensure 入口：逐镜串行（同场景同桶的后续镜直接命中复用，
 * 不会重复提交 t2i）。单镜失败只计数汇总，不阻断生图提交。
 * options.onSubmitted：某镜首次提交 t2i 时的回调（单镜生图路径用来提示等待原因）。
 */
export async function ensureScenePlatesQuiet(sceneIds, { onProgress = null, onSubmitted = null } = {}) {
    const stats = { applied: 0, reused: 0, skipped: 0, failed: 0, total: 0 };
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
