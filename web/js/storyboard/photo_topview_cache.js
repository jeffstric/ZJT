/**
 * 场景顶视图（由场景默认照片 AI 生成的俯视图）生图前兜底 ensure。
 *
 * 与 3D 渲染的「本镜绿标鸟瞰」（three_topview_capture.js）完全是两回事：
 * - 3D 鸟瞰：按 location.three_scene_code 重放渲染，**真实布局**，分镜级、必传；
 * - 场景顶视图（本模块）：由场景**默认照片**经 image_edit 生成，提示词就一句
 *   「我需要本图的顶视图」，**location 级一张**，替代默认照片作为生图的场景项参考。
 *   用途是提供材质/陈设外观，又不像默认照片那样把成图构图与门状态带偏。
 *
 * 分工：
 * - 主路径是**后台预生成**（场景照片落库时服务端 fire-and-forget 触发），
 *   正常情况下用户点生图时已经 ready，本模块直接短路返回；
 * - 本模块只做兜底：没 ready 就调一次 ensure 触发后台生成，并**短轮询**等它；
 *   超时/失败一律放行——后端注入侧读不到可用顶视图就回退默认场景照片，
 *   绝不阻断生图。
 *
 * 任何网络异常都按「放行」处理（返回空串），生图主流程不因前置缓存中断。
 */
import state from './state.js';
import { ensureLocationPhotoTopView } from './api.js';

// 等待预算（与后端 StoryboardAutoGenerateConstants.PHOTO_TOPVIEW_WAIT_SECONDS 对齐）：
// 2026-12-07 实测：单张 edit_image 从提交到落库约 155 秒（20:19:43 → 20:22:18），
// 旧值 60s 必然超时 → 首次生图踩空（没有场景参考图、各分镜纹理不一致）。
// 180s 留 25s 余量；超时仍放行不阻塞生图（后端回退默认照片）。
export const PHOTO_TOPVIEW_POLL_INTERVAL_MS = 3000;
export const PHOTO_TOPVIEW_WAIT_TIMEOUT_MS = 180 * 1000;

/** 分镜 prompt_json 里的 location id（与后端 _location_id 同口径）。 */
export function sceneLocationId(sceneId) {
    const scene = state.scenes.find((item) => item.id === sceneId);
    const prompt = scene && scene._fullPrompt;
    if (!prompt || typeof prompt !== 'object') return '';
    const location = prompt.location && typeof prompt.location === 'object' ? prompt.location : null;
    const source = prompt.source && typeof prompt.source === 'object' ? prompt.source : null;
    const key = location && (
        location.id || location.db_id || location.location_db_id
        || (source && (source.location_db_id || source.location_id))
    );
    return key ? String(key) : '';
}

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * 生图前兜底 ensure 一个分镜的场景顶视图。
 * 返回 { status: 'ready'|'generating'|'disabled'|'skipped', url? }；
 * 任何失败都返回 skipped（放行），绝不抛错。
 */
export async function ensurePhotoTopViewForScene(sceneId) {
    try {
        const locationId = sceneLocationId(sceneId);
        if (!locationId) return { status: 'skipped' };
        const first = await ensureLocationPhotoTopView(locationId);
        if (!first || typeof first !== 'object') return { status: 'skipped' };
        if (first.status === 'ready') return { status: 'ready', url: first.url || '' };
        if (first.status === 'disabled') return { status: 'disabled' };
        // generating：短轮询，超时放行（后端回退默认场景照片）
        const deadline = Date.now() + PHOTO_TOPVIEW_WAIT_TIMEOUT_MS;
        while (Date.now() < deadline) {
            await sleep(PHOTO_TOPVIEW_POLL_INTERVAL_MS);
            const next = await ensureLocationPhotoTopView(locationId);
            if (!next || typeof next !== 'object') return { status: 'skipped' };
            if (next.status === 'ready') return { status: 'ready', url: next.url || '' };
            if (next.status === 'disabled') return { status: 'disabled' };
        }
        return { status: 'generating' };
    } catch (error) {
        console.warn(`[photo-topview] scene=${sceneId} ensure 失败（放行，回退默认场景照片）:`, error);
        return { status: 'skipped' };
    }
}

/**
 * 批量入口：逐镜串行（同一 location 的后续镜直接命中 ready）。
 * 单镜失败只计数，不阻断。
 */
export async function ensurePhotoTopViewsQuiet(sceneIds) {
    const stats = { ready: 0, generating: 0, skipped: 0, disabled: 0, total: 0 };
    const seen = new Set();
    for (const sceneId of sceneIds || []) {
        const locationId = sceneLocationId(sceneId);
        if (!locationId || seen.has(locationId)) continue;
        seen.add(locationId);
        stats.total += 1;
        const result = await ensurePhotoTopViewForScene(sceneId);
        if (result.status === 'ready') stats.ready += 1;
        else if (result.status === 'generating') stats.generating += 1;
        else if (result.status === 'disabled') stats.disabled += 1;
        else stats.skipped += 1;
    }
    return stats;
}
